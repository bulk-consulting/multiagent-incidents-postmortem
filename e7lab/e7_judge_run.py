"""E3: the pilot's entry point. Judges the cases of runs that e7_run.py already produced (E1) and verified (E2), in a process of its own.

    python -I -B e7lab/e7_judge_run.py --pair RESULTS.json,OBSERVATIONS.json [--pair ...] --target <evaluated worktree> [--cases A,B] [--rubrics J1,J2]
                                       [--config judge.json --run --out-root DIR --prefix NAME [--salt S]]

Without --run nothing is called and nothing is written: it prints the PLAN (per case and rubric: ready, or not judged with the E2's reason code,
and the size of each packet). With --run it needs --config (an explicit JudgeConfig as JSON: provider, model and endpoint are never
defaulted, there is no fallback to another model or provider), --out-root (outside the evaluated worktree) and --prefix; the key is read by the
client from the environment variable or the file the configuration NAMES (never from a .env of the project).

Each --pair is ONE run of e7_run.py `cases` (its results file and its observations file, same run id; one start mode; Portuguese cases run
with --pt-analyst in their own run, so in their own pair). Inputs are read only; they are hashed into the provenance. This process imports nothing
of the evaluated system (agents, rag, api): the worktree is only READ, for the causal references and a development case's historical root cause
and for its commit. Both files of a pair must come from the explicit --target (the commit of the results and the worktree of the observations are
checked against it), and no run or execution may appear twice: all of it is refused BEFORE any call.

Reproducing a pilot: the same input files, the same configuration, the same salt (kept in the blind key file) give the same packets, packet ids and
prompts (their hashes are in the records); the Judge's answers are what may vary, so a second pass is a second invocation with the same inputs and
another --prefix. Exit codes: 0 done, 2 refused (usage or input problem; nothing was called).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import subprocess
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB))
import e7_cases  # noqa: E402
import e7_judge as ej  # noqa: E402
import e7_judge_metrics as jm  # noqa: E402
import e7_metrics as mt  # noqa: E402
import e7_packets as pk  # noqa: E402


class Refused(Exception):
    pass


def _read(path: str) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    try:
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    except ValueError:
        raise Refused(f"{path} is not valid JSON") from None


def target_commit(target: Path) -> str:
    """The evaluated worktree's HEAD, read only (git rev-parse): what the runner recorded as `commit` when it ran the cases."""
    done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=target, capture_output=True, text=True)
    commit = done.stdout.strip()
    if done.returncode != 0 or not commit:
        raise Refused(f"the commit of the target could not be read: {target}")
    return commit


def load_items(pairs: list[str], specs: dict, only_cases: set | None, target: Path) -> tuple[list[dict], list[dict]]:
    """The items to judge and the provenance of the inputs. A pair whose two files are not of the same run is refused here, and so is a pair
    that does not come from `target` (the results' commit, the observations' worktree), a run that appears twice and an execution that would
    be judged twice; every case is additionally verified by the E2 association when its packet is built."""
    items, inputs, runs = [], [], set()
    commit = target_commit(target)
    for pair in pairs:
        names = pair.split(",")
        if len(names) != 2:
            raise Refused(f"--pair must be RESULTS.json,OBSERVATIONS.json (got {pair!r})")
        results, results_sha = _read(names[0])
        observations, obs_sha = _read(names[1])
        run_id = (results.get("run") or {}).get("run_id")
        if not run_id or observations.get("run_id") != run_id:
            raise Refused(f"{pair}: the results and the observations are not of the same run")
        if run_id in runs:
            raise Refused(f"{pair}: run {run_id} is already in another --pair (the same run twice would duplicate every judgment)")
        runs.add(run_id)
        if results.get("commit") != commit:
            raise Refused(f"{pair}: the results come from commit {results.get('commit')!r}, the target is at {commit}")
        observed = observations.get("target")
        if not isinstance(observed, str) or Path(observed).resolve() != target:
            raise Refused(f"{pair}: the observations come from another worktree than the target")
        inputs.append({"results": Path(names[0]).name, "results_sha256": results_sha, "observations": Path(names[1]).name,
                       "observations_sha256": obs_sha, "run_id": run_id, "start": results.get("start")})
        for case_id in results.get("cases") or []:
            if only_cases is not None and case_id not in only_cases:
                continue
            if case_id not in specs:
                raise Refused(f"{pair}: case {case_id} is not one of the lab's cases (development or reserved)")
            items.append({"spec": specs[case_id], "start": results["start"], "results": results, "observations": observations})
    if not items:
        raise Refused("no case to judge")
    try:
        ej.check_items(items)
    except ValueError as error:
        raise Refused(str(error)) from None
    return items, inputs


