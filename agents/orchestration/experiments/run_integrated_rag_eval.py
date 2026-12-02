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

SKILLS EVALUATION (--skills; E5_Research_Skills_Evaluation_Protocol.md): the same driver with the RAG fixed at D
(extras=10, dynamic) and the Research prompt mode as the only varying factor: conditional and conditional_procedural,
8 incidents x 2 modes x 2 repetitions = 32 jobs in ONE run id (integrated_rag_eval_skills_<date>), the two modes
alternating in order. The control (prompt_mode legacy, RAG D) is NOT rerun: it is the 16 D jobs of the finished run
integrated_rag_eval_2026-12-02, read from its local files by --metrics and --build-blind (not interleaved with the new
jobs; see the protocol). modular_all is validated only offline (its text equals the legacy prompt; checked by --dry-run).

Usage (from the repository root; database up; the LLM is called only with --run):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --dry-run
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --run [--run-id ID] [--limit N]
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --metrics --run-id ID
    multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --build-blind --run-id ID
    ... --dry-run --skills [--prompt-modes conditional,conditional_procedural]
    ... --run --skills [--run-id integrated_rag_eval_skills_<date>] [--limit N]    # --metrics/--build-blind: just the run id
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
from agents.shared import llm_config  # noqa: E402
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
# skills evaluation: the RAG fixed at D, the prompt mode is the factor; the control is the D jobs of the finished run
SKILL_MODES = ("conditional", "conditional_procedural")
SKILL_RAG = CONFIGS["D"]
SKILLS_PREFIX = f"{PREFIX}_skills"
CONTROL_RUN = "integrated_rag_eval_2026-12-02"   # its D jobs (prompt_mode legacy) are the control
CONTROL_CONFIG, CONTROL_LABEL = "D", "legacy"
SKILL_COMPARISONS = (("legacy", "conditional", "conditional skills x the legacy prompt (RAG D)"),
                     ("legacy", "conditional_procedural", "procedural skills x the legacy prompt (RAG D)"),
                     ("conditional", "conditional_procedural", "procedural x extracted skills (descriptive)"))
# the 4B.2 blind rubric (run_causal_diagnosis_4b2.build_blind), unchanged
BLIND_DIMS = ["historical_cause_compatibility", "grounding_in_delivered_evidence", "current_incident_compatibility",
              "uncertainty_acknowledged", "unsupported_claims"]
DIAGNOSIS_TOKENS_NOTE = "null: the shared LLM client returns only the message (usage dropped); not estimated"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def skills_hashes(modes) -> dict:
    """SHA-256 of every file of the skills folders used by the modes: the skill texts must stay as they are for the whole
    evaluation (checked on every resume, because it is part of the settings)."""
    from agents.research import prompts as rp
    dirs = {"conditional": rp.SKILLS_DIR, "conditional_procedural": rp.PROCEDURAL_SKILLS_DIR}
    return {m: {str(f.relative_to(dirs[m])): file_sha(f) for f in sorted(dirs[m].rglob("*"))
                if f.is_file() and "__pycache__" not in f.parts} for m in modes}


