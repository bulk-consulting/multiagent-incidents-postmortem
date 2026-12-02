"""
E5 integrated evaluation of the two RAG candidates (E5_RAG_Integrated_Evaluation_Protocol.md): the whole Research ->
Diagnosis pipeline of run_diagnosis_cases.py (refinement loop, saved Triage round 1, legacy Research prompt, text
capture), with four RAG configurations:

    A  extras=5,  findings-budget=legacy    the historical configuration (the production default)
    B  extras=10, findings-budget=legacy    only the 10 + 10 consolidation
    C  extras=5,  findings-budget=dynamic   only the dynamic budget of the Diagnosis findings text
    D  extras=10, findings-budget=dynamic   both

8 incidents of the causal reference x 4 configurations x 2 repetitions = 64 jobs, in a fixed order: the 4 configurations
of a case run next to each other, in the order of a balanced Latin square row (each configuration takes each position
equally often). Each job runs in this process through run_diagnosis_cases.run_case after apply_rag_config(); the
previous configuration is restored in a finally, and the configuration in effect (read back from the modules) is
recorded in the result and in every trace record. Nothing else changes: models, temperatures, attempts, limits,
refinement rules, prompts and skills are the production ones (checked in the manifest on every resume).

Outputs (run id = integrated_rag_eval_<date>; never starts with diagnosis_cases_, which the 4B scripts read):
    results/<run id>.manifest.json   the 64 jobs and the settings (no text)
    results/<run id>.jsonl           one line per job attempt: ids, configuration, the run_diagnosis_cases row; resume
    context_traces/<run id>/         protected, not versioned: <run id>_s<n>.jsonl, one per session (text capture)
    context_traces/<run id>/blind/   material for the blind review (configuration hidden; the key is a separate file)
    results/<run id>.metrics.json    automatic metrics per job, per case x configuration and the comparisons (no text)

Usage (from the repository root; database up; the LLM is called only with --run):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --dry-run
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --run [--run-id ID] [--limit N]
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --metrics --run-id ID
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --build-blind --run-id ID
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from dotenv import dotenv_values  # noqa: E402

from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.diagnosis import prompts as dp  # noqa: E402
from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.orchestration.experiments import run_diagnosis_cases as rdc  # noqa: E402
from agents.orchestration.state import MAX_RESEARCH_ROUNDS  # noqa: E402
from agents.research import agent as research  # noqa: E402
from agents.research import tools  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402
from agents.triage import llm  # noqa: E402

RESULTS = HERE / "results"
TRACES = HERE / "context_traces"
PREFIX = "integrated_rag_eval"
CASES = ["DAN-211", "DAN-164", "DAN-121", "DAN-197", "DAN-018", "DAN-125", "DAN-104", "DAN-145"]  # the causal reference
CONFIGS = {"A": {"extras": 5, "findings_budget": "legacy"}, "B": {"extras": 10, "findings_budget": "legacy"},
           "C": {"extras": 5, "findings_budget": "dynamic"}, "D": {"extras": 10, "findings_budget": "dynamic"}}
LATIN = (("A", "B", "D", "C"), ("B", "C", "A", "D"), ("C", "D", "B", "A"), ("D", "A", "C", "B"))  # balanced (Williams)
REPETITIONS = 2
TRIAGE_ROUND = 1
RUN_ARGS = {"round": TRIAGE_ROUND, "hide_right": False, "loop": True, "prompt_mode": "legacy", "context_trace": "text",
            "live_triage": False}  # = run_diagnosis_cases.py --loop --context-trace text (the 4A captures)
COMPARISONS = (("A", "B", "consolidation"), ("A", "C", "formatting"), ("B", "D", "formatting with 10 + 10"),
               ("C", "D", "consolidation with the dynamic budget"), ("A", "D", "both"))
# the 4B.2 blind rubric (run_causal_diagnosis_4b2.build_blind), unchanged
BLIND_DIMS = ["historical_cause_compatibility", "grounding_in_delivered_evidence", "current_incident_compatibility",
              "uncertainty_acknowledged", "unsupported_claims"]
DIAGNOSIS_TOKENS_NOTE = "null: the shared LLM client returns only the message (usage dropped); not estimated"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def settings() -> dict:
    """Everything that must stay the same across the 64 jobs (and across resumes). The two RAG parameters are not here:
    they are per job. Nothing secret (no key, no URL)."""
    return {
        "research": {"model": dotenv_values(ROOT / ".env").get("LLM_MODEL"), "temperature": research.TEMPERATURE,
                     "max_tokens": research.MAX_TOKENS, "timeout": research.TIMEOUT, "max_llm_calls": research.MAX_LLM_CALLS,
                     "max_find_similar": research.MAX_FIND_SIMILAR, "prompt_mode": RUN_ARGS["prompt_mode"],
                     "n_refinement_candidates": research.N_REFINEMENT_CANDIDATES, "max_findings": research.MAX_FINDINGS,
                     "max_queries_per_call": tools.MAX_QUERIES_PER_CALL, "n_docs_per_query": tools.N_DOCS_PER_QUERY,
                     "max_post_mortems_per_call": tools.MAX_POST_MORTEMS_PER_CALL},
        "diagnosis": {"model": llm.MODEL, "temperature": diagnosis.TEMPERATURE, "max_tokens": diagnosis.MAX_TOKENS,
                      "options": diagnosis.LLM_OPTIONS, "max_turns": diagnosis.MAX_TURNS, "llm_attempts": llm.ATTEMPTS,
                      "max_passage_chars": dp.MAX_PASSAGE_CHARS, "max_total_chars": dp.MAX_TOTAL_CHARS},
        "max_research_rounds": MAX_RESEARCH_ROUNDS, "run_args": RUN_ARGS,
        "triage_run": {"path": str(rdc.TRIAGE_RUN.relative_to(ROOT)), "sha256": file_sha(rdc.TRIAGE_RUN)},
        "causal_reference": {"path": str(cc.REFERENCE.relative_to(ROOT)), "sha256": file_sha(cc.REFERENCE)},
    }


# ---------------------------------------------------------------- plan

def check_cases() -> None:
    reference = json.loads(cc.REFERENCE.read_text())
    if sorted(i["incident_id"] for i in reference["incidents"]) != sorted(CASES):
        raise ValueError("CASES is not the set of incidents of the causal reference")
    if missing := [c for c in CASES if c not in rdc.CASES]:
        raise ValueError(f"not cases of run_diagnosis_cases.py: {missing}")
    for case in CASES:
        rdc.triage_output(case, TRIAGE_ROUND)  # the saved Triage output exists (raises otherwise)


def plan_jobs(cases=CASES, repetitions: int = REPETITIONS) -> list[dict]:
    """Repetition by repetition, case by case; the 4 configurations of a case next to each other, in the Latin square
    row (case index + 2 x (repetition - 1)) mod 4. Fixed before any call."""
    jobs = []
    for rep in range(1, repetitions + 1):
        for index, case in enumerate(cases):
            for config in LATIN[(index + 2 * (rep - 1)) % 4]:
                jobs.append({"job_id": f"{case}|{config}|rep{rep}", "order": len(jobs) + 1, "case": case, "config": config,
                             "repetition": rep, **CONFIGS[config]})
    return jobs


def manifest(jobs: list[dict]) -> dict:
    body = {"evaluation": "E5 integrated evaluation of the RAG candidates (A/B/C/D)", "configs": CONFIGS,
            "repetitions": REPETITIONS, "cases": CASES, "settings": settings(), "jobs_planned": len(jobs), "jobs": jobs}
    body["jobs_sha256"] = sha(json.dumps(jobs, sort_keys=True))
    body["settings_sha256"] = sha(json.dumps(body["settings"], sort_keys=True, default=str))
    return body


# ---------------------------------------------------------------- one job

def variation(job: dict, attempt: int) -> str:
    return f"triage_round_{TRIAGE_ROUND}|{job['config']}|rep{job['repetition']}|a{attempt}"


def run_job(job: dict, run_id: str, writer, attempt: int = 1) -> dict:
    """One integrated run with the job's configuration; the configuration before it is restored afterwards."""
    before = rdc.rag_config()
    t0 = time.time()
    try:
        effective = rdc.apply_rag_config(job["extras"], job["findings_budget"])
        row = rdc.run_case(job["case"], SimpleNamespace(**RUN_ARGS), writer, run_id, variation(job, attempt))
    finally:
        rdc.apply_rag_config(before["extras"], before["findings_budget"])
    planned = {"extras": job["extras"], "findings_budget": job["findings_budget"]}
    return {"job_id": job["job_id"], "order": job["order"], "case": job["case"], "config": job["config"],
            "repetition": job["repetition"], "attempt": attempt, "variation": variation(job, attempt),
            "rag_config_planned": planned, "rag_config_effective": effective,
            "config_ok": effective == planned == row.get("rag_config"),
            "status": "execution_error" if "error" in row else "completed", "seconds": round(time.time() - t0, 1),
            "row": row}


