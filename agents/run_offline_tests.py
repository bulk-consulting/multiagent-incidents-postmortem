"""Offline regression: every test suite that needs no LLM and no external network, each in its own process under
agents/shared/offline_guard.py (any connection outside this machine is blocked and fails the suite).

The integration suites below call the real model; they are NOT part of this regression and must be run on purpose,
with authorization:
    agents.triage.tests.test_llm, agents.triage.tests.test_agent_loop, agents.triage.tests.test_scenarios,
    agents.reporting.tests.test_agent_loop, agents.reporting.tests.test_scenarios

Usage (from the repository root):
    multiagent_env/bin/python agents/run_offline_tests.py            # all offline suites
    multiagent_env/bin/python agents/run_offline_tests.py research   # only the modules whose name contains "research"
Exit code 0 only if every suite passed and no external connection was attempted.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = {  # real LLM calls (no fake client): never in the offline regression
    "agents.triage.tests.test_llm",
    "agents.triage.tests.test_agent_loop",
    "agents.triage.tests.test_scenarios",
    "agents.reporting.tests.test_agent_loop",
    "agents.reporting.tests.test_scenarios",
}
GUARD_EXIT = 3  # offline_guard: an external connection was attempted


def offline_suites(root: Path = ROOT) -> list[str]:
    paths = sorted(list(root.glob("agents/**/tests/test_*.py")) + list(root.glob("rag/**/tests/test_*.py")))
    modules = [".".join(p.relative_to(root).with_suffix("").parts) for p in paths]
    return [m for m in modules if m not in INTEGRATION]


def main() -> int:
    pattern = sys.argv[1] if len(sys.argv) > 1 else ""
    suites = [m for m in offline_suites() if pattern in m]
    failed = []
    for module in suites:
        t0 = time.time()
        proc = subprocess.run([sys.executable, "-m", "agents.shared.offline_guard", module], cwd=ROOT,
                              capture_output=True, text=True, timeout=900)
        out = proc.stdout + proc.stderr
        summary = next((line.strip() for line in reversed(out.splitlines()) if "checks passed" in line), "")
        status = "ok" if proc.returncode == 0 else ("EXTERNAL CALL BLOCKED" if proc.returncode == GUARD_EXIT else "FAILED")
        print(f"{status:22} {module:60} {summary} ({time.time() - t0:.0f}s)", flush=True)
        if proc.returncode != 0:
            failed.append(module)
            print("\n".join("    " + line for line in out.splitlines()[-15:]))
    print(f"\n{len(suites) - len(failed)} of {len(suites)} offline suites passed; excluded (real LLM): {sorted(INTEGRATION)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
