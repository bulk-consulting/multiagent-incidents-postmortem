"""Test: the production findings text reproduces benchmark 4B.1 in its 10 frozen rounds: budget "legacy" = variant A and
budget "dynamic" = variant C (SHA-256 of the text), and the Diagnosis capture records the same text. Also checks that
the historical benchmarks keep their original parameters. No LLM. Needs the local text traces of the 4A captures (not
versioned) and the local database (read only, to rebuild the frozen findings); without them only the parameter checks
run.

Run from the repository root:
    python -m agents.orchestration.tests.test_findings_budget_4b1_reproduction
"""
import json

from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.orchestration.experiments import causal_format_4b1 as fb
from agents.orchestration.experiments import rag_benchmark_lib as lib
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as b2
from agents.research import tools
from agents.shared.context_trace import sha256 as sha
from agents.triage.tests.checks import Checker

checker = Checker()
RESULTS_4B1 = fb.RESULTS / "causal_format_4b1_2026-12-01.json"

print("The historical benchmarks keep their parameters")
prompts_source = open(dp.__file__).read()
checker.check("production defaults are the development baseline D (10 + 10, dynamic findings text)",
              tools.EXTRA_FROM_LLM == 10 and '\nFINDINGS_BUDGET = "dynamic"' in prompts_source)
checker.check("importing the 4B.1 module pins the legacy text for the replays (the control A of the historical runs)",
              dp.FINDINGS_BUDGET == "legacy")
checker.check("the 4B.1 module pins the legacy findings text (4B.2 and 4B.3 import it)",
              "dp.FINDINGS_BUDGET = \"legacy\"" in open(fb.__file__).read() and b2.fb is fb)
checker.check("the retrieval benchmark copy keeps the historical 10 + 5", lib.EXTRA_FROM_LLM == 5 and lib.N_DOCS_PER_QUERY == 10)
checker.check("4B.2 still expects the historical Diagnosis settings and variants A x C",
              b2.EXPECTED_SETTINGS["temperature"] == 0 and b2.VARIANTS == ("A", "C"))

trace_dirs = sorted(fb.TRACES.glob("diagnosis_cases_*"))
if len(trace_dirs) != 3 or not RESULTS_4B1.exists():
    print("\n(the local 4A text traces are not present: reproduction checks skipped)")
    checker.finish()
    raise SystemExit

print("\nThe 10 frozen rounds of 4B.1")
expected = {(r["case"], r["research_round"]): r["variants"] for r in json.loads(RESULTS_4B1.read_text())["rounds"]}
corpus = fb.Corpus()
seen, same_a, same_c, trace_ok, chars, rebuilt = [], 0, 0, 0, {}, []
for d in trace_dirs:
    records, _, problems = cc.load_trace(next(d.glob("*.jsonl")))
    rows = {r["case"]: r for r in json.loads((fb.RESULTS / f"{d.name}.json").read_text())}
    for case in dict.fromkeys(r["case"] for r in records):
        for rnd in sorted({r["research_round"] for r in records if r["case"] == case}):
            findings, _ = fb.reconstruct(cc.select_records(records, case, rnd), rows[case], corpus)  # raises on hash mismatch
            legacy, dynamic = dp.findings_text(findings, budget="legacy"), dp.findings_text(findings, budget="dynamic")
            variants = expected[(case, rnd)]
            same_a += sha(legacy) == variants["A"]["findings_text_sha256"]
            same_c += sha(dynamic) == variants["C"]["findings_text_sha256"]
            trace_ok += dp.findings_text_trace(findings, "metadata", budget="dynamic")["rendered"]["sha256"] == sha(dynamic)
            seen.append((case, rnd))
            rebuilt.append(findings)
            chars[(case, rnd)] = (len(legacy), len(dynamic))
checker.check("the 10 rounds of 4B.1 (8 incidents, 2 with a refinement round) were rebuilt",
              len(seen) == 10 and set(seen) == set(expected))
checker.check("legacy = variant A in the 10 rounds", same_a == 10, f"{same_a}/10")
checker.check("dynamic = variant C in the 10 rounds", same_c == 10, f"{same_c}/10")
checker.check("the Diagnosis capture records the dynamic text it renders (10 rounds)", trace_ok == 10)
checker.check("dynamic stays within 30,000 rendered characters and never shortens the legacy text",
              all(a <= c <= dp.MAX_TOTAL_CHARS for a, c in chars.values()))
checker.check("with the pin in force, the default (no budget argument) is the legacy text in the 10 rounds",
              all(dp.findings_text(f) == dp.findings_text(f, budget="legacy") for f in rebuilt))

checker.finish()
