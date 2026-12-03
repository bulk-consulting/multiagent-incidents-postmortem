"""Test: TraceWriter (agents/shared/context_trace.py) protects git, never reuses a file, respects its size limit and
never raises from write() or summary(); persist() keeps agent, capture and persistence failures apart.

Git situations run in throwaway repositories under a temporary folder; one case uses an ignored folder of this
repository (experiments/context_traces/) and removes it. No LLM, no database.

Run from the repository root:
    python -m agents.shared.tests.test_trace_writer
"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker

checker = Checker()
ROOT = Path(__file__).resolve().parents[3]
TMP = Path(tempfile.mkdtemp(prefix="trace_writer_test_"))


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


def new_repo(name):
    repo = TMP / name
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "docs").mkdir()
    (repo / "docs" / "tracked.md").write_text("tracked\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init")
    return repo


def refused(fn):
    try:
        fn()
        return None
    except ct.TraceDirError as error:
        return str(error)


def ignored(repo, path):
    return git(repo, "check-ignore", "-q", str(path)).returncode == 0


try:
    # ------------------------------------------------------------ outside a repository
    print("Outside a git repository")
    out_dir = TMP / "outside" / "traces"
    w = ct.TraceWriter(out_dir, "run-1")
    checker.check("a new directory works: .gitignore with '*' created, trace file created empty",
                  (out_dir / ".gitignore").read_text().endswith("*\n") and w.path.is_file() and w.path.stat().st_size == 0)
    checker.check("permissions restricted to the user: file 0600, new directory 0700",
                  stat.S_IMODE(w.path.stat().st_mode) == 0o600 and stat.S_IMODE(out_dir.stat().st_mode) == 0o700)
    busy = TMP / "outside" / "busy"
    busy.mkdir()
    (busy / "notes.txt").write_text("someone else's file\n")
    ct.TraceWriter(busy, "run-1")
    checker.check("a directory with unrelated files works outside git, and gets NO .gitignore",
                  not (busy / ".gitignore").exists() and (busy / "run-1.jsonl").is_file())
    relative = ct.TraceWriter(Path(os.path.relpath(TMP / "outside" / "x" / ".." / "rel", Path.cwd())), "run-1")
    checker.check("the path is resolved (relative path with '..' -> absolute, no '..')",
                  relative.directory.is_absolute() and ".." not in relative.directory.parts
                  and relative.directory == (TMP / "outside" / "rel").resolve())
    (TMP / "outside" / "afile").write_text("x")
    checker.check("a path that is a file is refused", refused(lambda: ct.TraceWriter(TMP / "outside" / "afile", "r")))
    checker.check("an invalid run_id is refused (no path separators)", refused(lambda: ct.TraceWriter(out_dir, "../escape"))
                  and not (TMP / "outside" / "escape.jsonl").exists())

    # ------------------------------------------------------------ exclusive creation
    print("\nExclusive creation: a run_id is never reused")
    before = w.path.read_bytes()
    w.write({"x": 1})
    content = w.path.read_bytes()
    message = refused(lambda: ct.TraceWriter(out_dir, "run-1"))
    checker.check("the same run_id again is refused with a clear message", message and "already exists" in message)
    checker.check("the existing file is untouched (nothing appended)", w.path.read_bytes() == content and before == b"")
    w.finish()
    (out_dir / "run-9.summary.json").write_text("{}")
    checker.check("a run_id whose summary exists is refused too", refused(lambda: ct.TraceWriter(out_dir, "run-9")))

    # ------------------------------------------------------------ inside a repository
    print("\nInside a git repository")
    repo = new_repo("repo")
    w = ct.TraceWriter(repo / "traces", "run-1")
    checker.check("a new custom directory: own .gitignore, trace ignored, git status clean",
                  ignored(repo, w.path) and git(repo, "status", "--porcelain").stdout == "")
    own = repo / "own_ignore"
    own.mkdir()
    (own / ".gitignore").write_text("*.tmp\n")
    message = refused(lambda: ct.TraceWriter(own, "run-1"))
    checker.check("existing .gitignore that does not ignore the trace: refused, with the reason",
                  message and "would not ignore" in message)
    checker.check("...the existing .gitignore is not changed and no trace file is left",
                  (own / ".gitignore").read_text() == "*.tmp\n" and not (own / "run-1.jsonl").exists())
    fine = repo / "fine_ignore"
    fine.mkdir()
    (fine / ".gitignore").write_text("*.jsonl\n*.summary.json\n.gitignore\n")
    ct.TraceWriter(fine, "run-1")
    checker.check("existing .gitignore that ignores the trace: accepted and left as it was",
                  (fine / ".gitignore").read_text() == "*.jsonl\n*.summary.json\n.gitignore\n" and ignored(repo, fine / "run-1.jsonl"))
    message = refused(lambda: ct.TraceWriter(repo / "docs", "run-1"))
    checker.check("a directory with tracked files is refused, and gets no .gitignore",
                  message and "tracked" in message and not (repo / "docs" / ".gitignore").exists()
                  and not (repo / "docs" / "run-1.jsonl").exists())
    messy = repo / "messy"
    messy.mkdir()
    (messy / "draft.md").write_text("unrelated, untracked\n")
    message = refused(lambda: ct.TraceWriter(messy, "run-1"))
    checker.check("a directory with unrelated (untracked) files is refused, and gets no .gitignore",
                  message and not (messy / ".gitignore").exists())
    (repo / ".gitignore").write_text("ignored_area/\n")
    area = repo / "ignored_area" / "mixed"
    area.mkdir(parents=True)
    (area / "draft.md").write_text("unrelated\n")
    ct.TraceWriter(area, "run-1")
    checker.check("...but accepted under a folder git already ignores (still no .gitignore added there)",
                  not (area / ".gitignore").exists() and ignored(repo, area / "run-1.jsonl"))

    print("\nInside this repository")
    mine = ROOT / "agents" / "orchestration" / "experiments" / "context_traces" / f"_writer_test_{os.getpid()}"
    try:
        w = ct.TraceWriter(mine, "run-1")
        w.write({"x": 1})
        checker.check("the default trace area (experiments/context_traces/) works and the file is ignored",
                      ignored(ROOT, w.path) and git(ROOT, "status", "--porcelain", "--", str(mine)).stdout == "")
    finally:
        shutil.rmtree(mine, ignore_errors=True)
    checker.check("a tracked folder of this repository (docs/) is refused, untouched",
                  refused(lambda: ct.TraceWriter(ROOT / "docs", "run-1"))
                  and not (ROOT / "docs" / ".gitignore").exists() and not (ROOT / "docs" / "run-1.jsonl").exists())

    # ------------------------------------------------------------ size limit
    print("\nSize limit (UTF-8 bytes, newline included)")
    probe = ct.TraceWriter(TMP / "size", "probe")
    probe.write({"t": "ção 漢字 🚀"})
    one_line = probe.path.read_bytes()
    checker.check("the record is multibyte (bytes > characters)", len(one_line) > len(one_line.decode("utf-8")))
    exact = ct.TraceWriter(TMP / "size", "exact", max_bytes=len(one_line))
    exact.write_failures.clear()
    first = exact.write({"t": "ção 漢字 🚀"})
    second = exact.write({"t": "ção 漢字 🚀"})
    checker.check("a limit equal to one line in bytes takes that line and refuses the next",
                  first == 1 and second is None and exact.path.stat().st_size == len(one_line))
    checker.check("SizeLimit is recorded and the capture is incomplete",
                  exact.write_failures == [{"stage": "write", "error_type": "SizeLimit"}] and not exact.summary()["complete"])
    tight = ct.TraceWriter(TMP / "size", "tight", max_bytes=len(one_line) - 1)
    checker.check("one byte less: nothing is written (no partial record)",
                  tight.write({"t": "ção 漢字 🚀"}) is None and tight.path.stat().st_size == 0)
    checker.check("the default limit is 200 MiB", ct.TraceWriter(TMP / "size", "default").max_bytes == 200 * 1024 * 1024)

    # ------------------------------------------------------------ parallel writes
    print("\nParallel writes")
    par = ct.TraceWriter(TMP / "parallel", "run", max_bytes=10_000_000)
    lines_got = []

    def worker(k):
        for n in range(50):
            lines_got.append(par.write({"worker": k, "n": n, "t": "é" * (n % 7)}))

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rows = [json.loads(line) for line in par.path.read_text(encoding="utf-8").splitlines()]
    checker.check("400 writes from 8 threads: 400 whole JSON lines, line numbers 1..400 each once",
                  len(rows) == 400 and sorted(lines_got) == list(range(1, 401)))
    checker.check("the byte count matches the file", par.bytes == par.path.stat().st_size == par.summary()["size_bytes"])
    capped = ct.TraceWriter(TMP / "parallel", "capped", max_bytes=5_000)
    threads = [threading.Thread(target=lambda: [capped.write({"t": "é" * 40}) for _ in range(50)]) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    checker.check("parallel writes near the limit never pass it, and every line is whole",
                  capped.path.stat().st_size <= 5_000 and capped.bytes == capped.path.stat().st_size
                  and all(json.loads(x) for x in capped.path.read_text().splitlines())
                  and any(f["error_type"] == "SizeLimit" for f in capped.write_failures))

    # ------------------------------------------------------------ failures never raise
    print("\nFailures are recorded, never raised")
    broken = ct.TraceWriter(TMP / "broken", "run")
    broken.path.unlink()
    broken.path.mkdir()  # writing becomes impossible
    checker.check("a failed write returns None, records the error type only, and the capture is incomplete",
                  broken.write({"x": 1}) is None and broken.write_failures[0]["stage"] == "write"
                  and set(broken.write_failures[0]) == {"stage", "error_type"})
    summary = broken.summary()
    checker.check("summary(): a failure reading the file (here a directory) is recorded, not raised",
                  summary["sha256"] is None and summary["summary_failures"][0]["stage"] == "summary_read"
                  and summary["complete"] is False)
    unreadable = ct.TraceWriter(TMP / "broken", "gone")
    unreadable.write({"x": 1})
    unreadable.path.unlink()
    checker.check("summary(): a file removed after writing is reported, not raised",
                  unreadable.summary()["summary_failures"][0]["error_type"] == "FileNotFoundError")

    print("\nThe final summary is saved next to the trace")
    done = ct.TraceWriter(TMP / "final", "run")
    done.write({"x": "ção"})
    final = done.finish()
    saved = json.loads((TMP / "final" / "run.summary.json").read_text())
    checker.check("records, bytes, SHA-256 and completeness, written to <run_id>.summary.json (0600)",
                  saved["lines"] == 1 and saved["size_bytes"] == saved["bytes_written"] == done.path.stat().st_size
                  and saved["sha256"] == final["sha256"] and saved["complete"] is True
                  and stat.S_IMODE((TMP / "final" / "run.summary.json").stat().st_mode) == 0o600)
    again = done.finish()
    checker.check("a second finish() does not overwrite the summary: recorded as a failure",
                  again["summary_file"] is None and again["complete"] is False
                  and again["summary_failures"][-1]["stage"] == "summary_write")

    # ------------------------------------------------------------ persist(): three failures kept apart
    print("\npersist(): agent, capture and persistence failures")
    ok = ct.TraceWriter(TMP / "persist", "ok")
    good = ct.persist(ok, {"case": "X"}, {"status": "complete", "failures": []})
    checker.check("everything fine: complete, persisted, agent ok", good["status"] == "complete" and good["persisted"]
                  and good["line"] == 1 and good["agent_status"] == "ok" and good["record_status"] == "complete")
    capture_failed = ct.persist(ok, {"case": "X"}, {"status": "incomplete", "failures": [{"stage": "s", "error_type": "E"}]})
    checker.check("the capture failed: record_status incomplete, still persisted",
                  capture_failed["status"] == "incomplete" and capture_failed["persisted"] and capture_failed["agent_status"] == "ok")
    agent_failed = ct.persist(ok, {"case": "X"}, None, agent_error=RuntimeError("secret detail"))
    checker.check("the agent failed: agent_status failed (error type only), record missing, persisted",
                  agent_failed["agent_status"] == "failed" and agent_failed["agent_error_type"] == "RuntimeError"
                  and agent_failed["persisted"] and agent_failed["status"] == "incomplete"
                  and "secret detail" not in ok.path.read_text())
    lost = ct.TraceWriter(TMP / "persist", "lost")
    lost.path.unlink()
    lost.path.mkdir()
    not_written = ct.persist(lost, {"case": "X"}, {"status": "complete", "failures": []})
    checker.check("write() returned None: incomplete and persisted false, although the agent's record says complete",
                  not_written["status"] == "incomplete" and not_written["persisted"] is False and not_written["line"] is None
                  and not_written["record_status"] == "complete")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

checker.finish()
