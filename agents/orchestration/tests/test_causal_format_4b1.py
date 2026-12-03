"""Test: benchmark 4B.1 (agents/orchestration/experiments/causal_format_4b1.py). No LLM.

Unit part: synthetic findings, no database. Integration part (only if the local text traces and the database are
available; the database is read only): A reproduces the captured hashes and the 4A numbers, no variant passes 30,000,
B records its exclusions, C keeps every finding, chunk and baseline content without regressions, and the traces are
not changed.

Run from the repository root:
    python -m agents.orchestration.tests.test_causal_format_4b1
"""
import copy
import hashlib
import inspect
import json
from pathlib import Path

from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.orchestration.experiments import causal_format_4b1 as fb
from agents.triage.tests.checks import Checker

checker = Checker()


def finding(pm, deepened=True, passages=(), summary="A summary.", why="Because."):
    return {"post_mortem_id": pm, "company": "Co", "title": "T", "summary": summary, "deepened": deepened,
            **({"why": why, "passages": [{"section": "S", "content": c, "query_source": "llm"} for c in passages]} if deepened else {})}


def words(n, tag="w"):
    return " ".join(f"{tag}{i}" for i in range(n))  # ~ (len(tag)+2..4) chars per word


print("Rendering copy")
small = [finding("DAN-001", passages=[words(400), words(50)]), finding("DAN-002", deepened=False),
         finding("DAN-003", passages=[words(30)])]
checker.check("with the A limits, the local copy is byte for byte prompts.findings_text",
              fb.render(small)[0] == dp.findings_text(small))
big = [finding(f"DAN-{k:03d}", passages=[words(700, f"p{k}x")] * 4) for k in range(12)]
checker.check("...also when the global limit leaves findings out (same note)", fb.render(big)[0] == dp.findings_text(big)
              and "more past incidents left out for length" in fb.render(big)[0])

print("\nVariant B: global limit")
mid = [finding(f"DAN-{k:03d}", passages=[words(600, f"q{k}x")] * 3) for k in range(8)]
text_a, shown_a = fb.render(mid)
text_b, shown_b = fb.render(mid, default_limit=fb.B_LIMIT)
n_a, n_b = fb.presented_count(mid, shown_a, text_a), fb.presented_count(mid, shown_b, text_b)
checker.check("B with longer passages presents fewer findings than A here (the global rule of the code)", n_b < n_a == 8)
rec = {"findings_text": {"findings": [{"post_mortem_id": f["post_mortem_id"], "included": True,
                                       "parts": [{"kind": "passage", "key": f"{f['post_mortem_id']}-{j}", "normalized_chars": len(p["content"]),
                                                  "original": {"text": p["content"]}} for j, p in enumerate(f["passages"])]} for f in mid],
                         "excluded_by_global_limit": [], "rendered": {}}}
exp = fb.experimental_record(rec, mid, text_b, shown_b, "B")
checker.check("the experimental record lists exactly the findings B leaves out, marked excluded",
              exp["findings_text"]["excluded_by_global_limit"] == [f["post_mortem_id"] for f in mid[n_b:]]
              and all(f["included"] is False for f in exp["findings_text"]["findings"][n_b:]))
checker.check("the copy is marked experimental, not a model call, and the original is untouched",
              exp["experimental"]["not_a_model_call"] and "experimental" not in rec and rec["findings_text"]["excluded_by_global_limit"] == [])

print("\nVariant C: distribution")
c_find = [finding("DAN-010", passages=[words(300, "a"), words(260, "b"), words(40, "c")]), finding("DAN-011", passages=[words(500, "d")])]
text_a, shown_a = fb.render(c_find)
n = fb.presented_count(c_find, shown_a, text_a)
limits, passes = fb.distribute_c(c_find, n)
text_c, shown_c = fb.render(c_find, limits, presented=n)
checker.check("C stays within 30,000 rendered characters and presents the same findings, in the same order",
              len(text_c) <= fb.TOTAL and fb.presented_count(c_find, shown_c, text_c) == n
              and [line for line in text_c.splitlines() if line.startswith("### ")] == [line for line in text_a.splitlines() if line.startswith("### ")])
checker.check("C keeps every A passage as a prefix (no informative content lost; only the ' …' marker can go)",
              all(shown_c[key].startswith(shown_a[key].removesuffix(" …")) for key in shown_a))
checker.check("with enough room every truncated passage reaches its full text (no marker left)",
              all(not fb.is_truncated(c_find[k]["passages"][j]["content"], shown_c[(k, j)]) for (k, j) in shown_c))
checker.check("deterministic: the same limits twice", fb.distribute_c(c_find, n) == (limits, passes))
tight = fb.TOTAL - len(text_a)
short_long = [finding("DAN-020", passages=[words(220, "s"), words(5000, "L")])]
ta, sa = fb.render(short_long)
lim, _ = fb.distribute_c(short_long, 1)
tc, sc = fb.render(short_long, lim, presented=1)
checker.check("redistribution: the passage that reaches its full text stops, the other takes the rest of the room",
              not fb.is_truncated(short_long[0]["passages"][0]["content"], sc[(0, 0)])
              and fb.is_truncated(short_long[0]["passages"][1]["content"], sc[(0, 1)]) and 0 <= fb.TOTAL - len(tc) < 20
              and len(" ".join(short_long[0]["passages"][0]["content"].split())) > fb.A_LIMIT)
