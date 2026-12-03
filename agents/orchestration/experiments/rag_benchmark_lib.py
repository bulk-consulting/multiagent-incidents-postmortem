"""Pure functions of the RAG retrieval benchmark, levels 1 and 2 (no database, no model, no LLM).

They work on full rankings already computed by the runner (run_rag_retrieval_benchmark.py), so they can be tested
with synthetic data. The consolidation rules copy agents/research/tools.py exactly (the benchmark must not change
it); tests/test_rag_benchmark.py checks the copy against the real tool, with a fake search.

    Ranking: list of (post_mortem_id, similarity), best first, over the whole corpus (every post-mortem once).

Ties: rag/busca.py sorts the rows of ETAPA1 (which come ordered by post_mortem_id) by -similarity with Python's
stable sort, so equal similarities keep the post_mortem_id order. order_ranking does the same.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Iterable, Sequence

Ranking = list[tuple[str, float]]

# The current values in agents/research/tools.py (checked by the tests)
N_DOCS_PER_QUERY = 10
EXTRA_FROM_LLM = 5
MAX_QUERIES_PER_CALL = 2
RRF_K = 60  # the usual constant of Reciprocal Rank Fusion (Cormack et al., 2009)


# ---------------------------------------------------------------- rankings

def order_ranking(rows: Iterable[tuple[str, float]]) -> Ranking:
    """Production order: by post_mortem_id first (the ORDER BY of ETAPA1), then a stable sort by -similarity."""
    return sorted(sorted(rows, key=lambda r: r[0]), key=lambda r: -r[1])


def top_k(ranking: Ranking, k: int, exclude: Iterable[str] = ()) -> Ranking:
    """The first k of the ranking, leaving out the excluded IDs (= the SQL WHERE of ETAPA1, then [:n_docs])."""
    excluded = set(exclude)
    return [row for row in ranking if row[0] not in excluded][:k]


def rank_of(ranking: Sequence[tuple[str, float]], target: str) -> int | None:
    """1-based position of target, or None if it is not there."""
    for position, (pm_id, _) in enumerate(ranking, 1):
        if pm_id == target:
            return position
    return None


def similarity_of(ranking: Sequence[tuple[str, float]], target: str) -> float | None:
    return next((sim for pm_id, sim in ranking if pm_id == target), None)


def split_queries(queries: Sequence[str], max_queries: int = MAX_QUERIES_PER_CALL) -> tuple[list[str], list[str]]:
    """(queries the tool runs, queries it drops), as tools._search_with_queries: strip, drop empty ones, then cut."""
    cleaned = [q.strip() for q in queries if q.strip()]
    return cleaned[:max_queries], cleaned[max_queries:]


def merge_max(lists: Sequence[Ranking]) -> Ranking:
    """Merge by incident keeping the highest similarity, then sort by -similarity (stable: first seen first on ties).
    Copy of the merge in tools._search_with_queries."""
    by_id: dict[str, float] = {}
    for found in lists:
        for pm_id, sim in found:
            if pm_id not in by_id or sim > by_id[pm_id]:
                by_id[pm_id] = sim
    return sorted(by_id.items(), key=lambda row: -row[1])


# ---------------------------------------------------------------- current strategy (tools.find_similar_incidents)

def first_call(description: Ranking, queries: Sequence[Ranking], n_desc: int = N_DOCS_PER_QUERY,
               n_extra: int = EXTRA_FROM_LLM, n_per_query: int = N_DOCS_PER_QUERY,
               exclude: Iterable[str] = ()) -> dict:
    """The first find_similar_incidents call of a round. `queries` are the rankings of the queries the tool RUNS
    (already cut by split_queries). Returns every intermediate list."""
    exclude = list(exclude)
    guaranteed = top_k(description, n_desc, exclude)
    per_query = [top_k(ranking, n_per_query, exclude) for ranking in queries]
    merged = merge_max(per_query)
    guaranteed_ids = {pm_id for pm_id, _ in guaranteed}
    extras = [row for row in merged if row[0] not in guaranteed_ids]
    presented = guaranteed + extras[:n_extra]
    union = guaranteed + [row for row in merged if row[0] not in guaranteed_ids]
    return {"guaranteed": guaranteed, "per_query": per_query, "merged": merged, "extras": extras,
            "union": union, "presented": presented}


def later_call(queries: Sequence[Ranking], exclude: Iterable[str], n_per_query: int = N_DOCS_PER_QUERY) -> dict:
    """A later find_similar_incidents call in the same round: only the LLM queries, without the incidents seen."""
    exclude = list(exclude)
    per_query = [top_k(ranking, n_per_query, exclude) for ranking in queries]
    merged = merge_max(per_query)
    return {"per_query": per_query, "merged": merged, "union": merged, "presented": merged[:n_per_query]}


def replay_round(description: Ranking, calls: Sequence[Sequence[Ranking]]) -> dict:
    """All the find_similar_incidents calls of a round, in order (each one: the rankings of the queries it runs).
    The accumulated list is what the agent keeps in new_post_mortems: found_position in the results is the
    position there, not the rank in one query."""
    accumulated, steps, known = [], [], []
    for k, queries in enumerate(calls):
        step = first_call(description, queries, exclude=known) if k == 0 else later_call(queries, known)
        steps.append(step)
        accumulated += step["presented"]
        known += [pm_id for pm_id, _ in step["presented"]]
    return {"steps": steps, "accumulated": accumulated}


def exclusion_reason(step: dict, target: str, n_extra: int = EXTRA_FROM_LLM) -> str:
    """Why target is or is not in the list presented by a first call."""
    if rank_of(step["presented"], target):
        return "presented"
    position = rank_of(step["extras"], target)
    if position:
        return f"cut by the extras limit (position {position} of {len(step['extras'])} extras, limit {n_extra})"
    return "not in the top-k of the description nor of any query"


# ---------------------------------------------------------------- counterfactual strategies (benchmark only)

def strategy_desc_extra(description: Ranking, queries: Sequence[Ranking], n_desc: int, n_extra: int) -> Ranking:
    return first_call(description, queries, n_desc=n_desc, n_extra=n_extra)["presented"]


def strategy_union_max(description: Ranking, queries: Sequence[Ranking], budget: int = 15) -> Ranking:
    """Description and queries merged by the highest similarity of each incident, cut at budget."""
    return merge_max([top_k(description, budget)] + [top_k(r, budget) for r in queries])[:budget]


def strategy_rrf(description: Ranking, queries: Sequence[Ranking], budget: int = 15, k: int = RRF_K,
                 depth: int | None = None) -> Ranking:
    """Reciprocal Rank Fusion, equal weights: score = sum of 1 / (k + rank) over the sources (description and
    queries). depth=None fuses the full rankings; depth=10 only the first 10 of each source (an incident outside a
    source's top 10 gets nothing from it). Ties: higher best similarity first, then post_mortem_id.
    Returns (id, fused score)."""
    scores: dict[str, float] = defaultdict(float)
    best: dict[str, float] = {}
    for ranking in [description, *queries]:
        for position, (pm_id, sim) in enumerate(ranking[:depth] if depth else ranking, 1):
            scores[pm_id] += 1.0 / (k + position)
            best[pm_id] = max(best.get(pm_id, -1.0), sim)
    ordered = sorted(scores, key=lambda pm_id: (-scores[pm_id], -best[pm_id], pm_id))
    return [(pm_id, scores[pm_id]) for pm_id in ordered[:budget]]


# name -> (description, candidate budget, score type of the list). "cosine": cosine similarity of the best chunk
# (for a merged list, the highest over the sources); "rrf": the fused RRF score. Depth = how much of each source
# ranking the strategy reads.
STRATEGIES = {
    "baseline_10+5": ("current: 10 from the description + 5 extras from the LLM queries (top 10 of each query)", 15, "cosine"),
    "10+10": ("10 from the description + 10 extras (top 10 of each query)", 20, "cosine"),
    "10+15": ("10 from the description + 15 extras (top 10 of each query)", 25, "cosine"),
    "5+10": ("5 from the description + 10 extras (top 10 of each query)", 15, "cosine"),
    "union_max_15": ("description and queries merged by the highest similarity; reads the top 15 of each source "
                     "(the same result as the full rankings for a budget of 15); 15", 15, "cosine"),
    "rrf_15": (f"Reciprocal Rank Fusion of the FULL rankings (description and queries), equal weights, k={RRF_K}; 15",
               15, "rrf"),
    "rrf_top10_15": (f"Reciprocal Rank Fusion of the TOP 10 of each source, equal weights, k={RRF_K}; 15", 15, "rrf"),
}


def run_strategies(description: Ranking, queries: Sequence[Ranking]) -> dict[str, Ranking]:
    """The ordered candidate list of every strategy of STRATEGIES, for the first call of a round."""
    return {
        "baseline_10+5": strategy_desc_extra(description, queries, 10, 5),
        "10+10": strategy_desc_extra(description, queries, 10, 10),
        "10+15": strategy_desc_extra(description, queries, 10, 15),
        "5+10": strategy_desc_extra(description, queries, 5, 10),
        "union_max_15": strategy_union_max(description, queries, 15),
        "rrf_15": strategy_rrf(description, queries, 15),
        "rrf_top10_15": strategy_rrf(description, queries, 15, depth=N_DOCS_PER_QUERY),
    }


# ---------------------------------------------------------------- serialization (offline replays without the database)

def serialize_ranking(ranking: Sequence[tuple[str, float]]) -> list[list]:
    """[[id, score], ...] with the score as the float the search returned (JSON keeps every digit of a float)."""
    return [[pm_id, float(score)] for pm_id, score in ranking]


def deserialize_ranking(data: Sequence[Sequence]) -> Ranking:
    return [(str(pm_id), float(score)) for pm_id, score in data]


def rankings_from_results(texts: dict) -> dict[str, Ranking]:
    """The full rankings saved by the runner (results["texts"][key]["ranking"]), by text key."""
    return {key: deserialize_ranking(entry["ranking"]) for key, entry in texts.items()}


def extras_needed(step: dict, target: str) -> int | None:
    """How many extras the first call would need to present target (0 if guaranteed; None if never retrieved)."""
    if rank_of(step["guaranteed"], target):
        return 0
    return rank_of(step["extras"], target)


# ---------------------------------------------------------------- metrics

def recall_at(ranks: Sequence[int | None], k: int) -> float:
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks) if ranks else float("nan")


def mrr(ranks: Sequence[int | None]) -> float:
    return sum(1.0 / r for r in ranks if r) / len(ranks) if ranks else float("nan")


def median_rank(ranks: Sequence[int | None], missing: int | None = None) -> float | None:
    """Median position; a missing target counts as `missing` (e.g. corpus size + 1), or is left out if None."""
    values = [r if r is not None else missing for r in ranks]
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def summarize_ranks(ranks: Sequence[int | None], ks: Sequence[int] = (1, 5, 10, 15, 20, 30),
                    missing: int | None = None) -> dict:
    out = {"n": len(ranks), "mrr": mrr(ranks), "median_rank": median_rank(ranks, missing)}
    out.update({f"recall@{k}": recall_at(ranks, k) for k in ks})
    return out


def by_group(records: Sequence[dict], key: str, value: str) -> dict[str, list]:
    """Values of `value` grouped by `key` (records are dicts)."""
    groups: dict[str, list] = defaultdict(list)
    for record in records:
        groups[str(record[key])].append(record[value])
    return dict(groups)


def macro_by_case(records: Sequence[dict], value: str, metric) -> float:
    """metric() of each incident, then the mean over incidents: every incident weighs the same, however many
    repetitions or queries it has (the repetitions are not independent observations)."""
    per_case = [metric(values) for values in by_group(records, "case", value).values()]
    return statistics.mean(per_case) if per_case else float("nan")
