"""Offline equivalence of the evaluated system WITH and WITHOUT the lab's observers, against the real worktree.

Every run is a new process (e7_launch.py: python -I -B, cwd = the evaluated worktree, minimal environment, the guard on, the
fake model server with its synthetic key, the synthetic corpus: no real model, no database, no network). The evaluated worktree
is never modified: its git state and the size/mtime of every file are compared before and after each run.

    1. the project's own equivalence suite (test_request_snapshots: 136 checks against the goldens frozen at the baseline)
       without the observers, then with them: both must pass, the same number of checks
    2. the E7 runner over four synthetic cases (pause and resume, fallback by invalid answers, Research failing, Reporting 401):
       the result rows must be IDENTICAL with and without the observers, and the observations must match what the fake model
       server received
    3. negative controls: five wrappers that really change the behaviour; each must make suite 1 FAIL and make the comparison
       of 2 differ. A sixth control (every capture step raising) must NOT change either
    4. isolation: the other branch put back on sys.path (merging into the namespace package, and shadowing it) must be refused
       BEFORE any case runs (`payload_started: false`), and the final verification must still see a late change
    5. offline: a payload that tries to open the real `.env`, to connect outside, to write into the worktree (and swallows every
       refusal) is stopped, recorded, and the run exits 3
    6. write destinations: masked, exclusive, never in the worktree, never over a file, never through a symlink
    7. capture vs function: incomplete evidence is identified; a negative control swapping only the evidences between executions
       (the agents untouched, the rows identical) is detected by the association check
    8. timeouts and git failures: the check after the run happens anyway, and a git failure is never "intact"

Run:  <venv python> -I -B e7lab/tests/test_target_equivalence.py [--target PATH]      (about 3 minutes)
"""
import json
import re
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_isolation as iso  # noqa: E402
import e7_launch  # noqa: E402
from e7_check import Checker  # noqa: E402

TARGET = "/home/andre/bulk_projetos/incident-copilot-refactor"
EXPECTED_HEAD = "e67edfa6b7a64f8e3cc50f8488d1b617394006b4"
if "--target" in sys.argv:
    TARGET = sys.argv[sys.argv.index("--target") + 1]
SUITE = "agents.orchestration.tests.test_request_snapshots"
SCRIPT = str(LAB / "tests" / "scripts" / "e2e_cases.py")
SCRIPTS = LAB / "tests" / "scripts"
DIVERGENCES = ("alter_arg", "alter_return", "swallow_exc", "wrong_exc_type", "extra_call")

checker = Checker()
tmp = Path(tempfile.mkdtemp(prefix="e7lab_equiv_"))
runs = []
(tmp / "tmp").mkdir()
OUT = tmp / "out"
OUT.mkdir()


MARKER = b"nvapi-E7LABSYNTHETICMARKER0001"  # the key-shaped synthetic marker of e2e_cases.py


def run(name, *args, out_root=True, tmpdir=None):
    """`args` are the options and the mode of e7_run; --out-root is the only folder the run may write to."""
    if out_root:
        args = ("--out-root", str(OUT), *args)
    result = e7_launch.launch(TARGET, args, tmpdir or tmp / "tmp")
    result["name"] = name
    runs.append(result)
    summary = re.findall(r"^E7RUN (\{.*\})$", result["stdout"], re.M)
    result["summary"] = json.loads(summary[-1]) if summary else None
    counts = re.findall(r"(\d+) of (\d+) checks passed", result["stdout"])
    result["checks"] = tuple(map(int, counts[-1])) if counts else None
    return result


def leaked(*folders):
    """Every file under the folders holding the synthetic marker unmasked, except the test's own case inputs (e7lab_cases_*)."""
    found = []
    for folder in folders:
        for path in Path(folder).rglob("*"):
            if path.is_file() and not path.is_symlink() and not any(p.startswith("e7lab_cases_") for p in path.parts) \
                    and MARKER in path.read_bytes():
                found.append(str(path.relative_to(folder)))
    return found


