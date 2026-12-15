"""Test: the minimal E7 evaluation (agents/evaluation/run_e7_eval.py), offline. The agents are replaced by fakes HERE (the
graph's own injection points, as in orchestration/tests/test_graph.py); the runner itself replaces nothing. The cases and
the causal reference are the real files. No model, no database, no network.

    1. the cases and the reference: 12 reworded cases, 8 annotated incidents, each with its case file and its quotes
    2. the simulated analyst answers from the script, by topic
    3. the metrics of one final state: recall, chunk relevance, evidence recall, citation consistency, decisions; the
       negative cases of the step 2 review: an id with the url of another finding, nothing cited (not evaluated)
    4. one investigation through the graph: a question answered, a diagnosis citing the expected incident, end to end
    5. outcomes and failures: Research fails (node error, inconclusive, not an end-to-end success); an expected inconclusive
       (no node error); the pause for the analyst; a case that breaks (1 success + 1 exception = 50%); the summary
    6. the runner uses only public entry points: no experimental hook, no runner import, nothing of the core replaced

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.evaluation.tests.test_e7_eval
"""
import json
import os
import re
import tempfile
from pathlib import Path

os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

import agents.orchestration.graph as graph  # noqa: E402
import agents.triage.node as triage_node  # noqa: E402
from agents.diagnosis.schema import DiagnosisResult, Hypothesis  # noqa: E402
from agents.evaluation import run_e7_eval as e7  # noqa: E402
from agents.orchestration.state import make_serializer  # noqa: E402
from agents.triage.schema import TriageResult  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402

checker = Checker()
CASE = "DAN-104"

print("1. Cases and reference")
cases, reference = e7.case_ids(), e7.load_reference()
checker.check("12 reworded cases, each with the conversation script, the complete message and the real root cause",
              len(cases) == 12 and all({"conversation", "complete_message", "discovered_later"} <= set(e7.load_case(c))
                                       and len(e7.load_case(c)["conversation"]) == 5 for c in cases))
checker.check("8 annotated incidents, all among the cases, each with essential elements and non-empty quotes",
              len(reference) == 8 and set(reference) <= set(cases)
              and all(any(e.get("importance") == "essential" for e in r["elements"])
                      and all(ev["quote"] for e in r["elements"] for ev in e.get("evidence") or []) for r in reference.values()))

print("\n2. The simulated analyst")
conversation = e7.load_case(CASE)["conversation"]
answer, topics = e7.answer_for(["Which service is affected, and when did it start?"], conversation)
checker.check("questions about the service and the timing: the two script answers, in topic order",
              topics == ["service", "timing"] and answer == f"{conversation[1]['analyst']} {conversation[3]['analyst']}")
checker.check("a question that matches nothing: the service answer", e7.answer_for(["?"], conversation)[1] == ["service"])
checker.check("conversation start: the vague first message; complete start: the whole message",
              e7.first_message(e7.load_case(CASE), "conversation") == conversation[0]["analyst"]
              and e7.first_message(e7.load_case(CASE), "complete") == e7.load_case(CASE)["complete_message"])

print("\n3. Metrics of one final state")
quotes = [ev["quote"] for e in reference[CASE]["elements"] for ev in e.get("evidence") or []]
essential = [e for e in reference[CASE]["elements"] if e.get("importance") == "essential"]
quote = essential[0]["evidence"][0]["quote"]


def finding(i, passages, deepened=True):
    return {"post_mortem_id": i, "company": "Acme", "title": f"title {i}", "url": f"https://example.com/{i}", "summary": "s",
            "deepened": deepened, "passages": [{"section": "Root cause", "content": c, "query_source": "cause"} for c in passages]}


def hypothesis(*based_on):
    return Hypothesis(cause="the cause", based_on=list(based_on), matches="m", differs="d", same_trigger="yes",
                      same_component="yes", same_mechanism="yes", confidence="high")