many = [finding(f"DAN-{k:03d}", passages=[chr(97 + k) * 2000]) for k in range(5)]  # no spaces: grows 1 char per char
base_len = len(fb.render(many)[0])
lim2, _ = fb.distribute_c(many, 5, total=base_len + 3)
checker.check("room smaller than the number of passages: 1 character each to the first ones, in rendering order",
              [lim2[(k, 0)] - fb.A_LIMIT for k in range(5)] == [1, 1, 1, 0, 0] and len(fb.render(many, lim2, presented=5)[0]) == base_len + 3)
wordy = [finding(f"DAN-{k:03d}", passages=[words(400, f"m{k}x")]) for k in range(5)]
wordy_len = len(fb.render(wordy)[0])
lim3, _ = fb.distribute_c(wordy, 5, total=wordy_len + 3)
checker.check("...and when no passage can grow within the room (whole words), nothing passes the total",
              len(fb.render(wordy, lim3, presented=5)[0]) <= wordy_len + 3)
full_one = [finding("DAN-030", passages=[words(250, "z")])]
text_full, shown_full = fb.render(full_one, {(0, 0): 10_000}, presented=1)
checker.check("marker accounting: a passage shown in full has no ' …' and the rendered length is measured on the text",
              not shown_full[(0, 0)].endswith(" …") and shown_full[(0, 0)] == " ".join(full_one[0]["passages"][0]["content"].split()))

print("\nNo causal label in the formatting")
saved = cc.REFERENCE
cc.REFERENCE = Path("/nonexistent/causal_reference.json")
try:
    fb.distribute_c(c_find, n)
    fb.render(c_find, default_limit=fb.B_LIMIT)
    formatting_ok = True
except Exception:  # noqa: BLE001
    formatting_ok = False
finally:
    cc.REFERENCE = saved
sources = inspect.getsource(fb.render) + inspect.getsource(fb.distribute_c)
code = "\n".join(line for line in sources.splitlines() if not line.strip().startswith(('"', "#")) and '"""' not in line)
checker.check("render and distribute_c work without the reference file and do not use the evaluator or the reference",
              formatting_ok and not any(w in code for w in ("cc.", "REFERENCE", "analyze", "causal_evidence", "element")))

traces = sorted((fb.TRACES).glob("diagnosis_cases_*/*.jsonl"))
try:
    corpus = fb.Corpus() if traces else None
except Exception:  # noqa: BLE001 - no database: integration skipped
    corpus = None
if corpus is None:
    print("\n(integration skipped: no local text traces or no database)")
else:
    print("\nIntegration on the captured runs (read-only database)")
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in traces}
    result = fb.run(corpus)
    rounds = result["rounds"]
    checker.check("10 rounds evaluated, none skipped, A reproduces the three captured hashes in all of them",
                  len(rounds) == 10 and not result["skipped"] and all(r["replay"]["replay_ok"] for r in rounds))
    last_a = result["groups"]["last_round_per_case"]["A"]
    checker.check("A reproduces the 4A numbers (last round): elements 20/16/2/31/2, quotes 49/7/33/31/20/6",
                  last_a["elements"] == {"complete": 20, "partial": 16, "summary_only": 2, "absent": 31, "unknown": 2}
                  and last_a["quotes"] == {"delivered": 49, "partially_kept": 7, "truncated": 33, "discarded_selection": 31,
                                           "not_retrieved": 20, "unknown": 6})
    checker.check("no variant passes 30,000 rendered characters", all(r["variants"][v]["rendered_chars"] <= fb.TOTAL for r in rounds for v in "ABC"))
    b018 = next(r for r in rounds if r["case"] == "DAN-018" and r["research_round"] == 2)
    checker.check("B records its global-limit exclusions (DAN-018 round 2 leaves out the expected incident itself)",
                  "DAN-018" in b018["variants"]["B"]["findings_excluded_by_global_limit"]
                  and b018["variants"]["B"]["findings_presented"] < b018["variants"]["A"]["findings_presented"])
    checker.check("C presents exactly A's findings in every round and has no coverage regression (elements or quotes)",
                  all(r["variants"]["C"]["findings_presented"] == r["variants"]["A"]["findings_presented"]
                      and not r["A_vs_C"]["element_regressions"] and r["A_vs_C"]["quote_regressions"] == 0 for r in rounds))
    # C keeps every A passage as a prefix, on the real findings
    reference = json.loads(cc.REFERENCE.read_text())
    prefix_ok = True
    for path in traces:
        records, _, _ = cc.load_trace(path)
        rows = {r["case"]: r for r in json.loads((fb.RESULTS / f"{path.parent.name}.json").read_text())}
        for case in dict.fromkeys(r["case"] for r in records):
            for rnd in sorted({r["research_round"] for r in records if r["case"] == case}):
                sel = cc.select_records(records, case, rnd)
                findings, _ = fb.reconstruct(sel, rows[case], corpus)
                ta, sa = fb.render(findings)
                na = fb.presented_count(findings, sa, ta)
                lim, _ = fb.distribute_c(findings, na)
                tc, sc = fb.render(findings, lim, presented=na)
                prefix_ok &= all(sc[k].startswith(sa[k].removesuffix(" …")) for k in sa) and set(sc) == set(sa)
    checker.check("C keeps every baseline passage (same chunks, A text as prefix) in all 10 rounds", prefix_ok)
    after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in traces}
    checker.check("the original traces are unchanged", before == after)

checker.finish()
