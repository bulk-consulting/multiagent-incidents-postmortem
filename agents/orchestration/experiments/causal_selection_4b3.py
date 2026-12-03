"""
Benchmark level 4B.3: does a relevance + diversity selection of chunks (variant D) keep more causal evidence than
widening the passages chosen by the agent (variant C of level 4B.1)? Offline: no Diagnosis, no Research, no search,
no LLM. The database is read only (stored chunk embeddings and texts). The only new computation is the embedding of
the frozen incident descriptions with the retrieval's own function (rag/busca.vetorizar: same model, query
instruction, max length, normalization).

    C  level 4B.1 variant C (reproduced: findings text hash and coverage metrics must match the 4B.1 results)
    D  the same presented findings, order, deepened incidents, summaries, why and formatting; for each deepened
       presented finding, the chunks are chosen among the chunks retrieved for that incident before the discards (this
       round and earlier rounds of the same run; the chunks of C included; summary chunks excluded), by MMR:
           relevance = cosine(description embedding, stored chunk embedding)
           first: the most relevant; then argmax 0.7 * relevance - 0.3 * max cosine with the chunks already chosen
           a candidate with cosine >= 0.95 to a chosen chunk is rejected (near duplicate); ties: chunk_id
       the same number of chunks as C in that finding (when the candidates allow), and the same budget per finding
       (the characters C shows for its passages there), shared in equal passes; the rendered total must be within
       +-2% of C and never above 30,000 characters

The causal reference and the 4A evaluator are used only after selection and rendering, on counterfactual copies of
the records (marked experimental: these chunks were never sent to the model in the captured runs).

Usage (from the repository root; read-only database; loads the local embedding model):
    multiagent_env/bin/python agents/orchestration/experiments/causal_selection_4b3.py [--out results/causal_selection_4b3_<date>.json]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.diagnosis import prompts as dp  # noqa: E402
from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.orchestration.experiments import causal_format_4b1 as fb  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402

LAMBDA = 0.7
DUPLICATE = 0.95
TOLERANCE = 0.02
RESULTS_4B1 = HERE / "results" / "causal_format_4b1_2026-12-01.json"
DEEP_ORDER = ("llm", "cause", "fix")


# ---------------------------------------------------------------- candidates

def candidate_pool(research_records: list[dict], pm: str, c_chunk_ids: list[str]) -> dict:
    """Unique text chunks of incident pm retrieved in these records (searches, deep searches, auto-deepen), with every
    occurrence kept as provenance; the chunks of C are always in; summary chunks (-000) are excluded."""
    pool = {}

    def add(cid, occurrence, sha=None, text=None):
        if not cid or cid.endswith("-000"):
            return
        entry = pool.setdefault(cid, {"occurrences": [], "trace_sha256": set(), "trace_text": None})
        entry["occurrences"].append(occurrence)
        if sha:
            entry["trace_sha256"].add(sha)
        if text is not None and entry["trace_text"] is None:
            entry["trace_text"] = text

    for n, rec in enumerate(research_records):
        sources = [s for e in rec.get("tool_results", []) for s in e.get("sources") or []] + ((rec.get("refinement_search") or {}).get("sources") or [])
        for s in sources:
            for r in s.get("results", []):
                if r.get("post_mortem_id") != pm:
                    continue
                for item, kind in [(r.get("best_chunk") or {}, "best_chunk")] + [(p, "similar") for p in r.get("passages", [])]:
                    norm = item.get("normalized") or {}
                    add(item.get("chunk_id"), {"record": n, "where": f"search:{s.get('source')}", "as": kind, "rank": r.get("position")},
                        norm.get("sha256"), norm.get("text"))
        deep = [(r.get("post_mortem_id"), d) for e in rec.get("tool_results", []) for r in e.get("requests") or [] for d in r.get("deep_searches") or []]
        deep += [(d.get("post_mortem_id"), d) for d in (rec.get("auto_deepen") or {}).get("deep_searches") or []]
        for p, d in deep:
            if p != pm:
                continue
            for item in d.get("retrieved", []):
                norm = item.get("normalized") or {}
                add(item.get("chunk_id"), {"record": n, "where": f"deep:{d.get('query_source')}", "rank": item.get("position"),
                                           "outcome": item.get("outcome")}, norm.get("sha256"), norm.get("text"))
    for cid in c_chunk_ids:
        if cid not in pool and not cid.endswith("-000"):
            pool[cid] = {"occurrences": [{"where": "finding_of_C"}], "trace_sha256": set(), "trace_text": None}
    return pool


# ---------------------------------------------------------------- selection

def mmr_select(ids: list[str], relevance: dict, vectors: dict, n: int, lam: float = LAMBDA, duplicate: float = DUPLICATE):
    """MMR over the candidates. Returns (selected, rejected): selected items have order, chunk_id, relevance,
    redundancy (max cosine with the chunks chosen before) and mmr score; rejected items have the reason
    (near_duplicate_of <chunk_id> | beyond_chunk_count). Ties are broken by chunk_id (ascending)."""
    remaining = sorted(ids)
    selected, rejected = [], []
    while remaining and len(selected) < n:
        scored = []
        for cid in remaining:
            redundancy = max((float(vectors[cid] @ vectors[s["chunk_id"]]) for s in selected), default=0.0)
            score = relevance[cid] if not selected else lam * relevance[cid] - (1 - lam) * redundancy
            scored.append((-score, cid, redundancy, score))
        scored.sort()
        _, cid, redundancy, score = scored[0]
        selected.append({"order": len(selected) + 1, "chunk_id": cid, "relevance": round(relevance[cid], 6),
                         "redundancy": round(redundancy, 6), "mmr": round(score, 6)})
        remaining.remove(cid)
        for other in list(remaining):
            sim = float(vectors[other] @ vectors[cid])
            if sim >= duplicate:
                rejected.append({"chunk_id": other, "reason": f"near_duplicate_of {cid}", "cosine": round(sim, 6)})
                remaining.remove(other)
    rejected += [{"chunk_id": cid, "reason": "beyond_chunk_count", "relevance": round(relevance[cid], 6)} for cid in remaining]
    return selected, rejected


def allot(full_lengths: list[int], budget: int) -> list[int]:
    """Per-chunk limits within one finding budget: equal integer shares in passes; a chunk that fits whole keeps only
    what it needs and its share goes to the others. Never exceeds the budget in total."""
    limits = [0] * len(full_lengths)
    room = budget
    while room > 0:
        active = [k for k, full in enumerate(full_lengths) if limits[k] < full]
        if not active:
            break
        share = room // len(active)
        targets = active if share else active[:room]
        share = max(share, 1)
        for k in targets:
            grant = min(share, full_lengths[k] - limits[k], room)
            limits[k] += grant
            room -= grant
    return limits


# ---------------------------------------------------------------- data from the database (read only)

class Store:
    """Stored chunk texts (normalized as the agents see them) and embeddings; the description embeddings with the
    retrieval's own function, cached by text."""

    def __init__(self, corpus: fb.Corpus, embed=None):
        self.corpus, self._embed, self.cache, self.chunks = corpus, embed, {}, {}

    def description(self, text: str) -> np.ndarray:
        key = ct.sha256(text)
        if key not in self.cache:
            if self._embed is None:
                from rag import busca
                self._embed = busca.vetorizar
            v = np.asarray(self._embed(text), dtype=float)
            self.cache[key] = v / np.linalg.norm(v)
        return self.cache[key]

    def load(self, ids):
        missing = [c for c in ids if c not in self.chunks]
        if missing:
            rows = self.corpus.con.execute("select chunk_id, content, embedding::text from chunk where chunk_id = any(%s)", (missing,)).fetchall()
            for cid, content, emb in rows:
                section, text = self.corpus.split(content)
                v = np.array(json.loads(emb), dtype=float)
                self.chunks[cid] = {"section": section, "text": text, "sha256": ct.sha256(text), "vector": v / np.linalg.norm(v)}
        return {c: self.chunks[c] for c in ids}


