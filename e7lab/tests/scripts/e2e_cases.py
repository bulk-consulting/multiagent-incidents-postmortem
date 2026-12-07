"""Runs INSIDE the evaluated process (e7_run.py script mode, offline, fake model server, synthetic corpus): the E7 runner's own
run_all over four synthetic cases through the real graph and the real agents, observed or not.

    case SYN-010  Triage asks, the simulated analyst answers, the investigation resumes and ends with a diagnosis
    case SYN-022  the Reporting agent answers invalid JSON three times: the fallback report
    case SYN-016  the Research model server fails: the node error and the report built in code
    case SYN-009  the Reporting model server answers 401: an exception inside the Reporting node, then the fallback

A synthetic key-shaped MARKER sits in every case's reference cause (it ends up in the runner's rows): no file the run writes may
hold it. The optional third argument `run_all_control` runs the cases through the runner's run_all instead (it writes its
unmasked partial result to a temporary file after each case): the negative control that proves the test's disk scan sees it.

Arguments: <results name> <rows name> [run_all_control]: names INSIDE the --out-root of the run (written through e7_run.write_output: masked,
exclusive, outside the evaluated tree). The rows file is the runner's result without its timing fields (to compare a run with and
without the observers). When observed, the observations are checked here against what the fake server really received: every
Diagnosis and Reporting execution's base context must be the first user message of ITS requests, and every Research execution's
retrieved ids must be the findings of ITS case.
"""
import json
import sys
import tempfile
from pathlib import Path

import e7_observe
import e7_run
from e7_check import Checker

from agents.orchestration.tests import snapshot_harness as h

results_name, rows_name = sys.argv[1], sys.argv[2]
control = len(sys.argv) > 3 and sys.argv[3] == "run_all_control"
MARKER = "nvapi-E7LABSYNTHETICMARKER0001"  # key-shaped, synthetic: it must never reach the disk unmasked
checker = Checker()
tc, say, tools_, http_error = h.tool_call, h.say, h.call_tools, h.http_error
CASES = {"SYN-010": "Object storage reads fail with HTTP 503 in one region.", "SYN-022": "Gateway returns 502 after a config push.",
         "SYN-016": "Replica ran out of disk and writes fail.", "SYN-009": "Queue backlog keeps growing after a deploy of the scheduler."}


def triage_json(symptoms, service, enough=True, missing=()):
    return say(json.dumps({"symptoms": list(symptoms), "affected_service": service, "triggers": [], "category": None,
                           "enough_information": enough, "missing_information": list(missing), "related_incident": None}))


def listing(call_id):
    return tools_(tc(call_id, "list_investigations", {"service": "x"}))


QUERY = {"SYN-010": ["object storage read errors", "bad config push to a gateway"],
         "SYN-022": ["object storage read errors", "bad config push to a gateway"],
         "SYN-009": ["queue backlog after a deploy"]}  # the queries of the project's own scenarios: the candidates include the incident


def research(call_id, pm_id):
    return [tools_(tc(call_id, "find_similar_incidents", {"queries": QUERY[pm_id]})),
            tools_(tc(call_id + "b", "search_inside_incidents", {"searches": [{"post_mortem_id": pm_id, "query": "root cause",
                                                                           "why": "same symptom"}]}))]


