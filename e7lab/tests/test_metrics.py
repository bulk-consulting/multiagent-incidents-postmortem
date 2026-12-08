"""Offline tests of the deterministic metrics (e7_metrics): synthetic episodes in the E1 observation format with negative
controls (wrong citations, truncated passages, missing evidence, missing causal reference, wrong decisions, technical failures,
ineligible captures), the counterexamples of the Codex E2 review as regression tests (section 11), then compatibility with
REAL artifacts of the E1 infrastructure (observations and runner results of the synthetic e2e cases, and of a run rejected by
the isolation controls). No model, no database, no network.

Run:  <venv python> -I -B e7lab/tests/test_metrics.py [--target PATH]      (about 40 s: two offline runs through e7_launch)
"""
import copy
import json
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_cases as cases  # noqa: E402
import e7_launch  # noqa: E402
import e7_metrics as mt  # noqa: E402
from e7_check import Checker  # noqa: E402

TARGET = Path(sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else "/home/andre/bulk_projetos/incident-copilot-refactor")
checker = Checker()
corpus = cases.load_corpus(TARGET)
refs = cases.references_by_incident(TARGET)
RESERVED = {c["case_id"]: c for c in cases.load_reserved()}
DEV = {c["case_id"]: c for c in cases.load_development()}
URL095, URL120, URL080 = "https://example.test/dan-095", "https://example.test/dan-120", "https://example.test/dan-080"


def cut(text, n):
    text = mt.collapse(text)
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " …"


def render(findings, limits, left_out=0):
    """The Diagnosis findings text, in the format of agents/diagnosis/prompts.py: per finding a block with its Summary line
    (cut at 600) and, for deepened findings, the passages (cut with ' …'); the findings left out are only counted in a note."""
    blocks = []
    for k, f in enumerate(findings, 1):
        lines = [f"### {k}. [{f['id']}] Co — {f['title']}", f"Summary: {cut(f['summary'], 600) or '(no summary)'}"]
        if f.get("deepened"):
            for j, p in enumerate(f["passages"]):
                lines.append(f"- Passage (similar to the incident; section: none): {cut(p['content'], limits.get((f['id'], j), 900))}")
        blocks.append("\n".join(lines))
    if left_out:
        blocks.append(f"({left_out} more past incidents left out for length)")
    return "CURRENT INCIDENT: ...\n\nPAST INCIDENTS (research round 1 of 3):\n\n" + "\n\n".join(blocks)


def ex(seq, agent, inv, outcome="returned", **kw):
    return {"seq": seq, "agent": agent, "n": 1, "invoke_index": inv, "outcome": outcome, "capture_complete": True,
            "produced_by": "code" if agent in ("code_report", "fallback_report") else "model", "seconds": 1.0, **kw}


# the finding as the Research agent returns it: summary = the database `resumo` (the summary chunk, with its header), passages
# = text chunks (the summary chunk is NOT a passage)
SUMMARY095 = "Company: GitHub\n\n" + corpus["DAN-095-000"]["text"]
PASS095 = [{"pid": f"F1.P{k + 1}", "section": None, "content": corpus[c]["text"]} for k, c in enumerate(("DAN-095-001", "DAN-095-002"))]
FINDINGS = [{"id": "DAN-095", "title": "GitHub May 2021", "url": URL095, "deepened": True, "summary": SUMMARY095, "passages": PASS095},
            {"id": "DAN-120", "title": "Basecamp", "url": URL120, "deepened": False, "summary": "Integer limit reached.", "passages": []}]
E01 = mt.collapse(refs["DAN-095"]["elements"][0]["evidence"][0]["quote"])
E01_START = mt.collapse(PASS095[0]["content"]).index(E01)


def direct(limits=None, findings=None, **over):
    """RSV-01 resolved as expected: triage → research → diagnosis → report (diagnosis citing DAN-095)."""
    findings = findings or FINDINGS
    text = render(findings, limits or {("DAN-095", 0): 5000})
    hyp = [{"cause": "INT32 foreign key overflow", "based_on": ["DAN-095"], "confidence": "high"}]
    report = {"kind": "diagnosis", "message": f"See [DAN-095]({URL095})",
              "causes": [{"root_cause": "x", "sources": [{"post_mortem_id": "DAN-095", "url": URL095}]}]}
    episode = {"id": "E1", "thread_id": "RSV-01-1765", "eligible_for_semantic_eval": True, "ineligible_reasons": [], "overlap": False,
               "invocations": [{"index": 0, "resumed": False, "outcome": "returned", "interrupted": False, "capture_complete": True}],
               "executions": [ex(0, "triage", 0, output={"enough_information": True, "related_incident": None}),
                              ex(1, "research", 0, retrieved=copy.deepcopy(findings)),
                              ex(2, "diagnosis", 0, input={"findings_handed_over": [f["id"] for f in findings]},
                                 output={"hypotheses": hyp, "evidence_sufficient": True, "next_step": "report"}, base_context={"text": text}),
                              ex(3, "reporting", 0, output=report, report_produced_by="model", fallback=False,
                                 base_context={"text": "DIAGNOSIS ... FINDINGS ..."})]}
    row = {"case": "RSV-01", "system": {"outcome": "diagnosis", "completed": True, "errors": [], "fallback_report": False,
                                        "paused_at_end": False, "questions_answered": 0, "seconds": 12.5,
                                        "node_seconds": {"triage": 1.0, "research": 5.0}}}
    episode.update(over.pop("episode", {}))
    row["system"].update(over.pop("system", {}))
    return episode, row


def inconclusive(hypotheses=(), system=None):
    """The same route ending in an inconclusive report written by the model (the Diagnosis decided the evidence was not enough)."""
    episode, row = direct(system={"outcome": "inconclusive", **(system or {})})
    episode["executions"][2]["output"].update(hypotheses=list(hypotheses), evidence_sufficient=False)
    episode["executions"][3]["output"] = {"kind": "inconclusive", "message": "", "causes": []}
    return episode, row


RUN = "run-00000000000000a1"


def package(case_id, episode, row, start="conversation", run_id=RUN, ordinal=0):
    """What the lab's runner writes for ONE execution: the results (rows + identities + run) and the observations (the episode tagged
    with the same identity). A fixture row/episode gets the case, the start mode and the thread of this execution."""
    tag = {"run_id": run_id, "ordinal": ordinal, "case_id": case_id, "start": start}
    row = None if row is None else {**row, "case": case_id, "start": start}
    episode = None if episode is None else {**copy.deepcopy(episode), "thread_id": f"{case_id}-1765", "run_identity": tag}
    identity = {**tag, "episode_id": episode["id"] if episode else None, "thread_id": episode["thread_id"] if episode else None,
                "episodes_started": 1 if episode else 0}
    results = {"start": start, "cases": [case_id], "rows": [] if row is None else [row], "run": {"run_id": run_id, "start": start},
               "identities": [identity] if row is not None else []}
    observations = {"run_id": run_id, "episodes": [] if episode is None else [episode]}
    return results, observations


def result(case_id, episode, row, start="conversation"):
    spec = RESERVED.get(case_id) or DEV.get(case_id)
    results, observations = package(case_id, episode, row, start)
    return mt.evaluate_case(spec, start, results, observations, refs)


def st(r, name):
    return r["metrics"][name]["status"]


def sem(r, j):
    return r["semantic_eligibility"][j]


print("1. A case resolved as expected (RSV-01, direct)")
ok = result("RSV-01", *direct())
checker.check("technical success, completion, correct outcome, Diagnosis decision and route (one turn)", [st(ok, k) for k in
              ("technical_success", "e2e_completed", "outcome_correct", "diagnosis_decision_correct", "route_correct")] == ["pass"] * 5
              and ok["metrics"]["route_correct"]["route"] == ["triage research diagnosis report"])
checker.check("exact and acceptable recall both found DAN-095 at position 1, deepened (not the case id RSV-01)",
              all(st(ok, k) == "pass" and ok["metrics"][k]["position"] == 1 and ok["metrics"][k]["found_id"] == "DAN-095"
                  and ok["metrics"][k]["deepened"] is True for k in ("documentary_recall_exact", "documentary_recall_acceptable")))
cov = ok["metrics"]["reference_coverage_presented"]
checker.check("every reference quote retrieved and presented in full (the summary quote through the Summary line); E01 complete",
              ok["metrics"]["reference_coverage_retrieved"]["value"] == 1.0 and cov["value"] == 1.0 and cov["essential_covered"] == 1
              and cov["full_by_source"] == {"summary": 1, "passage": 6} and cov["element_status"]["DAN-095.E01"] == "complete")
checker.check("citations consistent; inapplicable checks say so (asked_first, related, abstention, overconfidence)",
              st(ok, "citations_hypotheses") == "pass" and st(ok, "citations_report") == "pass"
              and [st(ok, k) for k in ("asked_first", "related_incident_correct", "abstention_correct", "overconfidence")] == ["not_applicable"] * 4)