# ---------------------------------------------------------------- run and resume

def read_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run(jobs: list[dict], run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES, limit: int | None = None) -> dict:
    """Runs the jobs not completed yet, one at a time, in the planned order. Resumable with the same run id: the plan
    and the settings must be the same. A job that ended with an execution error runs again (new attempt number, so its
    trace records stay apart)."""
    if not run_id.startswith(PREFIX):
        raise ValueError(f"the run id must start with {PREFIX!r}")
    man = manifest(jobs)
    man_path, results_path = results_dir / f"{run_id}.manifest.json", results_dir / f"{run_id}.jsonl"
    if man_path.exists():
        old = json.loads(man_path.read_text())
        if old["jobs_sha256"] != man["jobs_sha256"]:
            raise ValueError(f"{man_path} is another plan; use a new run id")
        if old["settings_sha256"] != man["settings_sha256"]:
            raise ValueError(f"{man_path}: the settings changed since the first session (model, limits, files); not resumed")
    else:
        man_path.write_text(json.dumps(man, indent=1, default=str))
    previous = read_results(results_path)
    done = {r["job_id"] for r in previous if r["status"] == "completed"}
    attempts = {}
    for r in previous:
        attempts[r["job_id"]] = max(attempts.get(r["job_id"], 0), r["attempt"])
    session = len(list((traces_dir / run_id).glob(f"{run_id}_s*.jsonl"))) + 1 if (traces_dir / run_id).exists() else 1
    writer = ct.TraceWriter(traces_dir / run_id, f"{run_id}_s{session}")
    ran = 0
    try:
        for job in jobs:
            if job["job_id"] in done or (limit is not None and ran >= limit):
                continue
            record = run_job(job, run_id, writer, attempts.get(job["job_id"], 0) + 1)
            record["trace_file"] = writer.path.name
            with results_path.open("a") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            ran += 1
            row = record["row"]
            d = row.get("diagnosis") or {}
            print(f"{job['order']:2}/{len(jobs)} {job['job_id']:18} {record['status']:15} {record['seconds']:6}s "
                  f"rounds={len(row.get('rounds', []))} deepened={row.get('right_incident_deepened')} "
                  f"next={d.get('next_step')} conf={[h['confidence'] for h in d.get('hypotheses', [])]}", flush=True)
    finally:
        summary = writer.finish()
    return {"ran": ran, "done_before": len(done), "results": str(results_path), "protected": summary}