def settings(modes=None) -> dict:
    """Everything that must stay the same across the 64 jobs (and across resumes). The two RAG parameters are not here:
    they are per job. Nothing secret (no key, no URL). modes (skills evaluation): the prompt modes of the run; the prompt
    mode is then per job and the skill files are hashed."""
    body = {
        "research": {"model": llm_config.safe_label("model", dotenv_values(ROOT / ".env").get("LLM_MODEL")), "temperature": research.TEMPERATURE,
                     "max_tokens": research.MAX_TOKENS, "timeout": research.TIMEOUT, "max_llm_calls": research.MAX_LLM_CALLS,
                     "max_find_similar": research.MAX_FIND_SIMILAR, "prompt_mode": RUN_ARGS["prompt_mode"],
                     "n_refinement_candidates": research.N_REFINEMENT_CANDIDATES, "max_findings": research.MAX_FINDINGS,
                     "max_queries_per_call": tools.MAX_QUERIES_PER_CALL, "n_docs_per_query": tools.N_DOCS_PER_QUERY,
                     "max_post_mortems_per_call": tools.MAX_POST_MORTEMS_PER_CALL},
        "diagnosis": {"model": llm_config.safe_label("model", llm.MODEL), "temperature": diagnosis.TEMPERATURE, "max_tokens": diagnosis.MAX_TOKENS,
                      "options": diagnosis.LLM_OPTIONS, "max_turns": diagnosis.MAX_TURNS, "llm_attempts": llm.ATTEMPTS,
                      "max_passage_chars": dp.MAX_PASSAGE_CHARS, "max_total_chars": dp.MAX_TOTAL_CHARS},
        "max_research_rounds": MAX_RESEARCH_ROUNDS, "run_args": RUN_ARGS,
        "triage_run": {"path": str(rdc.TRIAGE_RUN.relative_to(ROOT)), "sha256": file_sha(rdc.TRIAGE_RUN)},
        "causal_reference": {"path": str(cc.REFERENCE.relative_to(ROOT)), "sha256": file_sha(cc.REFERENCE)},
    }
    # DeepInfra integration: provider, model and endpoint host of the Research client. Empty for NIM, so the settings (and the
    # hashes) of the historical runs do not change; a run with another provider can never resume or match a NIM one.
    body["research"].update(llm_config.manifest_fields())
    mixed = provider_split()
    if mixed:  # a provider other than NIM anywhere: said explicitly (nothing is added for a pure NIM run)
        body["diagnosis"].update({k: v for k, v in mixed["diagnosis"].items() if k != "model"})
        body["providers"] = mixed
    if modes:
        body["research"]["prompt_mode"] = list(modes)
        body["run_args"] = {**RUN_ARGS, "prompt_mode": "per job"}
        body["skills_sha256"] = skills_hashes(modes)
        body["rag"] = SKILL_RAG
    return body


def provider_split() -> dict | None:
    """None for a pure NIM run (the historical settings and hashes). Otherwise the provider, model and host of each agent (the
    Research agent: llm_config; the Diagnosis agent: the shared HTTP client, agents/triage/llm.py), each through
    llm_config.safe_label, and mixed = True when they are not on the same provider (a real run is then refused)."""
    research, diagnosis = llm_config.public_settings(), llm.public()
    if llm_config.manifest_fields() == {} and not llm.manifest_fields():
        return None
    return {"mixed": research["provider"] != diagnosis["provider"], "research": research, "diagnosis": diagnosis}


def providers_note(man: dict) -> dict:
    """What a dry run reports about the providers: the block when there is one, and that a real run is blocked only when mixed."""
    split = man["settings"].get("providers")
    if not split:
        return {}
    return {"providers": split, **({"real_run": "blocked (mixed providers)"} if split.get("mixed") else {})}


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


def plan_skills_jobs(modes=SKILL_MODES, cases=CASES, repetitions: int = REPETITIONS) -> list[dict]:
    """The skills evaluation: repetition by repetition, case by case; the modes of a case run next to each other, the one
    that goes first alternating with the case and the repetition (each mode first as often as the other). The RAG is D in
    every job. Fixed before any call."""
    modes = tuple(modes)
    jobs = []
    for rep in range(1, repetitions + 1):
        for index, case in enumerate(cases):
            shift = (index + rep - 1) % len(modes)
            for mode in modes[shift:] + modes[:shift]:
                jobs.append({"job_id": f"{case}|{mode}|rep{rep}", "order": len(jobs) + 1, "case": case, "config": mode,
                             "prompt_mode": mode, "repetition": rep, **SKILL_RAG})
    return jobs


def prompt_table() -> dict:
    """Per mode, stage and has_candidates: the skills and the SHA-256 of the system prompt (no model call). modular_all is
    checked against the legacy prompt: it is validated only by this offline equivalence."""
    from agents.research import prompts as rp
    table = {"modular_all_equals_legacy": rp.modular_system_prompt().text == rp.SYSTEM_PROMPT, "modes": {}}
    for mode in ("legacy", "modular_all", "conditional", "conditional_procedural"):
        table["modes"][mode] = {}
        for stage in rp.STAGES:
            for has in (False, True):
                text, skills = rp.system_prompt(mode, stage, has)
                table["modes"][mode][f"{stage}|candidates={has}"] = {"skills": list(skills), "chars": len(text), "sha256": sha(text)}
    return table