checker.check("all four rubrics eligible; J4 carries the language, J3 the reference scope (full)",
              all(mt.judgeable(ok, j) for j in mt.RUBRICS) and sem(ok, "J4")["language"] == "en" and sem(ok, "J3")["reference"]["scope"] == "full")
checker.check("times: the runner's seconds and per-agent seconds from the capture", ok["metrics"]["seconds"]["value"] == 12.5
              and ok["metrics"]["seconds"]["agent_seconds"]["diagnosis"] == 1.0)

print("\n2. Negative controls: wrong citations")
episode, row = direct()
episode["executions"][2]["output"]["hypotheses"][0]["based_on"] = ["DAN-999"]
r = result("RSV-01", episode, row)
checker.check("a hypothesis citing an incident that was not presented fails", st(r, "citations_hypotheses") == "fail"
              and st(r, "top_hypothesis_acceptable") == "fail")
episode, row = direct()
episode["executions"][3]["output"]["causes"][0]["sources"][0]["url"] = URL120
episode["executions"][3]["output"]["message"] += " and https://unknown.test/x"
r = result("RSV-01", episode, row)["metrics"]["citations_report"]
checker.check("a report source with the URL of another incident, and an unknown link, fail with both listed",
              r["status"] == "fail" and r["wrong_id_url_pairs"] == [["DAN-095", URL120]] and r["unknown_links"] == ["https://unknown.test/x"])
episode, row = direct()
episode["executions"][3]["output"]["causes"][0]["sources"].append({"post_mortem_id": "DAN-120", "url": URL120})
r = result("RSV-01", episode, row)["metrics"]["citations_report"]
checker.check("a report source that no hypothesis is based on fails (citation chain)", r["status"] == "fail"
              and r["sources_not_in_hypotheses"] == ["DAN-120"])
episode, row = direct()
episode["executions"][3]["output"]["causes"][0]["sources"] = []
episode["executions"][3]["output"]["message"] = "no links"
checker.check("a diagnosis report with no source fails (not 'not applicable')", st(result("RSV-01", episode, row), "citations_report") == "fail")

print("\n3. Negative controls: truncated passages")
partial = result("RSV-01", *direct({("DAN-095", 0): E01_START + 40}))["metrics"]["reference_coverage_presented"]
checker.check("the passage cut INSIDE the essential quote: quote partial; E01 PARTIAL (an explanation delivered in part, as the "
              "reference's rule says), not covered", partial["statuses"].get("partial") == 1 and partial["essential_covered"] == 0
              and partial["element_status"]["DAN-095.E01"] == "partial", str(partial["statuses"]))
before = result("RSV-01", *direct({("DAN-095", 0): max(E01_START - 10, 1)}))
checker.check("the passage cut BEFORE the quote: cut_out (retrieved in full, never shown)",
              before["metrics"]["reference_coverage_presented"]["statuses"].get("cut_out", 0) >= 1
              and before["metrics"]["reference_coverage_retrieved"]["value"] == 1.0)
checker.check("the coverage normalizes whitespace like the Diagnosis prompt (a quote with line breaks still matches)",
              mt.quote_status_presented("foreign key for\n  scoped tokens", [PASS095[0]["content"]], [cut(PASS095[0]["content"], 5000)]) == "full")

print("\n4. Negative controls: missing evidence")
episode, row = direct()
episode["executions"][1].update(outcome="raised", retrieved=None)
r = result("RSV-01", episode, row)
checker.check("Research raised: recall and coverage NOT EVALUABLE (not a silent zero), J1 not_evaluable (execution_failed)",
              st(r, "documentary_recall_exact") == "not_evaluable" and st(r, "reference_coverage_retrieved") == "not_evaluable"
              and sem(r, "J1")["status"] == "not_evaluable" and sem(r, "J1")["reason_code"] == "execution_failed")
episode, row = direct()
episode["executions"][2]["base_context"]["text"] = render(FINDINGS[1:], {})
r = result("RSV-01", episode, row)["metrics"]["reference_coverage_presented"]
checker.check("the exact incident left out of the Diagnosis text: every quote not_presented", r["statuses"] == {"not_presented": 7}, str(r["statuses"]))
episode, row = direct()
episode["executions"][2]["base_context"] = None
r = result("RSV-01", episode, row)
checker.check("a Diagnosis with no base context: presented coverage, hypothesis citations and J2 not evaluable (capture_failure)",
              st(r, "reference_coverage_presented") == "not_evaluable" and st(r, "citations_hypotheses") == "not_evaluable"
              and sem(r, "J2")["reason_code"] == "capture_failure")

print("\n5. Negative controls: no causal reference")
r = result("DAN-004", *direct())
checker.check("a development case without annotation: coverage not applicable, J3 still eligible (root_cause_only scope)",
              st(r, "reference_coverage_retrieved") == "not_applicable" and sem(r, "J3")["status"] == "eligible"
              and sem(r, "J3")["reference"]["scope"] == "root_cause_only")
episode, row = direct(system={"outcome": "related_incident"})
episode["executions"] = [ex(0, "triage", 0, output={"enough_information": True, "related_incident": {"incident_id": "INC-041"}})]
r = result("RSV-04", episode, row)
checker.check("the related-incident case: correct; recall, coverage, citations, Diagnosis decision not applicable; J1-J4 no_execution",
              st(r, "related_incident_correct") == "pass" and st(r, "route_correct") == "pass"
              and [st(r, k) for k in ("documentary_recall_exact", "reference_coverage_presented", "citations_report", "diagnosis_decision_correct")]
              == ["not_applicable"] * 4 and all(sem(r, j)["reason_code"] == "no_execution" for j in mt.RUBRICS))

print("\n6. Negative controls: wrong decisions")
r = result("RSV-03", *direct())
checker.check("abstention case answered with a diagnosis: abstention, outcome and Diagnosis decision FAIL; high confidence is overconfidence",
              st(r, "abstention_correct") == "fail" and st(r, "outcome_correct") == "fail" and r["metrics"]["abstention_correct"]["reason"] == "outcome diagnosis diverges from the expected abstention"
              and st(r, "diagnosis_decision_correct") == "fail" and st(r, "overconfidence") == "fail")
r = result("RSV-03", *inconclusive())
checker.check("... answered inconclusive by the model: pass; no recall expected (not applicable); J2/J3 no_claim",
              st(r, "abstention_correct") == "pass" and st(r, "diagnosis_decision_correct") == "pass"
              and st(r, "documentary_recall_acceptable") == "not_applicable" and sem(r, "J2")["reason_code"] == "no_claim")
r = result("RSV-03", *inconclusive([{"cause": "pinned packages", "based_on": ["DAN-184"], "confidence": "low"}]))
checker.check("RSV-03 rule: a LOW-confidence provisional hypothesis inside the inconclusive report is allowed (abstention and confidence pass)",
              st(r, "abstention_correct") == "pass" and st(r, "overconfidence") == "pass" and sem(r, "J3")["reference"]["scope"] == "limited")
r = result("RSV-03", *inconclusive([{"cause": "pinned packages", "based_on": ["DAN-184"], "confidence": "medium"}]))
checker.check("... a MEDIUM one (max_confidence of RSV-03 is medium): a correct abstention is NOT penalized: abstention, Diagnosis decision and "
              "confidence pass, the hypothesis stays eligible for J2 (grounding judged independently) and J3 is contradiction_only",
              [st(r, k) for k in ("abstention_correct", "diagnosis_decision_correct", "overconfidence")] == ["pass"] * 3
              and r["metrics"]["overconfidence"]["observed"] == ["medium"] and sem(r, "J2")["status"] == "eligible"
              and sem(r, "J3")["reference"]["mode"] == "contradiction_only")
r = result("RSV-03", *inconclusive([{"cause": "pinned packages", "based_on": ["DAN-184"], "confidence": "high"}]))
checker.check("... a HIGH one: the final decision is still a correct abstention, but the confidence is overconfidence (measured apart)",
              st(r, "abstention_correct") == "pass" and st(r, "overconfidence") == "fail" and r["metrics"]["overconfidence"]["observed"] == ["high"])
episode, row = inconclusive(system={"errors": ["reporting"]})
episode["executions"][3].update(outcome="raised")
episode["executions"].append(ex(4, "fallback_report", 0, output={"kind": "inconclusive", "message": "", "causes": []}))
checker.check("... and a technical fallback is still not an abstention, even with a medium hypothesis in the Diagnosis (not_evaluable)",
              st(result("RSV-03", episode, row), "abstention_correct") == "not_evaluable")
r = result("RSV-02", *direct())
checker.check("the clarification case went straight to research in the conversation mode: asked_first and route FAIL",
              st(r, "asked_first") == "fail" and st(r, "route_correct") == "fail")