def latest_completed(results: list[dict]) -> dict:
    out = {}
    for r in results:
        if r["status"] == "completed":
            out[r["job_id"]] = r  # the last completed attempt
    return out


def load_traces(run_id: str, traces_dir: Path = TRACES) -> list[dict]:
    """All records of the run's sessions, after the integrity check of each session (summary hash and completeness)."""
    records = []
    for path in sorted((traces_dir / run_id).glob(f"{run_id}_s*.jsonl")):
        recs, _, problems = cc.load_trace(path)
        if problems:
            raise ValueError(f"{path.name}: {problems}")
        records += recs
    return records


# ---------------------------------------------------------------- automatic metrics

def _round_records(records, job_record):
    by_round = {}
    for r in records:
        if r.get("run_id") and r.get("case") == job_record["case"] and r.get("variation") == job_record["variation"]:
            by_round.setdefault(r.get("research_round"), {})[r.get("agent")] = r
    return by_round


def job_metrics(job_record: dict, records: list[dict], reference: dict) -> dict:
    """Automatic metrics of one completed job (no text). Research, context (4A evaluator on the last round and on
    round 1) and Diagnosis."""
    case, row = job_record["case"], job_record["row"]
    rounds = row.get("rounds") or []
    by_round = _round_records(records, job_record)
    last = max(by_round) if by_round else None
    research_recs = [by_round[k]["research"]["record"] for k in sorted(by_round) if "research" in by_round[k]]
    first_tool = next((e for rec in research_recs for e in rec.get("tool_results", []) if e.get("first_call")), None)
    presented_first = [p.get("post_mortem_id") for p in (first_tool or {}).get("presented") or []]
    presented_any = {p.get("post_mortem_id") for rec in research_recs for e in rec.get("tool_results", [])
                     for p in e.get("presented") or []}
    usage = [r.get("research_usage_total") or {} for r in rounds]
    tokens = [u.get("total_tokens") for u in usage]
    out = {"job_id": job_record["job_id"], "case": case, "config": job_record["config"],
           "repetition": job_record["repetition"], "config_ok": job_record["config_ok"]}
    out["research"] = {
        "expected_presented": case in presented_any,
        "expected_position_first_call": presented_first.index(case) + 1 if case in presented_first else None,
        "expected_deepened": any(r.get("right_incident_deepened") for r in rounds),
        "expected_in_findings_last": row.get("right_incident_in_findings"),
        "candidates_first_call": len(presented_first) if first_tool else None,
        "llm_calls": sum(r.get("research_llm_calls") or 0 for r in rounds),
        "tokens_total": sum(tokens) if tokens and None not in tokens else None,
        "seconds": round(sum(r.get("research_seconds") or 0 for r in rounds), 1),
    }
    out["context"] = {}
    for label, rnd in (("last_round", last), ("round_1", 1)):
        if rnd not in by_round or {"research", "diagnosis"} - set(by_round[rnd]):
            out["context"][label] = None
            continue
        sel = cc.select_records(records, case, rnd, by_round[rnd]["research"]["run_id"], job_record["variation"])
        analysis = cc.analyze(reference, sel)
        els = analysis["elements"]
        quotes = [e for el in els for e in el["evidence"]]
        ft = (by_round[rnd]["diagnosis"]["record"].get("findings_text") or {})
        passages = [p for f in ft.get("findings", []) if f.get("included") for p in f.get("parts", []) if p.get("kind") == "passage"]
        out["context"][label] = {
            "research_round": rnd,
            "expected_retrieved": analysis["expected_incident"]["retrieved_anywhere"],
            "elements_complete": sum(el["coverage"] == "complete" for el in els),
            "elements_partial": sum(el["coverage"] == "partial" for el in els),
            "essential_complete": sum(el["coverage"] == "complete" for el in els if el["importance"] == "essential"),
            "required_complete": sum(el["coverage"] == "complete" for el in els if el.get("hypothesis_expectation") == "required"),
            "elements": len(els),
            "quotes_delivered_whole": sum(q["outcome"] == "delivered" for q in quotes),
            "quotes_truncated": sum(q["outcome"] in ("truncated", "partially_kept") for q in quotes),
            "quotes_excluded_global_limit": sum(q["outcome"] == "excluded_global_limit" for q in quotes),
            "quotes": len(quotes),
            "passages_truncated": sum(bool(p.get("truncated")) for p in passages),
            "findings_excluded_global_limit": len(ft.get("excluded_by_global_limit") or []),
            "findings_text_chars": (ft.get("rendered") or {}).get("chars"),
            "budget_in_trace": (ft.get("limits") or {}).get("budget"),
            "link_problems": len(analysis["records"]["link_problems"]),
        }
    d = row.get("diagnosis") or {}
    hyps = d.get("hypotheses") or []
    out["diagnosis"] = {
        "hypotheses": len(hyps),
        "confidence_final": [h.get("confidence") for h in hyps],
        "model_confidence": row.get("model_confidence"),
        "expected_cited_top": bool(hyps) and case in (hyps[0].get("based_on") or []),
        "expected_cited_any": any(case in (h.get("based_on") or []) for h in hyps),
        "evidence_sufficient": d.get("evidence_sufficient"),
        "next_step": d.get("next_step"),
        "research_rounds": len(rounds),
        "seconds": round(sum(r.get("diagnosis_seconds") or 0 for r in rounds), 1),
        "tokens": None, "tokens_note": DIAGNOSIS_TOKENS_NOTE,
    }
    return out


