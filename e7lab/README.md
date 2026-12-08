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
| `e7_packets.py` | E3: the Judge's packets, one per rubric and execution, built ONLY from an association verified by the E2 and an eligible rubric (`NotJudged` otherwise), from explicit field lists (`ALLOWED`/`NESTED`); J3 blind to the evidence, no reference for J1/J2/J4, opaque packet ids, leak guards |
| `e7_judge.py` | E3: `JudgeConfig` (provider, model and endpoint are explicit, no default), `OpenAICompatibleClient` (standard library; not run against a real provider yet), prompts from the frozen rubrics, strict validation of the structured answers (types, ranges, ids, literal claims, quotes checked by code, J3 score derived from the parts), one repair turn, provider retries, the per-judgment record, `judge_case` / `judge_batch` / `write_batch` |
| `e7_judge_metrics.py` | E3: aggregation of the records: the Judge's own health (judged / invalid / judge_error), the not-judged by E2 reason code, and the agents' results (J1; J2/J4 faithfulness, invented remediation, language; J3 graded and contradiction_only apart), never combined |
| `e7_judge_run.py` | E3: the pilot's entry point (a process of its own): `--pair RESULTS,OBSERVATIONS` (E1 outputs of one run) `--target` plans (no call, nothing written) or, with `--run --config --out-root --prefix`, judges and writes packets, blind key and records (with provenance and summary) |
| `JUDGE_PROMPT_VERSIONS.md` | E3: prompt versions v1/v2/v3 of the Judge, hashes, experimental evidence and limitations |
| `judge_config.deepinfra.json` | E3: the initial Judge configuration (DeepInfra, openai/gpt-oss-120b); only the NAME of the key variable, never a key |
| `tests/` | `test_observe_unit.py`, `test_isolation_unit.py` (stand-ins, no evaluated system); `test_target_equivalence.py` (against the real worktree, offline, about 1 min); `scripts/` (`e2e_cases.py`, `offline_breach.py`, `write_probe.py`, `late_poison.py`, `rejected_run.py`); `faulty_observers.py` (negative controls); E2: `test_cases.py`, `test_metrics.py` (section 11: the Codex E2 counterexamples), `scripts/pt_analyst.py`; E3: `test_judge.py` (simulated Judge, negative controls, loopback HTTP server) |

Run the tests (the existing venv; nothing is installed):

    PY=/home/andre/bulk_projetos/treinamento_dell/multiagent_env/bin/python
    $PY -I -B e7lab/tests/test_observe_unit.py
    $PY -I -B e7lab/tests/test_isolation_unit.py
    $PY -I -B e7lab/tests/test_target_equivalence.py [--target /path/to/worktree]
    $PY -I -B e7lab/tests/test_cases.py
    $PY -I -B e7lab/tests/test_metrics.py
    $PY -I -B e7lab/tests/test_judge.py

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

## The Judge (E3)

Offline only so far: no Judge client has been run against a provider, and no real case has been judged.

**Initial configuration** (`judge_config.deepinfra.json`; nothing is defaulted, there is no fallback to another model or provider):

    provider deepinfra | base_url https://api.deepinfra.com/v1/openai | model openai/gpt-oss-120b
    reasoning_effort medium | max_tokens 8192 (reasoning and answer share it) | temperature 0 (null: the field is not sent)
    key: the process environment variable DEEPINFRA_API_KEY, set by whoever starts the Judge process (the config only NAMES it; api_key_file is
         the alternative). A project `.env` is never read. Missing key: missing_api_key, no request is made.

`OpenAICompatibleClient` sends `model`, `messages`, `max_tokens`, `temperature` and `reasoning_effort` (only the ones configured) to `<base_url>/chat/completions`.
The final answer is `message.content`; the reasoning the provider returns apart (`reasoning_content` or `reasoning`) is kept out of it: it never reaches the
validator or the repair turn, and the record keeps only its size and hash (`keep_reasoning: true` keeps the text). An answer cut by the limit
(`finish_reason: length`, e.g. all of it spent reasoning) is the provider error `output_limit`, not an invalid answer, and is not retried. Tokens: prompt and
completion as reported, `reasoning_tokens` shown apart and INCLUDED in completion (total = prompt + completion, the reasoning is never added again); a provider
that EXPLICITLY reports another model than the configured one did not give a judgment of the configured Judge: the answer is NOT validated, repaired or retried;
the record is `judge_error` with `model_mismatch: the provider reported X, the configured model is Y` in `errors`, and the attempt keeps its raw answer, model
reported, tokens, finish reason and latency (the tokens were billed, so they stay in the totals). The lab never switches or substitutes the model. A provider that names
NO model is a different case: the answer is judged, the attempt says `model_matches: null` and the health counts it in `model_unidentified` (apart from
`model_mismatches`). The field names above follow the OpenAI convention and other hosts of the same model; whether DeepInfra uses exactly them is to be confirmed
in the (authorized) access check of the pilot.