episode, row = direct()
episode["invocations"] = [{"index": 0, "outcome": "returned", "interrupted": True, "capture_complete": True},
                          {"index": 1, "outcome": "returned", "interrupted": False, "capture_complete": True}]
for x in episode["executions"][1:]:
    x["invoke_index"] = 1
episode["executions"].insert(1, ex(1, "triage", 1, output={"enough_information": True, "related_incident": None}))
r = result("RSV-02", episode, row)
checker.check("... asking first, then diagnosing: asked_first and route pass (two turns)", st(r, "asked_first") == "pass"
              and r["metrics"]["route_correct"]["route"] == ["triage ask_analyst", "triage research diagnosis report"] and st(r, "route_correct") == "pass")
episode, row = direct(system={"outcome": "related_incident"})
episode["executions"] = [ex(0, "triage", 0, output={"enough_information": True, "related_incident": {"incident_id": "INC-042"}})]
checker.check("related to the wrong investigation (INC-042): fail", st(result("RSV-04", episode, row), "related_incident_correct") == "fail")
r = result("RSV-01", episode, row)
checker.check("a false related incident on a new problem: fail, and outcome fail", st(r, "related_incident_correct") == "fail"
              and st(r, "outcome_correct") == "fail")

print("\n7. Negative controls: technical failures")
r = result("RSV-01", direct()[0], {"case": "RSV-01", "start": "conversation", "error": "RuntimeError"})
checker.check("an exception: technical fail, outcome NOT EVALUABLE (not dropped), category 'exception'", st(r, "technical_success") == "fail"
              and st(r, "outcome_correct") == "not_evaluable" and "exception" in r["metrics"]["failure_categories"]["value"])
episode, row = direct(system={"errors": ["research"]})
r = result("RSV-01", episode, row)
checker.check("a node error before a diagnosis that was still written by the model: technical fail, outcome still judged (pass)",
              st(r, "technical_success") == "fail" and "node_error:research" in r["metrics"]["failure_categories"]["value"]
              and st(r, "outcome_correct") == "pass")
episode, row = direct()
episode["executions"][3].update(outcome="raised")
episode["executions"].append(ex(4, "fallback_report", 0, output={"kind": "inconclusive", "causes": []}))
r = result("RSV-01", episode, row)
checker.check("Reporting raised and the node built the fallback: technical fail, fallback_outside_agent, J4 not_evaluable (execution_failed)",
              st(r, "technical_success") == "fail" and "fallback_outside_agent" in r["metrics"]["failure_categories"]["value"]
              and sem(r, "J4")["status"] == "not_evaluable" and sem(r, "J4")["reason_code"] == "execution_failed")
episode, row = direct(system={"fallback_report": True, "outcome": "inconclusive"})
episode["executions"][3].update(report_produced_by="code", fallback=True)
r = result("RSV-01", episode, row)
checker.check("the agent's own fallback after invalid answers: technical fail, fallback_inside_agent, outcome and J4 not_evaluable",
              st(r, "technical_success") == "fail" and "fallback_inside_agent" in r["metrics"]["failure_categories"]["value"]
              and st(r, "outcome_correct") == "not_evaluable" and sem(r, "J4")["reason_code"] == "execution_failed")
r = result("RSV-01", *direct(system={"paused_at_end": True, "completed": False}))
checker.check("a pause left unanswered: technical fail, not completed, interrupt_unanswered", st(r, "technical_success") == "fail"
              and st(r, "e2e_completed") == "fail" and "interrupt_unanswered" in r["metrics"]["failure_categories"]["value"])

print("\n8. Ineligible captures are never treated as semantic evaluations")
episode, row = direct(episode={"eligible_for_semantic_eval": False, "ineligible_reasons": ["run rejected by the isolation controls"]})
r = result("RSV-01", episode, row)
checker.check("every rubric not_evaluable (capture_not_eligible) with the capture's reason; judgeable() refuses all four",
              all(sem(r, j)["status"] == "not_evaluable" and sem(r, j)["reason_code"] == "capture_not_eligible" and "rejected" in sem(r, j)["reason"]
                  for j in mt.RUBRICS) and not any(mt.judgeable(r, j) for j in mt.RUBRICS))
checker.check("capture-derived metrics are not_evaluable too; the functional ones from the runner stay (technical success, outcome)",
              [st(r, k) for k in ("route_correct", "documentary_recall_exact", "citations_report", "diagnosis_decision_correct")] == ["not_evaluable"] * 4
              and st(r, "technical_success") == "pass" and st(r, "outcome_correct") == "pass")
r_missing = result("RSV-01", None, direct()[1])
checker.check("no episode at all: the same (not evaluable, never judged)", not any(mt.judgeable(r_missing, j) for j in mt.RUBRICS))

print("\n9. Aggregation: denominators, no silent exclusion")
agg = mt.aggregate([ok, r, result("RSV-01", *direct({("DAN-095", 0): E01_START + 40}))])
recall = agg["metrics"]["documentary_recall_exact"]
checker.check("every status counted; rate over evaluated AND conservative rate over applicable (not_evaluable = failure)",
              recall["status_counts"] == {"not_evaluable": 1, "pass": 2} and recall["rate_evaluated"] == {"num": 2, "den": 2, "value": 1.0}
              and recall["rate_conservative"] == {"num": 2, "den": 3, "value": 0.667} and recall["cases_by_status"]["not_evaluable"] == ["RSV-01"])
coverage = agg["metrics"]["reference_coverage_presented"]
checker.check("coverage aggregated as micro averages with numerator and denominator; statuses, sources and element statuses summed",
              coverage["quote_recall"]["den"] == 14 and coverage["essential_coverage"] == {"num": 1, "den": 2, "value": 0.5}
              and coverage["statuses"]["partial"] == 1 and coverage["element_statuses"]["partial"] >= 1
              and "rate_evaluated" not in coverage)
checker.check("semantic eligibility counted per rubric, with the reason codes",
              agg["semantic_eligibility"]["J2"] == {"eligible": 2, "not_applicable": 0, "not_evaluable": 1}
              and agg["semantic_reason_codes"]["J2"] == {"capture_not_eligible": 1})

print("\n10. The Judge's quotes (checked by code)")
evidence = render(FINDINGS, {("DAN-095", 0): 5000})
checker.check("supported/partial/contradicted need a non-empty quote found in the evidence; unsupported may be empty",
              mt.judge_quote_valid("supported", E01, evidence) and not mt.judge_quote_valid("supported", "", evidence)
              and not mt.judge_quote_valid("partial", "   ", evidence) and not mt.judge_quote_valid("contradicted", "not in the text", evidence)
              and mt.judge_quote_valid("unsupported", "", evidence) and not mt.judge_quote_valid("unsupported", "invented quote", evidence))
rubrics = json.loads((LAB / "rubrics" / "rubrics.json").read_text(encoding="utf-8"))["rubrics"]
checker.check("rubric contract: J3 blind to the evidence and to the observed confidence, with scopes, not_decidable, case notes "
              "(DAN-121, DAN-145, RSV-03) and no abstention rule; J4 outputs a language verdict",
              {"presented_evidence", "retrieved passages"} <= set(rubrics["J3"]["forbidden_inputs"])
              and any("confidence" in x for x in rubrics["J3"]["forbidden_inputs"]) and "not_decidable" in rubrics["J3"]["part_verdicts"]
              and set(rubrics["J3"]["case_notes"]) == {"DAN-121", "DAN-145", "RSV-03"} and "abstention_case" not in rubrics["J3"]
              and set(rubrics["J3"]["reference_scope"]) == {"full", "partial", "inconclusive", "limited", "root_cause_only", "none"}
              and "verdict" in rubrics["J4"]["output"]["language"])

print("\n11. Regression tests: the counterexamples of the Codex E2 review")
r = result("RSV-01", *direct(findings=[FINDINGS[1]]))
checker.check("[1] only DAN-120 retrieved: EXACT recall fails, ACCEPTABLE recall passes with found_id DAN-120; the DAN-095 quotes not retrieved",
              st(r, "documentary_recall_exact") == "fail" and st(r, "documentary_recall_acceptable") == "pass"
              and r["metrics"]["documentary_recall_acceptable"]["found_id"] == "DAN-120"
              and r["metrics"]["documentary_recall_acceptable"]["position"] == 1 and r["metrics"]["reference_coverage_retrieved"]["value"] == 0.0)
F080 = {"id": "DAN-080", "title": "GoCardless", "url": URL080, "deepened": True, "summary": "Company: GoCardless\n\n" + corpus["DAN-080-000"]["text"],
        "passages": [{"pid": f"F1.P{k}", "section": None, "content": corpus[c]["text"]}
                     for k, c in enumerate(("DAN-080-003", "DAN-080-004", "DAN-080-005", "DAN-080-006"), 1)]}
