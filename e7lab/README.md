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
| `e7_cases.py` | E2: the 12 development cases (by path + hash, `cases/development_cases.json`, with their limitations) and the 4 reserved cases (`cases/reserved/`: four new scenarios selected on purpose, with reserved targets; frozen DEFINITIVELY on 2026-12-08 after the review recorded in `cases/reserved/REVISAO_HUMANA_RESERVA.md`: approval by André with AI assistance and independent technical checks by Codex; not an independent human validation nor an empirical demonstration of the system's quality); `build` / `verify` |
| `e7_metrics.py` | E2: deterministic metrics per case and aggregated, also per split and start mode (pass / fail / measured / not_applicable / not_evaluable); exact and acceptable recall apart; coverage per element part over the Summary line and the passages; decisions read from the capture (a technical fallback is not_evaluable); semantic eligibility per rubric with a `reason_code` |
| `rubrics/` | E2: J1–J4 rubrics, version 2 (`rubrics.json` + `RUBRICAS_J1_J4.md`): J3 blind to the evidence with reference scopes and `not_decidable`; no Judge client yet |
| `tests/` | `test_observe_unit.py`, `test_isolation_unit.py` (stand-ins, no evaluated system); `test_target_equivalence.py` (against the real worktree, offline, about 1 min); `scripts/` (`e2e_cases.py`, `offline_breach.py`, `write_probe.py`, `late_poison.py`, `rejected_run.py`); `faulty_observers.py` (negative controls); E2: `test_cases.py`, `test_metrics.py` (section 11: the Codex E2 counterexamples), `scripts/pt_analyst.py` |

Run the tests (the existing venv; nothing is installed):

    PY=/home/andre/bulk_projetos/treinamento_dell/multiagent_env/bin/python
    $PY -I -B e7lab/tests/test_observe_unit.py
    $PY -I -B e7lab/tests/test_isolation_unit.py
    $PY -I -B e7lab/tests/test_target_equivalence.py [--target /path/to/worktree]
    $PY -I -B e7lab/tests/test_cases.py
    $PY -I -B e7lab/tests/test_metrics.py

The reserved cases are NOT run during development and never used to choose or tune an improvement.
`e7_run.py ... cases --pt-analyst` lets the runner's simulated analyst also match Portuguese questions, in that process only
(`use_pt_analyst`: the runner's KEYWORDS extended in memory, English lists kept; the runner's file is not changed). Enable it
ONLY for the Portuguese cases, in a launch of their own (a separate subprocess): the change lasts until the process ends and
can change the answer to an English question (`Did the failover finish?`: symptoms → trigger + symptoms). English cases run
without the option, through the runner's original path; the equivalence of the English answers holds only for those runs.

The tests use the harness' fake model server on loopback with its synthetic key, the offline guard and the synthetic corpus: no
real model, no database, no network. A real run (`e7_run.py ... cases`) needs the real model and the database and is NOT part of E1.

Results are written only under `--out-root` (outside the evaluated tree), masked, never over an existing file. The runner's cases run in memory (`run_case`/`summarize`): no partial file. `suite`/`script` refuse `--no-offline`/`--no-synthetic`. Exit codes of
`e7_run.py`: 3 offline breach (network, `.env`, write, database), 4 origin violation, 5 write refused; a capture problem is reported (`capture`), never an exit code.