start = {"git": iso.git_state(TARGET), "tree": iso.tree_fingerprint(TARGET)}
print("0. The evaluated worktree")
checker.check(f"HEAD is the evaluated commit ({EXPECTED_HEAD[:7]})", start["git"]["head"] == EXPECTED_HEAD, start["git"]["head"])
checker.check("it is clean before the tests (no modified, staged or untracked file)", start["git"]["status"] == [],
              str(start["git"]["status"][:5]))

print("\n1. The project's own equivalence suite")
plain = run("suite without observers", "--no-observe", "suite", SUITE)
checker.check("without the observers: the suite passes", plain["returncode"] == 0 and plain["checks"] and plain["checks"][0] == plain["checks"][1],
              f"rc={plain['returncode']} {plain['checks']} {plain['stderr'][-300:]}")
obs_file = OUT / "suite_observations.json"
seen = run("suite with observers", "--obs-out", obs_file.name, "suite", SUITE)
checker.check("with the observers: the same suite passes with the same number of checks",
              seen["returncode"] == 0 and seen["checks"] == plain["checks"], f"rc={seen['returncode']} {seen['checks']} {seen['stderr'][-300:]}")
checker.check("origins verified in the process: no violation, no capture error, no offline breach",
              seen["summary"] and seen["summary"]["violations"] == [] and seen["summary"]["capture_errors"] == 0
              and seen["summary"]["blocked_connections"] == [] and seen["summary"]["env_open_attempts"] == []
              and seen["summary"]["write_attempts"] == [], str(seen["summary"]))
checker.check("the system's import-time `.env` reads were answered with the synthetic configuration (redirected, never opened)",
              len(seen["summary"]["env_redirected"]) >= 1 and all(r["path"].endswith(".env") for r in seen["summary"]["env_redirected"]),
              str(seen["summary"]["env_redirected"]))
data = json.loads(obs_file.read_text()) if obs_file.exists() else {"episodes": []}
executions = [x for e in data["episodes"] for x in e["executions"]]
agents_seen = {x["agent"] for x in executions}
checker.check("the 7 graph scenarios were observed as episodes, with the four agents",
              len(data["episodes"]) == 7 and agents_seen >= {"triage", "research", "diagnosis", "reporting"}, f"{len(data['episodes'])} {agents_seen}")
checker.check("pauses and resumes: invocations resumed and interrupted were recorded",
              any(i["resumed"] for e in data["episodes"] for i in e["invocations"])
              and any(i.get("interrupted") for e in data["episodes"] for i in e["invocations"]))
checker.check("exceptions: Research, Diagnosis and Reporting failures were recorded as raised executions",
              {x["agent"] for x in executions if x["outcome"] == "raised"} >= {"research", "diagnosis", "reporting"})
checker.check("a retried Diagnosis (invalid JSON, repeated request) shows its turns and corrections",
              any(x["agent"] == "diagnosis" and (x.get("base_context") or {}).get("corrections_built", 0) >= 1 for x in executions))
checker.check("the capture of the suite is functional-agnostic: every execution captured, every episode eligible",
              all(x["capture_complete"] for x in executions) and data["capture"]["episodes_eligible"] == len(data["episodes"]),
              str(data.get("capture")))
checker.check("no fake key, no header in the observations", "snapshot-fake-key" not in json.dumps(data) and "Authorization" not in json.dumps(data))