def control_status(results_dir: Path = RESULTS, modes=SKILL_MODES) -> dict:
    """The control run: its files are local (not versioned); when present, its settings must equal the new ones except for
    the prompt mode, the skill hashes and the RAG note."""
    path = results_dir / f"{CONTROL_RUN}.manifest.json"
    out = {"run_id": CONTROL_RUN, "config": CONTROL_CONFIG, "label": CONTROL_LABEL, "available": path.exists(),
           "interleaved_with_the_new_jobs": False}
    if path.exists():
        old_man = json.loads(path.read_text())
        old, new = old_man["settings"], settings(modes)
        for d in (old, new):
            d["research"].pop("prompt_mode", None)
            d["run_args"].pop("prompt_mode", None)
        new.pop("skills_sha256", None)
        new.pop("rag", None)
        out["settings_equal_but_prompt_mode"] = sha(json.dumps(old, sort_keys=True, default=str)) == sha(json.dumps(new, sort_keys=True, default=str))
        out["jobs"] = sum(j["config"] == CONTROL_CONFIG for j in old_man["jobs"])
    return out


def skills_manifest(jobs: list[dict], modes=SKILL_MODES, results_dir: Path = RESULTS) -> dict:
    body = {"evaluation": "E5 Research skills under the RAG baseline D (conditional, conditional_procedural)", "kind": "skills",
            "rag": SKILL_RAG, "modes": list(modes), "repetitions": REPETITIONS, "cases": CASES,
            "control": control_status(results_dir, modes), "prompts": prompt_table(),
            "settings": settings(modes), "jobs_planned": len(jobs), "jobs": jobs}
    body["jobs_sha256"] = sha(json.dumps(jobs, sort_keys=True))
    body["settings_sha256"] = sha(json.dumps(body["settings"], sort_keys=True, default=str))
    return body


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
        args = {**RUN_ARGS, "prompt_mode": job.get("prompt_mode", "legacy")}
        row = rdc.run_case(job["case"], SimpleNamespace(**args), writer, run_id, variation(job, attempt))
    finally:
        rdc.apply_rag_config(before["extras"], before["findings_budget"])
    planned = {"extras": job["extras"], "findings_budget": job["findings_budget"]}
    return {"job_id": job["job_id"], "order": job["order"], "case": job["case"], "config": job["config"],
            "repetition": job["repetition"], "attempt": attempt, "variation": variation(job, attempt),
            "prompt_mode": args["prompt_mode"], "rag_config_planned": planned, "rag_config_effective": effective,
            "config_ok": effective == planned == row.get("rag_config"),
            "status": "execution_error" if "error" in row else "completed", "seconds": round(time.time() - t0, 1),
            "row": row}


# ---------------------------------------------------------------- run and resume

def read_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run(jobs: list[dict], run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES, limit: int | None = None,
        man: dict | None = None) -> dict:
    """Runs the jobs not completed yet, one at a time, in the planned order. Resumable with the same run id: the plan
    and the settings must be the same. A job that ended with an execution error runs again (new attempt number, so its
    trace records stay apart)."""
    if not run_id.startswith(PREFIX):
        raise ValueError(f"the run id must start with {PREFIX!r}")
    if run_id == CONTROL_RUN:
        raise ValueError("this is the control run: its results are never written to again")
    llm_config.ensure_whole_pipeline_supported()  # a mixed provider run (Research DeepInfra, Diagnosis NIM): no real run, no resume
    man = man or manifest(jobs)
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
    mode = job_record.get("prompt_mode", "legacy")
    envelopes = [e for per_agent in by_round.values() for e in per_agent.values()]
    calls = [c for rec in research_recs for c in rec.get("llm_calls", [])]
    out = {"job_id": job_record["job_id"], "case": case, "config": job_record["config"],
           "repetition": job_record["repetition"], "config_ok": job_record["config_ok"], "prompt_mode": mode,
           # the mode in every trace envelope and in every captured Research call is the job's (a mismatch is flagged)
           "prompt_mode_ok": all(e.get("prompt_mode", mode) == mode for e in envelopes)
           and all(c.get("prompt_mode", mode) == mode for c in calls),
           "skills_used": sorted({k for c in calls for k in c.get("skills", [])})}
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
    # total tokens of the Diagnosis calls: the sum of the rounds, null when any round lacks the count (a result saved before
    # the client returned the usage has none: null, never a zero)
    round_tokens = [((r.get("diagnosis_usage_total") or {}).get("total_tokens") or {}).get("total") for r in rounds]
    diagnosis_tokens = sum(round_tokens) if round_tokens and None not in round_tokens else None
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
        "tokens": diagnosis_tokens, "tokens_note": DIAGNOSIS_TOKENS_NOTE if diagnosis_tokens is None else None,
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