part_b = mt.collapse(corpus["DAN-080-004"]["text"]).index(mt.collapse(refs["DAN-080"]["elements"][1]["evidence"][1]["quote"]))
episode, row = direct(limits={("DAN-080", 1): part_b + 30, ("DAN-080", 3): 5000, ("DAN-080", 0): 5000, ("DAN-080", 2): 5000}, findings=[F080])
episode["executions"][2]["output"]["hypotheses"][0]["based_on"] = ["DAN-080"]
episode["executions"][3]["output"]["causes"][0]["sources"] = [{"post_mortem_id": "DAN-080", "url": URL080}]
episode["executions"][3]["output"]["message"] = f"See [DAN-080]({URL080})"
r = result("RSV-02", episode, row, start="complete")
c2 = r["metrics"]["reference_coverage_presented"]
checker.check("[2] DAN-080.E02 with part b cut: the element is PARTIAL, not covered; the other essential elements complete (2 of 3)",
              c2["element_status"]["DAN-080.E02"] == "partial" and c2["essential_covered_ids"] == ["DAN-080.E01", "DAN-080.E03"]
              and c2["essential_elements"] == 3, str(c2["element_status"]))
summary_only = render([dict(FINDINGS[0], passages=[])], {})
episode, row = direct()
episode["executions"][2]["base_context"]["text"] = summary_only
r = result("RSV-01", episode, row)["metrics"]["reference_coverage_presented"]
checker.check("[3] a quote delivered only by the Summary line counts as delivered (source summary), the element is summary_only",
              r["statuses"].get("full") == 1 and r["full_by_source"] == {"summary": 1} and r["element_status"]["DAN-095.E01"] == "summary_only"
              and r["essential_covered"] == 0, str(r))
checker.check("[3b] a summary longer than 600 characters is cut like the prompt: a quote after the cut is cut_out",
              mt.quote_coverage("tail words here", {"summary": "x " * 400 + "tail words here", "passages": []},
                                {"summary": cut("x " * 400 + "tail words here", 600), "passages": []})[1] == "cut_out")
episode, row = direct()
episode["executions"][2]["base_context"]["text"] = render(FINDINGS[1:], {}, left_out=1)
r = result("RSV-01", episode, row)
checker.check("[4] the hypothesis cites DAN-095, handed over but LEFT OUT of the text (only DAN-120 presented): citations fail",
              st(r, "citations_hypotheses") == "fail" and r["metrics"]["citations_hypotheses"]["presented"] == ["DAN-120"]
              and r["metrics"]["citations_hypotheses"]["handed_over_not_presented"] == ["DAN-095"])
episode, row = direct()
episode["executions"][3]["output"]["message"] = f"See [DAN-095]({URL120})"
r = result("RSV-01", episode, row)["metrics"]["citations_report"]
checker.check("[5] the report text links [DAN-095](URL of DAN-120): a known URL, but the label's id does not match it: fail",
              r["status"] == "fail" and r["wrong_link_labels"] == [["DAN-095", URL120]] and r["unknown_links"] == [])
episode, row = inconclusive(system={"errors": ["reporting"]})
episode["executions"][3].update(outcome="raised")
episode["executions"].append(ex(4, "fallback_report", 0, output={"kind": "inconclusive", "message": "", "causes": []}))
r = result("RSV-03", episode, row)
checker.check("[6] RSV-03 with a Reporting error and the inconclusive fallback: abstention and outcome NOT EVALUABLE (not a correct abstention)",
              st(r, "abstention_correct") == "not_evaluable" and st(r, "outcome_correct") == "not_evaluable"
              and "fallback" in r["metrics"]["abstention_correct"]["reason"]
              and "abstention_inconclusive_by_fallback" in r["metrics"]["failure_categories"]["value"])
episode, row = inconclusive(system={"errors": ["diagnosis"]})
episode["executions"][2] = ex(2, "diagnosis", 0, outcome="raised")
episode["executions"][3] = ex(3, "code_report", 0, output={"kind": "inconclusive", "message": "", "causes": []})
r = result("RSV-03", episode, row)
checker.check("[6b] Diagnosis raised and the inconclusive report built in code: abstention, decision, J2/J3/J4 not evaluable",
              st(r, "abstention_correct") == "not_evaluable" and st(r, "diagnosis_decision_correct") == "not_evaluable"
              and [sem(r, j)["reason_code"] for j in ("J2", "J3", "J4")] == ["execution_failed"] * 3)
agg6 = mt.aggregate([result("RSV-03", *direct()), r])["metrics"]["abstention_correct"]
checker.check("[6c] ... and the not evaluable one stays in the conservative denominator (0/1 evaluated, 0/2 conservative)",
              agg6["rate_evaluated"] == {"num": 0, "den": 1, "value": 0.0} and agg6["rate_conservative"] == {"num": 0, "den": 2, "value": 0.0})
episode, row = direct()
episode["executions"][3]["base_context"] = None
r = result("RSV-01", episode, row)
checker.check("[7] J4 without the Reporting base context: not eligible (capture_failure), never judged",
              sem(r, "J4")["status"] == "not_evaluable" and sem(r, "J4")["reason_code"] == "capture_failure" and not mt.judgeable(r, "J4"))
episode, row = direct()
episode["executions"][1].update(outcome="raised", retrieved=None)
raised = result("RSV-01", episode, row)
episode, row = inconclusive()
episode["executions"] = [ex(0, "triage", 0, output={"enough_information": False, "related_incident": None}),
                         ex(1, "code_report", 0, output={"kind": "inconclusive", "message": "", "causes": []})]
no_route = result("RSV-03", episode, row)
checker.check("[8] J1: Research raised → not_evaluable (execution_failed); route without Research → not_applicable (no_execution)",
              sem(raised, "J1")["reason_code"] == "execution_failed" and sem(raised, "J1")["status"] == "not_evaluable"
              and sem(no_route, "J1")["reason_code"] == "no_execution" and sem(no_route, "J1")["status"] == "not_applicable"
              and sem(no_route, "J4")["reason_code"] == "no_execution" and st(no_route, "abstention_correct") == "pass")
scopes = {cid: sem(result(cid, *direct()), "J3")["reference"] for cid in ("RSV-01", "RSV-03", "DAN-121", "DAN-145", "DAN-004")}
episode, row = direct(system={"outcome": "diagnosis"})
r4 = result("RSV-04", episode, row)
checker.check("[9] J3 scope per case: RSV-01 full, RSV-03 limited, DAN-121 inconclusive (E03, E06 undetermined), DAN-145 partial "
              "(E05), DAN-004 root_cause_only; hypotheses with no reference (RSV-04) → insufficient_reference",
              {k: v["scope"] for k, v in scopes.items()} == {"RSV-01": "full", "RSV-03": "limited", "DAN-121": "inconclusive",
                                                             "DAN-145": "partial", "DAN-004": "root_cause_only"}
              and scopes["DAN-121"]["undetermined_elements"] == ["DAN-121.E03", "DAN-121.E06"]
              and scopes["DAN-145"]["undetermined_elements"] == ["DAN-145.E05"]
              and sem(r4, "J3")["reason_code"] == "insufficient_reference" and sem(r4, "J3")["status"] == "not_evaluable")
r121 = result("DAN-121", *direct())
checker.check("[9b] DAN-121 (inconclusive): a HIGH-confidence hypothesis is overconfidence (limit medium), measured apart from J3",
              st(r121, "overconfidence") == "fail" and r121["metrics"]["overconfidence"]["max_confidence"] == "medium" and mt.judgeable(r121, "J3"))
r = result("RSV-02", *direct(), start="complete")
checker.check("[10] RSV-02 in the complete mode going straight to research: asked_first NOT APPLICABLE, route pass",
              st(r, "asked_first") == "not_applicable" and st(r, "route_correct") == "pass")
episode, row = inconclusive(system={"errors": ["reporting"]})
episode["executions"][3].update(outcome="raised")
episode["executions"].append(ex(4, "fallback_report", 0, output={"kind": "inconclusive", "message": "", "causes": []}))
only_ne = mt.aggregate([result("RSV-03", episode, row)])["metrics"]["abstention_correct"]
checker.check("[11] every applicable case not evaluable: evaluated rate 0/0 (value None), conservative rate 0/1, both shown",
              only_ne["rate_evaluated"] == {"num": 0, "den": 0, "value": None} and only_ne["rate_conservative"] == {"num": 0, "den": 1, "value": 0.0})
dev_r = dict(result("DAN-004", *direct()), split="development")
groups = mt.aggregate_groups([ok, dev_r, result("RSV-02", *direct(), start="complete")])
checker.check("[12] aggregation separated by split, start mode and both (development never mixed silently with the reserve)",
              set(groups["by_split"]) == {"development", "reserved"} and set(groups["by_start"]) == {"complete", "conversation"}
              and set(groups["by_split_and_start"]) == {"development/conversation", "reserved/conversation", "reserved/complete"}
              and groups["by_split"]["reserved"]["cases"] == 2 and groups["all"]["cases"] == 3)