print("\n2. The E7 runner over four synthetic cases")
rows = {}
for label, extra in (("without observers", ["--no-observe"]), ("with observers", [])):
    tag = label.replace(" ", "_")
    out = OUT / f"rows_{tag}.json"
    run_tmp = tmp / f"tmp_{tag}"
    run_tmp.mkdir()
    r = run(f"e2e {label}", *extra, "script", SCRIPT, f"results_{tag}.json", out.name, tmpdir=run_tmp)
    checker.check(f"{label}: no file written by the run (temporary or result) holds the synthetic key-shaped marker unmasked",
                  leaked(run_tmp) == [] and MARKER not in out.read_bytes() and MARKER not in (OUT / f"results_{tag}.json").read_bytes()
                  and b"[REDACTED]" in (OUT / f"results_{tag}.json").read_bytes(), str(leaked(run_tmp)))
    rows[label] = out.read_text() if out.exists() else None
    if label == "with observers":
        e2e_summary = r["summary"]
        e2e_results = (OUT / f"results_{tag}.json").read_text() if (OUT / f"results_{tag}.json").exists() else ""
    checker.check(f"{label}: the script's own checks pass", r["returncode"] == 0, f"rc={r['returncode']} {r['stdout'][-1500:]} {r['stderr'][-500:]}")
checker.check("the runner's rows are IDENTICAL with and without the observers (decisions, outcomes, errors, fallbacks, pauses)",
              rows["with observers"] is not None and rows["with observers"] == rows["without observers"])
control_tmp = tmp / "tmp_run_all_control"
control_tmp.mkdir()
run("e2e run_all control", "script", SCRIPT, "results_control.json", "rows_control.json", "run_all_control", tmpdir=control_tmp)
checker.check("negative control: the runner's run_all DOES leave the marker unmasked in its partial file, and the scan sees it",
              any("partial.json" in f for f in leaked(control_tmp)), str(leaked(control_tmp)))
checker.check("the e2e run: capture complete, 4 episodes eligible, no offline breach, `.env` reads redirected",
              e2e_summary["capture"]["complete"] and e2e_summary["capture"]["episodes_eligible"] == 4
              and e2e_summary["blocked_connections"] == [] and e2e_summary["env_open_attempts"] == [] and e2e_summary["env_redirected"],
              str(e2e_summary))
checker.check("the runner's persisted results carry no key, header or fake key (masking policy applied to runner results too)",
              e2e_results != "" and "snapshot-fake-key" not in e2e_results and "Authorization" not in e2e_results
              and "Bearer" not in e2e_results and "nvapi-" not in e2e_results)

print("\n3. Negative controls: wrappers that really change the behaviour")
for fault in DIVERGENCES:
    r = run(f"suite fault {fault}", "--fault", fault, "suite", SUITE)
    checker.check(f"{fault}: the snapshot suite FAILS", r["returncode"] != 0 and r["checks"] is not None and r["checks"][0] < r["checks"][1],
                  f"rc={r['returncode']} {r['checks']}")
    out = OUT / f"rows_{fault}.json"
    e2e = run(f"e2e fault {fault}", "--fault", fault, "script", SCRIPT, f"results_{fault}.json", out.name)
    differs = out.exists() and out.read_text() != rows["without observers"]
    checker.check(f"{fault}: the runner's rows DIFFER from the control (rows file written: {out.exists()}; the script's own checks "
                  f"{'failed' if e2e['returncode'] else 'passed'})", differs)
r = run("suite capture_raise", "--fault", "capture_raise", "suite", SUITE)
checker.check("capture_raise (every capture step failing): the suite still passes, the same checks",
              r["returncode"] == 0 and r["checks"] == plain["checks"], f"rc={r['returncode']} {r['checks']}")
checker.check("... and the failures were noted, not raised", ((r["summary"] or {}).get("capture_errors") or 0) > 0, str(r["summary"]))
out = OUT / "rows_capture_raise.json"
run("e2e capture_raise", "--fault", "capture_raise", "script", SCRIPT, "results_cr.json", out.name)
checker.check("capture_raise: the runner's rows are still identical", out.exists() and out.read_text() == rows["without observers"])

print("\n4. Isolation: the other branch on sys.path")
judge_root = str(LAB.parent)
for position in ("last", "first"):
    r = run(f"poison {position}", "--poison-sys-path", judge_root, "--poison-position", position, "suite", SUITE)
    sm = r["summary"] or {}
    checker.check(f"the lab's branch put {position} on sys.path is refused BEFORE any case runs (exit 4, payload_started false, "
                  f"no test output)", r["returncode"] == 4 and sm.get("payload_started") is False and sm.get("violations")
                  and "checks passed" not in r["stdout"], f"rc={r['returncode']} {str(sm)[:300]}")
