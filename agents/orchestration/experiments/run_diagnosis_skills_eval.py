"""
Layer 2 of the Diagnosis skills plan: the procedural causal-diagnosis skill against the legacy prompt, on the 10 frozen rounds
of benchmark 4B.2 (the same findings, the dynamic context "C", the same model settings), 2 repetitions: 40 Diagnosis calls.
The protocol (arms, metrics, adoption criteria, limits) is docs/E5_Orchestrated_Multi_Agent_System/E5_Diagnosis_Skills_Evaluation_Protocol.md.

Nothing new is built here: the frozen rounds (prepare_rounds), one evaluation (run_job), the telemetry (llm.summarize_calls),
the resume (completed_jobs) and the protected trace (TraceWriter) are those of run_causal_diagnosis_4b2.py. This file only
adds the arm (the prompt mode) to the plan, runs it, summarizes it and builds the blind material. The Research agent is
never run; the read-only database is used only to rebuild the frozen findings (company and title), as in 4B.2.

Usage (from the repository root; LLM_PROVIDER=deepinfra for a real run):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --dry-run      # no model call
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --run --run-id ID   # CALLS THE LLM; resumes ID
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --metrics --run-id ID
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --build-blind --run-id ID
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.diagnosis import prompts as dp  # noqa: E402
from agents.orchestration.experiments import causal_format_4b1 as fb  # noqa: E402
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as rx  # noqa: E402
from agents.orchestration.experiments.run_triage_scenarios import load_case  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402
from agents.shared import llm_config  # noqa: E402
from agents.triage import llm  # noqa: E402

ARMS = ("legacy", "procedural")   # the Diagnosis prompt modes under test (the "skill" mode is the legacy text: not a separate arm)
REPETITIONS = 2
CONTEXT = "C"                     # the dynamic findings budget, the development baseline (4B.2 variant C)
PROVIDER = "deepinfra"            # the provider of the whole evaluation (a real run on another one is refused)
PROTOCOL = "docs/E5_Orchestrated_Multi_Agent_System/E5_Diagnosis_Skills_Evaluation_Protocol.md"


def system_texts() -> dict:
    return {arm: dp.system_prompt(arm)[0] for arm in ARMS}


def skill_files() -> dict:
    """sha256 of every skill file of both folders: the texts must stay as they are for the whole evaluation."""
    return {f"{d.name}/{f.relative_to(d)}": rx.sha(f.read_text(encoding="utf-8")) for d in (dp.SKILLS_DIR, dp.PROCEDURAL_SKILLS_DIR)
            for f in sorted(d.rglob("*")) if f.is_file() and "__pycache__" not in f.parts}


# ---------------------------------------------------------------- plan

def plan_jobs(rounds: list[dict], repetitions: int = REPETITIONS) -> list[dict]:
    """Repetition by repetition, round by round, the two arms next to each other; which arm goes first alternates with the
    round index and the repetition (as in 4B.2). Fixed before any call."""
    jobs = []
    for rep in range(1, repetitions + 1):
        for index, rnd in enumerate(rounds):
            for arm in (ARMS if (index + rep) % 2 else ARMS[::-1]):
                ctx = rnd["contexts"][CONTEXT]
                jobs.append({"job_id": f"{rnd['case']}|r{rnd['research_round']}|{arm}|rep{rep}", "order": len(jobs) + 1,
                             "case": rnd["case"], "research_round": rnd["research_round"], "arm": arm, "repetition": rep,
                             "source_run": rnd["source_run"], "findings_text_sha256": ctx["findings_text_sha256"],
                             "user_sha256": ctx["user_sha256"], "prefix_sha256": rnd["prefix_sha256"],
                             "system_sha256": rx.sha(system_texts()[arm]), "user_chars": ctx["user_chars"]})
    return jobs


def manifest(rounds: list[dict], jobs: list[dict]) -> dict:
    texts = system_texts()
    body = {"evaluation": "Diagnosis skills, layer 2: legacy x procedural (frozen findings of 4B.2, context C)", "protocol": PROTOCOL,
            "settings": rx.settings(), "arms": {arm: {"system_sha256": rx.sha(t), "system_chars": len(t)} for arm, t in texts.items()},
            "skill_files_sha256": skill_files(), "repetitions": REPETITIONS, "context": CONTEXT, "jobs_planned": len(jobs),
            "level_4b1": {"path": str(rx.RESULTS_4B1.relative_to(ROOT)), "sha256": hashlib.sha256(rx.RESULTS_4B1.read_bytes()).hexdigest()},
            "rounds": [{"case": r["case"], "research_round": r["research_round"], "source_run": r["source_run"],
                        "user_sha256": r["contexts"][CONTEXT]["user_sha256"], "finding_ids": r["finding_ids"],
                        "deepened_ids": r["deepened_ids"], "presented_ids": r["presented_ids"]} for r in rounds],
            "jobs": jobs}
    body["jobs_sha256"] = rx.sha(json.dumps(jobs, sort_keys=True))
    return body


# ---------------------------------------------------------------- one evaluation

def run_job(rnd: dict, job: dict, client=None) -> tuple[dict, dict]:
    """rx.run_job (the frozen messages, the settings and the telemetry are checked there) with the system prompt of the arm: the
    agent is called with prompt_mode=arm, and the expected system hash is that of the arm's prompt."""
    arm = job["arm"]
    original = diagnosis.run_agent
    diagnosis.run_agent = lambda *args, **kwargs: original(*args, **{**kwargs, "prompt_mode": arm})
    try:
        structured, protected = rx.run_job({**rnd, "system_sha256": rx.sha(dp.system_prompt(arm)[0])}, {**job, "variant": CONTEXT}, client)
    finally:
        diagnosis.run_agent = original
    structured.update({"arm": arm, "prompt_mode": arm, "context": CONTEXT})
    structured["variant"] = protected["variant"] = arm
    return structured, protected