findings = [finding("DAN-200", ["other text"], deepened=False), finding(CASE, [f"before {quote} after", "unrelated passage"])]
state = {"findings": findings, "research_rounds": 1,
         "diagnosis": DiagnosisResult(hypotheses=[hypothesis(CASE, "DAN-999")], evidence_sufficient=True, next_step="report"),
         "report": {"kind": "diagnosis", "message": "See https://example.com/DAN-104 and https://invented.example/x",
                    "causes": [{"sources": [{"post_mortem_id": CASE, "url": f"https://example.com/{CASE}"},
                                            {"post_mortem_id": "DAN-555", "url": "https://example.com/DAN-555"}]}]},
         "trace": [{"node": "triage", "seconds": 1.0}, {"node": "research", "seconds": 2.5}, {"node": "research", "seconds": 1.5}],
         "errors": [], "report_problems": []}
m = e7.case_metrics(CASE, state, reference[CASE])
rag, system = m["rag"], m["system"]
checker.check("recall: the expected incident is in the findings, 2nd, deepened",
              rag["expected_in_findings"] and rag["expected_position"] == 2 and rag["expected_deepened"])
checker.check("chunk relevance: 1 of the 2 passages of the expected incident has a reference quote",
              rag["expected_passages"] == 2 and rag["chunk_relevance"] == 0.5)
checker.check("evidence recall: the quote found, out of all the case's quotes; one essential element covered",
              rag["evidence_quotes"] == len(quotes) and rag["evidence_quotes_found"] == sum(q in f"before {quote} after" for q in quotes)
              and rag["essential_elements"] == len(essential) and rag["essential_elements_covered"] >= 1)
checker.check("citations: an incident outside the findings in the hypothesis and in the report sources, a link outside them in the text",
              rag["citations_hypotheses_consistent"] is False and rag["citations_report_consistent"] is False
              and rag["citations_unknown_incidents"] == ["DAN-555", "DAN-999"] and rag["citations_wrong_id_url_pairs"] == []
              and rag["citations_unknown_links"] == ["https://invented.example/x"])


def citations(report, based_on=()):
    """The citation metrics of the same findings with another report (and hypotheses citing based_on)."""
    hypotheses = [hypothesis(*based_on)] if based_on else []
    return e7.case_metrics(CASE, {**state, "report": report, "diagnosis": DiagnosisResult(
        hypotheses=hypotheses, evidence_sufficient=bool(hypotheses), next_step="report")}, None)["rag"]


swapped = citations({"kind": "diagnosis", "message": "",
                     "causes": [{"sources": [{"post_mortem_id": CASE, "url": "https://example.com/DAN-200"}]}]}, [CASE])
checker.check("review negative case: the id of one finding with the url of another (both known on their own) is inconsistent",
              swapped["citations_report_consistent"] is False and swapped["citations_unknown_incidents"] == []
              and swapped["citations_wrong_id_url_pairs"] == [[CASE, "https://example.com/DAN-200"]]
              and swapped["citations_unknown_links"] == [] and swapped["citations_hypotheses_consistent"] is True)
right = citations({"kind": "diagnosis", "message": f"See https://example.com/{CASE}.",
                   "causes": [{"sources": [{"post_mortem_id": CASE, "url": f"https://example.com/{CASE}"}]}]}, [CASE])
text_only = citations({"kind": "inconclusive", "message": "Compare with https://invented.example/y", "causes": []})
checker.check("the right pairs and a finding's link in the text (final period dropped) are consistent; a link in the text alone is checked too",
              right["citations_report_consistent"] is True and right["citations_hypotheses_consistent"] is True
              and text_only["citations_report_consistent"] is False and text_only["citations_unknown_links"] == ["https://invented.example/y"])
silent = citations({"kind": "inconclusive", "message": "No cause found.", "causes": []})
checker.check("review negative case: nothing cited (no hypothesis, no source, no link) is not evaluated (None), not a success",
              silent["citations_hypotheses_consistent"] is None and silent["citations_report_consistent"] is None)
checker.check("decisions and time: the top hypothesis cites the expected incident; seconds summed per node",
              system["top_cites_expected"] and system["report_kind"] == "diagnosis"
              and system["node_seconds"] == {"triage": 1.0, "research": 4.0})
checker.check("a case without annotation: no reference metrics, the others still there",
              "evidence_quotes" not in e7.case_metrics(CASE, state, None)["rag"] and e7.case_metrics(CASE, state, None)["rag"]["expected_in_findings"])