r = run("late poison", "script", str(SCRIPTS / "late_poison.py"))
sm = r["summary"] or {}
checker.check("the FINAL verification still sees a change made after the pre-run check (exit 4, violations listed)",
              r["returncode"] == 4 and sm.get("payload_started") is True and sm.get("violations")
              and "LATE_POISON_DONE" in r["stdout"], f"rc={r['returncode']} {str(sm)[:300]}")
r = run("not isolated", "--no-observe", "suite", SUITE)
checker.check("without -I -B the entry point refuses to start",
              e7_launch.subprocess.run([e7_launch.VENV_PYTHON, str(e7_launch.RUN), "--target", TARGET, "suite", SUITE],
                                       cwd=TARGET, capture_output=True, text=True,
                                       env={"PATH": "/usr/bin", "HOME": "/nonexistent"}).returncode == 2)

print("\n5. Offline: the real `.env`, the network and the worktree")
r = run("breach all", "script", str(SCRIPTS / "offline_breach.py"), "all")
sm = r["summary"] or {}
checker.check("a payload that swallows every refusal still ends in exit 3 (offline breach)", r["returncode"] == 3, f"rc={r['returncode']} {r['stderr'][-400:]}")
checker.check("the open of the real `.env` was refused and recorded (the file was never read)",
              "'open_env': 'refused'" in r["stdout"] and any(a["path"] == ".env" for a in sm.get("env_open_attempts", [])), str(sm.get("env_open_attempts")))
checker.check("dotenv asked for the real `.env`, or for no path, got only the synthetic configuration (key names, no real file)",
              "'dotenv_values_real_env': ['DATABASE_URL', 'NVIDIA_API_KEY', 'NVIDIA_BASE_URL']" in r["stdout"]
              and "'dotenv_values_no_path': ['DATABASE_URL', 'NVIDIA_API_KEY', 'NVIDIA_BASE_URL']" in r["stdout"], r["stdout"][-600:])
checker.check("the connection outside this machine was blocked by the offline guard and listed",
              "'connect': 'ExternalCallBlocked'" in r["stdout"] and any("example.com:80" in c for c in sm.get("blocked_connections", [])),
              str(sm.get("blocked_connections")))
checker.check("the write into the worktree was refused and recorded, and no file appeared",
              "'write': 'refused'" in r["stdout"] and sm.get("write_attempts") and not (Path(TARGET) / "e7lab_must_not_exist.txt").exists()
              and r["intact"], str(sm.get("write_attempts")))
checker.check("the database connections (psycopg.connect, Connection.connect) were refused and recorded, none opened",
              "'psycopg_connect': 'DatabaseBlocked'" in r["stdout"] and "'connection_connect': 'DatabaseBlocked'" in r["stdout"]
              and [a["entry"] for a in sm.get("db_attempts", [])] == ["psycopg.connect", "Connection.connect"], str(sm.get("db_attempts")))
r = run("breach db observed", "--obs-out", "db_breach_observations.json", "script", str(SCRIPTS / "offline_breach.py"), "db")
db_obs = json.loads((OUT / "db_breach_observations.json").read_text()) if (OUT / "db_breach_observations.json").exists() else {}
checker.check("regression: a run rejected before any episode existed reports capture.complete=false (summary and file)",
              r["returncode"] == 3 and (r["summary"] or {}).get("capture", {}).get("complete") is False
              and db_obs.get("episodes") == [] and db_obs["capture"]["complete"] is False and db_obs["capture"]["rejected_by_isolation"],
              str((r["summary"] or {}).get("capture")))
for only, field in (("env", "env_open_attempts"), ("net", "blocked_connections"), ("write", "write_attempts"), ("db", "db_attempts")):
    r = run(f"breach {only}", "script", str(SCRIPTS / "offline_breach.py"), only)
    checker.check(f"{only} alone: exit 3 and `{field}` recorded", r["returncode"] == 3 and (r["summary"] or {}).get(field),
                  f"rc={r['returncode']} {r['summary']}")