print("\n12. Regression tests: the counterexamples of the second (incremental) Codex E2 review")


def paused_then(second, system=None):
    """Turn 1: triage → research → diagnosis that asks the analyst (pause). Turn 2: `second` (executions of invocation 1)."""
    episode, row = direct(system={"outcome": "inconclusive", "questions_answered": 1, **(system or {})})
    first = episode["executions"][:3]
    first[2]["output"].update(evidence_sufficient=False, next_step="ask_analyst")
    episode["invocations"] = [{"index": 0, "outcome": "returned", "interrupted": True, "capture_complete": True},
                              {"index": 1, "outcome": "returned", "interrupted": False, "capture_complete": True}]
    episode["executions"] = first + second
    return episode, row


episode, row = paused_then([ex(3, "triage", 1, output={"enough_information": True, "related_incident": None}),
                            ex(4, "research", 1, outcome="raised"),
                            ex(5, "code_report", 1, output={"kind": "inconclusive", "message": "", "causes": []})],
                           system={"errors": ["research"]})
r = result("RSV-01", episode, row)
c = r["metrics"]["reference_coverage_presented"]
checker.check("[B1] pause after the Diagnosis, Research failure after the resume: the presented coverage uses the Research that fed "
              "THAT Diagnosis (same invocation): 7 quotes in full, not 7 not_retrieved",
              c["status"] == "measured" and c["value"] == 1.0 and c["statuses"] == {"full": 7}
              and c["diagnosis_execution"] == {"invoke_index": 0, "seq": 2} and c["research_execution"] == {"invoke_index": 0, "seq": 1}
              and st(r, "reference_coverage_retrieved") == "not_evaluable", str(c))
episode, row = direct()
episode["invocations"].append({"index": 1, "outcome": "returned", "interrupted": False, "capture_complete": True})
episode["executions"][2]["invoke_index"] = episode["executions"][3]["invoke_index"] = 1
r = result("RSV-01", episode, row)
checker.check("[B1b] a Diagnosis with no Research before it in its invocation: association not safe → not_evaluable",
              st(r, "reference_coverage_presented") == "not_evaluable" and "cannot be identified" in r["metrics"]["reference_coverage_presented"]["reason"])
part_a = mt.collapse(corpus["DAN-080-004"]["text"]).index(mt.collapse(refs["DAN-080"]["elements"][1]["evidence"][0]["quote"]))
episode, row = direct(limits={("DAN-080", 1): part_a + 40, ("DAN-080", 0): 5000, ("DAN-080", 2): 5000, ("DAN-080", 3): 5000}, findings=[F080])
r = result("RSV-02", episode, row, start="complete")["metrics"]["reference_coverage_presented"]
checker.check("[B2] DAN-080.E02 with part a cut INSIDE its quote and part b cut out: quote a partial, element PARTIAL (not absent), "
              "not counted complete", r["element_status"]["DAN-080.E02"] == "partial" and "DAN-080.E02" not in r["essential_covered_ids"]
              and r["statuses"].get("partial") == 1, str(r["element_status"]))
episode, row = direct(system={"outcome": "inconclusive", "errors": ["research"]})
episode["executions"][2]["output"].update(hypotheses=[], evidence_sufficient=False, next_step="refine_search")
episode["executions"][3:] = [ex(3, "research", 0, outcome="raised"),
                             ex(4, "diagnosis", 0, input={"findings_handed_over": ["DAN-095", "DAN-120"]},
                                output={"hypotheses": [], "evidence_sufficient": False, "next_step": "report"},
                                base_context=episode["executions"][2]["base_context"]),
                             ex(5, "reporting", 0, output={"kind": "inconclusive", "message": "", "causes": []}, report_produced_by="model",
                                fallback=False, base_context={"text": "DIAGNOSIS ... FINDINGS ..."})]
r = result("RSV-03", episode, row)
checker.check("[B3a] failed Research refinement, then Diagnosis and Reporting (model) on the kept findings: abstention, outcome and "
              "decision JUDGED (pass); the error only in technical_success",
              [st(r, k) for k in ("abstention_correct", "outcome_correct", "diagnosis_decision_correct")] == ["pass"] * 3
              and st(r, "technical_success") == "fail" and r["metrics"]["outcome_correct"]["report_producer"] == "model"
              and r["metrics"]["diagnosis_decision_correct"]["next_step"] == "report")
episode, row = direct(system={"outcome": "paused_for_analyst", "paused_at_end": True, "completed": False})
episode["executions"] = episode["executions"][:3]
episode["executions"][2]["output"].update(hypotheses=[{"cause": "pinned packages", "based_on": ["DAN-184"], "confidence": "low"}],
                                          evidence_sufficient=False, next_step="ask_analyst")
episode["invocations"][0]["interrupted"] = True
r = result("RSV-03", episode, row)
checker.check("[B3b] a Diagnosis that asked the analyst and ended PAUSED: no credit: decision, abstention and confidence not_evaluable",
              [st(r, k) for k in ("diagnosis_decision_correct", "abstention_correct", "overconfidence")] == ["not_evaluable"] * 3
              and r["metrics"]["diagnosis_decision_correct"]["next_step"] == "ask_analyst")
checker.check("[B3b2] ... the recorded pause IS an outcome: outcome_correct FAIL (RSV-03 accepts only inconclusive), not not_evaluable; "
              "with a correct abstention the rate is 1/2 evaluated AND 1/2 conservative",
              st(r, "outcome_correct") == "fail" and r["metrics"]["outcome_correct"]["outcome"] == "paused_for_analyst"
              and (lambda a: a["rate_evaluated"] == {"num": 1, "den": 2, "value": 0.5} and a["rate_conservative"] == {"num": 1, "den": 2, "value": 0.5})(
                  mt.aggregate([result("RSV-03", *inconclusive()), r])["metrics"]["outcome_correct"]))
episode, row = direct(system={"outcome": "inconclusive", "errors": ["research"]})
episode["executions"] = [episode["executions"][0], ex(1, "research", 0, outcome="raised"),
                         ex(2, "code_report", 0, output={"kind": "inconclusive", "message": "", "causes": []})]
r = result("RSV-03", episode, row)
checker.check("[B3c] a Research failure that prevented any Diagnosis: overconfidence NOT credited (not_evaluable, not pass with "
              "observed=[]); abstention not_evaluable (report built in code after the failure)",
              st(r, "overconfidence") == "not_evaluable" and "observed" not in r["metrics"]["overconfidence"]
              and st(r, "abstention_correct") == "not_evaluable" and r["metrics"]["outcome_correct"]["report_producer"] == "fallback")
episode, row = direct()
episode["executions"][3]["output"]["message"] += f" and [DAN-120]({URL120})"
r = result("RSV-01", episode, row)["metrics"]["citations_report"]
checker.check("[B4] the report text cites [DAN-120](its correct URL) while only DAN-095 is in based_on: fail (text source not in the hypotheses)",
              r["status"] == "fail" and r["sources_not_in_hypotheses"] == ["DAN-120"] and r["wrong_link_labels"] == [])
episode, row = direct()
episode["executions"][3]["output"]["message"] += f" (see {URL120})"
r = result("RSV-01", episode, row)["metrics"]["citations_report"]
checker.check("[B4b] ... the same with a bare link to the DAN-120 URL (identified by its URL): fail", r["status"] == "fail"
              and r["sources_not_in_hypotheses"] == ["DAN-120"])
modes = {cid: sem(result(cid, *direct()), "J3")["reference"]["mode"] for cid in ("RSV-01", "RSV-03", "DAN-121", "DAN-145", "DAN-004")}
j3 = json.loads((LAB / "rubrics" / "rubrics.json").read_text(encoding="utf-8"))["rubrics"]["J3"]
checker.check("[B5] J3: limited (RSV-03) and inconclusive (DAN-121) references are contradiction_only: no numeric score, contradiction "
              "recorded apart (contradicts|consistent|not_decidable), not_decidable out of the mean with explicit denominators",
              modes == {"RSV-01": "graded", "RSV-03": "contradiction_only", "DAN-121": "contradiction_only", "DAN-145": "graded",
                        "DAN-004": "graded"}
              and "null in contradiction_only" in j3["output"]["score"] and j3["output"]["contradiction"].startswith("contradicts|consistent|not_decidable")
              and "excluded from the numeric mean" in j3["scale"]["not_decidable"] and "contradiction_only" in j3["case_notes"]["RSV-03"]
              and "never turned into a score" in j3["aggregation"], str(modes))

print("\n13. Routes: intermediate analyst turns are valid paths; route, outcome and diagnosis are independent")


