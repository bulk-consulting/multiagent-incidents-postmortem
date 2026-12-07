"""Minimal evaluation of the Incident Copilot for E7 (deliverables 7.2 and 7.3): the whole system, as the API runs it.

Each case is one investigation through the real graph (agents.orchestration.graph.build_graph), from the analyst's first
message; when the graph pauses with questions, a simulated analyst answers from the case's script (the matching of the
historical run_trigger_policy.py, moved here). Only public entry points are used (build_graph, invoke, Command(resume=...),
get_state): nothing in the agents is replaced or configured, so the run measures the production code of this commit.

Cases and references already in the repository (read only):
    agents/orchestration/experiments/postmortems/DAN-xxx_rewrite.json   12 reworded post-mortems: the conversation script,
        the complete message and what was discovered later (the real root cause); the expected incident is the case itself
    agents/orchestration/experiments/datasets/causal_evidence_reference.json   8 of them, annotated by hand: the exact quotes
        of each causal element (trigger, mechanism...) in the chunks of the corpus

Metrics (per case, from the final state; summarized over the cases):
    7.2 RAG      recall: the expected incident is in the findings (position) and was deepened
                 chunk relevance: share of the expected incident's passages that contain a reference quote
                 evidence recall: reference quotes found in the passages; essential causal elements covered
                 citation consistency: the incidents cited by the hypotheses are in the findings; each report source is an
                     (id, url) pair of the same finding; each link in the report text is the url of a finding. A case with
                     nothing cited is "not evaluated" (None), not a success; the summary gives how many cases were evaluated
    7.3 system   decisions: the top hypothesis is based on the expected incident; questions asked; next step; report kind
                 time: seconds per case and per node (the graph's trace)
                 outcome: exception, diagnosis, inconclusive, paused_for_analyst, related_incident/questions, no_report.
                     An inconclusive report is an outcome, not a technical error: node errors are recorded apart
                 completed and end to end (a diagnosis without node error citing the expected incident): over ALL the
                     cases requested, so a case that raised counts as a failure (1 success + 1 exception = 0.5)
                 failures: node errors, fallback report (Reporting problems), pause left unanswered, exceptions

Limits (what these numbers are not):
    - chunk_relevance is a textual match: the share of the expected incident's passages, in the FINAL findings, that contain
      a reference quote. It is not semantic relevance, and it is not what the Diagnosis actually received: the Diagnosis
      sees the findings after its own context cuts (number of findings and passages, text length).
    - citation consistency checks identifiers and links against the findings. It is not a semantic evaluation and not a
      complete hallucination detector: a hypothesis can cite a real finding and still say something the finding does not
      support. Semantic faithfulness and causal correctness still need a human judgment or the LLM-as-a-Judge of the E7
      branch (the reference root cause is saved next to the top hypothesis for that).
    - the analyst's answers are resumed on the same thread with a checkpointer (Command(resume=...)), so the graph keeps
      its state between questions. The API does not: api/services/incident_service.py rebuilds the graph for each message,
      without checkpointer, from the history (description = all the analyst's messages joined; analyst_answers = the
      messages after the first). The path through the agents is the same, but the state is rebuilt, not resumed.
    - failures the cases do not provoke are covered offline by orchestration/tests/test_graph.py and test_request_snapshots.py.

It calls the real model (NIM, as configured in .env) and needs the database: run it only with authorization.
    multiagent_env/bin/python -I agents/evaluation/run_e7_eval.py [--cases DAN-104,DAN-145] [--start conversation|complete]
Output: agents/evaluation/results/e7_eval_<start>_<date>.json (rows, summary, commit)
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from agents.orchestration.graph import MAX_ANALYST_ROUNDS, build_graph  # noqa: E402
from agents.orchestration.state import make_serializer  # noqa: E402

DATA = ROOT / "agents" / "orchestration" / "experiments"
CASES_DIR = DATA / "postmortems"
REFERENCE = DATA / "datasets" / "causal_evidence_reference.json"
RESULTS = Path(__file__).resolve().parent / "results"
LINK = re.compile(r"https?://[^\s)>\]]+")  # the links of a text (the runner's own: no agent internals)

# The simulated analyst: the script answers conversation[1..4], matched to the questions by keywords (reproducible).
TOPICS = ["service", "trigger", "timing", "symptoms"]
KEYWORDS = {
    "service": ["service", "system", "component", "application", "product", "which", "name", "platform"],
    "trigger": ["change", "deploy", "before", "recent", "trigger", "update", "release", "maintenance",
                "command", "migration", "upgrade", "config"],
    "timing": ["when", "start", "since", "time", "who", "how many", "users", "customers", "scope", "region",
               "impact", "affect"],
    "symptoms": ["error", "symptom", "message", "log", "code", "behavior", "behaviour", "see", "metric",
                 "status", "latency", "fail", "observ"],
}


def case_ids() -> list[str]:
    return sorted(p.name.split("_")[0] for p in CASES_DIR.glob("*_rewrite.json"))


def load_case(case_id: str) -> dict:
    return json.loads((CASES_DIR / f"{case_id}_rewrite.json").read_text(encoding="utf-8"))


def load_reference() -> dict:
    """incident id -> its annotated causal elements (with the evidence quotes)."""
    return {i["incident_id"]: i for i in json.loads(REFERENCE.read_text(encoding="utf-8"))["incidents"]}


def first_message(case: dict, start: str) -> str:
    """conversation: the analyst's vague first message (the Triage agent has to ask); complete: the whole message."""
    return case["complete_message"] if start == "complete" else case["conversation"][0]["analyst"]