for flag in ("--no-synthetic", "--no-offline"):
    r = run(f"refuse {flag}", flag, "script", str(SCRIPTS / "offline_breach.py"), "env")
    checker.check(f"suite/script with {flag} is refused before anything is imported (exit 2, no run, no summary)",
                  r["returncode"] == 2 and "BREACH_RESULT" not in r["stdout"] and r["summary"] is None and flag in r["stderr"],
                  f"rc={r['returncode']} {r['stderr'][-200:]}")
r = run("rejected run", "--obs-out", "rejected_observations.json", "script", str(SCRIPTS / "rejected_run.py"), "results_rejected.json",
        "rows_rejected.json")
rejected = json.loads((OUT / "rejected_observations.json").read_text()) if (OUT / "rejected_observations.json").exists() else {}
checker.check("a run rejected by the final origin check (exit 4): its observations exist but NO episode is eligible",
              r["returncode"] == 4 and len(rejected.get("episodes", [])) == 4 and rejected["capture"]["rejected_by_isolation"]
              and not any(e["eligible_for_semantic_eval"] for e in rejected["episodes"])
              and all(any("rejected by the isolation controls" in x for x in e["ineligible_reasons"]) for e in rejected["episodes"]),
              f"rc={r['returncode']} {str(rejected.get('capture'))}")

print("\n6. Write destinations")
r = run("write mask", "script", str(SCRIPTS / "write_probe.py"), "mask")
probe = (OUT / "probe.json").read_text() if (OUT / "probe.json").exists() else ""
checker.check("a record with key-shaped strings is masked before it is persisted", r["returncode"] == 0 and probe != ""
              and not any(x in probe for x in ("nvapi-", "Bearer abc", "SUPERSECRETVALUE", "sk-abcdef", "KEYINAKEY", "OTHERKEYINKEY"))
              and json.loads(probe)["keys"] == {"[REDACTED]": 1, "[REDACTED]~2": 2}, probe[:300])
r = run("write twice", "script", str(SCRIPTS / "write_probe.py"), "twice")
checker.check("a second write to the same name is refused (exit 5) and the first file is unchanged",
              r["returncode"] == 5 and (OUT / "twice.json").read_text().count('"a": 1') == 1, f"rc={r['returncode']} {r['stderr'][-300:]}")
r = run("write escape", "script", str(SCRIPTS / "write_probe.py"), "escape")
checker.check("a name leaving --out-root is refused (exit 5) and nothing was created", r["returncode"] == 5 and not (tmp / "escape.json").exists()
              and not (OUT.parent / "escape.json").exists())
r = run("obs collision", "--obs-out", obs_file.name, "suite", "agents.shared.tests.test_redaction")
checker.check("observations over an existing file are refused (exit 5); the earlier file is unchanged",
              r["returncode"] == 5 and json.loads(obs_file.read_text())["schema"] == "e7lab.observations.v1", f"rc={r['returncode']} {r['stderr'][-300:]}")
(tmp / "linked").symlink_to(OUT)
r = run("out-root symlink", "--out-root", str(tmp / "linked"), "--obs-out", "viasymlink.json", "suite", "agents.shared.tests.test_redaction",
        out_root=False)
checker.check("an --out-root that is a symlink is refused (exit 5)", r["returncode"] == 5 and not (OUT / "viasymlink.json").exists(), f"rc={r['returncode']}")
r = run("out-root in worktree", "--out-root", TARGET, "--obs-out", "inside.json", "suite", "agents.shared.tests.test_redaction", out_root=False)
checker.check("an --out-root inside the evaluated worktree is refused (exit 5), nothing created there",
              r["returncode"] == 5 and not (Path(TARGET) / "inside.json").exists() and r["intact"], f"rc={r['returncode']}")