def compare(cells: dict, cases=CASES, comparisons=COMPARISONS) -> list[dict]:
    """For each pair (X, Y) and metric: per case, the difference of the means Y - X; how many cases improve, tie and
    regress (by the metric's direction), and the mean difference over the cases where both exist."""
    out = []
    for x, y, label in comparisons:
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


def read_manifest(run_id: str, results_dir: Path = RESULTS) -> dict:
    path = results_dir / f"{run_id}.manifest.json"
    return json.loads(path.read_text()) if path.exists() else {}


def control_jobs(results_dir: Path = RESULTS, traces_dir: Path = TRACES) -> list[tuple[dict, list[dict]]]:
    """The control of the skills evaluation: the completed D jobs of the finished run, relabelled "legacy" (job ids, config
    and prompt mode), each with the trace records of its own run. Read only: nothing is written to that run."""
    done = latest_completed(read_results(results_dir / f"{CONTROL_RUN}.jsonl"))
    records = load_traces(CONTROL_RUN, traces_dir)
    if not done:
        raise ValueError(f"the control run {CONTROL_RUN} is not in {results_dir} / {traces_dir} (local files, not versioned)")
    out = []
    for r in sorted(done.values(), key=lambda r: r["order"]):
        if r["config"] == CONTROL_CONFIG:
            out.append(({**r, "job_id": f"{r['case']}|{CONTROL_LABEL}|rep{r['repetition']}", "config": CONTROL_LABEL,
                         "prompt_mode": "legacy", "control": True}, records))
    return out


def expected_budget(config: str) -> str:
    return CONFIGS.get(config, SKILL_RAG)["findings_budget"]  # the skills runs and their control are all RAG D


def metrics(run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES) -> dict:
    """Automatic metrics of a run. A skills run (manifest kind "skills") is measured together with its control: the D jobs of
    the finished run, relabelled "legacy"; the comparisons are then legacy x each mode."""
    skills = read_manifest(run_id, results_dir).get("kind") == "skills"
    results = read_results(results_dir / f"{run_id}.jsonl")
    done = latest_completed(results)
    records = load_traces(run_id, traces_dir)
    reference = json.loads(cc.REFERENCE.read_text())
    per_job = [job_metrics(r, records, reference) for r in sorted(done.values(), key=lambda r: r["order"])]
    if skills:
        per_job += [job_metrics(r, recs, reference) for r, recs in control_jobs(results_dir, traces_dir)]
    cells = aggregate(per_job)
    body = {"run_id": run_id, "kind": "skills" if skills else "rag", "jobs_completed": len(done), "attempts": len(results),
            "execution_errors": sum(r["status"] == "execution_error" for r in results),
            "config_problems": [m["job_id"] for m in per_job if not m["config_ok"] or not m["prompt_mode_ok"]
                                or any(c and c["budget_in_trace"] != expected_budget(m["config"]) for c in m["context"].values())],
            "unit_note": "cases are the unit: the repetitions are averaged per case x configuration; jobs are not independent observations",
            "per_job": per_job, "per_case_config": cells,
            "comparisons": compare(cells, comparisons=SKILL_COMPARISONS if skills else COMPARISONS)}
    if skills:
        body["control"] = {"run_id": CONTROL_RUN, "jobs": sum(m["config"] == CONTROL_LABEL for m in per_job),
                           "interleaved_with_the_new_jobs": False}
    (results_dir / f"{run_id}.metrics.json").write_text(json.dumps(body, indent=1))
    return body


# ---------------------------------------------------------------- blind review (the 4B.2 format)

