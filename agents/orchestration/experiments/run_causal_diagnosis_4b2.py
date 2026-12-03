"""
Benchmark level 4B.2: does the formatting C of level 4B.1 change the hypotheses of the Diagnosis agent?

The 10 frozen rounds (8 incidents) of level 4B.1, variants A (current formatting) and C (dynamic budget), 3 repetitions
each: 60 Diagnosis evaluations, run one at a time, in a fixed interleaved order. The only experimental variable is the
findings text: the same model, system prompt, description, triage, findings and chunks (same order), round, previous
requests, model settings, validation, confidence and routing rules (agents/diagnosis/agent.run_agent is used as is).

Rounds 2 are replays conditional on the frozen history of the captured run; they are not new investigations. When the
Diagnosis asks for refine_search, the decision is recorded and nothing else runs (no search, no Research agent).

How the variant text gets in, without changing any agent file: during one evaluation, and only in this process,
agents.diagnosis.agent.user_message is replaced by a function that checks its arguments are the frozen ones and returns
the captured user-message prefix + the variant findings text; agents.diagnosis.agent.chat is wrapped to hash the
messages really passed to the client (the call itself goes to the original client). Both are restored in a finally.

Outputs (run id = causal_diagnosis_4b2_<date>):
    results/<run id>.manifest.json   the 60 jobs (ids, hashes, settings), no text
    results/<run id>.jsonl           one structured record per evaluation (no prompt, no model text: ids, flags,
                                     confidences, counts, hashes, times); used to resume
    context_traces/<run id>/         protected, not versioned: the model answers and correction messages (TraceWriter)
    context_traces/<run id>/blind/   material for the blind review (variant hidden; the key is a separate file)

Usage (from the repository root; the database is read only, to rebuild the frozen findings):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_causal_diagnosis_4b2.py --dry-run
    multiagent_env/bin/python -I agents/orchestration/experiments/run_causal_diagnosis_4b2.py --run [--run-id ID]  # resumes ID
    multiagent_env/bin/python -I agents/orchestration/experiments/run_causal_diagnosis_4b2.py --build-blind --run-id ID
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.diagnosis import prompts as dp  # noqa: E402
from agents.diagnosis.schema import parse_diagnosis_answer  # noqa: E402
from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.orchestration.experiments import causal_format_4b1 as fb  # noqa: E402
from agents.orchestration.state import MAX_RESEARCH_ROUNDS  # noqa: E402
from agents.shared import llm_config  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402
from agents.triage import llm  # noqa: E402

RESULTS_4B1 = HERE / "results" / "causal_format_4b1_2026-12-01.json"
VARIANTS = ("A", "C")
REPETITIONS = 3
EXPECTED_SETTINGS = {"max_tokens": 4096, "temperature": 0, "options": {"chat_template_kwargs": {"enable_thinking": False}}}
TOKENS_NOTE = "null: the shared LLM client returns only the message (usage dropped); not estimated"
DONE = ("completed", "no_valid_answer")  # results of the experiment; execution errors are retried on resume


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def settings() -> dict:
    # llm.manifest_fields(): empty for NIM (the historical settings and hashes stay), provider and host for another provider
    return {"model": llm_config.safe_label("model", llm.MODEL), "max_tokens": diagnosis.MAX_TOKENS, "temperature": diagnosis.TEMPERATURE,
            "options": diagnosis.LLM_OPTIONS, "max_turns": diagnosis.MAX_TURNS, **llm.manifest_fields()}


# ---------------------------------------------------------------- frozen rounds and contexts

def prepare_rounds(corpus, results_4b1: dict, traces_dir: Path = fb.TRACES) -> list[dict]:
    """The 10 frozen rounds with the A and C user messages, every hash checked against the capture and level 4B.1.
    Raises on any difference: no call is made with a context that is not exactly the expected one."""
    expected = {(r["case"], r["research_round"]): r for r in results_4b1["rounds"]}
    current = settings()
    if {k: current[k] for k in EXPECTED_SETTINGS} != EXPECTED_SETTINGS:
        raise ValueError(f"Diagnosis settings differ from the expected ones: {current}")
    rounds = []
    for d in sorted(traces_dir.glob("diagnosis_cases_*")):
        records, summary, problems = cc.load_trace(next(d.glob("*.jsonl")))
        if problems or summary is None:
            raise ValueError(f"{d.name}: trace integrity {problems or 'no summary'}")
        rows = {r["case"]: r for r in json.loads((fb.RESULTS / f"{d.name}.json").read_text())}
        for case in dict.fromkeys(r["case"] for r in records):
            for rnd in sorted({r["research_round"] for r in records if r["case"] == case}):
                sel = cc.select_records(records, case, rnd)
                row = rows[case]
                findings, replay = fb.reconstruct(sel, row, corpus)  # raises if the 3 captured hashes do not match
                captured_settings = sel["diagnosis"]["record"]["model_settings"]
                if {k: captured_settings[k] for k in ("max_tokens", "temperature", "options")} != {k: current[k] for k in ("max_tokens", "temperature", "options")}:
                    raise ValueError(f"{case} r{rnd}: captured model settings {captured_settings} differ from the current ones")
                text_a, shown_a = fb.render(findings)
                n = fb.presented_count(findings, shown_a, text_a)
                limits, _ = fb.distribute_c(findings, n)
                text_c, _ = fb.render(findings, limits, presented=n)
                ref = expected.get((case, rnd))
                if ref is None or sha(text_a) != ref["variants"]["A"]["findings_text_sha256"] or sha(text_c) != ref["variants"]["C"]["findings_text_sha256"]:
                    raise ValueError(f"{case} r{rnd}: A or C findings text differs from level 4B.1")
                requests = [row["rounds"][rnd - 1]["request"]] if row["rounds"][rnd - 1]["request"] else []
                args = (row["description"], row["triage"], findings, rnd, MAX_RESEARCH_ROUNDS, requests)
                user_a = dp.user_message(*args)
                if sha(user_a) != replay["captured"]["user_message"] or not user_a.endswith(text_a):
                    raise ValueError(f"{case} r{rnd}: A user message differs from the captured one")
                prefix = user_a[:len(user_a) - len(text_a)]
                contexts = {}
                for variant, text in (("A", text_a), ("C", text_c)):
                    user = prefix + text
                    contexts[variant] = {"findings_text": text, "user": user, "findings_text_sha256": sha(text),
                                         "user_sha256": sha(user), "findings_text_chars": len(text), "user_chars": len(user)}
                rounds.append({"case": case, "research_round": rnd, "source_run": sel["research"]["run_id"],
                               "variation": sel["research"]["variation"], "args": args, "prefix_sha256": sha(prefix),
                               "system_sha256": replay["captured"]["system_prompt"], "contexts": contexts,
                               "finding_ids": [f["post_mortem_id"] for f in findings],
                               "deepened_ids": [f["post_mortem_id"] for f in findings if f.get("deepened")],
                               "presented_ids": [f["post_mortem_id"] for f in findings[:n]]})
    return rounds


def plan_jobs(rounds: list[dict], repetitions: int = REPETITIONS) -> list[dict]:
    """Repetition by repetition, round by round (the order of the traces), A and C next to each other; which comes
    first alternates with the round index and the repetition. Fixed before any call."""
    jobs = []
    for rep in range(1, repetitions + 1):
        for index, rnd in enumerate(rounds):
            order = VARIANTS if (index + rep) % 2 else VARIANTS[::-1]
            for variant in order:
                ctx = rnd["contexts"][variant]
                jobs.append({"job_id": f"{rnd['case']}|r{rnd['research_round']}|{variant}|rep{rep}", "order": len(jobs) + 1,
                             "case": rnd["case"], "research_round": rnd["research_round"], "variant": variant, "repetition": rep,
                             "source_run": rnd["source_run"], "findings_text_sha256": ctx["findings_text_sha256"],
                             "user_sha256": ctx["user_sha256"], "prefix_sha256": rnd["prefix_sha256"],
                             "system_sha256": rnd["system_sha256"], "findings_text_chars": ctx["findings_text_chars"],
                             "user_chars": ctx["user_chars"]})
    return jobs


def manifest(rounds: list[dict], jobs: list[dict]) -> dict:
    body = {"benchmark": "4B.2 Diagnosis A x C (frozen findings, replay)", "settings": settings(),
            "repetitions": REPETITIONS, "variants": list(VARIANTS), "jobs_planned": len(jobs),
            "level_4b1": {"path": str(RESULTS_4B1.relative_to(ROOT)), "sha256": hashlib.sha256(RESULTS_4B1.read_bytes()).hexdigest()},
            "rounds": [{"case": r["case"], "research_round": r["research_round"], "source_run": r["source_run"],
                        "prefix_sha256": r["prefix_sha256"], "system_sha256": r["system_sha256"],
                        "finding_ids": r["finding_ids"], "deepened_ids": r["deepened_ids"], "presented_ids": r["presented_ids"],
                        **{f"{v}_findings_text_sha256": r["contexts"][v]["findings_text_sha256"] for v in VARIANTS},
                        **{f"{v}_user_sha256": r["contexts"][v]["user_sha256"] for v in VARIANTS},
                        **{f"{v}_user_chars": r["contexts"][v]["user_chars"] for v in VARIANTS}} for r in rounds],
            "jobs": jobs}
    body["jobs_sha256"] = sha(json.dumps(jobs, sort_keys=True))
    return body


# ---------------------------------------------------------------- one evaluation

def run_job(rnd: dict, job: dict, client=None) -> tuple[dict, dict]:
    """One Diagnosis evaluation through agents.diagnosis.agent.run_agent. Returns (structured record without text,
    protected record with the answers). client replaces the real LLM client (tests); None = the real one."""
    ctx = rnd["contexts"][job["variant"]]
    frozen = rnd["args"]
    sent, metas = [], []
    original_um, original_chat = diagnosis.user_message, diagnosis.chat
    target = client or original_chat

    def frozen_user_message(description, triage, findings, research_round, max_rounds, previous_requests):
        if (description, triage, research_round, max_rounds, previous_requests) != (frozen[0], frozen[1], frozen[3], frozen[4], frozen[5]) \
                or findings is not frozen[2]:
            raise AssertionError("run_agent was called with other arguments than the frozen ones")
        return ctx["user"]

    def recording_chat(messages, **kwargs):
        sent.append({"n_messages": len(messages), "system_sha256": sha(messages[0]["content"]),
                     "user_sha256": sha(messages[1]["content"]), "kwargs": kwargs})
        reply = target(messages, **kwargs)
        metas.append(llm.call_meta(reply))  # None for a fake client that returns a plain dict
        return reply

    status, result, messages, error_type, error_text = None, None, [], None, None
    start = time.time()
    diagnosis.user_message, diagnosis.chat = frozen_user_message, recording_chat
    try:
        result, messages = diagnosis.run_agent(*frozen, prompt_mode="legacy")  # the baseline stays legacy
        status = "completed"
    except AssertionError:
        raise
    except RuntimeError as error:
        if getattr(error, "messages", None) is not None:
            status, messages = "no_valid_answer", error.messages
        else:
            status, error_type, error_text = "execution_error", type(error).__name__, str(error)
    except Exception as error:  # noqa: BLE001 - recorded, retried on resume, never scored
        status, error_type, error_text = "execution_error", type(error).__name__, str(error)
    finally:
        diagnosis.user_message, diagnosis.chat = original_um, original_chat
    seconds = round(time.time() - start, 1)
    expected_kwargs = {"max_tokens": diagnosis.MAX_TOKENS, "temperature": diagnosis.TEMPERATURE, **diagnosis.LLM_OPTIONS}
    sent_ok = bool(sent) and all(s["system_sha256"] == rnd["system_sha256"] and s["user_sha256"] == ctx["user_sha256"]
                                 and s["kwargs"] == expected_kwargs for s in sent)
    if sent and not sent_ok:
        raise AssertionError(f"{job['job_id']}: the messages or settings passed to the client are not the expected ones")
    tokens = llm.summarize_calls(metas)["total_tokens"]["total"]  # null when any call has no count
    replies = [m["content"] for m in messages if m["role"] == "assistant"]
    corrections = [m["content"] for m in messages[2:] if m["role"] == "user"]
    structured = {"job_id": job["job_id"], "order": job["order"], "case": job["case"], "research_round": job["research_round"],
                  "variant": job["variant"], "repetition": job["repetition"], "status": status, "seconds": seconds,
                  "client_calls": len(sent), "messages_verified": sent_ok, "validation_errors": len(corrections),
                  "findings_text_sha256": ctx["findings_text_sha256"], "user_sha256": ctx["user_sha256"],
                  "user_chars": ctx["user_chars"], "findings_text_chars": ctx["findings_text_chars"],
                  "settings": settings(), "tokens": tokens, "tokens_note": TOKENS_NOTE if tokens is None else None,
                  "diagnosis_usage_total": llm.summarize_calls(metas),
                  "finding_ids": rnd["finding_ids"], "deepened_ids": rnd["deepened_ids"], "presented_ids": rnd["presented_ids"],
                  "replies_sha256": [sha(r) for r in replies], "error_type": error_type, "finished_at": datetime.now().isoformat(timespec="seconds")}
    if result is not None:
        try:
            draft_conf = [h.confidence for h in parse_diagnosis_answer(replies[-1]).hypotheses]
        except Exception:  # noqa: BLE001
            draft_conf = None
        cited = sorted({i for h in result.hypotheses for i in h.based_on})
        structured.update({
            "hypotheses": [{"rank": k + 1, "based_on": h.based_on, "confidence_model": (draft_conf or [None] * 9)[k] if draft_conf else None,
                            "confidence_final": h.confidence, "same_trigger": h.same_trigger, "same_component": h.same_component,
                            "same_mechanism": h.same_mechanism, "cause_sha256": sha(h.cause), "cause_chars": len(h.cause)}
                           for k, h in enumerate(result.hypotheses)],
            "cited_ids": cited, "cited_not_presented": [i for i in cited if i not in rnd["presented_ids"]],
            "expected_incident_cited": job["case"] in cited,
            "evidence_sufficient": result.evidence_sufficient, "next_step": result.next_step,
            "refine_requested": result.next_step == "refine_search", "search_request_chars": len(result.search_request or ""),
            "questions_for_analyst": len(result.questions_for_analyst or []), "gaps": len(result.gaps or [])})
    protected = {"job_id": job["job_id"], "variant": job["variant"], "status": status, "replies": replies,
                 "corrections": corrections, "error_text": error_text,
                 "result": result.model_dump() if result is not None else None}
    return structured, protected


# ---------------------------------------------------------------- run, resume, blind material

def completed_jobs(results_path: Path) -> set[str]:
    if not results_path.exists():
        return set()
    return {json.loads(line)["job_id"] for line in results_path.read_text().splitlines() if line.strip()
            and json.loads(line)["status"] in DONE}


def run(rounds, jobs, run_id: str, client=None, results_dir: Path = fb.RESULTS, traces_dir: Path = fb.TRACES, limit: int | None = None) -> dict:
    """Runs the jobs not done yet, one at a time, in the planned order. Resumable with the same run id: the manifest
    must be the same plan (same jobs hash)."""
    man = manifest(rounds, jobs)
    man_path, results_path = results_dir / f"{run_id}.manifest.json", results_dir / f"{run_id}.jsonl"
    if man_path.exists():
        if json.loads(man_path.read_text())["jobs_sha256"] != man["jobs_sha256"]:
            raise ValueError(f"{man_path} is another plan; use a new run id")
    else:
        man_path.write_text(json.dumps(man, indent=1))
    done = completed_jobs(results_path)
    session = len(list((traces_dir / run_id).glob(f"{run_id}_s*.jsonl"))) + 1 if (traces_dir / run_id).exists() else 1
    writer = ct.TraceWriter(traces_dir / run_id, f"{run_id}_s{session}")
    by_round = {(r["case"], r["research_round"]): r for r in rounds}
    ran = 0
    for job in jobs:
        if job["job_id"] in done or (limit is not None and ran >= limit):
            continue
        structured, protected = run_job(by_round[(job["case"], job["research_round"])], job, client)
        line = writer.write({"run_id": run_id, "agent": "diagnosis_4b2", **protected})
        structured["protected_record"] = {"file": writer.path.name, "line": line, "persisted": line is not None}
        with results_path.open("a") as f:
            f.write(json.dumps(structured) + "\n")
        ran += 1
        print(f"{job['order']:2}/{len(jobs)} {job['job_id']:22} {structured['status']:15} {structured['seconds']:6}s "
              f"next={structured.get('next_step')} conf={[h['confidence_final'] for h in structured.get('hypotheses', [])]}", flush=True)
    summary = writer.finish()
    return {"ran": ran, "done_before": len(done), "results": str(results_path), "protected": summary}


def build_blind(run_id: str, rounds, results_dir: Path = fb.RESULTS, traces_dir: Path = fb.TRACES) -> dict:
    """Blind review material in the protected directory: one item per completed evaluation, in a shuffled order fixed by
    the run id, without the variant; the key (blind id -> job) is a separate file. Each item has the current incident,
    the context actually delivered in that job and the answer, plus an empty rubric form (main hypothesis and set)."""
    results = [json.loads(line) for line in (results_dir / f"{run_id}.jsonl").read_text().splitlines() if line.strip()]
    latest = {}
    for r in results:
        latest[r["job_id"]] = r
    protected = {}
    for path in sorted((traces_dir / run_id).glob(f"{run_id}_s*.jsonl")):
        for line in path.read_text().splitlines():
            rec = json.loads(line)
            protected[rec["job_id"]] = rec
    by_round = {(r["case"], r["research_round"]): r for r in rounds}
    items = [r for r in latest.values() if r["status"] in DONE]
    random.Random(sha(run_id)).shuffle(items)
    blind_dir = traces_dir / run_id / "blind"
    blind_dir.mkdir(exist_ok=True)
    dims = ["historical_cause_compatibility", "grounding_in_delivered_evidence", "current_incident_compatibility",
            "uncertainty_acknowledged", "unsupported_claims"]
    packet, key = [], {}
    for n, r in enumerate(items, 1):
        bid = f"B{n:02d}"
        rnd = by_round[(r["case"], r["research_round"])]
        key[bid] = {"job_id": r["job_id"], "variant": r["variant"], "repetition": r["repetition"]}
        packet.append({"blind_id": bid, "case": r["case"], "research_round": r["research_round"],
                       "current_incident": {"description": rnd["args"][0], "triage": rnd["args"][1], "previous_requests": rnd["args"][5]},
                       "delivered_findings_text": rnd["contexts"][r["variant"]]["findings_text"],
                       "answer": (protected.get(r["job_id"]) or {}).get("result"), "status": r["status"],
                       "rubric": {"main_hypothesis": {d: None for d in dims}, "hypothesis_set": {d: None for d in dims}, "notes": ""}})
    (blind_dir / "blind_packet.json").write_text(json.dumps(packet, ensure_ascii=False, indent=1))
    (blind_dir / "blind_key.json").write_text(json.dumps(key, indent=1))
    for p in (blind_dir / "blind_packet.json", blind_dir / "blind_key.json"):
        p.chmod(0o600)
    return {"items": len(packet), "packet": str(blind_dir / "blind_packet.json"), "key": str(blind_dir / "blind_key.json")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="prepare and check the 60 jobs; no model call")
    mode.add_argument("--run", action="store_true", help="run the evaluations not done yet (calls the LLM)")
    mode.add_argument("--build-blind", action="store_true", help="build the blind review material of a run")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--manifest-out", type=Path, default=None, help="dry run: where to write the manifest (no text)")
    a = ap.parse_args()
    rounds = prepare_rounds(fb.Corpus(), json.loads(RESULTS_4B1.read_text()))
    jobs = plan_jobs(rounds)
    if a.dry_run:
        man = manifest(rounds, jobs)
        print(f"dry run: {len(rounds)} rounds, {len(jobs)} jobs, settings {man['settings']}, jobs sha256 {man['jobs_sha256'][:16]}")
        for j in jobs:
            print(f"  {j['order']:2} {j['job_id']:22} findings {j['findings_text_sha256'][:12]} user {j['user_sha256'][:12]} chars {j['user_chars']}")
        if a.manifest_out:
            a.manifest_out.write_text(json.dumps(man, indent=1))
            print(f"manifest: {a.manifest_out}")
        return 0
    run_id = a.run_id or f"causal_diagnosis_4b2_{datetime.now():%Y-%m-%d_%H%M%S}"
    if a.build_blind:
        if not a.run_id:
            print("error: --build-blind needs --run-id", file=sys.stderr)
            return 2
        print(build_blind(run_id, rounds))
        return 0
    print(f"run id: {run_id} (resume with --run --run-id {run_id})")
    print(run(rounds, jobs, run_id))
    return 0


if __name__ == "__main__":
    sys.exit(main())
