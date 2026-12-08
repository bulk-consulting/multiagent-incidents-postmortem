"""Entry point of the E7 lab inside the process that imports the evaluated system. Run it only through e7_launch.py:

    <venv python> -I -B e7lab/e7_run.py --target <worktree> <mode> ...      (cwd = the target)

-I (no PYTHON* variables, no script directory, no user site) and -B (no .pyc written into the evaluated tree) are required: the
process refuses to start without them. sys.path becomes [target, <the standard library and the venv>, e7lab]: the lab's other
branch (with its old agents/, rag/, api/) is never on the path, and after the run the origin of every module is verified.

Modes:
    suite MODULE       run a test suite of the evaluated tree (python -m style) with the guard and, by default, the observers
    script PATH        run a lab script the same way (it can call run_cases)
    cases              run the E7 runner on real cases (needs the real model: NOT used by the offline tests)

Options: --no-observe (the control without wrappers), --out-root DIR + --obs-out NAME (the masked observations are written to
DIR/NAME: see "Writes" below), --no-synthetic / --no-offline (real run only). --fault and --poison-sys-path exist for the negative
controls of the tests.

Before anything of the project runs, the origins are checked (e7_isolation.verify_before): a violation ends the run at once with
`payload_started: false`. After the run they are checked again (verify_origins).

Offline (default for suite and script): the guard blocks every connection outside this machine, the clients are pointed at the
test harness' fake server with its synthetic key, and rag.busca is replaced by the harness' synthetic corpus (no database). The
real `.env` is never opened (e7_offline: dotenv answers with the synthetic configuration; an audit hook refuses and records any
open of a `.env` outside the temporary folder, and any write into the evaluated tree).

Writes: the only files this process creates are under --out-root, through write_output (masked, created exclusively, never over an
existing file, never through a symlink, never inside the evaluated tree). The runner's cases run in memory (run_case/summarize):
no partial or temporary result file. (The test harness itself writes a temporary `.env` holding only its synthetic key.)

Exit codes: 0/payload code; 2 bad start; 3 offline breach (a blocked connection, a real `.env` open, a write into the evaluated
tree, a database connection, a refusal of the read-only protection of e7_dbguard: even if the payload caught the error); 4 origin violation; 5 a write destination refused. A capture problem is NOT an exit
code: it is reported in the summary (`capture`) and makes the episodes ineligible for semantic evaluation.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import runpy
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parent
JUDGE_ROOT = LAB.parent
EXIT_BREACH, EXIT_ISOLATION, EXIT_WRITE = 3, 4, 5


def write_output(name, data) -> str:
    """The only way this process persists a result (observations, the runner's results, a test's comparison file): `data` masked
    first (the system's redaction, then the backstop), then created under --out-root without overwriting anything."""
    import e7_isolation
    import e7_observe
    out = e7_isolation.OUTPUT  # the state lives in e7_isolation: this file runs as __main__ and is imported again by the scripts
    if out["root"] is None:
        raise e7_isolation.WriteRefused("no --out-root: nothing may be written")
    return e7_isolation.safe_write_json(out["root"], name, data, out["forbidden"], mask=lambda value: e7_observe.mask(value, out["redact"]))


def use_pt_analyst(e7):
    """The simulated analyst also understands questions in Portuguese, in THIS process only: the runner module's KEYWORDS is
    replaced in memory by its English lists with the lab's Portuguese words appended (e7_cases.extended_keywords). The
    runner's file is not changed; answer_for itself is the runner's, unchanged.
    Enable it ONLY for runs of Portuguese cases, each in its own subprocess (one e7_run.py ... cases --pt-analyst launch): the
    change lasts until the process ends, and it can change the answer to an English question too (e.g. 'Did the failover
    finish?' gets trigger + symptoms instead of symptoms). English cases run WITHOUT it, through the runner's original path."""
    import e7_cases
    e7.KEYWORDS = e7_cases.extended_keywords(e7.KEYWORDS)
    return e7.KEYWORDS


def _identity(recorder, known, run_id, ordinal, case_id, start) -> dict:
    """Which execution a result row belongs to (lab only: the runner's rows are untouched). The episodes the recorder opened WHILE this
    case ran are its own: with exactly one, it is tagged with the same identity written here, so the results and the capture name
    each other (run, position in the run, case, start mode, episode, thread). Without observers, or with none/several opened, no
    episode is claimed (episodes_started says how many)."""
    identity = {"run_id": run_id, "ordinal": ordinal, "case_id": case_id, "start": start, "episode_id": None, "thread_id": None,
                "episodes_started": None}
    if recorder is None:
        return identity
    started = [key for key in recorder.episodes if key not in known]
    identity["episodes_started"] = len(started)
    if len(started) == 1:
        episode = recorder.episodes[started[0]]
        episode["run_identity"] = {"run_id": run_id, "ordinal": ordinal, "case_id": case_id, "start": start}
        identity.update(episode_id=episode["id"], thread_id=episode["thread_id"])
    return identity


def run_cases(case_ids, start, out_name, cases_dir=None, reference=None, pt_analyst=False):
    """The E7 runner's own cases (agents/evaluation/run_e7_eval.py: load_reference, run_case, summarize, unchanged) over the graph
    the observers wrapped. Not run_all: run_all writes its whole result, unmasked, to a file after every case. Here nothing reaches
    the disk until the end, and then only masked, through write_output. The loop is run_all's own (same row on an exception:
    the type only, no message; the same result fields). cases_dir / reference replace the runner's two input locations;
    pt_analyst applies use_pt_analyst (recorded in the result as `simulated_analyst`)."""
    import subprocess
    from langgraph.checkpoint.memory import InMemorySaver
    e7 = importlib.import_module("agents.evaluation.run_e7_eval")
    if cases_dir:
        e7.CASES_DIR = Path(cases_dir)
    if reference:
        e7.REFERENCE = Path(reference)
    if pt_analyst:
        use_pt_analyst(e7)
    graph = e7.build_graph(InMemorySaver(serde=e7.make_serializer()))
    cases = list(case_ids or e7.case_ids())
    references = e7.load_reference()
    import e7_dbguard
    if e7_dbguard.installed():  # BEFORE the first investigation: if the protection cannot be imposed and verified, the run ends here (ReadOnlyViolation)
        importlib.import_module("rag.busca")  # the system's own import fills DATABASE_URL from its `.env`, as the first search would
        e7_dbguard.preflight(os.environ)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=e7.ROOT, capture_output=True, text=True).stdout.strip()
    import e7_isolation
    import e7_observe
    run_id, recorder = e7_isolation.OUTPUT.get("run_id"), e7_observe.ACTIVE
    rows, identities = [], []
    for ordinal, case_id in enumerate(cases):
        known = set(recorder.episodes) if recorder else set()
        try:
            row = e7.run_case(graph, case_id, start, references.get(case_id))
        except Exception as error:  # noqa: BLE001 - as run_all: a case that breaks is a result too
            row = {"case": case_id, "start": start, "error": type(error).__name__}
        rows.append(row)
        identities.append(_identity(recorder, known, run_id, ordinal, case_id, start))
        print(f"{case_id}: " + (row.get("error") or f"outcome={row.get('system', {}).get('outcome')}"), flush=True)
    result = {"commit": commit, "start": start, "cases": cases, "rows": rows, "summary": e7.summarize(rows),
              "run": {"run_id": run_id, "start": start, **({"db_guard": e7_dbguard.summary()} if e7_dbguard.installed() else {})}, "identities": identities,
              "simulated_analyst": "runner KEYWORDS + Portuguese (lab)" if pt_analyst else "runner KEYWORDS (English)"}
    write_output(out_name, result)
    return result