def embedding_check(store: Store, research_record: dict, description: str) -> dict:
    """The description embedding reproduces the similarities captured in the description search (similar passages)."""
    q = store.description(description)
    diffs = []
    for e in research_record.get("tool_results", []):
        for s in e.get("sources") or []:
            if s.get("source") != "description":
                continue
            for r in s.get("results", []):
                for p in r.get("passages", []):
                    if p.get("similarity") is not None and p.get("chunk_id"):
                        diffs.append(abs(float(store.load([p["chunk_id"]])[p["chunk_id"]]["vector"] @ q) - p["similarity"]))
    return {"pairs": len(diffs), "max_abs_diff": round(max(diffs), 6) if diffs else None}


# ---------------------------------------------------------------- variant D for one round

def build_d(findings, presented, shown_c, pools, store, description, fill: bool = False):
    """D findings (only the passages of deepened presented findings change), limits, and the selection log.
    fill=False (variant D, the main one): the same number of chunks as C in each finding.
    fill=True (variant D_fill, secondary, declared): after those chunks, the next chunks in the same MMR order are
    added while the finding budget is not used (real candidates, never padding; the last one may be cut); the extra
    chunks are recorded."""
    q = store.description(description)
    d_findings, limits, log = copy.deepcopy(findings), {}, []
    for k, f in enumerate(findings[:presented]):
        if not f.get("deepened"):
            continue
        c_ids = [p["chunk_id"] for p in f["passages"]]
        budget = sum(len(shown_c[(k, j)]) for j in range(len(c_ids)))
        pool = pools[f["post_mortem_id"]]
        data = store.load(sorted(pool))
        for cid, entry in pool.items():
            if entry["trace_sha256"] and data[cid]["sha256"] not in entry["trace_sha256"]:
                raise fb.ReplayError(f"{cid}: corpus text differs from the trace")
        relevance = {cid: float(data[cid]["vector"] @ q) for cid in pool}
        vectors = {cid: data[cid]["vector"] for cid in pool}
        ranking, rejected_all = mmr_select(sorted(pool), relevance, vectors, len(pool))
        selected = ranking[:len(c_ids)]
        rejected = [r for r in rejected_all if r["reason"] != "beyond_chunk_count"] + \
            [{"chunk_id": r["chunk_id"], "reason": "beyond_chunk_count", "relevance": r["relevance"]} for r in ranking[len(c_ids):]]
        full = lambda cid: len(" ".join(data[cid]["text"].split()))  # noqa: E731
        added = []
        if fill:
            for extra in ranking[len(c_ids):]:
                if sum(full(x["chunk_id"]) for x in selected + added) >= budget:
                    break
                added.append(extra)
            selected = selected + added
            rejected = [r for r in rejected if r["chunk_id"] not in {a["chunk_id"] for a in added}]
        lengths = [full(s["chunk_id"]) for s in selected]
        lims = allot(lengths, budget)
        c_source = {p["chunk_id"]: p for p in f["passages"]}
        passages = []
        for j, s in enumerate(selected):
            cid = s["chunk_id"]
            if cid in c_source:
                qs, origin = c_source[cid].get("query_source"), c_source[cid].get("origin")
            else:
                deep = [o["where"].split(":")[1] for o in pool[cid]["occurrences"] if o["where"].startswith("deep:")]
                qs = next((x for x in DEEP_ORDER if x in deep), None)
                origin = "deep_search" if qs else "similar"
            passages.append({"section": data[cid]["section"], "content": data[cid]["text"], "query_source": qs, "origin": origin,
                             "chunk_id": cid, "key": f"exp4b3D:{cid}"})
            limits[(k, j)] = lims[j]
        d_findings[k]["passages"] = passages
        sel_vecs = [vectors[s["chunk_id"]] for s in selected]
        c_vecs = [store.load([c])[c]["vector"] for c in c_ids]
        pair_mean = lambda vs: round(float(np.mean([vs[a] @ vs[b] for a in range(len(vs)) for b in range(a + 1, len(vs))])), 6) if len(vs) > 1 else None  # noqa: E731
        log.append({"finding": k + 1, "post_mortem_id": f["post_mortem_id"], "budget_chars": budget,
                    "candidates_unique": len(pool), "candidate_occurrences": sum(len(e["occurrences"]) for e in pool.values()),
                    "c_chunks": c_ids, "d_chunks": [s["chunk_id"] for s in selected], "selected": selected, "rejected": rejected,
                    "added_by_fill": [a["chunk_id"] for a in added],
                    "chunk_count_equal": len(selected) == len(c_ids),
                    "chunk_count_note": (None if len(selected) == len(c_ids) else
                                         f"fill added {len(added)} chunk(s)" if added else "fewer candidates after near-duplicate rejection"),
                    "relevance_mean": {"C": round(float(np.mean([relevance[c] for c in c_ids])), 6),
                                       "D": round(float(np.mean([s["relevance"] for s in selected])), 6) if selected else None},
                    "redundancy_mean_pairwise": {"C": pair_mean(c_vecs), "D": pair_mean(sel_vecs)},
                    "sections": {"C": len({store.load([c])[c]["section"] for c in c_ids}),
                                 "D": len({data[s["chunk_id"]]["section"] for s in selected})}})
    return d_findings, limits, log