def answer_for(questions: list[str], conversation: list[dict]) -> tuple[str, list[str]]:
    script = {topic: conversation[k + 1]["analyst"] for k, topic in enumerate(TOPICS)}
    text = " ".join(questions).lower()
    matched = [t for t in TOPICS if any(w in text for w in KEYWORDS[t])] or ["service"]
    return " ".join(script[t] for t in matched), matched


def _links(text: str | None) -> set[str]:
    return {link.rstrip(".,;:!?") for link in LINK.findall(text or "")}


def _as_dict(value):
    return value.model_dump() if hasattr(value, "model_dump") else value


def case_metrics(case_id: str, state: dict, reference: dict | None) -> dict:
    """The 7.2 and 7.3 metrics of one investigation, from its final state. reference: the case's causal annotation, or None."""
    findings = state.get("findings") or []
    ids = [f["post_mortem_id"] for f in findings]
    url_of = {f["post_mortem_id"]: f.get("url") for f in findings}
    expected = next((f for f in findings if f["post_mortem_id"] == case_id), None)
    diagnosis = _as_dict(state.get("diagnosis")) or {}
    hypotheses = diagnosis.get("hypotheses") or []
    report = _as_dict(state.get("report")) or {}
    sources = [s for c in report.get("causes") or [] for s in c.get("sources") or []]
    cited = [i for h in hypotheses for i in h.get("based_on") or []]
    pairs = [(s.get("post_mortem_id"), s.get("url")) for s in sources]
    links = _links(report.get("message"))
    unknown_incidents = sorted({i for i in cited if i not in url_of} | {i for i, _ in pairs if i not in url_of}, key=str)
    wrong_pairs = sorted({(i, u) for i, u in pairs if i in url_of and u != url_of[i]}, key=str)
    unknown_links = sorted(links - {u for u in url_of.values() if u})
    rag = {
        "expected_in_findings": expected is not None,
        "expected_position": ids.index(case_id) + 1 if expected else None,
        "expected_deepened": bool(expected and expected.get("deepened")),
        "findings": len(findings),
        # None: nothing cited, so nothing to check (not evaluated, not a success)
        "citations_hypotheses_consistent": all(i in url_of for i in cited) if cited else None,
        "citations_report_consistent": (not any(i not in url_of for i, _ in pairs) and not wrong_pairs and not unknown_links
                                        if pairs or links else None),
        "citations_unknown_incidents": unknown_incidents,
        "citations_wrong_id_url_pairs": [list(p) for p in wrong_pairs],
        "citations_unknown_links": unknown_links,
    }
    if reference is not None:  # the quotes are slices of the text the agents receive: a plain substring test
        passages = [p.get("content") or "" for f in findings if f["post_mortem_id"] == case_id for p in f.get("passages") or []]
        quotes = [(e, ev["quote"]) for e in reference["elements"] for ev in e.get("evidence") or []]
        found = [(e, q) for e, q in quotes if any(q in text for text in passages)]
        essential = {e["element_id"] for e in reference["elements"] if e.get("importance") == "essential"}
        rag.update({
            "expected_passages": len(passages),
            "chunk_relevance": (sum(any(q in text for _, q in quotes) for text in passages) / len(passages)) if passages else None,
            "evidence_quotes": len(quotes), "evidence_quotes_found": len(found),
            "essential_elements": len(essential),
            "essential_elements_covered": len(essential & {e["element_id"] for e, _ in found}),
        })
    top = hypotheses[0] if hypotheses else {}
    trace = state.get("trace") or []
    node_seconds: dict[str, float] = {}
    for line in trace:
        node_seconds[line["node"]] = round(node_seconds.get(line["node"], 0) + (line.get("seconds") or 0), 1)
    errors = [e["node"] for e in state.get("errors") or []]
    system = {
        "top_cites_expected": case_id in (top.get("based_on") or []),
        "next_step": diagnosis.get("next_step"), "evidence_sufficient": diagnosis.get("evidence_sufficient"),
        "report_kind": report.get("kind"), "research_rounds": state.get("research_rounds", 0),
        "node_seconds": node_seconds, "errors": errors, "fallback_report": bool(state.get("report_problems")),
        "top_cause": top.get("cause"),
    }
    return {"rag": rag, "system": system}