def _parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True)
    ap.add_argument("--run-id", help="identity of this run (e7_launch gives one): it goes into the results and the observations")
    ap.add_argument("--no-observe", action="store_true")
    ap.add_argument("--no-offline", action="store_true")
    ap.add_argument("--no-synthetic", action="store_true")
    ap.add_argument("--obs-out", help="name of the observations file inside --out-root")
    ap.add_argument("--out-root", help="the only folder results may be written to (outside the evaluated tree)")
    ap.add_argument("--fault")
    ap.add_argument("--poison-sys-path")
    ap.add_argument("--poison-position", choices=["first", "last"], default="last")
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("suite").add_argument("module")
    script = sub.add_parser("script")
    script.add_argument("path")
    script.add_argument("script_args", nargs="*")
    cases = sub.add_parser("cases")
    cases.add_argument("--cases", default="")
    cases.add_argument("--start", choices=["conversation", "complete"], default="conversation")
    cases.add_argument("--out", required=True, help="name of the results file inside --out-root")
    cases.add_argument("--pt-analyst", action="store_true", help="the simulated analyst also matches Portuguese questions (lab only): ONLY for Portuguese cases, in their own launch")
    return ap


def _prepare_and_run(args, target):
    """Configure, wrap and run. Returns the recorder (None without observers). SystemExit of the payload propagates."""
    import e7_observe

    offline = synthetic = args.mode != "cases"  # suite and script: always both (main refuses --no-offline / --no-synthetic)
    if synthetic:  # BEFORE any project module is imported: they read their `.env` at import time
        import e7_offline
        isolation = e7_offline.Isolation(target)
        isolation.install_audit()
        e7_offline.block_database()
        configuration = {}
        isolation.patch_dotenv(configuration)  # filled below, once the harness (stdlib only) is imported
    if offline:
        from agents.shared import offline_guard
        offline_guard.install()
    if synthetic:
        from agents.orchestration.tests import snapshot_harness as harness
        configuration.update({"NVIDIA_API_KEY": harness.FAKE_KEY, "NVIDIA_BASE_URL": harness.SERVER_URL,
                              "DATABASE_URL": "postgresql://offline:offline@127.0.0.1:9/offline_dummy"})
        harness.point_clients_at()
        harness.install_fake_rag()
    if args.mode == "cases":  # a REAL run: the database is read-only, imposed and verified on every connection (e7_dbguard), before the project is imported
        import e7_dbguard
        e7_dbguard.install()
    from agents.shared.redaction import redact
    import e7_isolation
    e7_isolation.OUTPUT["redact"] = lambda text: redact(text)[0]  # the system's own masking, for everything persisted
    if not args.no_observe:
        recorder = e7_observe.ACTIVE = e7_observe.Recorder(redact=e7_isolation.OUTPUT["redact"])
        if args.fault:  # negative controls: wrappers that DO change the behaviour (tests/faulty_observers.py)
            spec = importlib.util.spec_from_file_location("faulty_observers", LAB / "tests" / "faulty_observers.py")
            faulty = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(faulty)
            faulty.install(recorder, args.fault)
        else:
            e7_observe.install_observers(recorder)
    if args.mode == "suite":
        runpy.run_module(args.module, run_name="__main__", alter_sys=True)
    elif args.mode == "script":
        sys.argv = [args.path, *args.script_args]
        runpy.run_path(args.path, run_name="__main__")
    else:
        run_cases([c for c in args.cases.split(",") if c], args.start, args.out, pt_analyst=args.pt_analyst)


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
        print("e7_run: start it with python -I -B (through e7_launch.py)", file=sys.stderr)
        return 2
    target = Path(args.target).resolve()
    if Path.cwd().resolve() != target:
        print(f"e7_run: the working directory must be the target ({target})", file=sys.stderr)
        return 2
    # the only project root on the path is the target; the lab's own folder is appended, after the standard library and the venv
    sys.path.insert(0, str(target))
    if args.poison_sys_path:  # negative control only: puts the other branch back on the path, to prove the check sees it
        poison = str(Path(args.poison_sys_path).resolve())
        sys.path.insert(0, poison) if args.poison_position == "first" else sys.path.append(poison)
    sys.path.append(str(LAB))
    if args.mode != "cases" and (args.no_offline or args.no_synthetic):
        # offline without the synthetic configuration would import the system with its real `.env` and no database block
        print("e7_run: suite and script run offline AND synthetic only (--no-offline / --no-synthetic are for cases)", file=sys.stderr)
        return 2
    import e7_isolation
    import e7_observe

    overlap = e7_isolation.tmp_overlap(target, tempfile.gettempdir())
    if overlap:  # also when this file is started without the launcher: the worktree's `.env` must never pass for the harness's own
        print(f"e7_run: {overlap}: refused, nothing was started", file=sys.stderr)
        return 2
    if args.run_id is not None and not e7_isolation.RUN_ID.fullmatch(args.run_id):
        print("e7_run: --run-id must look like run-<16 hex digits>", file=sys.stderr)
        return 2
    run_id = args.run_id or e7_isolation.new_run_id()
    if (args.obs_out or args.mode == "cases") and not args.out_root:
        print("e7_run: --out-root is required to write any result", file=sys.stderr)
        return 2
    e7_isolation.OUTPUT.update(root=args.out_root, forbidden=[str(target)], run_id=run_id)

    # 1. the origins BEFORE the project runs: a violation ends the run here, nothing of the payload has started
    before = e7_isolation.verify_before(target, JUDGE_ROOT, LAB)
    if before:
        print("E7RUN " + json.dumps({"mode": args.mode, "payload_started": False, "violations": before}), flush=True)
        return EXIT_ISOLATION

    code = 0
    try:
        _prepare_and_run(args, target)
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
    except e7_isolation.WriteRefused as refused:
        print(f"e7_run: write refused: {refused}", file=sys.stderr)
        code = EXIT_WRITE
    except BaseException:  # noqa: BLE001 - the origins are verified even when the run broke (a poisoned path breaks imports)
        import traceback
        traceback.print_exc()
        code = 1
    recorder = e7_observe.ACTIVE  # also after a SystemExit or an exception of the payload: what was observed is still reported

    # 2. the origins AFTER the run (every module that really got imported)
    violations = e7_isolation.verify_origins(target, JUDGE_ROOT, LAB)
    breach = {"blocked_connections": [], "env_open_attempts": [], "write_attempts": [], "db_attempts": [], "env_redirected": [], "db_guard_refusals": []}
    if "e7_dbguard" in sys.modules and sys.modules["e7_dbguard"].installed():
        guard = sys.modules["e7_dbguard"]
        breach["db_guard_refusals"] = list(guard.summary()["refusals"]) + ([] if guard.still_guarded() else [{"kind": "entries_replaced_during_run"}])
    if "agents.shared.offline_guard" in sys.modules:
        breach["blocked_connections"] = list(sys.modules["agents.shared.offline_guard"].BLOCKED)
    if "e7_offline" in sys.modules:
        offline = sys.modules["e7_offline"]
        breach.update(env_open_attempts=list(offline.ENV_OPEN_ATTEMPTS), write_attempts=list(offline.WRITE_ATTEMPTS),
                      db_attempts=list(offline.DB_ATTEMPTS),
                      env_redirected=list(offline.REDIRECTED))
    summary = {"run_id": run_id, "mode": args.mode, "payload_started": True, "payload_exit_code": code, "violations": violations,
               "observed": recorder is not None, **breach}
    if "e7_dbguard" in sys.modules and sys.modules["e7_dbguard"].installed():
        summary["db_guard"] = sys.modules["e7_dbguard"].summary()
    rejected = [f"origin violations: {len(violations)}"] if violations else []
    rejected += [f"{k}: {len(v)}" for k, v in breach.items() if v and k != "env_redirected"]
    summary["rejected_by_isolation"] = rejected
    if recorder:  # eligibility is decided here: after the projection, the last mask AND the isolation checks of the whole run
        data = recorder.to_json({"target": str(target), "run_id": run_id}, rejected=rejected)
        summary.update(episodes=len(data["episodes"]), executions=sum(len(e["executions"]) for e in data["episodes"]),
                       capture_errors=len(recorder.capture_errors), capture=data["capture"])
        if args.obs_out and code != EXIT_WRITE:
            try:
                write_output(args.obs_out, data)
            except e7_isolation.WriteRefused as refused:
                print(f"e7_run: write refused: {refused}", file=sys.stderr)
                code = EXIT_WRITE
    print("E7RUN " + json.dumps(summary), flush=True)
    if violations:
        return EXIT_ISOLATION
    if breach["blocked_connections"] or breach["env_open_attempts"] or breach["write_attempts"] or breach["db_attempts"] or breach["db_guard_refusals"]:
        return EXIT_BREACH
    return code


if __name__ == "__main__":
    sys.exit(main())