def counterfactual_records(selection: dict, findings_d, presented, shown_d, text_d, log):
    """Experimental copies of the research and diagnosis records for the evaluator: the D chunks become the passages
    of the deepened presented findings (provenance resolved, experimental keys); in the deep-search records of those
    incidents, the chosen chunks are 'taken' and the others 'not_selected_4b3' (the captured outcomes are kept in
    'captured_outcome'); similar-passage records of those incidents are dropped only when the same chunk is also in a
    deep search of the round (so retrieval stays visible). Nothing marks these chunks as sent in the captured run."""
    research = copy.deepcopy(selection["research"]["record"])
    research["experimental"] = {"variant": "D", "source": "causal_selection_4b3", "not_the_captured_selection": True}
    chosen = {entry["post_mortem_id"]: set(entry["d_chunks"]) for entry in log}
    deep_ids = {}
    for e in research.get("tool_results", []):
        for r in e.get("requests") or []:
            if r.get("post_mortem_id") in chosen:
                for d in r.get("deep_searches") or []:
                    for item in d.get("retrieved", []):
                        item["captured_outcome"] = item.get("outcome")
                        item["outcome"] = "taken" if item.get("chunk_id") in chosen[r["post_mortem_id"]] else "not_selected_4b3"
                        deep_ids.setdefault(r["post_mortem_id"], set()).add(item.get("chunk_id"))
    for d in (research.get("auto_deepen") or {}).get("deep_searches") or []:
        if d.get("post_mortem_id") in chosen:
            for item in d.get("retrieved", []):
                item["captured_outcome"] = item.get("outcome")
                item["outcome"] = "taken" if item.get("chunk_id") in chosen[d["post_mortem_id"]] else "not_selected_4b3"
                deep_ids.setdefault(d["post_mortem_id"], set()).add(item.get("chunk_id"))
    similar_only_unselected = 0
    for e in research.get("tool_results", []):
        for s in e.get("sources") or []:
            for r in s.get("results", []):
                pm = r.get("post_mortem_id")
                if pm in chosen:
                    kept = []
                    for p in r.get("passages", []):
                        if p.get("chunk_id") in deep_ids.get(pm, set()):
                            continue
                        if p.get("chunk_id") not in chosen[pm]:
                            similar_only_unselected += 1
                        kept.append(p)
                    r["passages"] = kept
    by_pm = {f["post_mortem_id"]: f for f in findings_d}
    for f in research.get("findings", []):
        if f["post_mortem_id"] in chosen:
            f["passages"] = [{"position": j + 1, "key": p["key"], "chunk_id": p["chunk_id"], "provenance_status": "resolved",
                              "origin": p["origin"], "query_source": p["query_source"], "experimental_selection": "4b3_D"}
                             for j, p in enumerate(by_pm[f["post_mortem_id"]]["passages"])]
    for m in research.get("merge_passages") or []:
        if m.get("post_mortem_id") in chosen:
            m.update({"kept": [p["key"] for p in by_pm[m["post_mortem_id"]]["passages"]], "dropped_max_passages": [],
                      "dropped_same_text_as_similar": []})
    research.setdefault("provenance", {}).update({p["key"]: {"chunk_id": p["chunk_id"]} for f in findings_d for p in f.get("passages", []) if "key" in p})
    diagnosis = copy.deepcopy(selection["diagnosis"]["record"])
    diagnosis["experimental"] = {"variant": "D", "not_a_model_call": True, "source": "causal_selection_4b3"}
    parts_of = {f["post_mortem_id"]: f for f in diagnosis["findings_text"]["findings"]}
    out = []
    for k, f in enumerate(findings_d[:presented]):
        base = copy.deepcopy(parts_of[f["post_mortem_id"]])
        if f.get("deepened"):
            keep = [p for p in base["parts"] if p["kind"] != "passage"]
            for j, p in enumerate(f["passages"]):
                keep.append({"kind": "passage", "key": p["key"], "original": ct.text_field(p["content"], "text"),
                             "shown": ct.text_field(shown_d[(k, j)], "text"), "normalized_chars": len(" ".join(p["content"].split())),
                             "truncated": fb.is_truncated(p["content"], shown_d[(k, j)]), "limit": None})
            base["parts"] = keep
        out.append(base)
    out += [{"post_mortem_id": f["post_mortem_id"], "position": k + 1, "included": False, "excluded_reason": "max_total_chars"}
            for k, f in enumerate(findings_d[presented:], presented)]
    diagnosis["findings_text"]["findings"] = out
    diagnosis["findings_text"]["rendered"] = {"sha256": ct.sha256(text_d), "chars": len(text_d)}
    sel = dict(selection, research=dict(selection["research"], record=research), diagnosis=dict(selection["diagnosis"], record=diagnosis))
    return sel, similar_only_unselected