def plan(items: list[dict], references: dict, target_root, rubrics, salt: str) -> list[dict]:
    """What a run would do, with no client: per case and rubric, ready (and the packet size) or not judged (E2 status and reason code)."""
    out = []
    for it in items:
        for rubric in rubrics:
            row = {"case_id": it["spec"]["case_id"], "start": it["start"], "rubric": rubric}
            try:
                packet, _ = pk.build(rubric, it["spec"], it["start"], it["results"], it["observations"], references, target_root=target_root, salt=salt)
                row.update(status="ready", packet_chars=len(pk.canonical(packet)))
            except pk.NotJudged as why:
                row.update(status=why.status, reason_code=why.reason_code)
            out.append(row)
    return out


def preflight_output(out_root, target: Path, prefix: str) -> None:
    """Checked BEFORE any call (a call costs money), with the very rules of the write (e7_isolation.destination, the one safe_write_json
    applies to each of the three files): the output folder exists, is not a link, is outside the evaluated worktree; every file name of the
    prefix is relative, stays inside the folder, has its folder and does not exist yet (nothing is ever overwritten)."""
    import e7_isolation
    try:
        for name in ("packets", "blind_key", "records"):
            e7_isolation.destination(out_root, f"{prefix}.{name}.json", [target])
    except e7_isolation.WriteRefused as error:
        raise Refused(f"--out-root / --prefix: {error}") from None


def _lab_commit() -> str | None:
    done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=LAB, capture_output=True, text=True)
    return done.stdout.strip() or None if done.returncode == 0 else None


def main(argv=None, client=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pair", action="append", required=True)
    ap.add_argument("--target", required=True, help="the evaluated worktree, read only")
    ap.add_argument("--cases", default="")
    ap.add_argument("--rubrics", default=",".join(mt.RUBRICS))
    ap.add_argument("--run", action="store_true", help="really call the Judge (otherwise only the plan is printed)")
    ap.add_argument("--config")
    ap.add_argument("--out-root")
    ap.add_argument("--prefix")
    ap.add_argument("--salt", help="the blinding salt (default: a fresh random one, recorded in the blind key file)")
    args = ap.parse_args(argv)
    try:
        rubrics = tuple(r for r in args.rubrics.split(",") if r)
        if not rubrics or set(rubrics) - set(mt.RUBRICS):
            raise Refused(f"--rubrics must be among {mt.RUBRICS}")
        if len(rubrics) != len(set(rubrics)):
            raise Refused(f"--rubrics repeats a rubric ({','.join(rubrics)}): every case would be judged twice")
        target = Path(args.target).resolve()
        specs = {c["case_id"]: c for c in [*e7_cases.load_development(), *e7_cases.load_reserved()]}
        items, inputs = load_items(args.pair, specs, {c for c in args.cases.split(",") if c} or None, target)
        references = e7_cases.references_by_incident(target)
        salt = args.salt or secrets.token_hex(16)
        if not args.run:
            rows = plan(items, references, target, rubrics, salt)
            print(json.dumps({"mode": "plan", "calls": 0, "written": [], "items": rows}, indent=1))
            return 0
        if not (args.config and args.out_root and args.prefix):
            raise Refused("--run needs --config, --out-root and --prefix")
        config = ej.JudgeConfig.from_dict(_read(args.config)[0])
        preflight_output(args.out_root, target, args.prefix)
    except (Refused, ValueError, OSError, KeyError) as error:
        print(f"e7_judge_run: refused: {error}", file=sys.stderr)
        return 2
    client = client or ej.OpenAICompatibleClient(config)
    try:
        batch = ej.judge_batch(items, references, client, config, target_root=target, salt=salt, rubrics=rubrics)
    except ValueError as error:  # the identity check (before any call) or the final reconciliation of packets, key and records
        print(f"e7_judge_run: refused: {error}", file=sys.stderr)
        return 2
    batch["provenance"] = {"lab_commit": _lab_commit(), "rubrics_sha256": pk.sha256_text(pk.canonical(pk.rubrics_spec())),
                           "rubric_version": pk.rubrics_spec()["version"], "inputs": inputs, "rubrics": list(rubrics),
                           "cases": sorted({i["spec"]["case_id"] for i in items}), "target": str(target)}
    batch["summary"] = jm.aggregate_groups(batch["records"])
    try:
        written = ej.write_batch(batch, args.out_root, [target], args.prefix, secrets=ej.client_secrets(client))
    except Exception as error:  # noqa: BLE001 - the refusal of the write guard, nothing else is caught
        print(f"e7_judge_run: write refused: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"mode": "run", "written": [Path(w).name for w in written], "records": len(batch["records"]),
                      "status_counts": {s: sum(r["status"] == s for r in batch["records"]) for s in ej.STATUSES}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
