# e7lab: the E7 evaluation lab (branch experiments/llm-as-judge)

Everything experimental for the E7 evaluation lives here. Nothing of it is imported by, or copied into, the evaluated system.

| File | What it is |
| --- | --- |
| `e7_launch.py` | Starts `e7_run.py` in a new process (`python -I -B`, cwd = the evaluated worktree, minimal environment) and says whether the worktree stayed intact (git state + size/mtime of every file, before and after) |
| `e7_run.py` | Entry point inside that process: `suite`, `script` and `cases` modes; the offline setup; the observers; the origin check of every imported module |
| `e7_observe.py` | The passive observers (`Recorder`, `observe`, `RecordingGraph`, `install_observers`): base context, corrections built vs sent, reports built in code, capture completeness and eligibility |
| `e7_offline.py` | Offline isolation inside the process: the real `.env` is never opened (dotenv answered with a synthetic configuration; audit hook refuses and records any open), no write into the evaluated tree, psycopg connections refused and recorded |
| `e7_isolation.py` | `verify_before` / `verify_origins` (all descendants, namespace packages included), `tree_fingerprint`, `git_state` (failures are errors), `safe_write_json` (the only persistence path) |
| `e7_check.py` | PASS/FAIL printing for the lab's tests |
| `tests/` | `test_observe_unit.py`, `test_isolation_unit.py` (stand-ins, no evaluated system); `test_target_equivalence.py` (against the real worktree, offline, about 1 min); `scripts/` (`e2e_cases.py`, `offline_breach.py`, `write_probe.py`, `late_poison.py`, `rejected_run.py`); `faulty_observers.py` (negative controls) |

Run the tests (the existing venv; nothing is installed):

    PY=/home/andre/bulk_projetos/treinamento_dell/multiagent_env/bin/python
    $PY -I -B e7lab/tests/test_observe_unit.py
    $PY -I -B e7lab/tests/test_isolation_unit.py
    $PY -I -B e7lab/tests/test_target_equivalence.py [--target /path/to/worktree]

The tests use the harness' fake model server on loopback with its synthetic key, the offline guard and the synthetic corpus: no
real model, no database, no network. A real run (`e7_run.py ... cases`) needs the real model and the database and is NOT part of E1.

Results are written only under `--out-root` (outside the evaluated tree), masked, never over an existing file. The runner's cases run in memory (`run_case`/`summarize`): no partial file. `suite`/`script` refuse `--no-offline`/`--no-synthetic`. Exit codes of
`e7_run.py`: 3 offline breach (network, `.env`, write, database), 4 origin violation, 5 write refused; a capture problem is reported (`capture`), never an exit code.