print("\n4. One investigation through the graph (fake agents)")
GOOD = TriageResult(enough_information=True, symptoms=["reads fail"], affected_service="object store")
VAGUE = TriageResult(enough_information=False, missing_information=["Which service is it?"])
calls = {"triage": []}


def install(triage, research, diagnosis):
    triage, research, diagnosis = iter(triage), iter(research), iter(diagnosis)

    def next_or_raise(items):
        item = next(items)
        if isinstance(item, Exception):
            raise item
        return item

    def fake_triage(description, incidents=None):
        calls["triage"].append(description)
        return next_or_raise(triage)

    triage_node.run_agent = fake_triage
    graph.run_research = lambda *_args: next_or_raise(research)
    graph.run_diagnosis = lambda *_args: next_or_raise(diagnosis)
    graph.run_reporting = graph.code_report_node  # the report built in code, instead of the LLM


saved = (triage_node.run_agent, graph.run_research, graph.run_diagnosis, graph.run_reporting)
try:
    install([VAGUE, GOOD], [{"findings": findings, "seen_ids": ["DAN-200", CASE]}],
            [DiagnosisResult(hypotheses=[hypothesis(CASE)], evidence_sufficient=True, next_step="report")])
    g = graph.build_graph(InMemorySaver(serde=make_serializer()))
    row = e7.run_case(g, CASE, "conversation", reference[CASE])
    checker.check("the Triage question was answered from the script, and the answer reached the Triage agent",
                  row["system"]["questions_answered"] == 1 and row["pauses"][0]["answer_topics"] == ["service"]
                  and conversation[1]["analyst"] in calls["triage"][1])
    checker.check("end to end: a diagnosis report citing the expected incident, no error, no pause",
                  row["system"]["e2e_success"] and row["system"]["completed"] and row["system"]["outcome"] == "diagnosis"
                  and row["rag"]["citations_hypotheses_consistent"] and row["rag"]["citations_report_consistent"]
                  and not row["system"]["paused_at_end"])
    checker.check("the real root cause is saved next to the top hypothesis, for the human check",
                  row["reference_root_cause"] == e7.load_case(CASE)["discovered_later"]["root_cause"]
                  and row["system"]["top_cause"] == "the cause")

    print("\n5. Outcomes, failures and the summary")
    install([GOOD], [RuntimeError("search down")], [])
    failed = e7.run_case(graph.build_graph(InMemorySaver(serde=make_serializer())), CASE, "complete", reference[CASE])
    checker.check("Research fails: the node error is recorded, the flow still ends with a report, not an end-to-end success",
                  failed["system"]["errors"] == ["research"] and failed["system"]["completed"]
                  and failed["system"]["outcome"] == "inconclusive" and not failed["system"]["e2e_success"]
                  and not failed["rag"]["expected_in_findings"])
    install([GOOD], [{"findings": findings, "seen_ids": [CASE]}],
            [DiagnosisResult(hypotheses=[], evidence_sufficient=False, next_step="report", gaps=["nothing fits"])])
    weak = e7.run_case(graph.build_graph(InMemorySaver(serde=make_serializer())), CASE, "complete", reference[CASE])
    checker.check("an expected inconclusive (weak evidence): outcome inconclusive, completed, no node error; nothing cited, not evaluated",
                  weak["system"]["outcome"] == "inconclusive" and weak["system"]["completed"] and weak["system"]["errors"] == []
                  and not weak["system"]["e2e_success"] and weak["rag"]["citations_hypotheses_consistent"] is None
                  and weak["rag"]["citations_report_consistent"] is None)
    checker.check("the outcome of a pause left unanswered, and of a state without report",
                  e7.outcome(True, None) == "paused_for_analyst" and e7.outcome(True, "diagnosis") == "paused_for_analyst"
                  and e7.outcome(False, None) == "no_report" and e7.outcome(False, "related_incident") == "related_incident")
    mixed = e7.summarize([row, failed, weak, {**weak, "system": {**weak["system"], "outcome": "paused_for_analyst",
                                                                  "paused_at_end": True, "completed": False}}])
    checker.check("four outcomes kept apart: diagnosis, inconclusive with and without node error, pause; rates over the 4 cases",
                  mixed["outcomes"] == {"diagnosis": 1, "inconclusive": 2, "paused_for_analyst": 1}
                  and mixed["system"]["cases_with_node_errors"] == 1 and mixed["system"]["paused_at_end"] == 1
                  and mixed["system"]["completed"] == 0.75 and mixed["system"]["e2e_success"] == 0.25)
    checker.check("citation consistency only over the evaluated cases, and how many they were",
                  mixed["rag"]["citations_hypotheses_evaluated_cases"] == 1 and mixed["rag"]["citations_hypotheses_consistent"] == 1.0
                  and mixed["rag"]["citations_report_evaluated_cases"] == 1 and mixed["rag"]["citations_report_consistent"] == 1.0)
    with tempfile.TemporaryDirectory() as tmp:
        install([GOOD], [{"findings": findings, "seen_ids": [CASE]}],
                [DiagnosisResult(hypotheses=[hypothesis(CASE)], evidence_sufficient=True, next_step="report")])
        out = Path(tmp) / "e7.json"
        result = e7.run_all(graph.build_graph(InMemorySaver(serde=make_serializer())), [CASE, "DAN-000"], "complete", out)
        saved_file = json.loads(out.read_text())
    summary = result["summary"]
    checker.check("a case that breaks is a row with the error type only, and the run goes on",
                  result["rows"][1] == {"case": "DAN-000", "start": "complete", "error": "FileNotFoundError"}
                  and summary["cases_requested"] == 2 and summary["cases_run"] == 1 and summary["cases_failed_with_exception"] == 1
                  and summary["outcomes"] == {"diagnosis": 1, "exception": 1})
    checker.check("review negative case: 1 success + 1 exception in 2 cases requested is 50% completed and 50% end to end",
                  summary["system"]["completed"] == 0.5 and summary["system"]["e2e_success"] == 0.5)
    checker.check("the summary: recall, chunk relevance, evidence recall, citations, decisions, time (over the cases run)",
                  summary["rag"]["recall_expected_in_findings"] == 1.0 and summary["rag"]["mean_chunk_relevance"] == 0.5
                  and summary["rag"]["annotated_cases"] == 1 and summary["rag"]["evidence_quote_recall"] is not None
                  and summary["rag"]["citations_hypotheses_consistent"] == 1.0
                  and summary["rag"]["citations_hypotheses_evaluated_cases"] == 1
                  and summary["system"]["decision_top_cites_expected"] == 1.0 and summary["system"]["mean_seconds"] is not None)
    checker.check("the file has the commit, the rows and the summary", saved_file["summary"] == summary
                  and len(saved_file["commit"]) == 40 and len(saved_file["rows"]) == 2)