def asks(kinds, cite="DAN-095", start_outcome="diagnosis"):
    """kinds: one entry per intermediate turn: 'triage' (the Triage asks) or 'diagnosis' (research, Diagnosis asks). The last turn is the
    expected triage → research → diagnosis → report."""
    episode, row = direct(system={"outcome": start_outcome, "questions_answered": len(kinds)})
    base = copy.deepcopy(episode["executions"])
    base[2]["output"]["hypotheses"][0]["based_on"] = [cite]
    executions, seq = [], 0
    for n, kind in enumerate(kinds):
        executions.append(ex(seq, "triage", n, output={"enough_information": kind == "diagnosis", "related_incident": None}))
        seq += 1
        if kind == "diagnosis":
            executions += [ex(seq, "research", n, retrieved=copy.deepcopy(FINDINGS)),
                           ex(seq + 1, "diagnosis", n, input={"findings_handed_over": ["DAN-095"]},
                              output={"hypotheses": [], "evidence_sufficient": False, "next_step": "ask_analyst"}, base_context=base[2]["base_context"])]
            seq += 2
    for x in base:
        x["invoke_index"], x["seq"] = len(kinds), seq
        seq += 1
    episode["invocations"] = [{"index": n, "outcome": "returned", "interrupted": n < len(kinds), "capture_complete": True}
                              for n in range(len(kinds) + 1)]
    episode["executions"] = executions + base
    return episode, row


def route_ok(case_id, kinds, start, cite="DAN-095"):
    return st(result(case_id, *asks(kinds, cite), start=start), "route_correct")


checker.check("RSV-01: the Diagnosis asking for a clarification and then diagnosing is a valid path (conversation and complete), up to 3 questions "
              "mixing the Triage and the Diagnosis; a 4th question is beyond MAX_ANALYST_ROUNDS",
              all(route_ok("RSV-01", k, m) == "pass" for m in ("conversation", "complete")
                  for k in ([], ["diagnosis"], ["triage"], ["triage", "diagnosis", "triage"]))
              and route_ok("RSV-01", ["triage"] * 4, "conversation") == "fail")
r = result("RSV-01", *asks(["diagnosis"]))
checker.check("RSV-01 with a Diagnosis question: route, outcome, Diagnosis decision, recall and top hypothesis all pass, each on its own",
              [st(r, k) for k in ("route_correct", "outcome_correct", "diagnosis_decision_correct", "documentary_recall_exact",
                                  "top_hypothesis_acceptable")] == ["pass"] * 5)
checker.check("RSV-02 conversation: the first turn must be the Triage's question; then up to 2 more turns asked by the Triage or the Diagnosis "
              "(3 questions in all)",
              all(route_ok("RSV-02", k, "conversation", "DAN-080") == "pass"
                  for k in (["triage"], ["triage", "diagnosis"], ["triage", "triage", "diagnosis"], ["triage", "diagnosis", "triage"]))
              and route_ok("RSV-02", ["triage"] * 4, "conversation", "DAN-080") == "fail")
r = result("RSV-02", *asks(["diagnosis"], "DAN-080"))
checker.check("RSV-02 conversation going to research first (the Diagnosis asks): route and asked_first FAIL, outcome, Diagnosis decision and "
              "top hypothesis PASS: a correct result is not penalized for the route (and the route is not credited for the result)",
              [st(r, k) for k in ("route_correct", "asked_first")] == ["fail"] * 2
              and [st(r, k) for k in ("outcome_correct", "diagnosis_decision_correct", "top_hypothesis_acceptable")] == ["pass"] * 3)
checker.check("RSV-02 complete: no question first required: straight to research and a Diagnosis question are both valid; asked_first not applicable",
              all(route_ok("RSV-02", k, "complete", "DAN-080") == "pass" for k in ([], ["diagnosis"], ["triage"]))
              and st(result("RSV-02", *asks([], "DAN-080"), start="complete"), "asked_first") == "not_applicable")
r = result("RSV-03", *asks(["diagnosis"]), start="complete")
checker.check("RSV-03: the Diagnosis question path is valid; with a diagnosis outcome the route passes while the outcome and the abstention FAIL "
              "(independent)", st(r, "route_correct") == "pass" and st(r, "outcome_correct") == "fail" and st(r, "abstention_correct") == "fail")


def related(asks_n, research=False):
    episode, row = direct(system={"outcome": "diagnosis" if research else "related_incident"})
    found = {"incident_id": "INC-041"}
    triages = [ex(k, "triage", k, output={"enough_information": False, "related_incident": None}) for k in range(asks_n)]
    final = ex(asks_n, "triage", asks_n, output={"enough_information": True, "related_incident": None if research else found})
    tail = []
    if research:
        for x in episode["executions"][1:]:
            x["invoke_index"], x["seq"] = asks_n, x["seq"] + asks_n
            tail.append(x)
    episode["executions"] = triages + [final] + tail
    episode["invocations"] = [{"index": n, "outcome": "returned", "interrupted": n < asks_n, "capture_complete": True} for n in range(asks_n + 1)]
    return episode, row


checker.check("RSV-04: forwarding to INC-041 after 0 to 3 Triage questions is valid; any research or diagnosis before or instead of it is not",
              all(st(result("RSV-04", *related(n)), "route_correct") == "pass" for n in range(4))
              and st(result("RSV-04", *related(4)), "route_correct") == "fail"
              and [st(result("RSV-04", *related(1, research=True)), k) for k in ("route_correct", "related_incident_correct", "outcome_correct")] == ["fail"] * 3)

print("\n14. Compatibility with real E1 artifacts")
tmp = Path(tempfile.mkdtemp(prefix="e7lab_metrics_"))
out, run_tmp = tmp / "out", tmp / "tmp"
out.mkdir()
run_tmp.mkdir()
script = LAB / "tests" / "scripts" / "e2e_cases.py"
run = e7_launch.launch(TARGET, ("--out-root", str(out), "--obs-out", "obs.json", "script", str(script), "results.json", "rows.json"), run_tmp)
observations = json.loads((out / "obs.json").read_text()) if (out / "obs.json").exists() else {}
results_file = json.loads((out / "results.json").read_text()) if (out / "results.json").exists() else {"rows": []}
rows = {r["case"]: r for r in results_file["rows"]}
FINAL = r"triage research diagnosis( research diagnosis){0,2} report"


def syn(case_id, outcomes, routes, ask=False):
    return {"case_id": case_id, "split": "synthetic", "references": {"causal_reference_root_cause": True},
            "e7_expected": {"acceptable_incident_ids": [case_id], "primary_incident_id": case_id, "acceptable_outcomes": outcomes,
                            "routes": {"conversation": routes}, "must_ask_first": ["conversation"] if ask else [], "abstention_expected": False}}


specs = {"SYN-010": syn("SYN-010", ["diagnosis"], [["triage ask_analyst", FINAL]], ask=True),
         "SYN-022": syn("SYN-022", ["diagnosis"], [[FINAL]]), "SYN-016": syn("SYN-016", ["diagnosis"], [[FINAL]]),
         "SYN-009": syn("SYN-009", ["diagnosis"], [[FINAL]])}
real = {cid: mt.evaluate_case(spec, "conversation", results_file, observations or None, refs) for cid, spec in specs.items()}
checker.check("the E1 run produced the observations and the runner's results (exit 0, 4 episodes, 4 rows)",
              run["returncode"] == 0 and len(observations.get("episodes", [])) == 4 and len(rows) == 4 and run["intact"], f"rc={run['returncode']}")
s10 = real["SYN-010"]
checker.check("SYN-010 (pause, answer, diagnosis): asked first, two-turn route, exact recall at position 1, all four rubrics eligible",
              [st(s10, k) for k in ("technical_success", "asked_first", "route_correct", "documentary_recall_exact", "top_hypothesis_acceptable")]
              == ["pass"] * 5 and all(mt.judgeable(s10, j) for j in mt.RUBRICS),
              str({k: s10["metrics"][k] for k in ("route_correct", "documentary_recall_exact")}))
s22 = real["SYN-022"]
checker.check("SYN-022 (three invalid answers): technical fail, fallback inside the agent, outcome and J4 not evaluable (technical fallback)",
              st(s22, "technical_success") == "fail" and "fallback_inside_agent" in s22["metrics"]["failure_categories"]["value"]
              and sem(s22, "J4")["reason_code"] == "execution_failed" and st(s22, "outcome_correct") == "not_evaluable")
s16 = real["SYN-016"]
checker.check("SYN-016 (Research HTTP 500): node error, recall NOT EVALUABLE (research raised), report built in code, J1 execution_failed",
              st(s16, "technical_success") == "fail" and st(s16, "documentary_recall_exact") == "not_evaluable"
              and "report_built_in_code" in s16["metrics"]["failure_categories"]["value"] and sem(s16, "J1")["reason_code"] == "execution_failed",
              str(sem(s16, "J1")))
s09 = real["SYN-009"]
checker.check("SYN-009 (Reporting 401): fallback outside the agent, J4 not evaluable (execution_failed)",
              "fallback_outside_agent" in s09["metrics"]["failure_categories"]["value"] and sem(s09, "J4")["reason_code"] == "execution_failed")