def run_case(g, case_id: str, start: str, reference: dict | None) -> dict:
    case = load_case(case_id)
    config = {"configurable": {"thread_id": f"{case_id}-{time.time()}"}}
    t0 = time.time()
    out = g.invoke({"incident_id": case_id, "description": first_message(case, start)}, config)
    pauses = []
    while out.get("__interrupt__") and len(pauses) < MAX_ANALYST_ROUNDS:
        questions = out["__interrupt__"][0].value["questions"]
        answer, topics = answer_for(questions, case["conversation"])
        pauses.append({"questions": questions, "answer_topics": topics})
        out = g.invoke(Command(resume=answer), config)
    seconds = round(time.time() - t0, 1)
    state = g.get_state(config).values
    metrics = case_metrics(case_id, state, reference)
    paused = bool(out.get("__interrupt__"))
    completed = state.get("report") is not None and not paused
    metrics["system"].update({
        "seconds": seconds, "questions_answered": len(pauses), "paused_at_end": paused, "completed": completed,
        "outcome": outcome(paused, metrics["system"]["report_kind"] if state.get("report") is not None else None),
        "e2e_success": completed and not metrics["system"]["errors"] and metrics["system"]["report_kind"] == "diagnosis"
                       and metrics["system"]["top_cites_expected"],
    })
    real = case.get("discovered_later") or {}
    return {"case": case_id, "start": start, "pauses": pauses, **metrics,
            "reference_root_cause": real.get("root_cause") if isinstance(real, dict) else None}


def outcome(paused: bool, report_kind: str | None) -> str:
    """How the case ended. The node errors are recorded apart: an inconclusive report is not a technical error by itself."""
    if paused:
        return "paused_for_analyst"
    return report_kind or "no_report"  # diagnosis, inconclusive, related_incident, questions


def _rate(rows, group, key):
    values = [r[group][key] for r in rows if r[group].get(key) is not None]
    return round(sum(map(bool, values)) / len(values), 3) if values else None


def _mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), 3) if values else None


def _over_requested(rows, ok, key):
    """Share of ALL the cases requested: a case that raised an exception counts as a failure."""
    return round(sum(bool(r["system"][key]) for r in ok) / len(rows), 3) if rows else None


