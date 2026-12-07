"""The main graph: Triage → Research → Diagnosis → Report, with the refinement loop and the pause for the analyst.

    START → triage ─┬─ information missing ───► ask_analyst (interrupt) ──► triage
                    ├─ already investigated ──► related_incident ──► END
                    ├─ new problem ───────────► research ──► diagnosis ─┬─ evidence enough ─────────► report
                    │                              │ (failed, nothing found ──► report)
                    │                              ▲                    ├─ refine, rounds left ─────► research
                    │                              └────────────────────┤
                    │                                                   ├─ data from the analyst ───► ask_analyst
                    │                                                   └─ otherwise / error ───────► report (inconclusive)
                    └─ error ─────────────────► report (inconclusive)
    report ──► END        (Mari's Reporting agent validates its own report and fixes it, up to 3 attempts)

Node           function (this file)      agent / what it does
triage         agents.triage.node        Triage agent (Mari's node, added as it is)
research       research_node             Research agent: run_research -> agents/research/agent.py (run_agent)
diagnosis      diagnosis_node            Diagnosis agent: run_diagnosis -> agents/diagnosis/agent.py (run_agent)
ask_analyst    ask_analyst_node          no agent: interrupt() with the questions; the answer joins the description
related_incident  related_incident_step  no LLM: agents/reporting/related.py (built in code)
report         report_node               Reporting agent: run_reporting -> agents/reporting/node.py; code_report_node when
                                         there is no diagnosis or no triage_result (and as the fake Reporting agent of
                                         the tests)
validate_report  validate_report_node    optional, off by default: build_graph(validate_report=...)
The routing (route_after_*) is plain code that reads the state.

The contract (state keys, formats, who owns each node) is docs/E5_Orchestrated_Multi_Agent_System/E5_Estado_e_Formatos.md; the state is
agents/orchestration/state.py.

The agents are not rewritten: each node calls an agent and writes its result into the state. The Triage node is
Mari's (agents/triage/node.py), added to the graph as it is. The other agents are reached through the module variables
run_research, run_diagnosis and run_reporting, so the integration tests can replace them with fake ones (no model
call); for the Triage agent the tests replace agents.triage.node.run_agent.

The report is written by Mari's Reporting agent (agents/reporting/node.py), which also validates it (sources and links
in the findings, causes = the diagnosis hypotheses) and fixes it. When there is no diagnosis or no triage_result (an agent
failed before it), the report is the inconclusive one built in code (code_report_node), because the Reporting agent needs
both. A separate validation node (validate_report_node, the first design of the contract) can still be added
with build_graph(validate_report=...). The related-incident answer is Mari's too (agents/reporting/related.py, built in code).

Errors: when an agent fails (after its own retries), the node writes the error in `errors` and the routing goes to
the report, which comes out inconclusive. An investigation always ends with an answer.

After the analyst answers (ask_analyst), the investigation starts again with the richer description: the Triage
agent reads it, and the Research agent searches from scratch (rounds back to 0). The analyst is asked at most
MAX_ANALYST_ROUNDS times per investigation; after that the report comes out inconclusive.
"""
from __future__ import annotations

import time
from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agents.diagnosis import agent as diagnosis_agent
from agents.orchestration.state import MAX_REPORT_FIXES, MAX_RESEARCH_ROUNDS, InvestigationState
from agents.orchestration.trace import trace_error as _error
from agents.orchestration.trace import trace_step as _step
from agents.reporting.node import reporting_node
from agents.reporting.related import related_incident_node as reporting_related_node
from agents.research import agent as research_agent
from agents.shared.redaction import redact
from agents.triage.node import triage_node

MAX_ANALYST_ROUNDS = 3   # answers the analyst can give in one investigation (triage + diagnosis questions)
ANSWER_PREFIX = "\n\nAnalyst answer: "  # how an answer is joined to the description


# ---------------------------------------------------------------- the graph