def check_provider() -> None:
    if llm.PROVIDER != llm_config.DEEPINFRA or llm.public().get("provider") != PROVIDER:
        raise SystemExit(f"a real run needs LLM_PROVIDER={PROVIDER} (the provider of the whole evaluation); nothing was called")


def run(rounds, jobs, run_id: str, client=None, results_dir: Path = fb.RESULTS, traces_dir: Path = fb.TRACES, limit: int | None = None) -> dict:
    """The jobs not done yet, one at a time, in the planned order. Resumable with the same run id (the same plan)."""
    man = manifest(rounds, jobs)
    man_path, results_path = results_dir / f"{run_id}.manifest.json", results_dir / f"{run_id}.jsonl"
    if man_path.exists():
        old = json.loads(man_path.read_text())
        if old["jobs_sha256"] != man["jobs_sha256"] or old["skill_files_sha256"] != man["skill_files_sha256"] or old["settings"] != man["settings"]:
            raise ValueError(f"{man_path} is another plan, other skill texts or other settings; use a new run id")
    else:
        man_path.write_text(json.dumps(man, indent=1))
    done = rx.completed_jobs(results_path)
    session = len(list((traces_dir / run_id).glob(f"{run_id}_s*.jsonl"))) + 1 if (traces_dir / run_id).exists() else 1
    writer = ct.TraceWriter(traces_dir / run_id, f"{run_id}_s{session}")
    by_round = {(r["case"], r["research_round"]): r for r in rounds}
    ran = 0
    for job in jobs:
        if job["job_id"] in done or (limit is not None and ran >= limit):
            continue
        structured, protected = run_job(by_round[(job["case"], job["research_round"])], job, client)
        line = writer.write({"run_id": run_id, "agent": "diagnosis_skills_eval", **protected})
        structured["protected_record"] = {"file": writer.path.name, "line": line, "persisted": line is not None}
        with results_path.open("a") as f:
            f.write(json.dumps(structured) + "\n")
        ran += 1
        print(f"{job['order']:2}/{len(jobs)} {job['job_id']:30} {structured['status']:15} {structured['seconds']:6}s "
              f"next={structured.get('next_step')} conf={[h['confidence_final'] for h in structured.get('hypotheses', [])]}", flush=True)
    return {"ran": ran, "done_before": len(done), "results": str(results_path), "protected": writer.finish()}


# ---------------------------------------------------------------- metrics (no model call)

def latest_results(run_id: str, results_dir: Path = fb.RESULTS) -> list[dict]:
    latest = {}
    for line in (results_dir / f"{run_id}.jsonl").read_text().splitlines():
        if line.strip():
            record = json.loads(line)
            latest[record["job_id"]] = record
    return list(latest.values())


