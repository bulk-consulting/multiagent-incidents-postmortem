"""
Benchmark level 5: the Research agent's deepening decision, replayed on frozen candidates and histories.

Six contexts (the call that actually asked for search_inside_incidents in a captured text trace):
    hard     DAN-197, Triage round 2, concat input: the three targeted captures 2026-12-02 08:38:17, 08:38:49
             (two searches + the system reminder before the selection) and 08:39:27
    control  DAN-197, DAN-018 (round 1 of diagnosis_cases_2026-12-01_233257_loop) and DAN-211 (225008)
Variants:
    A  the captured history as is (legacy system prompt)
    B  the same history; the system message of the evaluated call gets COMPARISON_INSTRUCTION appended (fixed below,
       generic: no case, provider or expected ID)
    deterministic control (offline, no model): the first three distinct IDs in the order they were presented
6 contexts x 2 variants x 3 repetitions = 36 evaluations, one at a time, A/B interleaved in a fixed order.

The model is called through the agent's own path (agent._call_with_retry: client, tools, settings, the retry on an
empty or malformed answer), then agent.fill_missing_arguments, as in the agent node. Nothing requested is executed:
no search, no search_inside_incidents, no build_findings. A new find_similar_incidents request is recorded as such,
not as a selection. The IDs are validated offline as search_inside_incidents does (normalize_id, only incidents already
presented in the history, at most MAX_POST_MORTEMS_PER_CALL).

ID validation reproduces production exactly (validate_selection): each search_inside_incidents call is checked
against the tool's own argument schema (as LangGraph's ToolNode does; an invalid call is rejected as a whole, nothing
runs); then, per call, searches[:MAX_POST_MORTEMS_PER_CALL] is taken FIRST and each request is normalized and checked
against the incidents already presented; unknown and repeated IDs use up places in that limit, later requests are
never promoted. Accepted IDs are de-duplicated only for the per-incident metrics.

Outputs: results/<run id>.manifest.json and results/<run id>.jsonl (no text: IDs, flags, counts, hashes, tokens,
times; used to resume); context_traces/<run id>/ (protected: the why and query texts of the answers).

Usage (repository root):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_selection_replay_5.py --dry-run [--manifest-out PATH]
    multiagent_env/bin/python -I agents/orchestration/experiments/run_selection_replay_5.py --run [--run-id ID]   # resumes ID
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
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage  # noqa: E402

from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.research import agent, prompts, tools  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402

TRACES = HERE / "context_traces"
RESULTS = HERE / "results"
REPETITIONS = 3
VARIANTS = ("A", "B")
# Fixed before any run (2026-12-02). Generic: no case, provider, product or expected ID.
COMPARISON_INSTRUCTION = (
    "BEFORE CHOOSING WHAT TO DEEPEN: compare each candidate with the current incident on the operation that failed "
    "and on the nature of the failure (what was rejected, slow, lost or unavailable, and how). Keep apart what the "
    "analyst reported from causes you infer. The same region, provider or isolated words are not enough evidence of "
    "similarity. Weigh relevant differences in the failure mechanism. Then choose up to 3 incidents whose passages "
    "would give useful evidence to the diagnosis agent.")
CONTEXTS = [
    {"context": "DAN-197_t2_083817", "group": "hard", "trace": "research_scenarios_2026-12-02_083817_hybrid_rewrite", "case": "DAN-197", "round": 1},
    {"context": "DAN-197_t2_083849", "group": "hard", "trace": "research_scenarios_2026-12-02_083849_hybrid_rewrite", "case": "DAN-197", "round": 1},
    {"context": "DAN-197_t2_083927", "group": "hard", "trace": "research_scenarios_2026-12-02_083927_hybrid_rewrite", "case": "DAN-197", "round": 1},
    {"context": "DAN-197_t1_233257", "group": "control", "trace": "diagnosis_cases_2026-12-01_233257_loop", "case": "DAN-197", "round": 1},
    {"context": "DAN-018_t1_233257", "group": "control", "trace": "diagnosis_cases_2026-12-01_233257_loop", "case": "DAN-018", "round": 1},
    {"context": "DAN-211_t1_225008", "group": "control", "trace": "diagnosis_cases_2026-12-01_225008_loop", "case": "DAN-211", "round": 1},
]
DONE = ("completed", "no_tool_call")


def sha(text: str) -> str:
    return ct.sha256(text)


# ---------------------------------------------------------------- frozen decision histories

def _message(record: dict):
    """A LangChain message rebuilt from its context-trace record (text mode)."""
    role, content = record["role"], record["content"].get("text")
    if content is None:
        raise ValueError("the trace has no text for a message (text mode needed)")
    if role == "system":
        return SystemMessage(content)
    if role == "human":
        return HumanMessage(content)
    if role == "ai":
        calls = [{"name": c["name"], "args": json.loads(c["args"]["text"]), "id": c["id"], "type": "tool_call"} for c in record.get("tool_calls", [])]
        return AIMessage(content, tool_calls=calls)
    if role == "tool":
        return ToolMessage(content, tool_call_id=record["tool_call_id"], name=record.get("name"))
    raise ValueError(f"unknown role {role}")


def load_context(spec: dict, traces_dir: Path = TRACES) -> dict:
    """The history of the call that asked for search_inside_incidents, rebuilt and checked against the captured hashes
    of every message and tool-call argument; the presented candidates in order; the IDs known at that point."""
    path = next((traces_dir / spec["trace"]).glob("*.jsonl"))
    records, summary, problems = cc.load_trace(path)
    if problems or summary is None:
        raise ValueError(f"{spec['trace']}: trace integrity {problems or 'no summary'}")
    env = next(r for r in records if r.get("agent") == "research" and r["case"] == spec["case"] and r.get("research_round", 1) == spec["round"])
    rec = env["record"]
    if rec.get("mode") != "text" or rec.get("status") != "complete":
        raise ValueError(f"{spec['context']}: record not complete or not text mode")
    call = next(c for c in rec["llm_calls"] if any(t["name"] == "search_inside_incidents" for t in c["response"].get("tool_calls", [])))
    history = [_message(m) for m in call["messages"]]
    for rebuilt, captured in zip(history, call["messages"]):
        again = ct.message_record(rebuilt, "text")
        if again["content"]["sha256"] != captured["content"]["sha256"] or again.get("tool_call_id") != captured.get("tool_call_id") \
                or [(c["name"], c["id"], c["args"]["sha256"]) for c in again.get("tool_calls", [])] != \
                   [(c["name"], c["id"], c["args"]["sha256"]) for c in captured.get("tool_calls", [])]:
            raise ValueError(f"{spec['context']}: rebuilt message differs from the capture ({captured['role']})")
    if call.get("prompt_mode") != "legacy" or history[0].content != prompts.SYSTEM_PROMPT:
        raise ValueError(f"{spec['context']}: the evaluated call is not the legacy system prompt")
    consumed = {m.tool_call_id for m in history if isinstance(m, ToolMessage)}
    presented = []
    for e in rec["tool_results"]:
        if e["tool"] == "find_similar_incidents" and e.get("tool_call_id") in consumed:
            presented += [p["post_mortem_id"] for p in e["presented"]]
    order = list(dict.fromkeys(presented))
    captured_choice = [tools.normalize_id(s["post_mortem_id"]) for t in call["response"]["tool_calls"] if t["name"] == "search_inside_incidents"
                       for s in json.loads(t["args"]["text"]).get("searches", [])]
    return {**spec, "llm_call": call["llm_call"], "history": history, "messages_sha256": [sha(m.content) for m in history],
            "system_sha256": sha(history[0].content), "presented_order": order, "known_ids": sorted(set(order)),
            "deterministic_control": order[:tools.MAX_POST_MORTEMS_PER_CALL], "captured_choice": captured_choice,
            "reminder_in_history": any(isinstance(m, HumanMessage) and m.content.startswith("You have already searched") for m in history[1:])}


def variant_history(ctx: dict, variant: str) -> list:
    """A: the captured history. B: the same messages; only the system message gets the instruction appended."""
    history = list(ctx["history"])
    if variant == "B":
        history[0] = SystemMessage(history[0].content + "\n\n" + COMPARISON_INSTRUCTION)
    return history


def plan_jobs(contexts: list[dict], repetitions: int = REPETITIONS) -> list[dict]:
    jobs = []
    for rep in range(1, repetitions + 1):
        for index, ctx in enumerate(contexts):
            for variant in (VARIANTS if (index + rep) % 2 else VARIANTS[::-1]):
                jobs.append({"job_id": f"{ctx['context']}|{variant}|rep{rep}", "order": len(jobs) + 1, "context": ctx["context"],
                             "group": ctx["group"], "case": ctx["case"], "variant": variant, "repetition": rep,
                             "history_messages": len(ctx["history"]), "system_sha256": sha(variant_history(ctx, variant)[0].content),
                             "history_sha256": sha(json.dumps([sha(m.content) for m in variant_history(ctx, variant)]))})
    return jobs


def validate_selection(calls: list[dict], known: list[str] | set[str]) -> dict:
    """The production semantics of search_inside_incidents, without running it: per tool call, schema check (the
    tool's tool_call_schema, as ToolNode validates; invalid -> the whole call is rejected), then the first
    MAX_POST_MORTEMS_PER_CALL requests as sent, each normalized and accepted only if already presented. Requests after
    the limit are excess, whatever happened to the ones before. Duplicates inside the limit are accepted again (the
    tool searches the same incident again and de-duplicates the passages)."""
    from pydantic import ValidationError
    schema = tools.search_inside_incidents.tool_call_schema
    known = set(known)
    per_call, accepted, rejected, excess = [], [], [], []
    for call in calls:
        if call.get("name") != "search_inside_incidents":
            continue
        args = call.get("args") or {}
        try:
            schema.model_validate(args)
        except ValidationError as error:
            per_call.append({"tool_call_id": call.get("id"), "schema_valid": False, "schema_errors": len(error.errors()),
                             "accepted": [], "rejected": [], "excess": []})
            continue
        searches = list(args.get("searches") or [])
        acc, rej = [], []
        for item in searches[:tools.MAX_POST_MORTEMS_PER_CALL]:
            pm = tools.normalize_id(item["post_mortem_id"])
            (acc if pm in known else rej).append(pm)
        exc = [tools.normalize_id(item.get("post_mortem_id", "")) for item in searches[tools.MAX_POST_MORTEMS_PER_CALL:]]
        per_call.append({"tool_call_id": call.get("id"), "schema_valid": True, "schema_errors": 0, "accepted": acc,
                         "rejected": rej, "excess": exc})
        accepted += acc
        rejected += rej
        excess += exc
    return {"per_call": per_call, "accepted": accepted, "accepted_unique": list(dict.fromkeys(accepted)),
            "rejected": rejected, "excess": excess, "invalid_calls": sum(1 for c in per_call if not c["schema_valid"])}


def settings() -> dict:
    from dotenv import dotenv_values

    from agents.shared import llm_config
    body = {"model": llm_config.safe_label("model", dotenv_values(ROOT / ".env").get("LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")),
            "temperature": agent.TEMPERATURE, "max_completion_tokens": agent.MAX_TOKENS, "timeout": agent.TIMEOUT,
            "tool_choice": "auto", "tools": {t.name: t.tool_call_schema.model_json_schema() for t in tools.TOOLS},
            "client": "agent.llm_with_tools (production)", "retry": "agent._call_with_retry (production)",
            "max_ids_per_call": tools.MAX_POST_MORTEMS_PER_CALL}
    body.update(llm_config.manifest_fields())  # empty for NIM: the historical settings (and their hash) do not change
    return body


def frozen_digest(contexts) -> str:
    """Everything a resume must find unchanged besides the jobs: settings, instruction and, per context, every
    message (role, content hash, tool calls with name, id and argument hash, tool_call_id)."""
    frozen = [{"context": c["context"], "messages": [{k: v for k, v in ct.message_record(m, "metadata").items()} for m in c["history"]],
               "known_ids": c["known_ids"], "presented_order": c["presented_order"]} for c in contexts]
    return sha(json.dumps({"settings": settings(), "instruction": COMPARISON_INSTRUCTION, "contexts": frozen}, sort_keys=True, default=str))


def manifest(contexts, jobs) -> dict:
    body = {"benchmark": "5 deepening decision replay (A x B)", "instruction_sha256": sha(COMPARISON_INSTRUCTION),
            "instruction_chars": len(COMPARISON_INSTRUCTION), "repetitions": REPETITIONS,
            "settings": settings(),
            "contexts": [{k: c[k] for k in ("context", "group", "trace", "case", "round", "llm_call", "messages_sha256", "system_sha256",
                                            "presented_order", "deterministic_control", "captured_choice", "reminder_in_history")}
                         for c in contexts],
            "jobs": jobs}
    body["jobs_sha256"] = sha(json.dumps(jobs, sort_keys=True))
    body["frozen_sha256"] = frozen_digest(contexts)
    return body


# ---------------------------------------------------------------- one evaluation (no tool executed)

def run_job(ctx: dict, job: dict) -> tuple[dict, dict]:
    history = variant_history(ctx, job["variant"])
    start = time.time()
    status, error_type, error_text, msg, infos = None, None, None, None, []
    try:
        msg, infos, notices = agent._call_with_retry(history)
        agent.fill_missing_arguments(msg)
        status = "completed" if msg.tool_calls else "no_tool_call"
    except Exception as error:  # noqa: BLE001 - recorded, retried on resume, never scored
        status, error_type, error_text = "execution_error", type(error).__name__, str(error)
    seconds = round(time.time() - start, 1)
    calls = list(msg.tool_calls) if msg is not None else []
    requests = [s for c in calls if c["name"] == "search_inside_incidents" for s in (c["args"].get("searches") or [])
                if isinstance(s, dict)]
    requested = [tools.normalize_id(s.get("post_mortem_id", "")) for s in requests]
    check = validate_selection(calls, ctx["known_ids"])
    valid = check["accepted_unique"]
    usage = [i.get("usage") for i in infos]
    structured = {"job_id": job["job_id"], "order": job["order"], "context": ctx["context"], "group": ctx["group"], "case": ctx["case"],
                  "variant": job["variant"], "repetition": job["repetition"], "status": status, "error_type": error_type, "seconds": seconds,
                  "attempts": len(infos), "tools_requested": [c["name"] for c in calls],
                  "new_search_requested": any(c["name"] == "find_similar_incidents" for c in calls),
                  "search_inside_calls": len(check["per_call"]), "invalid_argument_calls": check["invalid_calls"],
                  "ids_requested": requested, "ids_accepted": check["accepted"], "ids_valid": valid,
                  "ids_rejected": check["rejected"], "ids_excess": check["excess"], "validation_per_call": check["per_call"],
                  "expected_selected": ctx["case"] in valid, "expected_rank": valid.index(ctx["case"]) + 1 if ctx["case"] in valid else None,
                  "selected_count": len(valid), "presented_rank_of_selected": [ctx["presented_order"].index(i) + 1 for i in valid],
                  "deterministic_control": ctx["deterministic_control"], "captured_choice": ctx["captured_choice"],
                  "why_sha256": [sha(s.get("why") or "") for s in requests], "query_sha256": [sha(s.get("query") or "") for s in requests],
                  "usage": usage, "tokens_total": (sum(u["total_tokens"] for u in usage) if usage and all(u for u in usage) else None),
                  "history_sha256": job["history_sha256"], "finished_at": datetime.now().isoformat(timespec="seconds")}
    protected = {"job_id": job["job_id"], "variant": job["variant"], "status": status, "error_text": error_text,
                 "requests": [{"post_mortem_id": s.get("post_mortem_id"), "query": s.get("query"), "why": s.get("why")} for s in requests],
                 "other_tool_calls": [{"name": c["name"], "args": c["args"]} for c in calls if c["name"] != "search_inside_incidents"],
                 "text": (msg.content if msg is not None and isinstance(msg.content, str) else None)}
    return structured, protected


def completed(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["job_id"] for line in path.read_text().splitlines() if line.strip() and json.loads(line)["status"] in DONE}


def run(contexts, jobs, run_id, results_dir: Path = RESULTS, traces_dir: Path = TRACES, limit: int | None = None) -> dict:
    man = manifest(contexts, jobs)
    man_path, res_path = results_dir / f"{run_id}.manifest.json", results_dir / f"{run_id}.jsonl"
    if man_path.exists():
        old = json.loads(man_path.read_text())
        if old["jobs_sha256"] != man["jobs_sha256"] or old.get("frozen_sha256") != man["frozen_sha256"]:
            raise ValueError(f"{man_path} is another plan (jobs, settings, instruction or frozen messages changed); use a new run id")
    else:
        man_path.write_text(json.dumps(man, indent=1))
    done = completed(res_path)
    session = len(list((traces_dir / run_id).glob(f"{run_id}_s*.jsonl"))) + 1 if (traces_dir / run_id).exists() else 1
    writer = ct.TraceWriter(traces_dir / run_id, f"{run_id}_s{session}")
    by_ctx = {c["context"]: c for c in contexts}
    ran = 0
    for job in jobs:
        if job["job_id"] in done or (limit is not None and ran >= limit):
            continue
        structured, protected = run_job(by_ctx[job["context"]], job)
        line = writer.write({"run_id": run_id, "agent": "research_selection_5", **protected})
        structured["protected_record"] = {"file": writer.path.name, "line": line, "persisted": line is not None}
        with res_path.open("a") as f:
            f.write(json.dumps(structured) + "\n")
        ran += 1
        print(f"{job['order']:2}/{len(jobs)} {job['job_id']:28} {structured['status']:15} {structured['seconds']:5}s valid={structured['ids_valid']} "
              f"expected={structured['expected_selected']} new_search={structured['new_search_requested']}", flush=True)
    return {"ran": ran, "done_before": len(done), "results": str(res_path), "protected": writer.finish()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--run", action="store_true")
    ap.add_argument("--run-id")
    ap.add_argument("--manifest-out", type=Path)
    a = ap.parse_args()
    contexts = [load_context(spec) for spec in CONTEXTS]
    jobs = plan_jobs(contexts)
    if a.dry_run:
        man = manifest(contexts, jobs)
        print(f"dry run: {len(contexts)} contexts, {len(jobs)} jobs, jobs sha256 {man['jobs_sha256'][:16]}, instruction sha256 {man['instruction_sha256'][:16]}")
        for c in man["contexts"]:
            print(f"  {c['context']:20} {c['group']:7} call {c['llm_call']} messages {len(c['messages_sha256'])} reminder {c['reminder_in_history']} "
                  f"presented {len(c['presented_order'])} deterministic {c['deterministic_control']} captured {c['captured_choice']}")
        if a.manifest_out:
            a.manifest_out.write_text(json.dumps(man, indent=1))
        return 0
    run_id = a.run_id or f"selection_replay_5_{datetime.now():%Y-%m-%d_%H%M%S}"
    print(f"run id: {run_id} (resume with --run --run-id {run_id})")
    print(run(contexts, jobs, run_id))
    return 0


if __name__ == "__main__":
    sys.exit(main())