# metric -> (path, direction): +1 higher is better, -1 lower is better, 0 descriptive only
METRICS = {
    "expected_presented": (("research", "expected_presented"), +1),
    "expected_position_first_call": (("research", "expected_position_first_call"), -1),
    "expected_deepened": (("research", "expected_deepened"), +1),
    "candidates_first_call": (("research", "candidates_first_call"), 0),
    "research_llm_calls": (("research", "llm_calls"), -1),
    "research_tokens": (("research", "tokens_total"), -1),
    "research_seconds": (("research", "seconds"), -1),
    "elements_complete": (("context", "last_round", "elements_complete"), +1),
    "essential_complete": (("context", "last_round", "essential_complete"), +1),
    "required_complete": (("context", "last_round", "required_complete"), +1),
    "quotes_delivered_whole": (("context", "last_round", "quotes_delivered_whole"), +1),
    "quotes_truncated": (("context", "last_round", "quotes_truncated"), -1),
    "quotes_excluded_global_limit": (("context", "last_round", "quotes_excluded_global_limit"), -1),
    "passages_truncated": (("context", "last_round", "passages_truncated"), 0),
    "findings_excluded_global_limit": (("context", "last_round", "findings_excluded_global_limit"), -1),
    "findings_text_chars": (("context", "last_round", "findings_text_chars"), 0),
    "expected_cited_top": (("diagnosis", "expected_cited_top"), +1),
    "expected_cited_any": (("diagnosis", "expected_cited_any"), +1),
    "evidence_sufficient": (("diagnosis", "evidence_sufficient"), 0),
    "diagnosis_research_rounds": (("diagnosis", "research_rounds"), 0),
    "diagnosis_seconds": (("diagnosis", "seconds"), -1),
}


