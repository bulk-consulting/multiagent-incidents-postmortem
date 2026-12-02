"""Test: the candidate consolidation 10 + 10 of the first find_similar_incidents call (tools.EXTRA_FROM_LLM = 10,
the default since 2026-12-02) against the historical 10 + 5 (EXTRA_FROM_LLM = 5, selected explicitly: control A). Fake search, no database, no LLM.

Run from the repository root:
    python -m agents.research.tests.test_consolidation_10_10
"""
from langchain_core.messages import ToolMessage

from agents.research import agent, tools
from agents.triage.tests.checks import Checker

checker = Checker()
DESC = "description of the current incident"
SIM = {  # query -> [(id, similarity)]: overlaps between the description and the queries, and a tie
    DESC: [(f"DAN-{n:03d}", round(0.90 - n / 200, 4)) for n in range(1, 31)],
    "q1": [(f"DAN-{n:03d}", round(0.88 - n / 150, 4)) for n in (5, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41)],
    "q2": [(f"DAN-{n:03d}", round(0.87 - n / 180, 4)) for n in (2, 32, 42, 43, 44, 45, 46, 47, 48, 49, 50)],
    "q3": [(f"DAN-{n:03d}", 0.99) for n in range(60, 70)],  # the 3rd query: always dropped (MAX_QUERIES_PER_CALL = 2)
    "REQ": [(f"DAN-{n:03d}", round(0.8 - n / 300, 4)) for n in range(1, 60)],
}


def fake_search(query, n_docs, n_passages, exclude=None, meta=None):
    rows = [(i, s) for i, s in SIM[query] if i not in set(exclude or [])]
    rows.sort(key=lambda r: (-r[1], r[0]))
    if meta is not None:  # context capture on: one raw record per incident, as tools.search_post_mortems does
        meta.extend({"post_mortem_id": i, "similarity": s, "best_chunk": {}, "passages": []} for i, s in rows[:n_docs])
    return [{"post_mortem_id": i, "company": "c", "title": "t", "summary": "s", "similarity": s,
             "best_chunk": {"type": "text", "section": "", "content": ""}, "passages": []} for i, s in rows[:n_docs]]


saved_search, saved_extra = tools.search_post_mortems, tools.EXTRA_FROM_LLM
tools.search_post_mortems = fake_search


def first_call(extra):
    tools.EXTRA_FROM_LLM = extra
    _, artifact = tools.find_similar_incidents.func(["q1", "q2", "q3"], {"description": DESC, "messages": []})
    return artifact


try:
    print("First call")
    new, old = first_call(10), first_call(5)
    new_ids, old_ids = [p["post_mortem_id"] for p in new["post_mortems"]], [p["post_mortem_id"] for p in old["post_mortems"]]
    desc10 = [i for i, _ in sorted(SIM[DESC], key=lambda r: (-r[1], r[0]))[:10]]
    checker.check("the default is the development baseline 10 + 10 (EXTRA_FROM_LLM = 10)", saved_extra == 10)
    checker.check("new configuration: at most 20 candidates (here exactly 20)", len(new_ids) == 20)
    checker.check("the 10 of the description come first, in their order, in both configurations",
                  new_ids[:10] == desc10 and old_ids[:10] == desc10)
    checker.check("historical configuration (EXTRA_FROM_LLM = 5): 15 candidates, exactly the first 15 of the new list",
                  len(old_ids) == 15 and new_ids[:15] == old_ids)
    sims = {p["post_mortem_id"]: p["similarity"] for p in new["post_mortems"]}
    extras = new_ids[10:]
    checker.check("no duplicates; an incident found by both queries appears once, with its highest similarity",
                  len(set(new_ids)) == 20 and extras.count("DAN-032") == 1 and sims["DAN-032"] == max(s for q in ("q1", "q2") for i, s in SIM[q] if i == "DAN-032"))
    checker.check("incidents already in the description list are not repeated as extras (DAN-005, DAN-002)",
                  "DAN-005" not in extras and "DAN-002" not in extras)
    checker.check("extras ordered by similarity (descending)", [sims[i] for i in extras] == sorted((sims[i] for i in extras), reverse=True))
    checker.check("the 3rd query is still dropped (MAX_QUERIES_PER_CALL = 2): none of its incidents",
                  not any(i in new_ids for i, _ in SIM["q3"]) and tools.MAX_QUERIES_PER_CALL == 2)
    desc_sim = dict(SIM[DESC])
    best_query_sim = {}
    for q in ("q1", "q2"):
        for i, sim in SIM[q]:
            best_query_sim[i] = max(sim, best_query_sim.get(i, -1))
    checker.check("scores unchanged: description candidates keep the description score, extras their best query score",
                  all(sims[i] == desc_sim[i] for i in desc10) and all(sims[i] == best_query_sim[i] for i in extras))

    from agents.shared import context_trace as ct
    tools.EXTRA_FROM_LLM = 10
    _, traced = tools.find_similar_incidents.func(["q1", "q2", "q3"], {"description": DESC, "messages": [],
                                                                       "context_trace_cfg": ct.experiment_config("metadata").to_state()})
    cut = traced["context_trace"]["cut"]
    checker.check("context trace: the extras beyond the limit are cut with the current limit (10)",
                  cut and all(c["reason"] == "extras_limit" and c["limit"] == 10 and c["position_in_extras"] > 10 for c in cut))

    print("\nLater calls and refinement are not affected")
    prior = [ToolMessage("", tool_call_id="t1", name="find_similar_incidents", artifact=old)]
    later = {}
    for extra in (5, 10):
        tools.EXTRA_FROM_LLM = extra
        _, art = tools.find_similar_incidents.func(["q1", "q2"], {"description": DESC, "messages": prior})
        later[extra] = [p["post_mortem_id"] for p in art["post_mortems"]]
    checker.check("a later find_similar_incidents call (same state) gives the same list with 5 or 10 (N_DOCS_PER_QUERY = 10)",
                  later[5] == later[10] and len(later[10]) <= tools.N_DOCS_PER_QUERY)
    refine = {}
    for extra in (5, 10):
        tools.EXTRA_FROM_LLM = extra
        out = agent.refinement_search({"description": DESC, "search_request": "REQ", "seen_ids": desc10})
        refine[extra] = [c["post_mortem_id"] for c in out["refinement_candidates"]]
    checker.check("refinement_search gives the same candidates with 5 or 10 (N_REFINEMENT_CANDIDATES = 10)",
                  refine[5] == refine[10] and len(refine[10]) == agent.N_REFINEMENT_CANDIDATES)
    checker.check("deepening limits unchanged (3 per call, 8 findings)", tools.MAX_POST_MORTEMS_PER_CALL == 3 and agent.MAX_FINDINGS == 8)
finally:
    tools.search_post_mortems, tools.EXTRA_FROM_LLM = saved_search, saved_extra

checker.finish()
