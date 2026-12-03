"""
Step 3 of the Triage → Research test with the reworded post-mortem cases (DAN-xxx_rewrite.json): the Research
agent receives each text that the Triage stage could hand over, and we check whether it finds and
looks inside (deepens) the right post-mortem.

Inputs per case (texts from the Triage run triage_scenarios_2026-11-23_2116_ask-trigger_rewrite.json):
    concat    conversation glued as in the E5 contract (first message + "Analyst answer: ..."), scenario B
    search    search_text written by the Triage agent at the end of the conversation, scenario B
    complete  the operator's complete message, scenario A
Each input is run once per Triage round (3 rounds), with that round's Triage symptoms as context.

Usage (from the repository root, database up):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_research_scenarios.py [--parallel 3]
        [--prompt-mode legacy|modular_all|conditional]   # default legacy (the skills plan, phase 2)
        [--context-trace off|metadata|text] [--trace-dir DIR]   # experimental context capture (default off)
        [--cases DAN-211,DAN-125] [--rounds 1]   # a subset (default: the 12 cases, the 3 Triage rounds); checked
                                                 # before the models start, like the trace directory
Output: agents/orchestration/experiments/results/research_scenarios_<date>.json
(per round: the old fields, plus llm_call_details, one item per LLM call, and usage_total; None = not sent by the
provider)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.research import agent, tools  # noqa: E402
from agents.shared import context_trace  # noqa: E402

TRIAGE_RUN = HERE / "results" / "triage_scenarios_2026-11-23_2116_ask-trigger_rewrite.json"


def jobs_from_triage():
    jobs = []
    for r in json.loads(TRIAGE_RUN.read_text()):
        if not r["turns"]:
            continue
        last = r["turns"][-1]
        res = last["result"]
        base = {"case": r["case"], "round": r["round"], "symptoms": res["symptoms"], "trigger": res["trigger"]}
        if r["scenario"] == "B":
            jobs.append({**base, "input": "concat", "text": last["description"]})
            jobs.append({**base, "input": "search", "text": last["result"]["search_text"]})
        else:
            jobs.append({**base, "input": "complete", "text": last["description"]})
    return sorted(jobs, key=lambda j: (j["round"], j["case"], j["input"]))


INPUTS = ("concat", "search", "complete")


def _list_arg(value: str) -> list[str]:
    """Comma-separated values, spaces removed, duplicates dropped (first occurrence kept)."""
    items = []
    for item in (value or "").split(","):
        item = item.strip()
        if item and item not in items:
            items.append(item)
    return items


def select_jobs(jobs: list[dict], inputs: str = ",".join(INPUTS), cases: str = "", rounds: str = "") -> list[dict]:
    """The jobs of the run, in their original order. Without --cases/--rounds (and with the default --inputs) it is
    exactly the original set. Unknown inputs, cases or rounds and an empty selection raise ValueError."""
    wanted_inputs, wanted_cases, wanted_rounds = _list_arg(inputs), _list_arg(cases), _list_arg(rounds)
    if not wanted_inputs:
        raise ValueError(f"--inputs is empty; expected some of {', '.join(INPUTS)}")
    errors = []
    if bad := [i for i in wanted_inputs if i not in INPUTS]:
        errors.append(f"unknown --inputs {bad}; expected some of {list(INPUTS)}")
    known_cases = sorted({j["case"] for j in jobs})
    if bad := [c for c in wanted_cases if c not in known_cases]:
        errors.append(f"unknown --cases {bad}; known: {known_cases}")
    known_rounds = sorted({str(j["round"]) for j in jobs})
    if bad := [r for r in wanted_rounds if r not in known_rounds]:
        errors.append(f"unknown --rounds {bad}; known: {known_rounds}")
    if errors:
        raise ValueError("; ".join(errors))
    selected = [j for j in jobs if j["input"] in wanted_inputs
                and (not wanted_cases or j["case"] in wanted_cases)
                and (not wanted_rounds or str(j["round"]) in wanted_rounds)]
    if not selected:
        raise ValueError(f"no job matches --inputs {wanted_inputs} --cases {wanted_cases or 'all'} "
                         f"--rounds {wanted_rounds or 'all'}")
    return selected


def results_file(prefix: str, suffix: str, trace_on: bool, now: datetime | None = None) -> Path:
    """Path of the results JSON. Capture off: the historical name (minute precision), as before. Capture on: the
    name has seconds and must not exist yet (an earlier run, its results or its traces are never reused; the trace
    directory and run_id come from this name). reserve() then creates it exclusively."""
    now = now or datetime.now()
    if not trace_on:
        return HERE / "results" / f"{prefix}_{now:%Y-%m-%d_%H%M}{suffix}.json"
    out = HERE / "results" / f"{prefix}_{now:%Y-%m-%d_%H%M%S}{suffix}.json"
    if out.exists():
        raise context_trace.TraceDirError(f"{out} already exists; a captured run never reuses earlier results")
    return out


def reserve(out: Path) -> None:
    """Creates the results file of a captured run exclusively (after the trace writer was accepted)."""
    try:
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        raise context_trace.TraceDirError(f"{out} already exists; a captured run never reuses earlier results") from None
    with os.fdopen(fd, "w") as f:
        f.write("[]\n")


def run_one(job, prompt_mode="legacy", trace_mode="off", writer=None, run_id=""):
    start = time.time()
    ids = {"run_id": run_id, "case": job["case"], "variation": f"triage_round_{job['round']}|{job['input']}",
           "research_round": 1, "prompt_mode": prompt_mode, "agent": "research"}
    cfg = context_trace.experiment_config(trace_mode, allow_text=True, **ids) if writer else None
    try:
        state = agent.run_agent(job["text"], job["symptoms"], prompt_mode=prompt_mode,
                                **({"trace_config": cfg} if cfg else {}))
    except Exception as e:  # record it and go on
        row = {**job, "prompt_mode": prompt_mode, "error": f"{type(e).__name__}: {str(e)[:300]}",
               "seconds": round(time.time() - start)}
        if writer:  # the agent failed: no record, only the reference saying so
            row["context_trace"] = {"mode": trace_mode, "file": str(writer.path),
                                    **context_trace.persist(writer, ids, None, agent_error=e)}
        return row
    trace_ref = {}
    if writer:
        trace_ref = {"context_trace": {"mode": trace_mode, "file": str(writer.path),
                                       **context_trace.persist(writer, ids, state.get("context_trace"))}}
    case = job["case"]
    findings = [r["post_mortem_id"] for r in state["findings"]]
    deepened = [d["id"] for d in state["plan"]["deepen"]]
    found = [r["post_mortem_id"] for r in state.get("new_post_mortems", [])]
    exp = next((r for r in state["findings"] if r["post_mortem_id"] == case), None)
    return {**job, "prompt_mode": prompt_mode,
            "found": case in found, "found_position": found.index(case) + 1 if case in found else 0,
            "deepened": case in deepened, "findings_position": findings.index(case) + 1 if case in findings else 0,
            "deepened_ids": deepened, "queries": state["plan"]["new_queries"],
            # 2026-11-30: deepened by the code's safety net, not by the model (agent._auto_deepen)
            "auto_deepened_ids": [d["id"] for d in state["plan"]["deepen"] if d.get("auto")],
            # times the code told the model to deepen now (agent.MAX_FIND_SIMILAR, prompts.DEEPEN_NOW)
            "reminders": sum(1 for m in state.get("messages", []) if "Do not search again" in str(getattr(m, "content", ""))),
            "why": exp.get("why") if exp else None, "llm_calls": len(state.get("llm_calls", [])),
            # 2026-12-01 (E5 skills plan, phase 0A): the details of each call; "llm_calls" above stays the count
            "llm_call_details": call_details(state), "usage_total": usage_total(state), **trace_ref,
            "seconds": round(time.time() - start)}


# The fields of agent._call_llm saved for each call. A field missing from the agent's log is saved as None (unknown).
CALL_FIELDS = ("seconds", "model_seconds", "usage", "finish_reason", "system_prompt_chars", "messages_chars",
               "tool_calls", "invalid", "fields_filled",
               # 2026-12-01 (phase 2): how the system prompt of the call was built
               "prompt_mode", "skills", "system_prompt_sha256",
               # 2026-12-02 (DeepInfra integration): the provider's cost and where the call went (None in older logs)
               "estimated_cost", "provider", "model", "endpoint_host")


def call_details(state: dict, capture_mode: str | None = None) -> list[dict]:
    """One item per LLM call of the run, in order (a second try after an empty or malformed answer is a call too).
    capture_mode (run_diagnosis_cases.py, new telemetry): the model's tool arguments follow the capture rules
    ("metadata": hash and size; "text": redacted copy). None keeps this runner's historical format."""
    details = [{"call": n, **{field: info.get(field) for field in CALL_FIELDS}}
               for n, info in enumerate(state.get("llm_calls", []), 1)]
    if capture_mode:
        for item in details:
            for field in ("tool_calls", "invalid"):
                item[field] = [{"name": context_trace.name_field(c.get("name"), capture_mode),
                                "args": context_trace.text_field(c.get("args"), capture_mode)}
                               for c in item.get(field) or []]
    return details