def build_graph(checkpointer=None, report=None, validate_report=None, related_incident=None):
    """The compiled main graph. checkpointer: InMemorySaver in the tests, PostgresSaver in the demo (needed for the
    pause: interrupt). report: replaces report_node (Reporting agent + code fallback). validate_report: an optional
    validation node after the report (e.g. validate_report_node). related_incident: replaces Mari's node."""
    g = StateGraph(InvestigationState)
    g.add_node("triage", triage_node)
    related = related_incident or reporting_related_node

    def related_incident_step(state):  # Mari's node + one line in the trace
        start = time.time()
        out = related(state)
        rid = ((out.get("report") or {}).get("related_incident") or {}).get("incident_id")
        return {**out, **_step("related_incident", start, f"already under investigation: {rid}")}

    g.add_node("related_incident", related_incident_step)
    g.add_node("research", research_node)
    g.add_node("diagnosis", diagnosis_node)
    g.add_node("ask_analyst", ask_analyst_node)
    g.add_node("report", report or report_node)
    if validate_report:
        g.add_node("validate_report", validate_report)
    g.add_edge(START, "triage")
    g.add_conditional_edges("triage", route_after_triage)
    g.add_edge("related_incident", END)
    g.add_conditional_edges("research", route_after_research)
    g.add_conditional_edges("diagnosis", route_after_diagnosis)
    g.add_edge("ask_analyst", "triage")
    if validate_report:  # optional: Mari's Reporting agent already validates its own report
        g.add_edge("report", "validate_report")
        g.add_conditional_edges("validate_report", route_after_validation)
    else:
        g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)


# ---------------------------------------------------------------- the agents (replaced by fakes in the tests)

def _run_research(description: str, symptoms: list[str], request: str, previous: dict | None) -> dict:
    """The Research agent. Returns its final state."""
    return research_agent.run_agent(description, symptoms, request=request, previous=previous)


def _run_diagnosis(description, triage: dict, findings, research_round: int, max_rounds: int,
                   previous_requests: list[str]):
    result, _messages = diagnosis_agent.run_agent(description, triage, findings, research_round, max_rounds,
                                                  previous_requests)
    return result


run_research = _run_research
run_diagnosis = _run_diagnosis
run_reporting = reporting_node  # Mari's node: report, report_attempts, report_problems, errors


# ---------------------------------------------------------------- nodes

def research_node(state: InvestigationState) -> dict:
    start = time.time()
    rounds = state.get("research_rounds", 0)
    previous = ({"findings": state.get("findings", []), "seen_ids": state.get("seen_ids", [])}
                if rounds > 0 else None)  # a refinement starts from what was already found
    request = state.get("search_request", "") if rounds > 0 else ""
    try:
        out = run_research(state["description"], state.get("symptoms", []), request, previous)
    except Exception as e:
        # the round counts, so that a broken search does not loop forever
        return {"research_rounds": rounds + 1, **_error("research", start, e)}
    findings = out.get("findings", [])
    deepened = [r["post_mortem_id"] for r in findings if r.get("deepened")]
    # the request goes into the trace (and the API log) masked, then cut; the search itself used the original
    return {"findings": findings, "seen_ids": out.get("seen_ids", []), "research_rounds": rounds + 1,
            **_step("research", start, f"round {rounds + 1}: {len(findings)} incidents, deepened {deepened}"
                                       + (f"; request: {redact(request)[0][:80]!r}" if request else ""))}


def _triage_for_diagnosis(triage_result) -> dict:
    if triage_result is None:
        return {}
    triage = {"affected_service": triage_result.affected_service, "symptoms": list(triage_result.symptoms),
              "category": triage_result.category}
    if hasattr(triage_result, "triggers"):  # the changes the analyst mentioned (all of them, not only the latest)
        triage["triggers"] = list(triage_result.triggers)
    return triage


