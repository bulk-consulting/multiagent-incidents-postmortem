"""Equivalence snapshots for the E7 refactor (refactor/core-cleanup): what every agent sends to the model, what the RAG
receives and what the system returns, frozen at the baseline commit 53b4c2d (tag e7-pre-refactor).

The golden files (fixtures/request_snapshots/*.json) were generated ONCE, on the baseline code. This suite only compares
them and has no mode that writes them: a difference means the behaviour changed. A change that is declared
on purpose (for example a step that is "behavioural" in the plan) must be shown as a diff of the golden file and approved
before the file is updated.

Boundaries (see snapshot_harness.py), chosen because the refactor does not move them:
    - the JSON body each agent sends on the wire to a fake LLM server on loopback (Triage, Diagnosis and Reporting through
      the shared HTTP client; Research through ChatNVIDIA, with the bound tools): system prompt, user messages, history,
      tool schemas, tool_choice, max_tokens, temperature, chat_template_kwargs, the corrections sent back, the retries;
    - every call to rag.search (query, number of documents and passages, excluded ids), in order;
    - the public entry points: graph.build_graph (with the same checkpointer and serializer as the demo) and
      research_agent.run_agent; the Research demo (agents/research/demo.py) through its main();
    - how many times each SKILL.md is read (agents.shared.skill_loader.load_skill), so the frequency of the prompt assembly
      is frozen too (the Research agent reads its three skills at every call of its agent node). The one declared exception is
      the Research demo (see DECLARED_SKILL_READ_CHANGE): it used the legacy prompt (no skill read) and now uses the production one.

Scenarios: a new incident with a sufficient diagnosis; refinement up to the last round (Triage correction, Diagnosis
invalid JSON and repeated request, Reporting correction); pause for the analyst with two resumes (Triage asks, then the
Diagnosis asks; mixed tool batch with an unknown incident id); related incident in Portuguese; Research failing (node
retries); Diagnosis with HTTP 429 all the time (rate-limit retries x HTTP retries); Reporting with HTTP 401 (fallback);
Research alone: empty and malformed answers, arguments as JSON text, the limit of 4 LLM calls, the reminder after two
searches, more than 3 incidents per call, an unknown id, a refinement without findings and one without new candidates,
the automatic deepening; the demo; the Diagnosis user message (dynamic findings budget) on edge cases.

Not covered here (other suites or later steps): the API (needs a disposable database), the real model (temperature 1.0 in
the Research agent: a real run is a smoke test, the equivalence comes from these snapshots).

Run from the repository root (offline: no real key, no database, no network outside this machine):
    multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_request_snapshots
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"  # a Pydantic class missing from STATE_CLASSES breaks the run

from agents.orchestration.tests import snapshot_harness as h  # noqa: E402

h.point_clients_at()      # before any agent module is imported
h.install_fake_rag()

from agents.shared import skill_loader  # noqa: E402

SKILL_READS: list[str] = []
_load_skill = skill_loader.load_skill


def _counting_load_skill(root, name):
    SKILL_READS.append(f"{Path(root).parent.name}/{name}")
    return _load_skill(root, name)


skill_loader.load_skill = _counting_load_skill

from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

import agents.orchestration.graph as graph  # noqa: E402
from agents.diagnosis import prompts as diagnosis_prompts  # noqa: E402
from agents.orchestration.state import make_serializer  # noqa: E402
from agents.research import agent as research_agent  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402

checker = Checker()
ROOT = Path(__file__).resolve().parents[3]

# Frozen at the baseline (also in the refactor plan, section 11.1): the system prompt of each agent and the 7 skills.
SYSTEM_PROMPT_SHA256 = {
    "triage": (3448, "ff1994b06006fd029d7fa4bef4750e44dbe1531b68a5d32de9c7a2433bb3163b"),
    "research": (1968, "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87"),
    "diagnosis": (5005, "430f7e35d681af9a38e3d95c19f0bc9175ffda098bb384e6a2cd493a14a438e2"),
    "reporting": (6865, "4ed84ac7f7c723f6b2b5264c0c740d51fb98a2cae7f44648f2ca35c620de1e99"),
}
SKILL_FILE_SHA256 = {
    "agents/triage/skills/incident-triage/SKILL.md": "9cc2917eb6f7f421ef28747c2a54cb347d5d85b102a21f5da5561f66a374cd7e",
    "agents/research/skills/incident-search/SKILL.md": "274fc7a7833e074ab2d589a494a24ef0f98dd861dd63d9b44047b253c1877ce5",
    "agents/research/skills/incident-selection/SKILL.md": "7155385489710195c01f05901183eb021767fea4769d3f5259f0e22a81d23461",
    "agents/research/skills/research-refinement/SKILL.md": "e11a6f44a17f7eedba355bffb7e56b871aa022463f0d7d8bde12e98f43650475",
    "agents/diagnosis/skills/causal-diagnosis/SKILL.md": "fd6bd6abd2e5629b1c9f9be93cec5c9204a3d91f50dbcb7e44e8aad21d86bf27",
    "agents/reporting/skills/diagnostic-report/SKILL.md": "4cc0b480eaa62d3b86ea1324b1fd0716936d6c39ddaffcbce9f1e8bc4bc45a13",
    "agents/reporting/skills/inconclusive-report/SKILL.md": "084132f2710e0bfa17e676eba8e198cd799efc8aec4c2e77623659877996f1d3",
}

# The ONE declared difference from the baseline in the skill reads (step 7 of the refactor, authorized by André on 2026-12-07).
# At the baseline the Research demo built the legacy prompt (no prompt_mode in its entry state, and the agent defaulted to
# "legacy"), which reads no skill: the golden has no reads for this scenario. The demo now uses the same prompt as the system
# (the three skills, read each time the agent node runs). The text sent to the model is the same: the requests, the RAG calls
# and the demo output are still compared with the golden, untouched. Only the expected reads of this scenario change: the
# golden's own list (empty), plus the three skills in order for each of the 2 runs of the agent node in this scenario (the demo
# script has two scripted model answers and no retry). The number of runs is fixed here, not inferred from the HTTP requests.
# Every other scenario is compared with the golden as is.
RESEARCH_SKILL_READS = ["research/incident-search", "research/incident-selection", "research/research-refinement"]
DECLARED_SKILL_READ_CHANGE = {"demo_research_stream"}
DEMO_NODE_RUNS = 2  # two cycles of three skill reads


def expected_skill_reads(scenario_name, golden):
    if scenario_name not in DECLARED_SKILL_READ_CHANGE:
        return golden["skill_reads"]
    return golden["skill_reads"] + RESEARCH_SKILL_READS * DEMO_NODE_RUNS


# ---------------------------------------------------------------- scripted model answers

tc, say, tools_, http_error = h.tool_call, h.say, h.call_tools, h.http_error
ANSWER = "\n\nAnalyst answer: "


def triage_json(symptoms, service, triggers=(), enough=True, missing=(), related=None, category=None):
    return say(json.dumps({"symptoms": list(symptoms), "affected_service": service, "triggers": list(triggers),
                           "category": category, "enough_information": enough, "missing_information": list(missing),
                           "related_incident": related}))


def list_investigations(call_id, service):
    return tools_(tc(call_id, "list_investigations", {"service": service}))


def find_similar(call_id, *queries):
    return tc(call_id, "find_similar_incidents", {"queries": list(queries)})


def search_inside(call_id, *searches):
    return tc(call_id, "search_inside_incidents", {"searches": list(searches)})


def deep(pm_id, query, why=None):
    item = {"post_mortem_id": pm_id, "query": query}
    if why is not None:
        item["why"] = why
    return item


def hyp(cause, based_on, trigger, component, mechanism, confidence):
    return {"cause": cause, "based_on": list(based_on), "matches": f"matches for {cause[:30]}",
            "differs": f"differs for {cause[:30]}", "same_trigger": trigger, "same_component": component,
            "same_mechanism": mechanism, "confidence": confidence}


def draft(hypotheses, gaps=(), request="", questions=()):
    return say(json.dumps({"hypotheses": list(hypotheses), "gaps": list(gaps), "search_request": request,
                           "questions_for_analyst": list(questions)}, indent=2))


def source(pm_id):
    return {"post_mortem_id": pm_id, "title": h.BY_ID[pm_id]["title"], "url": h.BY_ID[pm_id]["url"]}


def cause(root, pm_ids, confidence):
    return {"root_cause": root, "remediation_steps": ["Roll back the change.", "Add a canary check."],
            "changes": None, "prevention_checklist": ["Review config pushes."],
            "sources": [source(i) for i in pm_ids], "confidence": confidence}


def report_json(kind, summary, message, causes=(), gaps=(), checks=()):
    return say(json.dumps({"kind": kind, "summary": summary, "message": message, "causes": list(causes),
                           "gaps": list(gaps), "suggested_checks": list(checks)}))


def links(*pm_ids):
    return "\n".join(f"- [{i}]({h.BY_ID[i]['url']})" for i in pm_ids)


D1 = ("Since 14:05 our object storage reads fail with HTTP 503 in one region; writes still work. "
      "We pushed a gateway config change at 14:00.")
D2 = "Payments API calls time out intermittently since this morning; p99 latency went from 200 ms to 9 s. No deploy today."
D3 = "Something is broken in production, users are complaining."
D3_A1 = "The checkout service returns HTTP 502 since the deploy at 09:00."
D3_A2 = "Yes, the new-checkout feature flag was turned on at 09:00."
D4 = "A página de login está retornando erro 500 desde o deploy das 14h, com timeouts de conexão no Redis nos logs."
D5 = "The primary database replica ran out of disk at 03:10 and replication stopped; writes are failing."
D6 = "Internal service-to-service calls fail the TLS handshake since midnight; nothing was deployed."
D7 = "Batch jobs are delayed by hours; the queue backlog keeps growing after yesterday's deploy of the scheduler."
R1 = "DNS lookups for internal hosts fail intermittently in one zone."
R2 = "Tokens are rejected as expired right after being issued; clocks on two nodes disagree."
R3 = "Certificate errors on the public endpoint after a rotation."
R4 = "Disk usage alerts on the primary keep firing although cleanup ran."
DEMO = "Our object storage returns 503 on reads after a gateway config change."

OBJECT_TRIAGE = [list_investigations("call_t1", "object storage"),
                 triage_json(["object storage reads fail with HTTP 503", "writes still work"], "object storage",
                             ["gateway config change at 14:00"])]


def simple_triage(service, symptoms, triggers=()):
    return [list_investigations("call_t1", service), triage_json(symptoms, service, triggers)]


PREVIOUS_FINDINGS = [  # an earlier round, for the refinement without new candidates (R4)
    {"post_mortem_id": "SYN-012", "company": "Synthetic Co 3", "title": h.BY_ID["SYN-012"]["title"],
     "url": h.BY_ID["SYN-012"]["url"], "summary": "Disk full on a replica: earlier round.", "similarity": 0.81,
     "deepened": True, "why": "same component: a replica disk",
     "passages": [{"section": "Root cause", "content": "## Root cause\ndisk full on a replica. " + "volume quota " * 30,
                   "similarity": 0.77, "origin": "deep_search", "query": "disk full", "query_source": "llm"}]},
    {"post_mortem_id": "SYN-024", "company": "Synthetic Co 6", "title": h.BY_ID["SYN-024"]["title"],
     "url": h.BY_ID["SYN-024"]["url"], "summary": "Another disk case.", "similarity": 0.74, "deepened": False,
     "passages": [{"section": "Impact", "content": "## Impact\n" + "disk volume " * 40, "similarity": 0.7,
                   "origin": "similar", "query": "disk"}]},
]

SCENARIOS = [
    {"name": "g1_diagnosis_first_round", "kind": "graph", "description": D1,
     "scripts": {
         "triage": OBJECT_TRIAGE,
         "research": [
             tools_(find_similar("call_r1", "object storage read errors", "bad config push to a gateway",
                                 "a third query that must be ignored")),
             tools_(search_inside("call_r2",
                                  deep("SYN-010", "storage read errors root cause fix", "same symptom: reads fail"),
                                  deep("syn-022 ", "gateway config rollback", "a config push before the failure")))],
         "diagnosis": [draft([hyp("A gateway config push broke the read path of the object store.", ["SYN-010"],
                                  "yes", "yes", "yes", "high"),
                              hyp("A storage node ran out of read capacity.", ["SYN-022"], "no", "yes", "no", "high")],
                             gaps=["We do not know which gateway setting changed."])],
         "reporting": [report_json(
             "diagnosis", "The most likely cause is the gateway config push.",
             "Most likely cause: the gateway config push.\n" + links("SYN-010", "SYN-022"),
             causes=[cause("A gateway config push broke the read path.", ["SYN-010"], "high"),
                     cause("A storage node ran out of read capacity.", ["SYN-022"], "medium")])]},
     "intent": lambda r: [("ends with a diagnosis report", r["report"]["kind"] == "diagnosis"),
                          ("one research round", r["research_rounds"] == 1)]},

    {"name": "g2_refinement_to_last_round", "kind": "graph", "description": D2,
     "scripts": {
         "triage": [triage_json(["payments API calls time out", "p99 latency 9 s"], "payments-api"),
                    list_investigations("call_t2", "payments"),
                    triage_json(["payments API calls time out", "p99 latency 9 s"], "payments-api")],
         "research": [
             tools_(find_similar("call_r1", "payments api timeout latency")),
             say("These candidates are enough for now."),
             tools_(search_inside("call_r3", deep("SYN-016", "connection pool exhaustion", "pool limits like ours"))),
             say("No new incident looks related.")],
         "diagnosis": [
             say("I think it is the database."),
             draft([hyp("The database connection pool was exhausted.", ["SYN-021"], "unknown", "yes", "yes", "medium")],
                   gaps=["No pool metrics."], request="database connection pool exhaustion timeouts"),
             draft([hyp("Lock contention slowed the ledger.", ["SYN-016"], "no", "yes", "yes", "medium")],
                   request="database connection pool exhaustion timeouts"),
             draft([hyp("Lock contention slowed the ledger.", ["SYN-016"], "no", "yes", "yes", "medium")],
                   request="lock contention in the payments ledger"),
             draft([hyp("A noisy neighbour on the database host.", ["SYN-016"], "no", "no", "no", "high")],
                   gaps=["Nothing in the corpus matches the latency pattern."], request="noisy neighbour database host")],
         "reporting": [
             report_json("diagnosis", "Probably lock contention.", "Lock contention.\n" + links("SYN-016"),
                         causes=[cause("Lock contention.", ["SYN-016"], "low")]),
             report_json("inconclusive", "The evidence is not enough for a diagnosis.",
                         "The evidence found is not enough.\n\n**What is missing**\n- pool metrics",
                         gaps=["Nothing in the corpus matches the latency pattern."],
                         checks=["Check the database connection pool metrics."])]},
     "intent": lambda r: [("three research rounds", r["research_rounds"] == 3),
                          ("ends with an inconclusive report", r["report"]["kind"] == "inconclusive"),
                          ("the Reporting agent needed 2 attempts", r["report_attempts"] == 2)]},

    {"name": "g3_ask_analyst_two_resumes", "kind": "graph", "description": D3, "resumes": [D3_A1, D3_A2],
     "scripts": {
         "triage": [
             triage_json(["users are complaining"], None, enough=False,
                         missing=["Which service is failing?", "What error do users see?"]),
             list_investigations("call_t2", "checkout"),
             triage_json(["checkout returns HTTP 502"], "checkout", ["deploy at 09:00"]),
             list_investigations("call_t3", "checkout"),
             triage_json(["checkout returns HTTP 502"], "checkout", ["deploy at 09:00", "new-checkout flag on at 09:00"])],
         "research": [
             tools_(find_similar("call_r1", "checkout 502 after deploy"),
                    search_inside("call_r2", deep("SYN-005", "bad config", "guessed before searching"))),
             tools_(search_inside("call_r3", deep("SYN-019", "deploy rollback 502", "a deploy before 502s"))),
             tools_(find_similar("call_r4", "feature flag rollout broke checkout")),
             tools_(search_inside("call_r5", deep("SYN-031", "feature flag rollout", "a flag turned on before"),
                                  deep("SYN-012", "checkout errors", "same service kind")))],
         "diagnosis": [
             draft([hyp("A bad deploy of checkout.", ["SYN-019"], "yes", "yes", "no", "medium")],
                   gaps=["Was a flag changed?"], questions=["Was a feature flag changed during the deploy?"]),
             draft([hyp("The new-checkout flag enabled a broken code path.", ["SYN-031"], "yes", "yes", "yes", "high")])],
         "reporting": [report_json(
             "diagnosis", "The new-checkout flag is the most likely cause.",
             "Most likely cause: the new-checkout flag.\n" + links("SYN-031"),
             causes=[cause("The flag enabled a broken code path.", ["SYN-031"], "high")])]},
     "intent": lambda r: [("two pauses for the analyst", len(r["interrupts"]) == 2),
                          ("two analyst answers", r["analyst_answers"] == [D3_A1, D3_A2]),
                          ("ends with a diagnosis report", r["report"]["kind"] == "diagnosis")]},

    {"name": "g4_related_incident_pt", "kind": "graph", "description": D4,
     "scripts": {"triage": [
         list_investigations("call_t1", "login"),
         triage_json(["login page returns HTTP 500", "Redis connection timeouts"], "login", ["deploy at 14:00"],
                     related={"incident_id": "INC-042", "title": "Login page returns HTTP 500 after the 14:00 deploy; "
                                                                 "Redis connection timeouts in the logs"})]},
     "intent": lambda r: [("related-incident answer", r["report"]["kind"] == "related_incident"),
                          ("in Portuguese", r["report"]["summary"].startswith("Este problema"))]},

    {"name": "g5_research_fails", "kind": "graph", "description": D5,
     "scripts": {"triage": simple_triage("database", ["replica out of disk", "writes failing"], ["none"]),
                 "research": http_error(500, {"error": {"message": "upstream overloaded"}}, times=3)},
     "intent": lambda r: [("the research error is recorded", [e["node"] for e in r["errors"]] == ["research"]),
                          ("inconclusive report built in code", r["report"]["kind"] == "inconclusive")]},

    {"name": "g6_diagnosis_429_always", "kind": "graph", "description": D6,
     "scripts": {"triage": simple_triage("internal gateway", ["TLS handshake failures"]),
                 "research": [tools_(find_similar("call_r1", "expired tls certificate")),
                              tools_(search_inside("call_r2", deep("SYN-002", "certificate expiry", "same handshake errors")))],
                 "diagnosis": http_error(429, {"error": {"message": "Too Many Requests"}}, times=18)},
     "intent": lambda r: [("the diagnosis error is recorded", [e["node"] for e in r["errors"]] == ["diagnosis"]),
                          ("inconclusive report built in code", r["report"]["kind"] == "inconclusive")]},

    {"name": "g7_reporting_401_fallback", "kind": "graph", "description": D7,
     "scripts": {"triage": simple_triage("batch scheduler", ["queue backlog grows", "jobs delayed"],
                                         ["scheduler deploy yesterday"]),
                 "research": [tools_(find_similar("call_r1", "queue backlog after a deploy")),
                              tools_(search_inside("call_r2", deep("SYN-009", "backlog after scheduler deploy",
                                                                   "a deploy before the backlog")))],
                 "diagnosis": [draft([hyp("The scheduler deploy halved the worker pool.", ["SYN-009"],
                                          "yes", "yes", "yes", "high")])],
                 "reporting": http_error(401, {"error": {"message": "invalid api key"}})},
     "intent": lambda r: [("fallback report", r["report"]["kind"] == "inconclusive" and r["report_attempts"] == 0),
                          ("the reporting error is recorded", [e["node"] for e in r["errors"]] == ["reporting"])]},

    {"name": "r1_empty_malformed_limit_auto_deepen", "kind": "research", "args": (R1, ["dns lookups fail"], "", None),
     "scripts": {"research": [
         say(""),
         tools_(find_similar("call_r1", "dns resolution failure")),
         tools_(tc("call_bad", "find_similar_incidents", "{not json")),
         tools_(tc("call_r2", "find_similar_incidents", {"queries": json.dumps(["expired tls certificate", "dns cache"])}))]},
     "intent": lambda r: [("4 LLM calls: the limit", r["n_llm_calls"] == 4),
                          ("automatic deepening", any(d.get("auto") for d in r["plan"]["deepen"]))]},

    {"name": "r2_reminder_and_search_limits", "kind": "research", "args": (R2, [], "", None),
     "scripts": {"research": [
         tools_(find_similar("call_r1", "clock skew")),
         tools_(find_similar("call_r2", "token validation failure")),
         tools_(tc("call_r3", "search_inside_incidents", {"searches": json.dumps([
             deep("SYN-009", "clock drift tokens"), deep("SYN-009", "token expiry", "same node clock issue"),
             deep("SYN-999", "unknown", "an id that was never found"), deep("SYN-033", "lease", "lease timing")])}))]},
     "intent": lambda r: [("3 LLM calls", r["n_llm_calls"] == 3),
                          ("warnings for the unknown id and the 4th incident", len(r["plan"]["warnings"]) == 2)]},

    {"name": "r3_refinement_without_findings", "kind": "research",
     "args": (R3, ["certificate errors"], "check the certificate rotation job",
              {"findings": [], "seen_ids": ["SYN-029", "SYN-010"]}),
     "scripts": {"research": [tools_(find_similar("call_r1", "certificate rotation")), say("Done searching.")]},
     "intent": lambda r: [("no refinement search (no earlier findings)", r["refinement_candidates"] is None)]},

    {"name": "r4_refinement_without_new_candidates", "kind": "research",
     "args": (R4, ["disk alerts"], "disk cleanup job did not free space",
              {"findings": PREVIOUS_FINDINGS, "seen_ids": [pm["post_mortem_id"] for pm in h.CORPUS]}),
     "scripts": {"research": [say("No new incidents to examine.")]},
     "intent": lambda r: [("the earlier deepened finding comes back", "SYN-012" in [f["post_mortem_id"] for f in r["findings"]]),
                          ("the earlier finding that was only listed (never deepened) is looked at again (revisit, E7 refinement 1)",
                           [f["post_mortem_id"] for f in r["findings"]] == ["SYN-024", "SYN-012"])]},

    {"name": "demo_research_stream", "kind": "demo", "description": DEMO,
     "scripts": {"research": [
         tools_(find_similar("call_r1", "object storage 503 reads", "gateway config change")),
         tools_(search_inside("call_r2", deep("SYN-028", "503 on reads", "same 503 on reads"),
                              deep("SYN-022", "gateway config", "a gateway config change")))]},
     "intent": lambda r: [("the demo shows the findings step", "STEP 5" in r["output"])]},
]

# ---------------------------------------------------------------- running and projecting


def model(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def graph_result(out, interrupts):
    keys = ("incident_id", "description", "analyst_answers", "symptoms", "findings", "seen_ids", "search_request",
            "research_rounds", "pending_questions", "report_problems", "report_attempts", "errors")
    result = {"state_keys": sorted(k for k in out if k != "__interrupt__"), **{k: out.get(k) for k in keys}}
    result.update({"triage_result": model(out.get("triage_result")), "diagnosis": model(out.get("diagnosis")),
                   "report": model(out.get("report")),
                   "trace": [{"node": t["node"], "summary": t["summary"]} for t in out.get("trace", [])],
                   "interrupts": interrupts})
    return result


def run_graph(scenario):
    g = graph.build_graph(InMemorySaver(serde=make_serializer()))
    config = {"configurable": {"thread_id": scenario["name"]}}
    out = g.invoke({"incident_id": scenario["name"], "description": scenario["description"]}, config)
    interrupts = []
    for answer in scenario.get("resumes", []):
        interrupts.append([model(i.value) for i in out.get("__interrupt__", [])])
        out = g.invoke(Command(resume=answer), config)
    return graph_result(out, interrupts)


def message_view(m):
    view = {"type": m.type, "content": m.content}
    if isinstance(m, AIMessage):
        view["tool_calls"] = [{"id": c["id"], "name": c["name"], "args": c["args"]} for c in m.tool_calls]
        view["invalid_tool_calls"] = [{"id": c.get("id"), "name": c.get("name"), "args": c.get("args"),
                                       "error": c.get("error")} for c in m.invalid_tool_calls]
    if isinstance(m, ToolMessage):
        view.update({"tool_call_id": m.tool_call_id, "name": m.name, "status": m.status, "artifact": m.artifact})
    return view


def run_research(scenario):
    description, symptoms, request, previous = scenario["args"]
    state = research_agent.run_agent(description, symptoms, request=request, previous=previous)
    # new_post_mortems is, at the baseline, the concatenation of the post_mortems of the find_similar_incidents artifacts
    # (compared in full in "messages"): stored as that fact plus the ids, not a second copy. If it ever differs from the
    # artifacts, the whole list is stored, so the comparison with the golden file fails.
    found = [pm for m in state.get("messages", []) if isinstance(m, ToolMessage) and m.name == "find_similar_incidents"
             for pm in ((m.artifact or {}).get("post_mortems") or [])]
    new = state.get("new_post_mortems")
    new_view = ({"same_as_find_similar_artifacts": True, "ids": [pm["post_mortem_id"] for pm in new]}
                if new is not None and h.first_difference(found, new) is None else new)
    return {"findings": state.get("findings"), "seen_ids": state.get("seen_ids"), "deepened": state.get("deepened"),
            "new_post_mortems": new_view, "plan": state.get("plan"),
            "search_log": state.get("search_log"), "refinement_candidates": state.get("refinement_candidates"),
            "n_llm_calls": len(state.get("llm_calls", [])),
            "messages": [message_view(m) for m in state.get("messages", [])]}


def run_demo(scenario):
    from agents.research import demo
    console, buffer = h.capture_console()
    saved_console, saved_argv = demo.console, sys.argv
    demo.console, sys.argv = console, ["demo.py", "--pause", "0", scenario["description"]]
    try:
        demo.main()
    finally:
        demo.console, sys.argv = saved_console, saved_argv
    text = re.sub(r"\(\d+(?:\.\d+)?s\)", "(<seconds>)", buffer.getvalue())
    text = re.sub(r"Total: \d+s", "Total: <seconds>", text)
    return {"output": text}


RUNNERS = {"graph": run_graph, "research": run_research, "demo": run_demo}


def run_scenario(scenario):
    h.script(**scenario["scripts"])
    h.RAG_CALLS.clear()
    SKILL_READS.clear()
    with h.no_waiting():
        result = RUNNERS[scenario["kind"]](scenario)
    requests = []
    for r in h.normalize([{k: v for k, v in r.items() if k != "authorization_ok"} for r in h.REQUESTS]):
        # a body identical to an earlier one (retries) is stored as a reference to it: lossless, the files stay small.
        # Type-sensitive (h.first_difference): Python's == would take false and 0 (or 1 and 1.0) as the same body.
        same = next((k for k, earlier in enumerate(requests)
                     if "body" in earlier and h.first_difference(earlier["body"], r["body"]) is None), None)
        requests.append(r if same is None else {**{k: v for k, v in r.items() if k != "body"}, "body_same_as_request": same})
    snapshot = {"scenario": scenario["name"], "baseline": h.BASELINE, "requests": requests,
                "rag_calls": list(h.RAG_CALLS), "result": h.normalize(json.loads(json.dumps(result, default=str))),
                "skill_reads": list(SKILL_READS)}
    integrity = {"leftover": h.leftover(), "unscripted": list(h.UNSCRIPTED),
                 "auth": all(r["authorization_ok"] for r in h.REQUESTS),
                 "paths": sorted({(r["method"], r["path"]) for r in h.REQUESTS})}
    return snapshot, integrity


def compare(label, expected, actual):
    found = h.first_difference(expected, actual)
    checker.check(label, found is None,
                  "" if found is None else f"first difference at {found[0]}: expected {h.short(found[1])} / got {h.short(found[2])}")


system_prompts: dict[str, set] = {}
try:
    for scenario in SCENARIOS:
        print(f"\n{scenario['name']}")
        try:
            snapshot, integrity = run_scenario(scenario)
        except Exception as error:  # noqa: BLE001 - a behaviour change can make a scenario raise: report it, go on
            checker.check("the scenario runs without an exception", False, f"{type(error).__name__}: {h.short(str(error))}")
            continue
        for r in snapshot["requests"]:
            messages = (r.get("body") or {}).get("messages") or [{}]
            if messages[0].get("role") == "system":
                system_prompts.setdefault(r["agent"], set()).add(messages[0]["content"])
        checker.check("every scripted model answer was used", integrity["leftover"] == {}, str(integrity["leftover"]))
        checker.check("no request without a scripted answer", integrity["unscripted"] == [], str(integrity["unscripted"]))
        checker.check("every request carried the fake key (never a real one)", integrity["auth"])
        checker.check("every request was a POST to /v1/chat/completions", integrity["paths"] == [("POST", "/v1/chat/completions")],
                      str(integrity["paths"]))
        for name, ok in scenario["intent"](snapshot["result"]):
            checker.check(f"scenario intent: {name}", ok)
        golden = json.loads((h.FIXTURES / f"{scenario['name']}.json").read_text(encoding="utf-8"))
        compare(f"model requests identical to the baseline ({len(golden['requests'])} requests: bodies, order, agents)",
                golden["requests"], snapshot["requests"])
        compare(f"RAG calls identical to the baseline ({len(golden['rag_calls'])} calls, in order)",
                golden["rag_calls"], snapshot["rag_calls"])
        compare("result identical to the baseline (state / findings / report / demo output)",
                golden["result"], snapshot["result"])
        if scenario["name"] in DECLARED_SKILL_READ_CHANGE:
            compare("skill files read: the baseline's (none) + the three Research skills, in order, at each run of the agent node "
                    "(declared change of step 7: the demo uses the production prompt)",
                    expected_skill_reads(scenario["name"], golden), snapshot["skill_reads"])
            checker.check("that change is exactly two cycles of the three skills, in order (2 runs of the node x 3 reads)",
                          golden["skill_reads"] == [] and snapshot["skill_reads"] == RESEARCH_SKILL_READS * 2)
        else:
            compare("skill files read the same number of times, in the same order", golden["skill_reads"], snapshot["skill_reads"])

    print("\nDiagnosis user message (dynamic findings budget), edge cases")
    big = []
    for k, pm in enumerate(h.CORPUS[:10]):
        texts = [c for c in pm["chunks"] if c["type"] == "text"]
        big.append({"post_mortem_id": pm["post_mortem_id"], "company": pm["company"], "title": pm["title"],
                    "url": pm["url"], "summary": "Summary " + "word " * (40 + 30 * k), "deepened": k % 3 != 2,
                    "why": "why " * (20 + 50 * (k % 2)),
                    "passages": [{"section": h._split(c["raw"])[0], "content": h._split(c["raw"])[1] * (1 + j % 3),
                                  "query_source": ("llm", "cause", "fix", None)[j % 4]} for j, c in enumerate(texts)]})
    triage = {"affected_service": "object storage", "symptoms": ["reads fail"], "category": None,
              "triggers": ["gateway config change"]}
    messages = {
        "big_findings_round_2_with_previous_request": diagnosis_prompts.user_message(
            D1, triage, big, 2, 3, ["storage gateway config push"]),
        "no_findings_last_round_no_triage": diagnosis_prompts.user_message(D1, {}, [], 3, 3, None),
        "empty_triggers_one_round": diagnosis_prompts.user_message(D1, {**triage, "triggers": []}, big[:2], 1, 1, []),
    }
    golden = json.loads((h.FIXTURES / "diagnosis_user_messages.json").read_text(encoding="utf-8"))["messages"]
    for name, text in messages.items():
        compare(f"{name}: identical to the baseline ({len(text)} characters)", golden.get(name), text)
    checker.check("the big findings case really exercises the 30,000-character budget (note of findings left out)",
                  "left out for length" in messages["big_findings_round_2_with_previous_request"])

    print("\nSystem prompts and skills (frozen at the baseline)")
    for agent, (size, digest) in SYSTEM_PROMPT_SHA256.items():
        seen = system_prompts.get(agent, set())
        got = [(len(t.encode()), hashlib.sha256(t.encode()).hexdigest()) for t in seen]
        checker.check(f"{agent}: one system prompt on the wire, {size} bytes, sha256 {digest[:8]}",
                      got == [(size, digest)], str(got))
    for rel, digest in SKILL_FILE_SHA256.items():
        actual = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        checker.check(f"{rel} unchanged", actual == digest, actual)

    from agents.shared import offline_guard
    checker.check("offline guard: no connection outside this machine was attempted", offline_guard.BLOCKED == [],
                  str(offline_guard.BLOCKED))
finally:
    h.shutdown()

checker.finish()