finally:
    triage_node.run_agent, graph.run_research, graph.run_diagnosis, graph.run_reporting = saved

print("\n6. Public entry points only")
source = Path(e7.__file__).read_text(encoding="utf-8")
code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
checker.check("no experimental hook of the core (trace_config, prompt_mode, HIDDEN_IDS, EXTRA_FROM_LLM, FINDINGS_BUDGET, telemetry)",
              not re.search(r"trace_config|prompt_mode|HIDDEN_IDS|EXTRA_FROM_LLM|FINDINGS_BUDGET|telemetry_out|context_trace", code))
checker.check("no import of a historical runner, and nothing of the core is replaced (no assignment to a module attribute)",
              "orchestration.experiments" not in code
              and not re.search(r"^\s*(graph|triage_node|research|diagnosis|reporting|tools|agent)\.\w+\s*=", code, re.M))
imports = re.findall(r"^\s*from\s+(agents\.[\w.]+)\s+import\s+(.+)$", code, re.M)
checker.check("from the agents, only the graph's public entry points and the state serializer (no private name, no Reporting internals)",
              {m for m, _ in imports} == {"agents.orchestration.graph", "agents.orchestration.state"}
              and not any(n.strip().startswith("_") for _, names in imports for n in names.split("#")[0].split(",")))
checker.finish()