def build_blind(run_id: str, results_dir: Path = RESULTS, traces_dir: Path = TRACES) -> dict:
    """Blind review material in the protected directory, as in 4B.2: one item per completed job, shuffled in an order
    fixed by the run id, without the configuration; the key is a separate file. Each item has the current incident,
    the findings text delivered in the last Diagnosis round and the final answer, plus the empty 4B.2 rubric."""
    done = latest_completed(read_results(results_dir / f"{run_id}.jsonl"))
    records = load_traces(run_id, traces_dir)
    items = [(r, records) for r in sorted(done.values(), key=lambda r: r["order"])]
    if read_manifest(run_id, results_dir).get("kind") == "skills":  # the control goes into the same blind pass (one judge session)
        items += control_jobs(results_dir, traces_dir)
    random.Random(sha(run_id)).shuffle(items)
    blind_dir = traces_dir / run_id / "blind"
    blind_dir.mkdir(exist_ok=True)
    packet, key = [], {}
    for n, (r, records) in enumerate(items, 1):
        bid = f"I{n:02d}"
        row = r["row"]
        by_round = _round_records(records, r)
        last = max(by_round)
        rendered = ((by_round[last].get("diagnosis") or {}).get("record", {}).get("findings_text") or {}).get("rendered") or {}
        key[bid] = {"job_id": r["job_id"], "config": r["config"], "repetition": r["repetition"], "attempt": r["attempt"],
                    **({"prompt_mode": r["prompt_mode"]} if "prompt_mode" in r else {})}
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
            "manifest": str(out), **providers_note(man)}


def dry_run_skills(modes=SKILL_MODES, results_dir: Path = RESULTS) -> dict:
    """No model call, no search: the cases and saved Triage outputs, the RAG D in effect, the prompt table (modular_all =
    legacy), the control files, and the plan of 16 jobs per mode; writes the dry-run manifest."""
    check_cases()
    before = rdc.rag_config()
    try:
        applied = rdc.apply_rag_config(SKILL_RAG["extras"], SKILL_RAG["findings_budget"])
    finally:
        rdc.apply_rag_config(before["extras"], before["findings_budget"])
    jobs = plan_skills_jobs(modes)
    man = skills_manifest(jobs, modes, results_dir)
    out = results_dir / f"{SKILLS_PREFIX}_dryrun_manifest_{datetime.now():%Y-%m-%d}.json"
    out.write_text(json.dumps(man, indent=1, default=str))
    return {"jobs": len(jobs), "jobs_per_mode": {m: sum(j["prompt_mode"] == m for j in jobs) for m in modes},
            "rag_applied": applied, "defaults_are_D": before == SKILL_RAG, "restored": rdc.rag_config() == before,
            "modular_all_equals_legacy": man["prompts"]["modular_all_equals_legacy"], "control": man["control"],
            "skills_files_hashed": {m: len(v) for m, v in man["settings"]["skills_sha256"].items()},
            "first_position_per_mode": {m: sum(j["prompt_mode"] == m for j in jobs[::len(modes)]) for m in modes},
            "jobs_sha256": man["jobs_sha256"], "settings_sha256": man["settings_sha256"], "manifest": str(out),
            **providers_note(man)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="plan and check; no model call")
    mode.add_argument("--run", action="store_true", help="run (or resume) the 64 jobs: calls the LLM")
    mode.add_argument("--metrics", action="store_true", help="automatic metrics of a run (no model call)")
    mode.add_argument("--build-blind", action="store_true", help="blind review material of a run (no model call)")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--limit", type=int, default=None, help="--run: at most N jobs in this session")
    ap.add_argument("--skills", action="store_true", help="--dry-run/--run: the Research skills evaluation (RAG fixed at D)")
    ap.add_argument("--prompt-modes", default=",".join(SKILL_MODES), help="--skills: the modes to run (default both)")
    a = ap.parse_args()
    modes = tuple(m for m in a.prompt_modes.split(",") if m)
    if a.skills and (not modes or any(m not in SKILL_MODES for m in modes)):
        print(f"error: --prompt-modes must be some of {SKILL_MODES}", file=sys.stderr)
        return 2
    if a.dry_run:
        print(json.dumps(dry_run_skills(modes) if a.skills else dry_run(), indent=1))
        return 0
    if a.run and a.skills:
        check_cases()
        run_id = a.run_id or f"{SKILLS_PREFIX}_{datetime.now():%Y-%m-%d}"
        if not run_id.startswith(SKILLS_PREFIX):
            print(f"error: a skills run id must start with {SKILLS_PREFIX!r}", file=sys.stderr)
            return 2
        jobs = plan_skills_jobs(modes)
        print(json.dumps(run(jobs, run_id, limit=a.limit, man=skills_manifest(jobs, modes)), indent=1))
        return 0
    if a.run:
        check_cases()
        run_id = a.run_id or f"{PREFIX}_{datetime.now():%Y-%m-%d}"
        if run_id.startswith(SKILLS_PREFIX):
            print("error: this id is for the skills evaluation; use --skills", file=sys.stderr)
            return 2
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