def diagnosis_node(state: InvestigationState) -> dict:
    start = time.time()
    rounds = state.get("research_rounds", 1)
    try:
        # the request that led to this round's search (a new request must not repeat it)
        previous = [state["search_request"]] if rounds > 1 and state.get("search_request") else []
        result = run_diagnosis(state["description"], _triage_for_diagnosis(state.get("triage_result")),
                               state.get("findings", []), rounds, MAX_RESEARCH_ROUNDS, previous)
    except Exception as e:
        return {"diagnosis": None, **_error("diagnosis", start, e)}
    update = {"diagnosis": result, "search_request": result.search_request,
              "pending_questions": list(result.questions_for_analyst)}
    top = result.hypotheses[0] if result.hypotheses else None
    summary = (f"{result.next_step}; sufficient: {result.evidence_sufficient}"
               + (f"; top: [{top.confidence}] {top.based_on}" if top else "; no hypothesis"))
    return {**update, **_step("diagnosis", start, summary)}


def ask_analyst_node(state: InvestigationState) -> dict:
    """Pauses with the questions; the answer is joined to the description and the investigation starts again.
    Nothing expensive before interrupt(): the node runs again from the start when the graph is resumed."""
    answer = interrupt({"incident_id": state.get("incident_id"), "questions": state.get("pending_questions", [])})
    answer = str(answer).strip()
    return {"description": state["description"] + ANSWER_PREFIX + answer, "analyst_answers": [answer],
            "pending_questions": [],
            # start again with the richer description: a fresh search, not a refinement
            "research_rounds": 0, "findings": [], "seen_ids": [], "search_request": "", "diagnosis": None,
            # trace/log only: the answer masked, then cut (the description above keeps the original)
            "trace": [{"node": "ask_analyst", "seconds": 0, "summary": f"answer: {redact(answer)[0][:80]!r}"}]}


def report_node(state: InvestigationState) -> dict:
    """The Reporting agent (Mari's) when there is a diagnosis; the inconclusive report built in code otherwise."""
    if state.get("diagnosis") is None or state.get("triage_result") is None:
        return code_report_node(state)
    start = time.time()
    out = run_reporting(state)
    report = out.get("report")
    report = (report.model_dump() if hasattr(report, "model_dump") else report) or {}
    summary = f"{report.get('kind')}, {len(report.get('causes', []))} causes, attempts: {out.get('report_attempts')}"
    if out.get("report_problems"):
        summary += f"; fallback after problems: {len(out['report_problems'])}"
    return {**out, **_step("report", start, summary)}


def code_report_node(state: InvestigationState) -> dict:
    """The report built in code from the diagnosis and the findings, in the format of the contract (section 6),
    without the LLM. Used when there is no diagnosis (inconclusive), and by the tests as a fake Reporting agent."""
    start = time.time()
    d = state.get("diagnosis")
    by_id = {r["post_mortem_id"]: r for r in state.get("findings", [])}
    errors = state.get("errors", [])
    if d is not None and d.evidence_sufficient:
        causes = [{"root_cause": h.cause, "remediation_steps": [], "changes": None, "prevention_checklist": [],
                   "sources": [{"post_mortem_id": i, "title": by_id[i].get("title", ""), "url": by_id[i].get("url", "")}
                               for i in h.based_on if i in by_id],
                   "confidence": h.confidence} for h in d.hypotheses if h.confidence in ("high", "medium")]
        report = {"incident_id": state.get("incident_id"), "kind": "diagnosis",
                  "summary": f"Most likely cause: {d.hypotheses[0].cause}", "causes": causes, "gaps": list(d.gaps),
                  "suggested_checks": []}
    else:
        gaps = list(d.gaps) if d is not None else []
        if errors:
            gaps.append("The investigation could not finish: " + "; ".join(f"{e['node']} failed" for e in errors))
        if not gaps:
            gaps = ["No past incident gave enough evidence for a diagnosis."]
        report = {"incident_id": state.get("incident_id"), "kind": "inconclusive",
                  "summary": "The evidence found is not enough for a diagnosis.", "causes": [], "gaps": gaps,
                  "suggested_checks": list(d.questions_for_analyst) if d is not None else []}
    report["message"] = _code_report_message(report)
    return {"report": report, "report_problems": [],
            **_step("report", start, f"{report['kind']}, {len(report['causes'])} causes")}