def _get(m, path):
    for key in path:
        m = (m or {}).get(key) if isinstance(m, dict) else None
    return float(m) if isinstance(m, (bool, int, float)) else None


def aggregate(per_job: list[dict]) -> dict:
    """Per case x configuration: the mean of the repetitions (booleans as fractions) and whether the repetitions agree
    (stability). Cases, not jobs, are the unit of the comparisons."""
    cells = {}
    for m in per_job:
        cells.setdefault((m["case"], m["config"]), []).append(m)
    out = {}
    for (case, config), ms in sorted(cells.items()):
        values = {}
        for name, (path, _) in METRICS.items():
            xs = [v for v in (_get(m, path) for m in ms) if v is not None]
            values[name] = statistics.mean(xs) if xs else None
        out[f"{case}|{config}"] = {
            "case": case, "config": config, "repetitions": len(ms), "means": values,
            "stable_next_step": len({m["diagnosis"]["next_step"] for m in ms}) == 1,
            "stable_expected_deepened": len({m["research"]["expected_deepened"] for m in ms}) == 1,
            "stable_expected_cited_top": len({m["diagnosis"]["expected_cited_top"] for m in ms}) == 1,
        }
    return out


def compare(cells: dict, cases=CASES) -> list[dict]:
    """For each pair (X, Y) and metric: per case, the difference of the means Y - X; how many cases improve, tie and
    regress (by the metric's direction), and the mean difference over the cases where both exist."""
    out = []
    for x, y, label in COMPARISONS:
        metrics = {}
        for name, (_, direction) in METRICS.items():
            diffs = {}
            for case in cases:
                a, b = cells.get(f"{case}|{x}"), cells.get(f"{case}|{y}")
                if a and b and a["means"][name] is not None and b["means"][name] is not None:
                    diffs[case] = round(b["means"][name] - a["means"][name], 4)
            signed = [d * direction for d in diffs.values()] if direction else []
            metrics[name] = {"cases": len(diffs), "mean_diff": round(statistics.mean(diffs.values()), 4) if diffs else None,
                             "per_case": diffs, "direction": direction,
                             **({"better": sum(s > 0 for s in signed), "equal": sum(s == 0 for s in signed),
                                 "worse": sum(s < 0 for s in signed)} if direction else {})}
        out.append({"pair": f"{x} x {y}", "effect": label, "metrics": metrics})
    return out


def metrics(run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES) -> dict:
    results = read_results(results_dir / f"{run_id}.jsonl")
    done = latest_completed(results)
    records = load_traces(run_id, traces_dir)
    reference = json.loads(cc.REFERENCE.read_text())
    per_job = [job_metrics(r, records, reference) for r in sorted(done.values(), key=lambda r: r["order"])]
    cells = aggregate(per_job)
    body = {"run_id": run_id, "jobs_completed": len(done), "attempts": len(results),
            "execution_errors": sum(r["status"] == "execution_error" for r in results),
            "config_problems": [m["job_id"] for m in per_job if not m["config_ok"]
                                or any(c and c["budget_in_trace"] != CONFIGS[m["config"]]["findings_budget"]
                                       for c in m["context"].values())],
            "unit_note": "cases are the unit: the repetitions are averaged per case x configuration; 64 jobs are not 64 observations",
            "per_job": per_job, "per_case_config": cells, "comparisons": compare(cells)}
    (results_dir / f"{run_id}.metrics.json").write_text(json.dumps(body, indent=1))
    return body


# ---------------------------------------------------------------- blind review (the 4B.2 format)