def hypothesis(pm_id):
    return {"cause": f"The cause seen in {pm_id}.", "based_on": [pm_id], "matches": "m", "differs": "d", "same_trigger": "yes",
            "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}


def draft(pm_id):
    return say(json.dumps({"hypotheses": [hypothesis(pm_id)], "gaps": [], "search_request": "", "questions_for_analyst": []}))


def report(pm_id):
    pm = h.BY_ID[pm_id]
    return say(json.dumps({"kind": "diagnosis", "summary": "The most likely cause is known.", "message": f"Cause.\n- [{pm_id}]({pm['url']})",
                           "causes": [{"root_cause": "The cause.", "remediation_steps": [], "changes": None, "prevention_checklist": [],
                                       "sources": [{"post_mortem_id": pm_id, "title": pm["title"], "url": pm["url"]}],
                                       "confidence": "high"}], "gaps": [], "suggested_checks": []}))


h.script(
    triage=[triage_json(["something fails"], None, enough=False, missing=["Which service fails?"]),
            listing("t1"), triage_json(["reads fail with 503"], "object storage"),
            listing("t2"), triage_json(["502 after a config push"], "gateway"),
            listing("t3"), triage_json(["replica disk full"], "database"),
            listing("t4"), triage_json(["queue backlog grows"], "scheduler")],
    research=research("r1", "SYN-010") + research("r2", "SYN-022") + http_error(500, {"error": {"message": "overloaded"}}, times=3)
    + research("r4", "SYN-009"),
    diagnosis=[draft("SYN-010"), draft("SYN-022"), draft("SYN-009")],
    reporting=[report("SYN-010"), say("not json"), say("still not json"), say("{broken"), *http_error(401, {"error": {"message": "invalid api key"}})])

work = Path(tempfile.mkdtemp(prefix="e7lab_cases_"))
(work / "cases").mkdir()
for case_id, text in CASES.items():
    (work / "cases" / f"{case_id}_rewrite.json").write_text(json.dumps({
        "complete_message": text, "conversation": [{"analyst": text}] + [{"analyst": f"answer {k}: {text}"} for k in range(4)],
        "discovered_later": {"root_cause": f"reference cause {MARKER}"}}))
(work / "reference.json").write_text(json.dumps({"incidents": []}))

import agents.evaluation.run_e7_eval as e7  # noqa: E402

final_states = {}
case_metrics = e7.case_metrics


def spy(case_id, state, reference):
    """What the final state of each case holds (error texts, trace lines, hypotheses, report), to compare two runs in depth."""
    final_states[case_id] = {"errors": state.get("errors"), "trace": [(t["node"], t["summary"]) for t in state.get("trace", [])],
                             "diagnosis": getattr(state.get("diagnosis"), "model_dump", lambda **k: None)(mode="json"),
                             "report": getattr(state.get("report"), "model_dump", lambda **k: state.get("report"))(mode="json"),
                             "report_attempts": state.get("report_attempts"), "report_problems": state.get("report_problems"),
                             "findings": [f["post_mortem_id"] for f in state.get("findings", [])],
                             "passages": [[f["post_mortem_id"], [[p.get("section"), p.get("content")] for p in f.get("passages") or []]]
                                          for f in state.get("findings", [])]}
    return case_metrics(case_id, state, reference)


e7.case_metrics = spy
with h.no_waiting():
    if control:  # the negative control: the runner's run_all, which writes its partial result unmasked after every case
        from langgraph.checkpoint.memory import InMemorySaver
        e7.CASES_DIR, e7.REFERENCE = work / "cases", work / "reference.json"
        result = e7.run_all(e7.build_graph(InMemorySaver(serde=e7.make_serializer())), list(CASES), "conversation",
                            Path(tempfile.mkdtemp(prefix="e7lab_control_")) / "partial.json")
    else:
        result = e7_run.run_cases(list(CASES), "conversation", results_name, work / "cases", work / "reference.json")

rows = {r["case"]: r for r in result["rows"]}
for row in rows.values():
    for key in ("seconds", "node_seconds"):
        row.get("system", {}).pop(key, None)
requests = [(r["agent"], json.dumps(r["body"], sort_keys=True)) for r in h.REQUESTS]  # what the fake server received, in order
e7_run.write_output(rows_name, {"rows": result["rows"], "outcomes": result["summary"]["outcomes"], "final_states": final_states,
                                "requests": requests})

print("\nThe runner's own results")
checker.check("four rows, no exception of the runner", len(rows) == 4 and all("error" not in r for r in rows.values()))
checker.check("SYN-010: paused once, answered, diagnosis citing the case, end to end",
              rows["SYN-010"]["system"]["questions_answered"] == 1 and rows["SYN-010"]["system"]["e2e_success"]
              and rows["SYN-010"]["system"]["outcome"] == "diagnosis")
checker.check("SYN-022: the fallback report after three invalid answers", rows["SYN-022"]["system"]["fallback_report"]
              and rows["SYN-022"]["system"]["report_kind"] == "inconclusive")
checker.check("SYN-016: the Research error is a node error and the report is inconclusive",
              rows["SYN-016"]["system"]["errors"] == ["research"] and rows["SYN-016"]["system"]["report_kind"] == "inconclusive")
checker.check("SYN-009: the Reporting 401 ends in the fallback", rows["SYN-009"]["system"]["errors"] == ["reporting"]
              and rows["SYN-009"]["system"]["report_kind"] == "inconclusive")
checker.check("the fake server saw only its own scripted traffic", h.leftover() == {} and h.UNSCRIPTED == [])

recorder = e7_observe.ACTIVE
if recorder is None:
    print("\n(no observers in this run: the control without wrappers)")
    checker.finish()

print("\nThe observations")
data = recorder.to_json()
episodes = {e["thread_id"].rsplit("-", 1)[0]: e for e in data["episodes"]}
checker.check("one episode per case, none unattached, no capture error", len(data["episodes"]) == 4 and data["unattached"] == []
              and data["capture_errors"] == [], str(data["capture_errors"]))
e1 = episodes["SYN-010"]
checker.check("SYN-010: invocation 0 paused, invocation 1 is the resume; the Triage ran once in each",
              [(i["index"], i["resumed"], i["interrupted"]) for i in e1["invocations"]] == [(0, False, True), (1, True, False)]
              and [(x["agent"], x["invoke_index"]) for x in e1["executions"]]
              == [("triage", 0), ("triage", 1), ("research", 1), ("diagnosis", 1), ("reporting", 1)])
research_exec = next(x for x in e1["executions"] if x["agent"] == "research")
diagnosis_exec = next(x for x in e1["executions"] if x["agent"] == "diagnosis")
reporting_exec = next(x for x in e1["executions"] if x["agent"] == "reporting")
checker.check("retrieved (Research) and the base context (Diagnosis, Reporting) are separate records",
              "retrieved" in research_exec and "base_context" not in research_exec and "base_context" in diagnosis_exec
              and "retrieved" not in diagnosis_exec and any(f["id"] == "SYN-010" and f["deepened"] for f in research_exec["retrieved"]))


def groups(agent):
    """The requests of one agent grouped by execution: retries of an execution repeat the same first user message."""
    out = []
    for r in h.REQUESTS:
        if r["agent"] == agent:
            text = r["body"]["messages"][1]["content"]
            if not out or out[-1] != text:
                out.append(text)
    return out


ordered = [x for e in data["episodes"] for x in e["executions"]]  # the cases ran one after the other
for agent in ("diagnosis", "reporting"):
    executions_of = [x for x in ordered if x["agent"] == agent]
    sent = groups(agent)
    # every execution sent requests (a raised one too); a RETURNED one must carry its base context, equal to its own requests'
    returned_ok = [x["outcome"] != "returned" or (x.get("base_context") and x["base_context"]["text"] == sent[k])
                   for k, x in enumerate(executions_of) if k < len(sent)]
    checker.check(f"the base context of EVERY {agent} execution is the user message its own requests carried (none missing, "
                  f"no HTTP interception)", len(executions_of) == len(sent) and all(returned_ok),
                  f"{len(executions_of)} executions, {len(sent)} groups sent, ok={returned_ok}")
for case_id, episode in episodes.items():
    returned = [x for x in episode["executions"] if x["agent"] == "research" and x["outcome"] == "returned"]
    recorded = [[f["id"], [[p["section"], p["content"]] for p in f["passages"]]] for f in returned[-1]["retrieved"]] if returned else []
    checker.check(f"{case_id}: the evidence retrieved by its Research execution (ids, sections AND passage contents) is that "
                  f"case's final state", len(returned) <= 1 and recorded == final_states[case_id]["passages"],
                  f"{len(returned)} returned executions")
fallback = next(x for x in episodes["SYN-022"]["executions"] if x["agent"] == "reporting")
checker.check("SYN-022: three turns; 3 corrections built, only 2 really sent (the last has no answer); problems; fallback flagged",
              fallback["fallback"] and fallback["attempts"] == 3 and fallback["base_context"]["turns"] == 3
              and fallback["base_context"]["corrections_built"] == 3 and fallback["base_context"]["corrections_sent"] == 2
              and fallback["problems"] and fallback["produced_by"] == "model" and "inside the Reporting agent" in fallback["fallback_scope"])
bodies022 = [r["body"] for r in h.REQUESTS if r["agent"] == "reporting" and "502" in json.dumps(r["body"]["messages"][1])]
checker.check("... and the fake server really received 3 requests for it (so 2 corrections reached the model)",
              len(bodies022) == 3 and sum(m["role"] == "user" for m in bodies022[-1]["messages"][2:]) == 2)
failed_research = [x for x in episodes["SYN-016"]["executions"] if x["agent"] == "research"]
checker.check("SYN-016: the failed Research execution(s) are recorded as raised, with the error type, no result",
              failed_research and all(x["outcome"] == "raised" and "error" in x and "retrieved" not in x for x in failed_research)
              and not any(x["agent"] == "diagnosis" for x in episodes["SYN-016"]["executions"]))
raised = [x for x in episodes["SYN-009"]["executions"] if x["agent"] == "reporting"]
checker.check("SYN-009: the Reporting 401 is an execution that raised (the node turned it into the fallback)",
              len(raised) == 1 and raised[0]["outcome"] == "raised")
built_outside = [x for x in episodes["SYN-009"]["executions"] if x["agent"] == "fallback_report"]
checker.check("SYN-009: the fallback report built OUTSIDE the agent, by the node, is its own execution produced by code",
              len(built_outside) == 1 and built_outside[0]["produced_by"] == "code" and built_outside[0]["model_called"] is False
              and built_outside[0]["output"]["kind"] == "inconclusive"
              and [x["agent"] for x in episodes["SYN-009"]["executions"]][-2:] == ["reporting", "fallback_report"])
in_code = [x for x in episodes["SYN-016"]["executions"] if x["agent"] == "code_report"]
checker.check("SYN-016: the report built in code by the graph (no diagnosis) is identified, produced by code, no Reporting execution",
              len(in_code) == 1 and in_code[0]["produced_by"] == "code" and in_code[0]["input"]["diagnosis_present"] is False
              and not any(x["agent"] == "reporting" for x in episodes["SYN-016"]["executions"]))
checker.check("capture is complete: every episode eligible for semantic evaluation, no missed execution",
              data["capture"]["complete"] and data["capture"]["episodes_eligible"] == 4 and data["missed"] == []
              and all(e["eligible_for_semantic_eval"] and not e["overlap"] for e in data["episodes"]))
checker.check("functional outcomes stay separate from capture: failing agents are 'raised' yet fully captured",
              all(x["capture_complete"] for e in data["episodes"] for x in e["executions"])
              and any(x["outcome"] == "raised" for e in data["episodes"] for x in e["executions"]))
text = json.dumps(data)
checker.check("no key, header or fake key in the observations", h.FAKE_KEY not in text and "Authorization" not in text
              and "Bearer" not in text)
checker.finish()