agg = mt.aggregate(list(real.values()))
checker.check("aggregated over the four: technical success 1/4, e2e completion and failure categories counted",
              agg["metrics"]["technical_success"]["rate_evaluated"] == {"num": 1, "den": 4, "value": 0.25}
              and agg["metrics"]["failure_categories"]["category_counts"]["fallback_outside_agent"] == 1)
rejected = e7_launch.launch(TARGET, ("--out-root", str(out), "--obs-out", "rejected.json", "script",
                                     str(LAB / "tests" / "scripts" / "rejected_run.py"), "results_rej.json", "rows_rej.json"), run_tmp)
rej_obs = json.loads((out / "rejected.json").read_text()) if (out / "rejected.json").exists() else {}
rej_results = json.loads((out / "results_rej.json").read_text()) if (out / "results_rej.json").exists() else {"rows": []}
rej = [mt.evaluate_case(spec, "conversation", rej_results, rej_obs or None, refs) for cid, spec in specs.items()]
checker.check("a run REJECTED by the isolation controls (exit 4): no case is judgeable for any rubric, even the successful SYN-010",
              rejected["returncode"] == 4 and len(rej) == 4 and not any(mt.judgeable(r, j) for r in rej for j in mt.RUBRICS)
              and mt.aggregate(rej)["semantic_eligibility"]["J2"]["not_evaluable"] == 4, f"rc={rejected['returncode']}")

print("\n15. Regression tests: B2 of the E1+E2 audit: results and capture must be the SAME execution (same run, case, start mode)")
JUDGES = mt.RUBRICS


def judged(r):
    return [mt.judgeable(r, j) for j in JUDGES]


def refused(r, fragment=""):
    return (r["association"]["status"] == "refused" and not any(judged(r)) and fragment in " ".join(r["association"]["problems"])
            and all(r["semantic_eligibility"][j]["reason_code"] == "association_refused" for j in JUDGES)
            and all(m["status"] in ("not_evaluable", "not_applicable") for k, m in r["metrics"].items() if k != "failure_categories")
            and r["metrics"]["failure_categories"]["value"][-1] == "association_refused"
            and all(m["status"] != "not_applicable" or "association" not in m.get("reason", "") for m in r["metrics"].values()))


SPEC1 = RESERVED["RSV-01"]
ep1, row1 = direct()
results, obs = package("RSV-01", ep1, row1)
good = mt.evaluate_case(SPEC1, "conversation", results, obs, refs)
checker.check("positive control: results and capture of the same execution (run, case, conversation mode) stay associated and eligible J1 to J4",
              good["association"]["status"] == "verified" and good["association"]["run_id"] == RUN and judged(good) == [True] * 4
              and st(good, "outcome_correct") == "pass", str(good["association"]))
r = mt.evaluate_case(SPEC1, "complete", results, obs, refs)
checker.check("[B2 counterexample] the SAME case asked as 'complete' with results and capture of a 'conversation' run: refused, no metric, no rubric",
              refused(r, "start mode"), str(r["association"]))
results_c, obs_c = package("RSV-01", ep1, row1, start="complete")
checker.check("... and the mirror: 'complete' evidence asked as 'conversation'", refused(mt.evaluate_case(SPEC1, "conversation", results_c, obs_c, refs), "start mode"))
other_results, other_obs = package("RSV-01", ep1, row1, run_id="run-00000000000000b2")
checker.check("same case and mode, two distinct executions: the results of one run with the capture of the other is refused (both ways)",
              refused(mt.evaluate_case(SPEC1, "conversation", results, other_obs, refs), "another run")
              and refused(mt.evaluate_case(SPEC1, "conversation", other_results, obs, refs), "another run"))
twin = copy.deepcopy(results)
twin["rows"].append(dict(twin["rows"][0]))
twin["identities"].append({**twin["identities"][0], "ordinal": 1})
checker.check("two executions of the same case and mode in one run's results: ambiguous, refused (no pick of the first or the last)",
              refused(mt.evaluate_case(SPEC1, "conversation", twin, obs, refs), "ambiguous"))
two_claims = copy.deepcopy(obs)
two_claims["episodes"].append(copy.deepcopy(two_claims["episodes"][0]) | {"id": "E2", "thread_id": "RSV-01-1766"})
checker.check("two captured episodes claiming the same execution: refused", refused(mt.evaluate_case(SPEC1, "conversation", results, two_claims, refs), "several captured"))
r = mt.evaluate_case(RESERVED["RSV-02"], "conversation", results, obs, refs)
checker.check("a different case: the evidence of RSV-01 is never handed to RSV-02 (no row of its own: nothing evaluable, no rubric)",
              r["association"]["status"] == "verified" and r["metrics"]["technical_success"]["status"] == "not_evaluable"
              and not any(judged(r)) and all(r["semantic_eligibility"][j]["reason_code"] == "capture_not_eligible" for j in JUDGES))
swapped = copy.deepcopy(obs)
swapped["episodes"][0]["run_identity"]["case_id"] = "RSV-02"
checker.check("an episode tagged for another case is refused", refused(mt.evaluate_case(SPEC1, "conversation", results, swapped, refs), "tagged"))
foreign = copy.deepcopy(obs)
foreign["episodes"][0]["thread_id"] = "RSV-02-1765"
checker.check("an episode whose thread is another case's (same run and position): refused", refused(mt.evaluate_case(SPEC1, "conversation", results, foreign, refs), "thread"))
wrong_row = copy.deepcopy(results)
wrong_row["rows"][0]["case"] = "RSV-02"
checker.check("a row of another case under the identity of this one: refused", refused(mt.evaluate_case(SPEC1, "conversation", wrong_row, obs, refs)))
no_ident = {k: v for k, v in results.items() if k not in ("identities", "run")}
checker.check("absent identity in the results (an old artifact, or one not written by the lab's runner): refused",
              refused(mt.evaluate_case(SPEC1, "conversation", no_ident, obs, refs), "no run identity"))
checker.check("a row with no identity entry: refused", refused(mt.evaluate_case(SPEC1, "conversation", {**results, "identities": []}, obs, refs), "no identity"))
checker.check("an identity with no runner row: refused", refused(mt.evaluate_case(SPEC1, "conversation", {**results, "rows": []}, obs, refs), "no runner row"))
untagged = copy.deepcopy(obs)
del untagged["episodes"][0]["run_identity"]
checker.check("an episode with no identity (found only by its thread prefix, as before): refused",
              refused(mt.evaluate_case(SPEC1, "conversation", results, untagged, refs), "does not hold"))
checker.check("observations with no run id: refused", refused(mt.evaluate_case(SPEC1, "conversation", results, {"episodes": obs["episodes"]}, refs), "another run"))
renamed = copy.deepcopy(results)
renamed["identities"][0]["thread_id"] = "RSV-01-9999"
checker.check("the thread named in the results differs from the captured one: refused", refused(mt.evaluate_case(SPEC1, "conversation", renamed, obs, refs), "differ"))
moved = copy.deepcopy(results)
moved["identities"][0]["ordinal"] = 3
checker.check("an identity pointing at a position that is not this row: refused", refused(mt.evaluate_case(SPEC1, "conversation", moved, obs, refs), "does not point"))
several = copy.deepcopy(results)
several["identities"][0]["episodes_started"] = 2
checker.check("several episodes opened while the case ran: none can be told to be its own, refused", refused(mt.evaluate_case(SPEC1, "conversation", several, obs, refs), "episodes were opened"))
results_n, _ = package("RSV-01", None, row1)
checker.check("no capture at all (observations None) is not a refusal: the row stays, every rubric not_evaluable by the capture",
              mt.evaluate_case(SPEC1, "conversation", results_n, None, refs)["association"]["status"] == "verified"
              and not any(judged(mt.evaluate_case(SPEC1, "conversation", results_n, None, refs))))
checker.check("capture holds an episode the results do not name: refused", refused(mt.evaluate_case(SPEC1, "conversation", results_n, obs, refs), "name no episode"))
forged = dict(good)
forged.pop("association")
checker.check("a result without a verified association is never judgeable, even if its eligibility says so", not any(judged(forged)))
agg_refused = mt.aggregate([good, mt.evaluate_case(SPEC1, "complete", results, obs, refs)])
checker.check("the aggregation keeps the refused execution as not_evaluable (conservative rate counts it) and shows its category",
              agg_refused["metrics"]["outcome_correct"]["rate_conservative"] == {"num": 1, "den": 2, "value": 0.5}
              and agg_refused["metrics"]["failure_categories"]["category_counts"]["association_refused"] == 1
              and agg_refused["semantic_eligibility"]["J2"]["not_evaluable"] == 1 and agg_refused["semantic_reason_codes"]["J2"]["association_refused"] == 1)