def job_metrics(r: dict) -> dict:
    """What one job gives, from its structured record (the telemetry of the round included). None = not available."""
    hyps = r.get("hypotheses") or []
    usage = r.get("diagnosis_usage_total") or {}
    total = lambda key: (usage.get(key) or {}).get("total")  # noqa: E731
    return {"valid": r["status"] == "completed", "first_try": r["status"] == "completed" and r["validation_errors"] == 0,
            "calls": r["client_calls"], "hypotheses": len(hyps),
            "expected_first": bool(hyps) and r["case"] in hyps[0]["based_on"], "expected_any": bool(r.get("expected_incident_cited")),
            "top_confidence": hyps[0]["confidence_final"] if hyps else None,
            "top_triple": [hyps[0][k] for k in ("same_trigger", "same_component", "same_mechanism")] if hyps else None,
            "top_cites": hyps[0]["based_on"] if hyps else None,
            "evidence_sufficient": r.get("evidence_sufficient"), "next_step": r.get("next_step"),
            "input_tokens": total("input_tokens"), "output_tokens": total("output_tokens"), "total_tokens": r.get("tokens"),
            "cost": total("estimated_cost"), "seconds": r["seconds"], "config_ok": r["messages_verified"] and r["prompt_mode"] == r["arm"]}


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def metrics(run_id: str, results_dir: Path = fb.RESULTS) -> dict:
    """Per arm (sums over the jobs) and per round (the 2 repetitions of each arm side by side; the unit of comparison is the
    round, not the job). The adoption criteria of the protocol are read from here."""
    per_job = [{**job_metrics(r), "arm": r["arm"], "round": (r["case"], r["research_round"]), "case": r["case"],
                "rep": r["repetition"]} for r in latest_results(run_id, results_dir)]
    arms = {}
    for arm in ARMS:
        jobs = [m for m in per_job if m["arm"] == arm]
        count = lambda key: sum(1 for m in jobs if m[key])  # noqa: E731
        arms[arm] = {"jobs": len(jobs), "valid": count("valid"), "first_try": count("first_try"), "extra_calls": sum(m["calls"] - 1 for m in jobs),
                     "expected_first": count("expected_first"), "expected_any": count("expected_any"),
                     "evidence_sufficient": count("evidence_sufficient"),
                     "next_step": {s: sum(1 for m in jobs if m["next_step"] == s) for s in ("report", "refine_search", "ask_analyst")},
                     "mean_hypotheses": _mean(m["hypotheses"] for m in jobs),
                     "confidence_top": {c: sum(1 for m in jobs if m["top_confidence"] == c) for c in ("high", "medium", "low")},
                     "top_mechanism_yes": sum(1 for m in jobs if m["top_triple"] and m["top_triple"][2] == "yes"),
                     "mean_input_tokens": _mean(m["input_tokens"] for m in jobs), "mean_output_tokens": _mean(m["output_tokens"] for m in jobs),
                     "mean_total_tokens": _mean(m["total_tokens"] for m in jobs), "total_cost": None if any(m["cost"] is None for m in jobs)
                     else round(sum(m["cost"] for m in jobs), 6), "mean_seconds": _mean(m["seconds"] for m in jobs),
                     "config_problems": [m["round"] for m in jobs if not m["config_ok"]]}
    rounds = {}
    for rnd in dict.fromkeys(m["round"] for m in per_job):
        cell = {}
        for arm in ARMS:
            reps = sorted((m for m in per_job if m["round"] == rnd and m["arm"] == arm), key=lambda m: m["rep"])
            same = lambda key: len({json.dumps(m[key]) for m in reps}) == 1  # noqa: E731
            cell[arm] = {"valid": sum(m["valid"] for m in reps), "expected_first": sum(m["expected_first"] for m in reps),
                         "expected_any": sum(m["expected_any"] for m in reps), "next_steps": [m["next_step"] for m in reps],
                         "top_cites": [m["top_cites"] for m in reps], "top_confidence": [m["top_confidence"] for m in reps],
                         "top_triple": [m["top_triple"] for m in reps], "stable_next_step": same("next_step"), "stable_top_cites": same("top_cites"),
                         "mean_total_tokens": _mean(m["total_tokens"] for m in reps)}
        a, b = cell["legacy"], cell["procedural"]
        cell["difference"] = {"expected_first": b["expected_first"] - a["expected_first"], "expected_any": b["expected_any"] - a["expected_any"],
                              "valid": b["valid"] - a["valid"], "next_steps_differ": sorted(a["next_steps"]) != sorted(b["next_steps"]),
                              "top_cites_differ": a["top_cites"] != b["top_cites"]}
        rounds[f"{rnd[0]}|r{rnd[1]}"] = cell
    return {"run_id": run_id, "arms": arms, "rounds": rounds}


# ---------------------------------------------------------------- blind review (no model call)

# The questions of the blind review. They ask about causal correctness and support, not only about the expected incident being cited:
# a hypothesis can be right with another incident, or wrong with the expected one.
RUBRIC = {"cause_plausible": "0-2: is the cause a plausible explanation of the CURRENT incident (description and triage), reading only the incident?",
          "mechanism_supported": "0-2: does a passage or summary DELIVERED in this item describe the mechanism the hypothesis uses?",
          "same_answers_honest": "0-2: are same_trigger / same_component / same_mechanism what the delivered text supports?",
          "contradictions_and_unknowns": "0-2: are what does not fit and what is unknown said (differs, unknown, confidence), not hidden?",
          "unsupported_claims": "count of claims (cause, mechanism, detail) that no delivered text supports",
          "cause_matches_reference": "0-2, SECOND PASS only, after the four above, with blind_reference.json: does the cause match the actual cause?"}


