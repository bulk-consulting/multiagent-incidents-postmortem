# Historical experiments (E4 and E5)

This folder keeps only the **data** of the experiments: `results/` (114 files), `datasets/` (the causal evidence
reference) and `postmortems/` (the 12 reworded cases). Their bytes are protected by
`agents/orchestration/tests/fixtures/baseline_artifacts_53b4c2d.json`.

The **runners** that produced the results were removed from this branch in step 2 of the E7 refactor
(`refactor/core-cleanup`). They depended on experimental hooks of the agents (prompt modes, context capture, hidden
incidents, findings budgets, call metadata) that the next steps remove from the production code. They are not lost:
the code that produced every result is at the local annotated tag **`e7-pre-refactor`**, commit
`53b4c2de5c625d24d35f382745e67e5557f86ef8` (branch `integration/e6`).

The evaluation of the refactored system for E7 (7.2 RAG, 7.3 multi-agent system) is `agents/evaluation/run_e7_eval.py`. It
reads the cases and the reference kept here and uses only the public entry points of the graph.

## Reproducing a historical experiment

Run it at the tag, in a separate worktree, never against the refactored code:

    git worktree add ../incident-copilot-historical e7-pre-refactor
    cd ../incident-copilot-historical
    # the same environment as then: the .env (NVIDIA_API_KEY; DeepInfra variables only for the runs that used it),
    # the database with the corpus up, multiagent_env; then, for example:
    multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_cases.py --cases DAN-104 --loop

- The `.env` is not versioned: copy it by hand; never commit it.
- A remote model does not repeat its answers: a new run reproduces the protocol, not the same numbers.
- Levels 4A to 5 read the local context traces (`experiments/context_traces/`, ignored by git, only in the original checkout:
  not copied, not changed by the refactor). Without them those runners can do only their offline parts.
- The DeepInfra runs (Diagnosis and Research skills evaluations) need the DeepInfra variables; a NIM run is not the same
  experiment.
- Each runner's docstring has its usage; the protocols and results are in `docs/E5_Orchestrated_Multi_Agent_System/` and in
  `agents/orchestration/experiments/results/*.md`.

## Index: runner (at the tag) → what it measured → results here

| Runner (removed) | What it measured | Results (`results/`) |
| --- | --- | --- |
| `run_triage.py`, `run_triage_v2.py` | Triage on the 32 E3/E4 questions; two new output fields | `triage_*`, `triage_v2_*` |
| `run_triage_scenarios.py`, `run_triage_trigger_check.py` | Triage on the reworded cases (complete message, conversation); the trigger question | `triage_scenarios_*`, `triage_trigger_check_*` |
| `run_trigger_policy.py` | when to ask about recent changes (policies A and B) through the real graph | `trigger_policy_*` |
| `retrieval_scenarios.py`, `retrieval_variants.py` | search only: position of the right incident for each text and symptom strategy | `retrieval_scenarios_*`, `retrieval_variants_*` |
| `run_research_scenarios.py` | Research agent on the Triage texts: found and deepened the right incident | `research_scenarios_*` |
| `run_diagnosis_cases.py` | Research → Diagnosis on the cases (refinement loop, right incident hidden) | `diagnosis_cases_*` |
| `run_diagnosis_config.py` | Diagnosis model settings (repeatability) | `diagnosis_config_*`, `diagnosis_config_findings/` |
| `capture_walkthrough.py` | step-by-step recording of one investigation (input of `visual/build_replay.py`) | `walkthrough_*`, replays in `agents/orchestration/visual/` |
| `run_rag_retrieval_benchmark.py`, `rag_benchmark_lib.py` | RAG benchmark levels 1 and 2 (rankings, consolidation, counterfactuals) | `rag_retrieval_benchmark_*` |
| `candidate_representation_3a.py` | level 3a: the candidate list shown to the Research agent | (in its doc) |
| `causal_coverage_4a.py` | level 4A: coverage of the causal evidence along a captured run | (in the 4A doc) |
| `causal_format_4b1.py`, `run_causal_diagnosis_4b2.py`, `causal_selection_4b3.py` | levels 4B.1–4B.3: formatting and selection of the findings, effect on the Diagnosis | `causal_format_4b1_*`, `causal_diagnosis_4b2_*`, `causal_selection_4b3_*` |
| `run_selection_replay_5.py` | level 5: the deepening decision replayed on frozen histories | `selection_replay_5_*` |
| `run_integrated_rag_eval.py` | E5 integrated evaluation of the RAG candidates; Research skills evaluation (`--skills`) | `integrated_rag_eval_*`, `research_skills_*`, `integrated_blind_scores_frozen*` |
| `run_diagnosis_skills_eval.py` | Diagnosis skills: procedural skill against the legacy prompt (DeepInfra) | `diagnosis_skills_*` |

The test suites of these runners (`orchestration/tests/test_causal_*`, `test_diagnosis_skills_eval`,
`test_findings_budget_4b1_reproduction`, `test_integrated_rag_eval`, `test_rag_benchmark`, `test_runner_capture`,
`test_selection_replay_5`, `test_skills_eval`) are at the tag too. The functional checks of the mixed suites stayed in
this branch: see "Step 2" in `agents/orchestration/tests/fixtures/README.md`.
