"""Starts e7_run.py in a NEW process against an evaluated worktree, and reports whether the worktree stayed intact.

This module imports nothing of the evaluated system and no third-party package: it can run in any Python.

The child gets a minimal environment (PATH, HOME, a temporary folder, no PYTHON* variable): nothing of the caller's environment
(keys included) is handed over. The evaluated tree is fingerprinted (every file's size and mtime) and its git state read
(`HEAD`, `status`, untracked files included) before and after: `intact` is true only if both are identical.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB))
import e7_isolation  # noqa: E402

VENV_PYTHON = "/home/andre/bulk_projetos/treinamento_dell/multiagent_env/bin/python"  # the existing venv: nothing is installed
RUN = LAB / "e7_run.py"


def launch(target, run_args, tmpdir, python=VENV_PYTHON, timeout=900, git_timeout=60, run_id=None) -> dict:
    """Runs `python -I -B e7_run.py --target <target> <run_args>` with cwd = target. Returns returncode, stdout, stderr, whether
    it timed out and the before/after state of the tree. The check AFTER runs always (also after a timeout, the child being
    killed first), and `intact` is true only when both states were really verified (no git error) and are identical.
    A temporary folder that overlaps the worktree is refused (TmpOverlap) before anything starts. Every launch has its own run id
    (given or new), handed to the child: it ends up in that run's results and observations and nowhere else (returned as `run_id`)."""
    target = str(Path(target).resolve())
    overlap = e7_isolation.tmp_overlap(target, tmpdir)
    if overlap:  # BEFORE anything runs, not even git: such a run could read the worktree's own `.env` as the harness's
        raise e7_isolation.TmpOverlap(f"e7_launch: {overlap}: refused, nothing was started")
    run_id = run_id or e7_isolation.new_run_id()
    before = {"git": e7_isolation.git_state(target, git_timeout), "tree": e7_isolation.tree_fingerprint(target)}
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "TMPDIR": str(tmpdir),
           "LANG": os.environ.get("LANG", "C.UTF-8")}
    timed_out, stdout, stderr, returncode, start_error = False, "", "", None, None
    try:
        proc = subprocess.Popen([python, "-I", "-B", str(RUN), "--target", target, "--run-id", run_id, *run_args], cwd=target, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            stdout, stderr = proc.communicate()
        returncode = proc.returncode
    except OSError as error:  # the child could not even start (missing interpreter, bad working directory...)
        start_error = type(error).__name__
    finally:
        after = {"git": e7_isolation.git_state(target, git_timeout), "tree": e7_isolation.tree_fingerprint(target)}
    verified = not before["git"]["errors"] and not after["git"]["errors"]
    return {"run_id": run_id, "returncode": returncode, "stdout": stdout, "stderr": stderr, "timed_out": timed_out, "start_error": start_error,
            "before": before,
            "after": after, "verified": verified, "intact": verified and before == after}