**Answer also found in the evidence.** When a Diagnosis cause (J2) or the Reporting summary/message (J4) is found WHOLE (40+ characters) and verbatim inside the
evidence it is judged against, the record carries `answer_verbatim_in_evidence: {flag, fields}` and the health counts the flagged records. It is information
only: it never makes a rubric ineligible and is not part of the packet. Limitation: a textual coincidence proves neither contamination (the agent may have copied
the sentence faithfully, which is what it should do) nor that the claim is semantically grounded; whoever reads the results may use the flag to look at those
records, nothing more. The structural protections do not depend on it: provenance and association (E2), the allowed fields, the blinding, and the code check of
every quote against the captured evidence.

**Units, quotes and J3 (what the Judge must answer).** The units of J2 and J4 are fixed by the lab from the answer's own fields and positions
(`e7_packets.j2_units` / `j4_units`): J2, the non-empty `cause`, `matches` and `differs` of each hypothesis (`hypotheses[0].cause`...); J4, `summary`,
`message` and, per cause, `causes[i].root_cause` and each `remediation_steps[j]`, `changes[j]` and `prevention_checklist[j]`. The Judge answers ONE verdict per
unit, by its id; a unit missing, repeated or outside the list makes the answer invalid (one repair, then `invalid`), the section/field comes from the unit (the
Judge cannot declare it) and the claims in the result are exactly the expected units, so the denominators never depend on how many items the Judge returned.
Deviation to note: the frozen rubric text says "each sentence"; the lab's unit is the whole field/item (a code split of free text into sentences is not reliable
and would change the denominators), and the prompt says so; a field with mixed support gets `partial`. A quote must lie WHOLE inside ONE allowed source (the
evidence text, the incident description, each symptom; J1: its own passage): the sources are never joined. Limit: the evidence text is ONE source, so a quote that
crosses two passages inside it is not detected. J3 receives only `index` and `cause` of each hypothesis (`matches` and `differs` cite the evidence), enforced by
a J3-specific allowlist; its score 2 needs `matches` in EVERY required part (a required part is established by the reference: `not_decidable` there is refused;
the parts the reference leaves undetermined stay `not_decidable` and do not lower it); `not_decidable` as a score only when the reference establishes no required part.

**Robustness and identity.** Every field of a Judge answer is type-checked before it is used as a key or an index; an answer no check anticipated is `invalid`, never
an aborted batch. A body cut while read is the retryable provider error `incomplete_response`. The model the provider names is read before anything else: an
explicit divergence ends the judgment as `judge_error` (`model_mismatch`) even when the answer is empty, cut or malformed, without retry. The pilot refuses before
any call: results of another commit than `--target`, observations of another worktree, a run (or an execution) that would be judged twice, and an output prefix
the write itself would refuse (`e7_isolation.destination`, the rule `safe_write_json` applies). Packets, blind key and records are reconciled (same judgments)
before anything is written. The exact key value the client loaded is masked wherever text persists (raw answers, errors, reasoning, result, every written file)
and is never sent back to the provider in the repair turn, whatever its format. Validation diagnostics never include a free value of the answer (only its kind and size, or the count of unexpected keys), so no truncated or reformatted copy of a reflected key can escape the mask. A repeated rubric in `--rubrics` is refused before any call, and the preflight also refuses a prefix whose final file names (suffix included) exceed the file system's name or path limit. The recorded configuration includes the sanitized endpoint
(`scheme://host[:port]/path`) and every operational parameter, and its hash covers them; a `base_url` with credentials, query, parameters or fragment is refused.