r = run("no out-root", "--obs-out", "x.json", "suite", "agents.shared.tests.test_redaction", out_root=False)
checker.check("writing anything without --out-root is refused before the run (exit 2)", r["returncode"] == 2)

print("\n7. Capture is not function; swapping only the evidences is detected")
swap = run("e2e swap_evidence", "--fault", "swap_evidence", "script", SCRIPT, "results_swap.json", "rows_swap.json")
swapped_rows = (OUT / "rows_swap.json").read_text() if (OUT / "rows_swap.json").exists() else None
checker.check("swap_evidence: the agents are untouched (the runner's rows are IDENTICAL to the control)",
              swapped_rows is not None and swapped_rows == rows["without observers"])
failed_lines = [line for line in swap["stdout"].splitlines() if "FAIL" in line]
checker.check("swap_evidence: the association check FAILS (exit non-zero) on the base context and on the retrieved evidence",
              swap["returncode"] != 0 and any("base context of EVERY diagnosis" in line for line in failed_lines)
              and any("evidence retrieved by its Research" in line for line in failed_lines), str(failed_lines[:4]))

for fault, names in (("swap_passages", ["evidence retrieved by its Research"]), ("drop_context", ["base context of EVERY reporting"])):
    r = run(f"e2e {fault}", "--fault", fault, "script", SCRIPT, f"results_{fault}.json", f"rows_{fault}.json")
    fault_rows = (OUT / f"rows_{fault}.json").read_text() if (OUT / f"rows_{fault}.json").exists() else None
    failed_lines = [line for line in r["stdout"].splitlines() if "FAIL" in line]
    checker.check(f"{fault}: the agents untouched (rows identical) and the association check FAILS on it",
                  fault_rows == rows["without observers"] and r["returncode"] != 0
                  and all(any(n in line for line in failed_lines) for n in names), str(failed_lines[:3]) + r["stderr"][-200:])

print("\n8. Timeouts and git failures")
slow = e7_launch.launch(TARGET, ("--no-observe", "suite", SUITE), tmp / "tmp", timeout=1)
slow["name"] = "timeout"
runs.append(slow)
checker.check("a timeout kills the child, still runs the check AFTER, and reports the timeout",
              slow["timed_out"] is True and slow["returncode"] not in (0, None) and slow["after"]["git"]["head"] == EXPECTED_HEAD
              and slow["verified"] is True, f"{slow['returncode']} {slow['after']['git']}")
checker.check("... and the tree is intact after the killed run", slow["intact"], str(slow["before"]["git"]) + str(slow["after"]["git"]))
nostart = e7_launch.launch(TARGET, ("--no-observe", "suite", SUITE), tmp / "tmp", python="/nonexistent/python")
nostart["name"] = "start failure"
runs.append(nostart)
checker.check("a child that cannot even start: the error is reported and the check AFTER still happened (verified, intact)",
              nostart["start_error"] == "FileNotFoundError" and nostart["returncode"] is None and nostart["verified"] and nostart["intact"],
              str({k: nostart[k] for k in ("start_error", "returncode", "verified", "intact")}))
nogit = tmp / "not_a_repo"
nogit.mkdir()
bad = e7_launch.launch(nogit, ("--no-observe", "suite", "x"), tmp / "tmp", timeout=60)
checker.check("a folder where git cannot verify is NEVER reported intact (verified false, git errors listed)",
              bad["verified"] is False and bad["intact"] is False and bad["before"]["git"]["errors"], str(bad["before"]["git"]))

print("\n9. The evaluated worktree stayed intact")
end = {"git": iso.git_state(TARGET), "tree": iso.tree_fingerprint(TARGET)}
checker.check(f"every one of the {len(runs)} runs left it intact (git state and file fingerprint, before and after)",
              all(r["intact"] for r in runs), str([r["name"] for r in runs if not r["intact"]]))
checker.check("every run's git state was really verified (no git error before or after)", all(r["verified"] for r in runs))
checker.check("the whole session left it exactly as it found it (HEAD, status, every file)", end == start)
checker.finish()
