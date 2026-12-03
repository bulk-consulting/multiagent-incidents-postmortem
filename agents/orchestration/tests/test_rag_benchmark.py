"""Test: the pure functions of the RAG benchmark (agents/orchestration/experiments/rag_benchmark_lib.py).

Synthetic data only: no database, no embedding model, no LLM. One part checks that the copy of the consolidation
rules is exact, by running the REAL tool (agents/research/tools.py find_similar_incidents) with a fake search.

Run from the repository root:
    python -m agents.orchestration.tests.test_rag_benchmark
"""
import math
import random

from langchain_core.messages import ToolMessage

from agents.orchestration.experiments import rag_benchmark_lib as lib
from agents.research import tools
from agents.triage.tests.checks import Checker

checker = Checker()


def ranking(*pairs):
    return lib.order_ranking(pairs)


print("Rankings and ties")
r = ranking(("DAN-003", 0.5), ("DAN-001", 0.9), ("DAN-002", 0.5), ("DAN-004", 0.1))
checker.check("sorted by similarity; ties keep the post_mortem_id order (as rag/busca.py)",
              [p for p, _ in r] == ["DAN-001", "DAN-002", "DAN-003", "DAN-004"])
checker.check("top_k leaves out the excluded IDs, then cuts", lib.top_k(r, 2, exclude={"DAN-001"}) == [("DAN-002", 0.5), ("DAN-003", 0.5)])
checker.check("rank_of is 1-based; a missing target is None", lib.rank_of(r, "DAN-003") == 3 and lib.rank_of(r, "DAN-999") is None)

print("\nQueries kept and dropped")
used, dropped = lib.split_queries(["  q1 ", "", "q2", "q3", "   "])
checker.check("strip, drop empty ones, keep 2, the rest are dropped", used == ["q1", "q2"] and dropped == ["q3"])

print("\nConsolidation of scores")
merged = lib.merge_max([[("A", 0.6), ("B", 0.5)], [("B", 0.8), ("C", 0.6)]])
checker.check("deduplicated, highest similarity kept", dict(merged) == {"A": 0.6, "B": 0.8, "C": 0.6})
checker.check("ordered by similarity; a tie keeps the first seen (A before C)", [p for p, _ in merged] == ["B", "A", "C"])

print("\nThe first call of a round (10 from the description + 5 extras)")
desc = ranking(*[(f"D{n:02d}", 0.5 - n / 100) for n in range(30)])
q1 = ranking(*[(f"Q{n:02d}", 0.9 - n / 100) for n in range(30)], ("D00", 0.95))
step = lib.first_call(desc, [q1])
checker.check("the description's 10 are kept first, even with lower similarity than the extras",
              [p for p, _ in step["presented"][:10]] == [f"D{n:02d}" for n in range(10)])
checker.check("an extra already guaranteed by the description is not counted twice",
              "D00" not in [p for p, _ in step["extras"]] and len(step["presented"]) == 15)
checker.check("only 5 extras are presented", [p for p, _ in step["presented"][10:]] == ["Q00", "Q01", "Q02", "Q03", "Q04"])
checker.check("why a candidate is missing: cut by the extras limit",
              lib.exclusion_reason(step, "Q07").startswith("cut by the extras limit (position 8 of 9"))
checker.check("why a candidate is missing: never in any top 10", lib.exclusion_reason(step, "Q20").startswith("not in the top-k"))
checker.check("extras needed: 0 if guaranteed, the extra's position, None if never retrieved",
              lib.extras_needed(step, "D03") == 0 and lib.extras_needed(step, "Q07") == 8 and lib.extras_needed(step, "Q20") is None)
step_ex = lib.first_call(desc, [q1], exclude={"D00", "Q00"})
checker.check("excluded IDs never come back", not {"D00", "Q00"} & {p for p, _ in step_ex["presented"]})

print("\nLater calls and the accumulated position")
q2 = ranking(*[(f"Q{n:02d}", 0.9 - n / 100) for n in range(30)])
replay = lib.replay_round(desc, [[q1], [q2]])
second = replay["steps"][1]
checker.check("a later call leaves out what was presented before and keeps 10",
              [p for p, _ in second["presented"]] == [f"Q{n:02d}" for n in range(5, 15)])
checker.check("first-search position differs from the accumulated position (Q07: absent first, 18th accumulated)",
              lib.rank_of(replay["steps"][0]["presented"], "Q07") is None and lib.rank_of(replay["accumulated"], "Q07") == 18)

print("\nCounterfactual strategies")
d = ranking(("A", 0.70), ("B", 0.60), ("C", 0.50))
qa = ranking(("C", 0.90), ("D", 0.80), ("A", 0.10))
checker.check("union by the highest similarity, with the budget", lib.strategy_union_max(d, [qa], 3) == [("C", 0.9), ("D", 0.8), ("A", 0.7)])
rrf = lib.strategy_rrf(d, [qa], budget=4, k=60)
expected = {"A": 1 / 61 + 1 / 63, "B": 1 / 62, "C": 1 / 63 + 1 / 61, "D": 1 / 62}
checker.check("RRF scores = sum of 1/(k + rank)", all(math.isclose(s, expected[p]) for p, s in rrf))
checker.check("RRF ties: higher best similarity first (C 0.9 before A 0.7; D 0.8 before B 0.6)",
              [p for p, _ in rrf] == ["C", "A", "D", "B"])
