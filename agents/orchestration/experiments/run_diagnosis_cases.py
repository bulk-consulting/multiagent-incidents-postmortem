"""
Diagnosis agent on the reworded post-mortem cases: Triage output (from the Triage run) → Research agent (hybrid)
→ Diagnosis agent. Saves, for each case, what the Diagnosis agent said next to the real root cause of the
post-mortem ("discovered_later" in DAN-xxx_rewrite.json), to be checked by hand.

Usage (from the repository root, database up):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_cases.py --cases DAN-104 [--round 1]
        [--hide-right]   # the right post-mortem is hidden from every search: a new problem, outside the corpus
        [--loop]         # refinement loop: while the Diagnosis asks for refine_search, run the Research agent again
                         # with its request (up to MAX_RESEARCH_ROUNDS), like the graph will do
        [--prompt-mode legacy|modular_all|conditional]   # the Research agent's system prompt (default legacy)
        [--context-trace off|metadata|text] [--trace-dir DIR]   # experimental context capture (default off); the
                         # records go to a new JSONL ignored by git (DIR is checked before any model call: no
                         # tracked files, never reused, see context_trace.TraceWriter); the results only reference
                         # them, and <run>.summary.json is saved next to the trace
Output: agents/orchestration/experiments/results/diagnosis_cases_<date>.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.diagnosis.schema import parse_diagnosis_answer  # noqa: E402
from agents.orchestration.experiments.run_triage_scenarios import load_case  # noqa: E402
from agents.research import agent as research  # noqa: E402
from agents.research import tools  # noqa: E402
from agents.orchestration.state import MAX_RESEARCH_ROUNDS  # noqa: E402
from agents.orchestration.experiments.run_research_scenarios import (  # noqa: E402
    _list_arg, call_details, reserve, results_file, usage_total)
from agents.shared import context_trace  # noqa: E402

TRIAGE_RUN = HERE / "results" / "triage_scenarios_2026-11-23_2116_ask-trigger_rewrite.json"
CASES = ["DAN-104", "DAN-145", "DAN-211", "DAN-125", "DAN-018", "DAN-017", "DAN-116", "DAN-164",
         "DAN-004", "DAN-121", "DAN-154", "DAN-197"]


def triage_output(case_id, rnd):
    for r in json.loads(TRIAGE_RUN.read_text()):
        if r["case"] == case_id and r["scenario"] == "B" and r["round"] == rnd and r["turns"]:
            last = r["turns"][-1]
            res = last["result"]
            return last["description"], {k: res.get(k) for k in ("affected_service", "trigger", "symptoms", "category")}
    raise LookupError(f"no Triage run for {case_id} round {rnd}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--round", type=int, default=1, help="which Triage round to take the conversation from")
    ap.add_argument("--hide-right", action="store_true",
                    help="hide the right post-mortem from every search (a new problem, outside the corpus)")
    ap.add_argument("--loop", action="store_true", help="refinement loop up to MAX_RESEARCH_ROUNDS")
    ap.add_argument("--prompt-mode", choices=research.prompts.PROMPT_MODES, default="legacy",
                    help="how the Research agent's system prompt is built (default: legacy, the prompt of the baseline)")
    ap.add_argument("--context-trace", choices=context_trace.MODES, default="off",
                    help="experimental capture of the context given to the Research and Diagnosis agents (default off)")
    ap.add_argument("--trace-dir", default="", help="where the capture goes (default: experiments/context_traces/<run>)")
    ap.add_argument("--live-triage", action="store_true",
                    help="run the current Triage agent on the conversation (triggers list) instead of the saved output")
    a = ap.parse_args()
    tag = ("_hidden" if a.hide_right else "") + ("_loop" if a.loop else "") + ("_livetriage" if a.live_triage else "")
    tag += f"_{a.prompt_mode}" if a.prompt_mode != "legacy" else ""  # the default keeps the old file names
    cases = _list_arg(a.cases)
    if not cases or (unknown := [c for c in cases if c not in CASES]):
        sys.exit(f"error: --cases must name some of {CASES}" + (f"; unknown: {unknown}" if cases else ""))
    # results file and trace writer are checked BEFORE any model call (capture off: the historical name)
    writer = None
    try:
        out = results_file("diagnosis_cases", tag, a.context_trace != "off")
        if a.context_trace != "off":
            writer = context_trace.TraceWriter(a.trace_dir or HERE / "context_traces" / out.stem, out.stem)
            reserve(out)
    except context_trace.TraceDirError as error:
        sys.exit(f"error: {error}")
    # the Research agent's per-call telemetry of this runner: the model's arguments as hash and size in EVERY mode;
    # their text (text mode) stays only in the protected JSONL of the TraceWriter
    details_mode = "metadata"
    results = []
    for case_id in cases:
        t0 = time.time()
        description, triage = triage_output(case_id, a.round)
        if a.live_triage:  # the current Triage agent (with the triggers list), on the same conversation
            from agents.triage.agent import run_agent as run_triage
            live = run_triage(description)
            triage = {"affected_service": live.affected_service, "triggers": list(live.triggers),
                      "symptoms": list(live.symptoms), "category": live.category}
        tools.HIDDEN_IDS = {case_id} if a.hide_right else set()
        row = {"case": case_id, "round": a.round, "prompt_mode": a.prompt_mode, "hidden": sorted(tools.HIDDEN_IDS),
               "description": description,
               "triage": triage,
               "real_root_cause": load_case(case_id, rewrite=True)["discovered_later"]["root_cause"]}
        state, request, rounds = None, "", []
        trace_ref = {}
        try:
            max_rounds = MAX_RESEARCH_ROUNDS if a.loop else 1
            for rnd in range(1, max_rounds + 1):
                ids = {"run_id": out.stem, "case": case_id, "variation": f"triage_round_{a.round}",
                       "research_round": rnd, "prompt_mode": a.prompt_mode}
                r_cfg = d_cfg = None
                d_out = {}
                if writer:  # only this runner turns the capture on (text allowed here, explicitly)
                    r_cfg = context_trace.experiment_config(a.context_trace, allow_text=True, agent="research", **ids)
                    d_cfg = context_trace.experiment_config(a.context_trace, allow_text=True, agent="diagnosis", **ids)
                trace_ref = {}
                try:
                    state = research.run_agent(description, triage["symptoms"], request=request, previous=state,
                                               prompt_mode=a.prompt_mode, **({"trace_config": r_cfg} if r_cfg else {}))
                except Exception as error:
                    if writer:
                        trace_ref["research"] = context_trace.persist(writer, {**ids, "agent": "research"}, None, error)
                    raise
                findings = state["findings"]
                if writer:
                    trace_ref["research"] = context_trace.persist(writer, {**ids, "agent": "research"},
                                                                  state.get("context_trace"))
                d_error = None
                try:
                    result, messages = diagnosis.run_agent(description, triage, findings, rnd, MAX_RESEARCH_ROUNDS,
                                                           [request] if request else [],
                                                           **({"trace_config": d_cfg, "trace_out": d_out} if d_cfg else {}))
                except Exception as error:
                    d_error = error
                    raise
                finally:
                    if writer:
                        trace_ref["diagnosis"] = context_trace.persist(writer, {**ids, "agent": "diagnosis"}, d_out, d_error)
                draft = parse_diagnosis_answer(messages[-1]["content"])
                rounds.append({
                    "research_round": rnd, "request": request,
                    "research_warnings": (state.get("plan") or {}).get("warnings", []),
                    "research_llm_calls": len(state.get("llm_calls", [])),
                    "searches": [{"step": e.get("step"), "query": (e.get("query") or "")[:150], "ids": e.get("ids")}
                                 for e in state.get("search_log", [])],
                    "findings": [{"id": r["post_mortem_id"], "deepened": r["deepened"], "title": r.get("title")}
                                 for r in findings],
                    "right_incident_in_findings": any(r["post_mortem_id"] == case_id for r in findings),
                    "right_incident_deepened": any(r["post_mortem_id"] == case_id and r["deepened"] for r in findings),
                    "diagnosis": result.model_dump(),
                    # the model's own confidence, before the limit applied by code (rules.decide)
                    "model_confidence": [h.confidence for h in draft.hypotheses],
                    "diagnosis_turns": sum(m["role"] == "assistant" for m in messages),
                    "prompt_chars": len(messages[1]["content"]),
                    # 2026-12-01: the Research agent's per-call telemetry (tokens, skills, prompt hash), as in
                    # run_research_scenarios.py; the Diagnosis agent's tokens are not returned by its client
                    "research_llm_call_details": call_details(state, details_mode),
                    "research_usage_total": usage_total(state),
                    **({"context_trace": {"mode": a.context_trace, "file": str(writer.path), **trace_ref}} if writer else {}),
                })
                if result.next_step != "refine_search":
                    break
                request = result.search_request
            last = rounds[-1]
            row.update({k: last[k] for k in ("findings", "right_incident_in_findings", "right_incident_deepened",
                                             "diagnosis", "model_confidence", "diagnosis_turns", "prompt_chars")})
            # without --loop the rounds are not saved: the experimental fields of the round go to the row too
            row.update({k: last[k] for k in ("research_llm_call_details", "research_usage_total", "context_trace")
                        if k in last})
            if a.loop:
                row["rounds"] = rounds
        except Exception as e:  # record it and go on
            row["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            row["error_round"] = len(rounds) + 1
            if writer and trace_ref:  # the captures of the failed round (agent_status says which agent failed)
                row["error_context_trace"] = {"mode": a.context_trace, "file": str(writer.path), **trace_ref}
            if a.loop:
                row["rounds"] = rounds
            if getattr(e, "messages", None):  # the Diagnosis agent's answers that were rejected
                row["error_answers"] = [{"role": m["role"], "content": m["content"][:1500]}
                                        for m in e.messages[2:]]
        row["seconds"] = round(time.time() - t0)
        results.append(row)
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        d = row.get("diagnosis") or {}
        print(f"\n{'=' * 100}\n{case_id} ({row['seconds']}s) · right incident deepened: {row.get('right_incident_deepened')}"
              f" · rounds: {len(row.get('rounds', [])) or 1} · {row.get('error', '')}")
        for k in row.get("rounds", [])[:-1]:
            dk = k["diagnosis"]
            print(f"  round {k['research_round']}: {[h['confidence'] for h in dk['hypotheses']]} "
                  f"→ {dk['next_step']} {dk['search_request']!r}")
        print(f"REAL CAUSE: {row['real_root_cause'][:400]}")
        for h in d.get("hypotheses", []):
            print(f"  [{h['confidence']}] trigger={h['same_trigger']} component={h['same_component']} {h['cause']}  (based on {h['based_on']})")
        print(f"  evidence_sufficient={d.get('evidence_sufficient')} next_step={d.get('next_step')} "
              f"search_request={d.get('search_request')!r} questions={d.get('questions_for_analyst')}")
        print(f"  gaps: {d.get('gaps')}")
    if writer:  # also saved next to the trace (<run>.summary.json)
        print(f"context trace: {writer.finish()}")
    print(f"\nsaved to {out}")


if __name__ == "__main__":
    main()