def summarize(rows: list[dict]) -> dict:
    """Denominators: completed and e2e_success over cases_requested; citation consistency over its evaluated cases; the
    other rates over cases_run (the cases that did not raise)."""
    ok = [r for r in rows if "error" not in r]
    annotated = [r for r in ok if "evidence_quotes" in r["rag"]]
    outcomes = ["exception" if "error" in r else r["system"]["outcome"] for r in rows]
    return {
        "cases_requested": len(rows), "cases_run": len(ok), "cases_failed_with_exception": len(rows) - len(ok),
        "outcomes": {k: outcomes.count(k) for k in sorted(set(outcomes))},
        "rag": {
            "recall_expected_in_findings": _rate(ok, "rag", "expected_in_findings"),
            "recall_expected_deepened": _rate(ok, "rag", "expected_deepened"),
            "mean_expected_position": _mean(r["rag"]["expected_position"] for r in ok),
            "annotated_cases": len(annotated),
            "mean_chunk_relevance": _mean(r["rag"]["chunk_relevance"] for r in annotated),
            "evidence_quote_recall": (round(sum(r["rag"]["evidence_quotes_found"] for r in annotated)
                                            / sum(r["rag"]["evidence_quotes"] for r in annotated), 3)
                                      if annotated and sum(r["rag"]["evidence_quotes"] for r in annotated) else None),
            "essential_element_coverage": (round(sum(r["rag"]["essential_elements_covered"] for r in annotated)
                                                 / sum(r["rag"]["essential_elements"] for r in annotated), 3)
                                           if annotated and sum(r["rag"]["essential_elements"] for r in annotated) else None),
            "citations_hypotheses_consistent": _rate(ok, "rag", "citations_hypotheses_consistent"),
            "citations_hypotheses_evaluated_cases": sum(r["rag"]["citations_hypotheses_consistent"] is not None for r in ok),
            "citations_report_consistent": _rate(ok, "rag", "citations_report_consistent"),
            "citations_report_evaluated_cases": sum(r["rag"]["citations_report_consistent"] is not None for r in ok),
            "citations_unknown_incidents": sum(len(r["rag"]["citations_unknown_incidents"]) for r in ok),
            "citations_wrong_id_url_pairs": sum(len(r["rag"]["citations_wrong_id_url_pairs"]) for r in ok),
            "citations_unknown_links": sum(len(r["rag"]["citations_unknown_links"]) for r in ok),
        },
        "system": {
            "decision_top_cites_expected": _rate(ok, "system", "top_cites_expected"),
            "report_kinds": {k: sum(r["system"]["report_kind"] == k for r in ok)
                             for k in sorted({str(r["system"]["report_kind"]) for r in ok})},
            "mean_questions_answered": _mean(r["system"]["questions_answered"] for r in ok),
            "mean_seconds": _mean(r["system"]["seconds"] for r in ok),
            "median_seconds": round(statistics.median(r["system"]["seconds"] for r in ok), 1) if ok else None,
            "completed": _over_requested(rows, ok, "completed"),
            "e2e_success": _over_requested(rows, ok, "e2e_success"),
            "cases_with_node_errors": sum(bool(r["system"]["errors"]) for r in ok),
            "fallback_reports": sum(r["system"]["fallback_report"] for r in ok),
            "paused_at_end": sum(r["system"]["paused_at_end"] for r in ok),
        },
    }


def run_all(g, cases: list[str], start: str, out: Path) -> dict:
    reference = load_reference()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    rows = []
    for case_id in cases:
        try:
            row = run_case(g, case_id, start, reference.get(case_id))
        except Exception as error:  # noqa: BLE001 - a case that breaks is a result too: record it and go on
            row = {"case": case_id, "start": start, "error": type(error).__name__}  # the type only: no message in the file
        rows.append(row)
        result = {"commit": commit, "start": start, "cases": cases, "rows": rows, "summary": summarize(rows)}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        system = row.get("system", {})
        print(f"{case_id}: " + (row.get("error") or f"{system['seconds']}s outcome={system['outcome']} "
              f"top_right={system['top_cites_expected']} e2e={system['e2e_success']}"), flush=True)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default=",".join(case_ids()))
    ap.add_argument("--start", choices=["conversation", "complete"], default="conversation")
    a = ap.parse_args()
    out = RESULTS / f"e7_eval_{a.start}_{datetime.now():%Y-%m-%d_%H%M}.json"
    result = run_all(build_graph(InMemorySaver(serde=make_serializer())), a.cases.split(","), a.start, out)
    print(json.dumps(result["summary"], indent=1), f"\nsaved to {out}", sep="\n")


if __name__ == "__main__":
    main()