def build_blind(run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES) -> dict:
    """Blind review material in the protected directory, as in 4B.2: one item per completed job, shuffled in an order
    fixed by the run id, without the configuration; the key is a separate file. Each item has the current incident,
    the findings text delivered in the last Diagnosis round and the final answer, plus the empty 4B.2 rubric."""
    done = latest_completed(read_results(results_dir / f"{run_id}.jsonl"))
    records = load_traces(run_id, traces_dir)
    items = sorted(done.values(), key=lambda r: r["order"])
    random.Random(sha(run_id)).shuffle(items)
    blind_dir = traces_dir / run_id / "blind"
    blind_dir.mkdir(exist_ok=True)
    packet, key = [], {}
    for n, r in enumerate(items, 1):
        bid = f"I{n:02d}"
        row = r["row"]
        by_round = _round_records(records, r)
        last = max(by_round)
        rendered = ((by_round[last].get("diagnosis") or {}).get("record", {}).get("findings_text") or {}).get("rendered") or {}
        key[bid] = {"job_id": r["job_id"], "config": r["config"], "repetition": r["repetition"], "attempt": r["attempt"]}
        packet.append({"blind_id": bid, "case": r["case"], "research_round": last,
                       "current_incident": {"description": row["description"], "triage": row["triage"],
                                            "previous_requests": [x["request"] for x in row.get("rounds", [])[1:]]},
                       "delivered_findings_text": rendered.get("text"), "answer": row.get("diagnosis"), "status": r["status"],
                       "rubric": {"main_hypothesis": {d: None for d in BLIND_DIMS},
                                  "hypothesis_set": {d: None for d in BLIND_DIMS}, "notes": ""}})
    (blind_dir / "blind_packet.json").write_text(json.dumps(packet, ensure_ascii=False, indent=1))
    (blind_dir / "blind_key.json").write_text(json.dumps(key, indent=1))
    for p in (blind_dir / "blind_packet.json", blind_dir / "blind_key.json"):
        p.chmod(0o600)
    return {"items": len(packet), "packet": str(blind_dir / "blind_packet.json"), "key": str(blind_dir / "blind_key.json")}


# ---------------------------------------------------------------- dry run

def dry_run(results_dir: Path = RESULTS) -> dict:
    """No model call, no search: checks the cases and the saved Triage outputs, applies and restores each configuration,
    plans the 64 jobs and writes the dry-run manifest."""
    check_cases()
    before = rdc.rag_config()
    applied = {}
    try:
        for name, cfg in CONFIGS.items():
            applied[name] = rdc.apply_rag_config(cfg["extras"], cfg["findings_budget"])
    finally:
        rdc.apply_rag_config(before["extras"], before["findings_budget"])
    jobs = plan_jobs()
    man = manifest(jobs)
    out = results_dir / f"{PREFIX}_dryrun_manifest_{datetime.now():%Y-%m-%d}.json"
    out.write_text(json.dumps(man, indent=1, default=str))
    positions = {c: [0] * 4 for c in CONFIGS}
    for i in range(0, len(jobs), 4):
        for k, j in enumerate(jobs[i:i + 4]):
            positions[j["config"]][k] += 1
    return {"jobs": len(jobs), "configs_applied": applied, "restored": rdc.rag_config() == before, "default": before,
            "positions_per_config": positions, "jobs_sha256": man["jobs_sha256"], "settings_sha256": man["settings_sha256"],
            "manifest": str(out)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="plan and check; no model call")
    mode.add_argument("--run", action="store_true", help="run (or resume) the 64 jobs: calls the LLM")
    mode.add_argument("--metrics", action="store_true", help="automatic metrics of a run (no model call)")
    mode.add_argument("--build-blind", action="store_true", help="blind review material of a run (no model call)")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--limit", type=int, default=None, help="--run: at most N jobs in this session")
    a = ap.parse_args()
    if a.dry_run:
        print(json.dumps(dry_run(), indent=1))
        return 0
    if a.run:
        check_cases()
        run_id = a.run_id or f"{PREFIX}_{datetime.now():%Y-%m-%d}"
        print(json.dumps(run(plan_jobs(), run_id, limit=a.limit), indent=1))
        return 0
    if not a.run_id:
        print("error: --metrics and --build-blind need --run-id", file=sys.stderr)
        return 2
    if a.metrics:
        body = metrics(a.run_id)
        print(json.dumps({k: body[k] for k in ("run_id", "jobs_completed", "attempts", "execution_errors", "config_problems")}, indent=1))
        return 0
    print(json.dumps(build_blind(a.run_id), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