def usage_total(state: dict) -> dict:
    """Tokens of the whole run. A total is None when any call has no count for it (an unknown is not a zero)."""
    calls = state.get("llm_calls", [])
    total = {}
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        values = [(info.get("usage") or {}).get(key) for info in calls]
        total[key] = sum(values) if values and None not in values else None
    total["calls_without_usage"] = sum(1 for info in calls if not info.get("usage"))
    return total


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--inputs", default="concat,search,complete", help="e.g. concat")
    ap.add_argument("--cases", default="", help="only these cases, e.g. DAN-211,DAN-125 (default: all)")
    ap.add_argument("--rounds", default="", help="only these Triage rounds, e.g. 1 or 1,3 (default: all)")
    ap.add_argument("--prompt-mode", choices=agent.prompts.PROMPT_MODES, default="legacy",
                    help="how the Research agent's system prompt is built (default: legacy, the prompt of the baseline)")
    ap.add_argument("--context-trace", choices=context_trace.MODES, default="off",
                    help="experimental capture of the context given to the agent (default off)")
    ap.add_argument("--trace-dir", default="", help="where the capture goes (default: experiments/context_traces/<run>)")
    a = ap.parse_args()
    # arguments, results file and trace writer are checked BEFORE the embedding model and the LLM client start
    try:
        jobs = select_jobs(jobs_from_triage(), a.inputs, a.cases, a.rounds)
    except ValueError as error:
        sys.exit(f"error: {error}")
    inputs = _list_arg(a.inputs)
    suffix = "_hybrid_rewrite"  # "hybrid": the name of the agent's mode in the older result files
    if a.prompt_mode != "legacy":  # the default keeps the old file names
        suffix += f"_{a.prompt_mode}"
    writer = None
    try:
        out = results_file("research_scenarios", suffix, a.context_trace != "off")
        if a.context_trace != "off":
            writer = context_trace.TraceWriter(a.trace_dir or HERE / "context_traces" / out.stem, out.stem)
            reserve(out)
    except context_trace.TraceDirError as error:
        sys.exit(f"error: {error}")
    tools.busca.vetorizar("warm-up")
    agent.llm_with_tools()
    done, lock, start = [], threading.Lock(), time.time()

    def one(job):
        r = run_one(job, a.prompt_mode, a.context_trace, writer, out.stem)
        with lock:
            done.append(r)
            out.write_text(json.dumps(done, ensure_ascii=False, indent=1))
            n, total = len(done), len(jobs)
            elapsed = time.time() - start
            status = r.get("error", "")[:60] or (f"deepened (findings #{r['findings_position']})" if r["deepened"]
                                                 else ("found, NOT deepened" if r["found"] else "NOT found"))
            print(f"progress: {n}/{total} · {elapsed / 60:.1f} min · ~{elapsed / n * (total - n) / 60:.0f} min left · "
                  f"r{r['round']} {r['case']} {r['input']}: {status}", flush=True)
        return r

    with ThreadPoolExecutor(max_workers=max(1, a.parallel)) as pool:
        list(pool.map(one, jobs))
    print("\nexpected post-mortem deepened (of 12 cases x 3 rounds):")
    for inp in inputs:
        rs = [r for r in done if r["input"] == inp and "error" not in r]
        print(f"  {inp:9} deepened {sum(r['deepened'] for r in rs)}/{len(rs)} · found {sum(r['found'] for r in rs)}/{len(rs)}"
              f" · errors {sum(1 for r in done if r['input'] == inp and 'error' in r)}")
    if writer:  # also saved next to the trace (<run>.summary.json)
        print(f"context trace: {writer.finish()}")
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