def evaluate_round(reference, selection, row, corpus, store, expected_c):
    findings, replay = fb.reconstruct(selection, row, corpus)
    text_a, shown_a = fb.render(findings)
    n = fb.presented_count(findings, shown_a, text_a)
    limits_c, _ = fb.distribute_c(findings, n)
    text_c, shown_c = fb.render(findings, limits_c, presented=n)
    if ct.sha256(text_c) != expected_c["findings_text_sha256"]:
        raise fb.ReplayError("C findings text differs from level 4B.1")
    research_records = [e["record"] for e in selection["earlier_research"]] + [selection["research"]["record"]]
    pools = {f["post_mortem_id"]: candidate_pool(research_records, f["post_mortem_id"], [p["chunk_id"] for p in f["passages"]])
             for f in findings[:n] if f.get("deepened")}
    description = row["description"]
    check = embedding_check(store, selection["research"]["record"], description)
    rec_c = fb.experimental_record(selection["diagnosis"]["record"], findings, text_c, shown_c, "C")
    res_c = cc.analyze(reference, dict(selection, diagnosis=dict(selection["diagnosis"], record=rec_c)))
    sum_c = fb.summarize(res_c)
    if {k: sum_c[k] for k in ("quotes", "elements")} != {k: expected_c[k] for k in ("quotes", "elements")}:
        raise fb.ReplayError("C coverage differs from level 4B.1")
    out = {"case": selection["research"]["case"], "research_round": selection["research"]["research_round"],
           "replay_ok": replay["replay_ok"], "embedding_check": check,
           "C": {"findings_text_sha256": ct.sha256(text_c), "rendered_chars": len(text_c), **sum_c,
                 "elements_detail": {e["element_id"]: e["coverage"] for e in res_c["elements"]}}}
    for name, fill in (("D", False), ("D_fill", True)):
        d_findings, limits_d, log = build_d(findings, n, shown_c, pools, store, description, fill=fill)
        text_d, shown_d = fb.render(d_findings, limits_d, presented=n)
        trimmed = 0
        while len(text_d) > fb.TOTAL:  # hard cap: shorten the last passage (never pads)
            last = max(limits_d)
            limits_d[last] = max(0, limits_d[last] - (len(text_d) - fb.TOTAL) - 2)
            text_d, shown_d = fb.render(d_findings, limits_d, presented=n)
            trimmed += 1
        sel_d, similar_only = counterfactual_records(selection, d_findings, n, shown_d, text_d, log)
        res_d = cc.analyze(reference, sel_d)  # evaluation only after selection and rendering
        ratio = len(text_d) / len(text_c) - 1
        eq = {"rendered_ratio": round(ratio, 5), "within_tolerance": abs(ratio) <= TOLERANCE, "at_most_total": len(text_d) <= fb.TOTAL,
              "chunk_counts_equal": all(e["chunk_count_equal"] for e in log), "trimmed_to_total": trimmed,
              "similar_only_unselected_records": similar_only}
        eq["equivalent"] = eq["within_tolerance"] and eq["at_most_total"] and (eq["chunk_counts_equal"] or fill)
        out[name] = {"findings_text_sha256": ct.sha256(text_d), "rendered_chars": len(text_d), **fb.summarize(res_d),
                     "elements_detail": {e["element_id"]: e["coverage"] for e in res_d["elements"]}, "equivalence": eq,
                     "per_finding_budget": [{"finding": e["finding"], "post_mortem_id": e["post_mortem_id"], "budget_chars": e["budget_chars"],
                                             "d_chars": sum(len(shown_d[(e["finding"] - 1, j)]) for j in range(len(e["d_chunks"]))),
                                             "c_chunks": len(e["c_chunks"]), "d_chunks": len(e["d_chunks"])} for e in log],
                     "selection": log}
        out[f"C_vs_{name}"] = fb.compare(res_c, res_d)
    return out