five_ten = lib.strategy_desc_extra(desc, [q1], 5, 10)
checker.check("5+10: 5 from the description, extras capped by each query's top 10 (D00 already guaranteed: 9 extras)",
              len(five_ten) == 14 and five_ten[5][0] == "Q00")
third = ranking(("X", 0.99))
checker.check("a dropped 3rd query, evaluated apart, can add its candidate",
              "X" not in [p for p, _ in lib.strategy_desc_extra(desc, [q1, q2], 10, 5)]
              and "X" in [p for p, _ in lib.strategy_desc_extra(desc, [q1, q2, third], 10, 5)])

print("\nMetrics")
ranks = [1, 3, None, 12]
checker.check("Recall@K counts a missing target as a miss", lib.recall_at(ranks, 1) == 0.25 and lib.recall_at(ranks, 10) == 0.5)
checker.check("MRR: a missing target adds 0", math.isclose(lib.mrr(ranks), (1 + 1 / 3 + 1 / 12) / 4))
checker.check("median rank: missing as corpus size + 1, or left out",
              lib.median_rank(ranks, missing=213) == 7.5 and lib.median_rank(ranks) == 3)
records = [{"case": "A", "r": 1}, {"case": "A", "r": 1}, {"case": "A", "r": 1}, {"case": "A", "r": 1}, {"case": "B", "r": None}]
checker.check("macro by incident: 4 repetitions of A weigh the same as 1 of B",
              lib.macro_by_case(records, "r", lambda v: lib.recall_at(v, 10)) == 0.5 and lib.recall_at([x["r"] for x in records], 10) == 0.8)
checker.check("empty lists give NaN, not an error", math.isnan(lib.recall_at([], 5)) and math.isnan(lib.mrr([])))

print("\nThe copy of the rules matches the real tool (agents/research/tools.py)")
checker.check("constants equal the tool's (the benchmark copy keeps the historical 10 + 5; the tool defaults to 10 + 10 since 2026-12-02, so compare with 5 set explicitly)",
              (lib.N_DOCS_PER_QUERY, lib.EXTRA_FROM_LLM, lib.MAX_QUERIES_PER_CALL)
              == (tools.N_DOCS_PER_QUERY, 5, tools.MAX_QUERIES_PER_CALL) == (10, 5, 2) and tools.EXTRA_FROM_LLM == 10)
RANKS = {}


def fake_search(query, n_docs, n_passages, exclude=None):
    return [{"post_mortem_id": p, "company": "c", "title": "t", "summary": "", "similarity": s,
             "best_chunk": {}, "passages": []} for p, s in lib.top_k(RANKS[query], n_docs, exclude or [])]


def compare_with_tool(n_extra, trials=40):
    """The benchmark copy (lib.first_call/later_call with n_extra) against the real tool configured with the same
    EXTRA_FROM_LLM, on random rankings with ties."""
    original, saved_extra = tools.search_post_mortems, tools.EXTRA_FROM_LLM
    tools.search_post_mortems, tools.EXTRA_FROM_LLM = fake_search, n_extra
    rng = random.Random(7)
    ok_first = ok_later = 0
    try:
        for trial in range(trials):
            ids = [f"DAN-{n:03d}" for n in range(60)]
            for name in ("desc", "q1", "q2", "q3"):  # rounded scores create ties on purpose
                RANKS[name] = lib.order_ranking([(i, round(rng.random(), 2)) for i in ids])
            state = {"description": "desc", "messages": []}
            text, artifact = tools.find_similar_incidents.func(["q1", "q2", "q3"], state)
            mine = lib.first_call(RANKS["desc"], [RANKS["q1"], RANKS["q2"]], n_extra=n_extra)
            ok_first += [p["post_mortem_id"] for p in artifact["post_mortems"]] == [p for p, _ in mine["presented"]]
            state["messages"] = [ToolMessage("", tool_call_id="t1", name="find_similar_incidents", artifact=artifact)]
            _, artifact2 = tools.find_similar_incidents.func(["q2", "q3"], state)
            mine2 = lib.later_call([RANKS["q2"], RANKS["q3"]], [p for p, _ in mine["presented"]])
            ok_later += [p["post_mortem_id"] for p in artifact2["post_mortems"]] == [p for p, _ in mine2["presented"]]
    finally:
        tools.search_post_mortems, tools.EXTRA_FROM_LLM = original, saved_extra
    return ok_first, ok_later