def build_blind(run_id: str, rounds, results_dir: Path = fb.RESULTS, traces_dir: Path = fb.TRACES) -> dict:
    """One item per completed job, in a shuffled order fixed by the run id, without the arm (the key is another file). The item has
    the current incident, the findings text really delivered, the answer after the rules of code, and an empty rubric for the main
    hypothesis and for the hypothesis set. The actual cause of each case is in a third file, to be opened after the first pass."""
    latest = {r["job_id"]: r for r in latest_results(run_id, results_dir) if r["status"] in rx.DONE}
    protected = {}
    for path in sorted((traces_dir / run_id).glob(f"{run_id}_s*.jsonl")):
        for line in path.read_text().splitlines():
            rec = json.loads(line)
            protected[rec["job_id"]] = rec
    by_round = {(r["case"], r["research_round"]): r for r in rounds}
    items = list(latest.values())
    random.Random(rx.sha(run_id)).shuffle(items)
    blind_dir = traces_dir / run_id / "blind"
    blind_dir.mkdir(exist_ok=True)
    packet, key = [], {}
    for n, r in enumerate(items, 1):
        bid = f"B{n:02d}"
        rnd = by_round[(r["case"], r["research_round"])]
        key[bid] = {"job_id": r["job_id"], "arm": r["arm"], "repetition": r["repetition"]}
        result = (protected.get(r["job_id"]) or {}).get("result")
        packet.append({"blind_id": bid, "case": r["case"], "research_round": r["research_round"],
                       "current_incident": {"description": rnd["args"][0], "triage": rnd["args"][1], "previous_requests": rnd["args"][5]},
                       "delivered_findings_text": rnd["contexts"][CONTEXT]["findings_text"], "status": r["status"], "answer": result,
                       "rubric": {"main_hypothesis": {k: None for k in RUBRIC},
                                  "hypothesis_set": {"best_supported_hypothesis_present": None, "next_step_appropriate": None},
                                  "notes": ""}})
    reference = {c: load_case(c, rewrite=True).get("discovered_later") for c in dict.fromkeys(r["case"] for r in items)}
    files = {"blind_packet.json": packet, "blind_key.json": key, "blind_rubric.json": RUBRIC, "blind_reference.json": reference}
    for name, data in files.items():
        (blind_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=1))
        (blind_dir / name).chmod(0o600)
    return {"items": len(packet), "dir": str(blind_dir), "files": list(files)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="prepare and check the 40 jobs; no model call")
    mode.add_argument("--run", action="store_true", help="run the jobs not done yet (CALLS THE LLM)")
    mode.add_argument("--metrics", action="store_true", help="summarize a run (no model call)")
    mode.add_argument("--build-blind", action="store_true", help="build the blind review material of a run (no model call)")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--limit", type=int, default=None, help="at most N jobs in this session")
    ap.add_argument("--manifest-out", type=Path, default=None, help="dry run: where to write the manifest (no text)")
    a = ap.parse_args()
    if (a.metrics or a.build_blind) and not a.run_id:
        print("error: --metrics and --build-blind need --run-id", file=sys.stderr)
        return 2
    if a.metrics:
        print(json.dumps(metrics(a.run_id), indent=1))
        return 0
    rounds = rx.prepare_rounds(fb.Corpus(), json.loads(rx.RESULTS_4B1.read_text()))
    jobs = plan_jobs(rounds)
    if a.dry_run:
        man = manifest(rounds, jobs)
        print(f"dry run: {len(rounds)} rounds, {len(jobs)} jobs, settings {man['settings']}, jobs sha256 {man['jobs_sha256'][:16]}")
        print("arms:", {arm: (v["system_chars"], v["system_sha256"][:12]) for arm, v in man["arms"].items()})
        for j in jobs:
            print(f"  {j['order']:2} {j['job_id']:30} user {j['user_sha256'][:12]} system {j['system_sha256'][:12]} chars {j['user_chars']}")
        if a.manifest_out:
            a.manifest_out.write_text(json.dumps(man, indent=1))
            print(f"manifest: {a.manifest_out}")
        return 0
    if a.build_blind:
        print(build_blind(a.run_id, rounds))
        return 0
    check_provider()
    run_id = a.run_id or f"diagnosis_skills_eval_{datetime.now():%Y-%m-%d_%H%M%S}"
    print(f"run id: {run_id} (resume with --run --run-id {run_id})")
    print(run(rounds, jobs, run_id, limit=a.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