def aggregate(rounds, variants=("C", "D", "D_fill")):
    agg = {}
    for v in variants:
        tot = {k: Counter() for k in ("quotes", "elements", "essential", "required")}
        for r in rounds:
            for k in tot:
                tot[k].update(r[v][k])
        agg[v] = {**{k: dict(c) for k, c in tot.items()}, "rendered_chars": sum(r[v]["rendered_chars"] for r in rounds), "rounds": len(rounds)}
    for v in variants[1:]:
        t = Counter()
        for r in rounds:
            t.update(r[f"C_vs_{v}"]["element_transitions"])
        agg[f"C_vs_{v}"] = {"element_transitions": dict(t), "element_gains": sum(len(r[f"C_vs_{v}"]["element_gains"]) for r in rounds),
                            "element_regressions": sum(len(r[f"C_vs_{v}"]["element_regressions"]) for r in rounds),
                            "quote_gains": sum(r[f"C_vs_{v}"]["quote_gains"] for r in rounds),
                            "quote_regressions": sum(r[f"C_vs_{v}"]["quote_regressions"] for r in rounds)}
    return agg


def run(corpus, store, traces_dir: Path = fb.TRACES) -> dict:
    expected = {(r["case"], r["research_round"]): r["variants"]["C"] for r in json.loads(RESULTS_4B1.read_text())["rounds"]}
    reference = json.loads(cc.REFERENCE.read_text())  # evaluation only (after selection and rendering, inside evaluate_round)
    rounds, skipped = [], []
    for d in sorted(traces_dir.glob("diagnosis_cases_*")):
        records, summary, integrity = cc.load_trace(next(d.glob("*.jsonl")))
        if integrity or summary is None:
            skipped.append({"trace": d.name, "reason": integrity or ["no summary"]})
            continue
        rows = {r["case"]: r for r in json.loads((fb.RESULTS / f"{d.name}.json").read_text())}
        for case in dict.fromkeys(r["case"] for r in records):
            for rnd in sorted({r["research_round"] for r in records if r["case"] == case}):
                try:
                    r = evaluate_round(reference, cc.select_records(records, case, rnd), rows[case], corpus, store, expected[(case, rnd)])
                    r["trace"] = d.name
                    rounds.append(r)
                except (fb.ReplayError, cc.SelectionError) as error:
                    skipped.append({"trace": d.name, "case": case, "round": rnd, "reason": str(error)})
    last = {}
    for r in rounds:
        if r["research_round"] >= last.get(r["case"], {"research_round": 0})["research_round"]:
            last[r["case"]] = r
    eq_d = [r for r in rounds if r["D"]["equivalence"]["equivalent"]]
    eq_fill = [r for r in rounds if r["D_fill"]["equivalence"]["equivalent"]]
    from rag import busca
    snapshot = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{busca.MODELO.replace('/', '--')}" / "refs" / "main"
    return {"benchmark": "4B.3 selection C x D (offline, no model call)", "created": datetime.now().isoformat(timespec="seconds"),
            "parameters": {"lambda": LAMBDA, "duplicate_cosine": DUPLICATE, "tolerance": TOLERANCE, "total": fb.TOTAL,
                           "embedding_model": busca.MODELO, "embedding_revision": snapshot.read_text().strip() if snapshot.exists() else None,
                           "query_instruction_sha256": ct.sha256(busca.PREFIXO_PERGUNTA), "max_seq_length": 1024, "normalized": True},
            "reference": {"path": str(cc.REFERENCE.relative_to(ROOT)), "sha256": ct.sha256(cc.REFERENCE.read_text())},
            "level_4b1": {"path": str(RESULTS_4B1.relative_to(ROOT)), "sha256": ct.sha256(RESULTS_4B1.read_text())},
            "description_embeddings": len(store.cache), "skipped": skipped,
            "non_equivalent_rounds": {v: [f"{r['case']} r{r['research_round']}" for r in rounds if not r[v]["equivalence"]["equivalent"]]
                                      for v in ("D", "D_fill")},
            "rounds": rounds,
            "groups": {"first_rounds": aggregate([r for r in rounds if r["research_round"] == 1]),
                       "refinement_rounds": aggregate([r for r in rounds if r["research_round"] > 1]),
                       "last_round_per_case": aggregate(list(last.values())),
                       "D_equivalent_rounds_only": aggregate(eq_d, ("C", "D")),
                       "D_fill_equivalent_rounds_only": aggregate(eq_fill, ("C", "D_fill"))}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=HERE / "results" / f"causal_selection_4b3_{datetime.now():%Y-%m-%d_%H%M%S}.json")
    a = ap.parse_args()
    corpus = fb.Corpus()
    result = run(corpus, Store(corpus))
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"rounds {len(result['rounds'])}, skipped {result['skipped'] or 'none'}, non-equivalent {result['non_equivalent_rounds'] or 'none'}")
    for r in result["rounds"]:
        line = f"  {r['case']} r{r['research_round']}: emb {r['embedding_check']['max_abs_diff']} | C {r['C']['rendered_chars']} {r['C']['elements']}"
        for v in ("D", "D_fill"):
            e = r[v]["equivalence"]
            line += (f" | {v} {r[v]['rendered_chars']} ({e['rendered_ratio']:+.2%}, eq {e['equivalent']}) {r[v]['elements']} "
                     f"+{len(r['C_vs_' + v]['element_gains'])}/-{len(r['C_vs_' + v]['element_regressions'])}")
        print(line)
    for g, agg in result["groups"].items():
        print(f"== {g}: " + " | ".join(f"{v} {agg[v]['elements']} req {agg[v]['required']}" for v in ("C", "D", "D_fill") if v in agg)
              + " | " + " | ".join(f"{k}: {agg[k]}" for k in agg if k.startswith("C_vs")))
    print(f"saved to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