def _code_report_message(report: dict) -> str:
    """The text for the chat (Markdown), so the code report has the same fields as the Reporting agent's Report."""
    lines = [report["summary"]]

    # 1. The causes, with their sources (only in a diagnosis).
    for number, cause in enumerate(report["causes"], start=1):
        lines += ["", f"**Cause {number}** (confidence: {cause['confidence']})", cause["root_cause"]]
        for source in cause["sources"]:
            lines.append(f"- Source: [{source['post_mortem_id']} - {source['title']}]({source['url']})")

    # 2. What is missing.
    if report["gaps"]:
        lines += ["", "**What is missing**"]
        for gap in report["gaps"]:
            lines.append(f"- {gap}")

    # 3. What the analyst can check now.
    if report["suggested_checks"]:
        lines += ["", "**What you can check now**"]
        for check in report["suggested_checks"]:
            lines.append(f"- {check}")

    return "\n".join(lines)


def validate_report_node(state: InvestigationState) -> dict:
    """Provisional (Mari's validation): every source must be in the findings with the same url; a diagnosis needs
    at least 1 cause with a source; an inconclusive report needs at least 1 gap."""
    start = time.time()
    report = state.get("report") or {}
    report = report.model_dump() if hasattr(report, "model_dump") else report
    urls = {r["post_mortem_id"]: r.get("url", "") for r in state.get("findings", [])}
    problems = []
    if report.get("kind") == "diagnosis":
        if not report.get("causes"):
            problems.append("a diagnosis report needs at least 1 cause")
        for c in report.get("causes", []):
            if not c.get("sources"):
                problems.append(f"cause without a source: {c.get('root_cause', '')[:60]}")
            for s in c.get("sources", []):
                if s.get("post_mortem_id") not in urls:
                    problems.append(f"source not in the findings: {s.get('post_mortem_id')}")
                elif s.get("url") != urls[s["post_mortem_id"]]:
                    problems.append(f"url of {s['post_mortem_id']} differs from the findings")
    elif report.get("kind") == "inconclusive" and not report.get("gaps"):
        problems.append("an inconclusive report needs at least 1 gap")
    attempts = state.get("report_attempts", 0) + (1 if problems else 0)
    return {"report_problems": problems, "report_attempts": attempts,
            **_step("validate_report", start, "ok" if not problems else f"{len(problems)} problems")}


# ---------------------------------------------------------------- routing (code)

def route_after_triage(state: InvestigationState) -> Literal["ask_analyst", "related_incident", "research", "report"]:
    """Where the graph goes after the Triage agent. The order of the checks matters."""
    result = state.get("triage_result")

    # 1. The Triage agent failed: the graph ends with an inconclusive report.
    if result is None:
        return "report"

    # 2. Information is missing: ask the analyst (unless the limit of answers was reached).
    if not result.enough_information:
        if len(state.get("analyst_answers", [])) >= MAX_ANALYST_ROUNDS or not state.get("pending_questions"):
            return "report"
        return "ask_analyst"

    # 3. The problem is already being investigated: tell the analyst.
    if result.related_incident is not None:
        return "related_incident"

    # 4. A new problem: search the post-mortems.
    return "research"


def route_after_research(state: InvestigationState) -> Literal["diagnosis", "report"]:
    # the Research agent failed and there is nothing to diagnose (a failed refinement keeps the earlier findings)
    return "diagnosis" if state.get("findings") else "report"


def route_after_diagnosis(state: InvestigationState) -> Literal["report", "research", "ask_analyst"]:
    d = state.get("diagnosis")
    if d is None:  # the Diagnosis agent failed
        return "report"
    if d.evidence_sufficient:
        return "report"
    if d.next_step == "refine_search" and state.get("research_rounds", 0) < MAX_RESEARCH_ROUNDS:
        return "research"
    if (d.next_step == "ask_analyst" and state.get("pending_questions")
            and len(state.get("analyst_answers", [])) < MAX_ANALYST_ROUNDS):
        return "ask_analyst"
    return "report"


def route_after_validation(state: InvestigationState) -> Literal["report", "__end__"]:
    if state.get("report_problems") and state.get("report_attempts", 0) <= MAX_REPORT_FIXES:
        return "report"
    return END