**Citation instructions (after the pilot).** In the first pilot (2 development cases) 42 of 77 J1/J2/J4 items had no valid quote: 37 copied the text under judgment,
2 had ellipses, 2 had a letter or a final period changed, 1 was a paraphrase; the validator had no false positive. The Judge's system prompt for J1, J2 and J4 now has a
`citation protocol` (`e7_judge.citation_protocol`): the text under judgment is the object and never a source; a quote is one literal contiguous excerpt of one allowed
source; no paraphrase, ellipsis, join or edited end; without evidence the verdict is `unsupported` with an empty quote, never an invented quote; search before `unsupported`;
with a synthetic example. The validator, the units, the denominators, the scales and the rubrics did not change. Known limit: an `unsupported` verdict may have an empty quote
(the rubric), so code cannot check it; in the pilot 3 `matches` that the evidence did support were so judged (reviewed by hand, see the pilot's diagnosis).

**Semantic instructions of J2 and J4 (after the complementary run).** In the complementary J4 run, all 22 valid verdicts were `unsupported` (12 remediation steps, 10 prevention
items) and the instructions may have contributed (not confirmed): they tied "no excerpt I can copy" to `unsupported`, and the rubric words (`stated`, `not in`) lean literal. J2 and J4 now
have a `grounding protocol` (`e7_judge.grounding_protocol`): grounding is a relation of MEANING between the claim and the sources; wording need not match; a paraphrase,
translation, change of tense or reformulation that keeps the meaning can be supported; a plan is not an action done and another incident's event is not this incident's;
`unsupported` means no semantic support, never "no identical wording"; the literal requirement applies to the QUOTE only, which may be worded differently from the claim;
in J4 a recommendation is judged by context and applicability. The old sentence that made a missing excerpt `unsupported` was replaced (J2/J4 only; the J1 and J3 prompts are
byte-identical to the second pass, pinned by hash in the tests). Validator, units, denominators, scales and the frozen rubrics did not change. The offline tests check what the
prompt says and what the validator accepts; they are NOT evidence that the real model now judges correctly: that is the calibration. The 22 items are not
automatically false negatives: the 12 remediation steps are written in the past ("Audited ...") while the sources show another incident's PLANS ("We will audit ...") or events,
so a human must decide them. Timeout adopted for the next evaluations: `timeout_s` 240 in `judge_config.deepinfra.json` (it was 120; the J4 run of the case with 27 units took 154.5 s after three
timeouts at 120 s); no other model parameter moved. The three prompt versions, their hashes, the evidence and the limitations are in `JUDGE_PROMPT_VERSIONS.md`.

**Read-only PostgreSQL in the REAL runs (`e7_dbguard.py`, implemented).** `e7_run.py cases` installs the guard before any project module is imported: the two psycopg entries the
system uses (`psycopg.connect`, `Connection.connect`; rag/busca.py opens one connection per search) are wrapped so that EVERY connection gets `-c default_transaction_read_only=on`
appended last to its startup options, is VERIFIED on itself (`current_setting('default_transaction_read_only')` and `('transaction_read_only')` must both read `on`; the check
is a read, no write is ever attempted) and gets `connection.read_only = True` (`BEGIN READ ONLY`). A connection that cannot be proven is closed and `ReadOnlyViolation` (a
BaseException: the runner's `except Exception` and the retry policies do not swallow it) is raised; refusals are also kept and make the run exit with the breach code 3.
Before the first case a PREFLIGHT opens one guarded connection: if it fails, the run ends before any investigation. The results carry `run.db_guard` (counts, first verification
with values and server version, preflight, refusals; never a DSN, password or host). Limits: it governs the connections the system opens through psycopg (the only ones it
has); it is the database's read-only mode, not a revoked privilege (a read-only role would be a second layer, outside the lab); the tests use a stand-in server, so the
behavior of the real server is shown only by the preflight of each real run.

**Running the pilot, reproducibly** (inputs are the E1 outputs, verified by the E2 when each packet is built):

    # 1. the runs (E1; need the real model and database: NOT part of E3), one launch per start mode, Portuguese cases in their own with --pt-analyst
    e7_launch / e7_run.py --out-root R --obs-out obs_conv.json  cases --start conversation --cases ... --out results_conv.json
    # 2. the plan: nothing is called, nothing written
    python -I -B e7lab/e7_judge_run.py --pair R/results_conv.json,R/obs_conv.json --target <worktree>
    # 3. the judgment (the key is in this process' environment only)
    DEEPINFRA_API_KEY=... python -I -B e7lab/e7_judge_run.py --pair ... --target <worktree> --run \
        --config e7lab/judge_config.deepinfra.json --out-root J --prefix pilot1 [--salt S]
    # 4. a second pass over the same packets: the same command with --prefix pilot2 and the SAME --salt from J/pilot1.blind_key.json

The same inputs, configuration and salt give byte-identical packets and blind key; the Judge's answers may differ between passes (temperature 0 does not
guarantee determinism), which is what the second pass measures. The records carry the hashes of the packet, the prompt and the rubric, and `provenance` has the
lab commit and the sha256 of every input file.

`record["status"]`: `judged` (a valid answer; negative verdicts are results), `invalid` (two invalid answers: a Judge error), `judge_error` (the
provider failed, or explicitly reported another model than the configured one), `not_evaluable` / `not_applicable` (decided by the E2 before any call; reason code kept).