trials = 40
ok_first, ok_later = compare_with_tool(lib.EXTRA_FROM_LLM)  # the historical control (10 + 5, set explicitly on the tool)
checker.check(f"first call: same presented list as the tool in {trials} random cases with ties (3rd query dropped)",
              ok_first == trials, f"{ok_first}/{trials}")
checker.check(f"later call: same presented list as the tool in {trials} random cases", ok_later == trials, f"{ok_later}/{trials}")
ok_first10, ok_later10 = compare_with_tool(10)
checker.check("the baseline 10 + 10 (tools.EXTRA_FROM_LLM = 10, the default) is exactly the benchmark's 10 + 10 rule, first and later call",
              ok_first10 == trials and ok_later10 == trials and tools.EXTRA_FROM_LLM == 10, f"{ok_first10}/{ok_later10}")

print("\nPersistence of the rankings (no loss of precision)")
import json  # noqa: E402

precise = [("DAN-001", 0.6172839506172839), ("DAN-002", 0.1 + 0.2), ("DAN-003", 1 / 3), ("DAN-004", -0.000123456789012345)]
restored = lib.deserialize_ranking(json.loads(json.dumps(lib.serialize_ranking(precise), separators=(",", ":"))))
checker.check("a JSON round trip keeps every float bit for bit (not the 4-decimal top30)",
              restored == precise and all(a[1] == b[1] for a, b in zip(restored, precise)))
checker.check("the rounded top30 would lose it (why the full ranking is saved)",
              [[p, round(s, 4)] for p, s in precise][0][1] != precise[0][1])

print("\nPersistence of the alternative lists")
lists = lib.run_strategies(desc, [q1, q2])
checker.check("every strategy of STRATEGIES produces a list", set(lists) == set(lib.STRATEGIES))
checker.check("the baseline list is exactly the current presented list",
              lists["baseline_10+5"] == lib.first_call(desc, [q1, q2])["presented"])
checker.check("score types: cosine for the similarity lists, rrf for the fusions",
              {n: v[2] for n, v in lib.STRATEGIES.items()} == {"baseline_10+5": "cosine", "10+10": "cosine", "10+15": "cosine",
                                                               "5+10": "cosine", "union_max_15": "cosine",
                                                               "rrf_15": "rrf", "rrf_top10_15": "rrf"})
checker.check("each list respects its budget and is serializable with order and scores",
              all(len(rows) <= lib.STRATEGIES[n][1] for n, rows in lists.items())
              and all(lib.deserialize_ranking(json.loads(json.dumps(lib.serialize_ranking(rows)))) == rows for rows in lists.values()))

print("\nRRF limited to the top 10 of each source")
deep = ranking(*[(f"X{n:02d}", 0.9 - n / 100) for n in range(20)], ("Y", 0.10))       # X00 1st ... X19 20th, Y 21st
shallow_hit = ranking(*[(f"X{n:02d}", 0.5 + n / 100) for n in range(20)], ("Y", 0.10))  # X19 1st ... X00 20th, Y 21st
full = dict(lib.strategy_rrf(deep, [shallow_hit], budget=21))
top10 = dict(lib.strategy_rrf(deep, [shallow_hit], budget=21, depth=10))
checker.check("full depth: every incident gets a score from both sources", math.isclose(full["X00"], 1 / 61 + 1 / 80))
checker.check("top 10: a source contributes nothing beyond its 10th (X00 is 20th in the 2nd source)",
              math.isclose(top10["X00"], 1 / 61))
checker.check("top 10: an incident outside every top 10 (Y) is in the full fusion but not in the top-10 fusion",
              "Y" in full and "Y" not in top10 and len(top10) == 20)
checker.check("rrf_top10_15 is the depth-10 fusion with a budget of 15",
              lists["rrf_top10_15"] == lib.strategy_rrf(desc, [q1, q2], 15, depth=10))

print("\nCompatibility of the existing metrics")
checker.check("summarize_ranks keeps its keys",
              set(lib.summarize_ranks([1, None])) == {"n", "mrr", "median_rank", "recall@1", "recall@5", "recall@10",
                                                      "recall@15", "recall@20", "recall@30"})
checker.check("the default RRF (full rankings) did not change with the depth option",
              lib.strategy_rrf(d, [qa], budget=4, k=60) == rrf)

print("\nRe-running the strategies from the serialized rankings (no database)")
saved = {"texts": {"kd": {"ranking": lib.serialize_ranking(desc)}, "k1": {"ranking": lib.serialize_ranking(q1)},
                   "k2": {"ranking": lib.serialize_ranking(q2)}}}
loaded = lib.rankings_from_results(json.loads(json.dumps(saved))["texts"])
again = lib.run_strategies(loaded["kd"], [loaded["k1"], loaded["k2"]])
checker.check("same lists, same order, same scores as with the original rankings", again == lists)
replayed = lib.replay_round(loaded["kd"], [[loaded["k1"]], [loaded["k2"]]])
checker.check("the historical replay also runs from the serialized rankings",
              replayed["accumulated"] == lib.replay_round(desc, [[q1], [q2]])["accumulated"])

checker.finish()