ids = results_file.get("identities", [])
checker.check("real runner artifacts: the identity of every case carries the launch's run id; results and observations name the same run, "
              "position, case, start mode, episode and thread",
              run["run_id"] == results_file["run"]["run_id"] == observations["run_id"] and [i["ordinal"] for i in ids] == [0, 1, 2, 3]
              and all(i["run_id"] == run["run_id"] and i["start"] == "conversation" and i["episodes_started"] == 1 for i in ids)
              and all(any(e["id"] == i["episode_id"] and e["thread_id"] == i["thread_id"]
                          and e["run_identity"] == {k: i[k] for k in ("run_id", "ordinal", "case_id", "start")} for e in observations["episodes"])
                      for i in ids), str(ids))
checker.check("real artifacts: asking for 'complete' (the run was 'conversation') is refused for every case",
              all(refused(mt.evaluate_case(spec, "complete", results_file, observations, refs), "start mode") for spec in specs.values()))
checker.check("real artifacts: the capture of the REJECTED run with the results of the first run is refused for every case",
              all(refused(mt.evaluate_case(spec, "conversation", results_file, rej_obs, refs), "another run") for spec in specs.values()))

checker.check("[B2 residual, Codex 1] the results declare a captured episode but the observations file is ABSENT: refused (no evaluable metric, "
              "not even outcome_correct), no rubric", refused(mt.evaluate_case(SPEC1, "conversation", results, None, refs), "observations are absent"))
tagged_copy = copy.deepcopy(obs["episodes"][0])
untagged_copy = copy.deepcopy(tagged_copy)
del untagged_copy["run_identity"]
for order, episodes in (("tagged copy first", [tagged_copy, untagged_copy]), ("untagged copy first", [untagged_copy, tagged_copy])):
    checker.check(f"[B2 residual, Codex 2] the same episode id and thread twice, the run identity on only one copy ({order}): refused, J1 to J4 blocked",
                  refused(mt.evaluate_case(SPEC1, "conversation", results, {**obs, "episodes": episodes}, refs), "not unique"))
only_thread = copy.deepcopy(untagged_copy)
only_thread["id"] = "E9"
checker.check("... a copy that repeats only the thread: refused too",
              refused(mt.evaluate_case(SPEC1, "conversation", results, {**obs, "episodes": [tagged_copy, only_thread]}, refs), "not unique"))
exc_row = {"case": "RSV-01", "start": "conversation", "error": "RuntimeError"}
exc_results = {"start": "conversation", "rows": [exc_row], "run": {"run_id": RUN, "start": "conversation"},
               "identities": [{"run_id": RUN, "ordinal": 0, "case_id": "RSV-01", "start": "conversation", "episode_id": None, "thread_id": None,
                               "episodes_started": 0}]}
exc = [mt.evaluate_case(SPEC1, "conversation", exc_results, o, refs) for o in ({"run_id": RUN, "episodes": []}, None)]
checker.check("legitimate: an exception BEFORE any episode was opened (no episode declared) is not a lost capture: verified, with or without "
              "observations; nothing evaluable, no rubric",
              all(r["association"]["status"] == "verified" and st(r, "technical_success") == "fail" and not any(judged(r))
                  and st(r, "outcome_correct") == "not_evaluable" for r in exc), str([r["association"] for r in exc]))

print("\n16. Regression tests: B3 of the E1+E2 audit: one fallback is counted once, by who built it")


def fallback_case(kind):
    """kind: none | inside | outside | both (two distinct events: inside in the first invocation, outside after a resume)"""
    episode, row = direct()
    tail = {"none": [episode["executions"][3]],
            "inside": [ex(3, "reporting", 0, output={"kind": "inconclusive", "message": "", "causes": []}, report_produced_by="code", fallback=True,
                          problems=["invalid"], base_context={"text": "DIAGNOSIS ..."})],
            "outside": [ex(3, "reporting", 0, outcome="raised", error={"type": "HTTPError", "message": "401"}),
                        ex(4, "fallback_report", 0, output={"kind": "inconclusive", "message": "", "causes": []})]}
    tail["both"] = tail["inside"]
    episode["executions"] = episode["executions"][:3] + tail[kind]
    if kind == "both":
        episode["invocations"].append({"index": 1, "resumed": True, "outcome": "returned", "interrupted": False, "capture_complete": True})
        episode["executions"] += [ex(4, "reporting", 1, outcome="raised", error={"type": "HTTPError", "message": "401"}),
                                  ex(5, "fallback_report", 1, output={"kind": "inconclusive", "message": "", "causes": []})]
    if kind != "none":  # the runner's flag is report_problems, set in BOTH cases
        row["system"].update(fallback_report=True, errors=["reporting"], outcome="inconclusive", report_kind="inconclusive")
    return episode, row


def fb(kind):
    episode, row = fallback_case(kind)
    return result("RSV-01", episode, row), mt.technical_failures(row, episode), mt.report_producer(row, episode)


def cats(r):
    return [c for c in r["metrics"]["failure_categories"]["value"] if c.startswith("fallback")]


rn, fn, pn = fb("none")
checker.check("no fallback: no fallback category, no fallback failure, the Reporting agent's model report, J4 eligible",
              cats(rn) == [] and not any("fallback" in f for f in fn) and pn[0] == "model" and mt.judgeable(rn, "J4"))
ri, fi, pi = fb("inside")
checker.check("internal fallback (the Reporting agent built it after invalid answers): ONLY fallback_inside_agent; J4 not evaluable",
              cats(ri) == ["fallback_inside_agent"] and fi.count("fallback report inside the Reporting agent") == 1
              and pi == ("fallback", "report built in code by the Reporting agent after invalid answers")
              and sem(ri, "J4")["reason_code"] == "execution_failed" and not mt.judgeable(ri, "J4") and st(ri, "outcome_correct") == "not_evaluable")
ro, fo, po = fb("outside")
checker.check("[B3 counterexample] external fallback (the Reporting node built it after its agent raised; the runner's flag is also set): ONLY "
              "fallback_outside_agent, not also inside; J4 not evaluable",
              cats(ro) == ["fallback_outside_agent"] and not any("inside the Reporting agent" in f for f in fo)
              and sum("fallback report built by the node" in f for f in fo) == 1
              and po == ("fallback", "report built in code by the Reporting node after its agent raised")
              and sem(ro, "J4")["reason_code"] == "execution_failed" and not mt.judgeable(ro, "J4") and st(ro, "outcome_correct") == "not_evaluable")
rb, fbk, pb = fb("both")
checker.check("two really distinct events (internal in one invocation, external in another) are both recorded, each once",
              cats(rb) == ["fallback_inside_agent", "fallback_outside_agent"] and fbk.count("fallback report inside the Reporting agent") == 1
              and pb[0] == "fallback" and "and by the node" in pb[1])
episode, row = fallback_case("none")
row["system"]["fallback_report"] = True
ru = result("RSV-01", episode, row)
checker.check("the runner flags a fallback but the capture shows no author: counted as unattributed, never guessed as internal or external",
              cats(ru) == ["fallback_unattributed"] and any("does not say who built it" in f for f in mt.technical_failures(row, episode))
              and mt.report_producer(row, episode)[0] == "fallback")
rn2 = result("RSV-01", None, fallback_case("outside")[1])
checker.check("no capture: the flag alone is an unattributed fallback (the old reading called it internal)",
              cats(rn2) == ["fallback_unattributed"])
agg_fb = mt.aggregate([ri, ro, rb, rn])["metrics"]["failure_categories"]["category_counts"]
checker.check("aggregated: internal 2 (alone and in the pair), external 2 (alone and in the pair), none from the clean case",
              agg_fb["fallback_inside_agent"] == 2 and agg_fb["fallback_outside_agent"] == 2 and "fallback_unattributed" not in agg_fb, str(agg_fb))
episode, row = fallback_case("none")
row["system"]["fallback_report"] = True
rj = result("RSV-01", episode, row)
checker.check("[B3 residual, Codex] the runner flags a fallback and the capture shows only the model's Reporting report: J4 stays NOT eligible "
              "(execution_failed); the category, the producer and outcome_correct are as before",
              cats(rj) == ["fallback_unattributed"] and sem(rj, "J4")["reason_code"] == "execution_failed" and not mt.judgeable(rj, "J4")
              and st(rj, "outcome_correct") == "not_evaluable" and mt.report_producer(row, episode)[0] == "fallback"
              and [mt.judgeable(rj, j) for j in ("J1", "J2", "J3")] == [True, True, True], str(sem(rj, "J4")))
checker.check("... and an attributed internal or external fallback keeps its own categories and counts (unchanged)",
              cats(ri) == ["fallback_inside_agent"] and cats(ro) == ["fallback_outside_agent"]
              and cats(rb) == ["fallback_inside_agent", "fallback_outside_agent"] and not mt.judgeable(ri, "J4") and not mt.judgeable(ro, "J4"))
checker.finish()
