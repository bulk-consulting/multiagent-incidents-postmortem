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
Output: agents/orchestration/experiments/results/research_scenarios_<date>.json
(per round: the old fields, plus llm_call_details, one item per LLM call, and usage_total; None = not sent by the
provider)
"""
from __future__ import annotations

import argparse
import json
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


def run_one(job, prompt_mode="legacy"):
    start = time.time()
    try:
        state = agent.run_agent(job["text"], job["symptoms"], prompt_mode=prompt_mode)
    except Exception as e:  # record it and go on
        return {**job, "prompt_mode": prompt_mode, "error": f"{type(e).__name__}: {str(e)[:300]}",
                "seconds": round(time.time() - start)}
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
            "llm_call_details": call_details(state), "usage_total": usage_total(state),
            "seconds": round(time.time() - start)}


# The fields of agent._call_llm saved for each call. A field missing from the agent's log is saved as None (unknown).
CALL_FIELDS = ("seconds", "model_seconds", "usage", "finish_reason", "system_prompt_chars", "messages_chars",
               "tool_calls", "invalid", "fields_filled",
               # 2026-12-01 (phase 2): how the system prompt of the call was built
               "prompt_mode", "skills", "system_prompt_sha256")


def call_details(state: dict) -> list[dict]:
    """One item per LLM call of the run, in order (a second try after an empty or malformed answer is a call too)."""
    return [{"call": n, **{field: info.get(field) for field in CALL_FIELDS}}
            for n, info in enumerate(state.get("llm_calls", []), 1)]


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
    ap.add_argument("--prompt-mode", choices=agent.prompts.PROMPT_MODES, default="legacy",
                    help="how the Research agent's system prompt is built (default: legacy, the prompt of the baseline)")
    a = ap.parse_args()
    tools.busca.vetorizar("warm-up")
    agent.llm_with_tools()
    jobs = [j for j in jobs_from_triage() if j["input"] in a.inputs.split(",")]
    suffix = "_hybrid_rewrite"  # "hybrid": the name of the agent's mode in the older result files
    if a.prompt_mode != "legacy":  # the default keeps the old file names
        suffix += f"_{a.prompt_mode}"
    out = HERE / "results" / f"research_scenarios_{datetime.now():%Y-%m-%d_%H%M}{suffix}.json"
    done, lock, start = [], threading.Lock(), time.time()

    def one(job):
        r = run_one(job, a.prompt_mode)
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
    for inp in a.inputs.split(","):
        rs = [r for r in done if r["input"] == inp and "error" not in r]
        print(f"  {inp:9} deepened {sum(r['deepened'] for r in rs)}/{len(rs)} · found {sum(r['found'] for r in rs)}/{len(rs)}"
              f" · errors {sum(1 for r in done if r['input'] == inp and 'error' in r)}")
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
