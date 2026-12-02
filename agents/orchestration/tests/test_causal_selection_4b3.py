"""Test: benchmark 4B.3 (agents/orchestration/experiments/causal_selection_4b3.py). No LLM, no search.

Unit part: synthetic vectors, findings and records (no database, no embedding model). Integration part (local text
traces + read-only database + the local embedding model, if available): C reproduces level 4B.1, the description
embedding reproduces the captured similarities, D_fill meets the budget tolerance, and the traces are not changed.

Run from the repository root:
    python -m agents.orchestration.tests.test_causal_selection_4b3
"""
import copy
import hashlib
import inspect
import json
from pathlib import Path

import numpy as np

from agents.diagnosis.prompts import _cut
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.orchestration.experiments import causal_format_4b1 as fb
from agents.orchestration.experiments import causal_selection_4b3 as cs
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker

checker = Checker()


def unit(*xs):
    v = np.array(xs, dtype=float)
    return v / np.linalg.norm(v)


print("MMR")
vec = {"c1": unit(1, 0, 0), "c2": unit(0.9, 0.1, 0), "c3": unit(0, 1, 0)}
rel = {"c1": 0.9, "c2": 0.85, "c3": 0.5}
sel, rej = cs.mmr_select(list(vec), rel, vec, 3, duplicate=0.999)
expected_c3 = 0.7 * 0.5 - 0.3 * max(float(vec["c3"] @ vec["c1"]), 0.0)
checker.check("first: the most relevant; then 0.7 * relevance - 0.3 * max cosine with the chosen ones",
              sel[0]["chunk_id"] == "c1" and sel[0]["mmr"] == 0.9 and sel[1]["chunk_id"] == "c3"
              and abs(sel[1]["mmr"] - round(expected_c3, 6)) < 1e-6 and abs(sel[1]["redundancy"] - float(vec["c3"] @ vec["c1"])) < 1e-6)
tie = {"b": unit(1, 0), "a": unit(0, 1)}
checker.check("ties are broken by chunk_id", cs.mmr_select(["b", "a"], {"a": 0.5, "b": 0.5}, tie, 1)[0][0]["chunk_id"] == "a")
above = {"x": unit(1, 0), "y": unit(1, 0.30)}   # cosine 0.958
below = {"x": unit(1, 0), "w": unit(1, 0.34)}   # cosine 0.947
_, r_above = cs.mmr_select(["x", "y"], {"x": 0.9, "y": 0.8}, above, 2)
s_below, r_below = cs.mmr_select(["x", "w"], {"x": 0.9, "w": 0.8}, below, 2)
checker.check("a candidate with cosine >= 0.95 to a chosen chunk is rejected (near_duplicate_of), one just below is kept",
              float(above["x"] @ above["y"]) >= 0.95 > float(below["x"] @ below["w"])
              and r_above and r_above[0]["reason"] == "near_duplicate_of x" and [s["chunk_id"] for s in s_below] == ["x", "w"] and not r_below)
s3, r3 = cs.mmr_select(["c1", "c2", "c3"], rel, vec, 1, duplicate=0.999)
checker.check("candidates beyond the chunk count are recorded as rejected (beyond_chunk_count)",
              [s["chunk_id"] for s in s3] == ["c1"] and {r["reason"] for r in r3} == {"beyond_chunk_count"})

print("\nBudget per finding")
lim = cs.allot([300, 5000, 4000], 3000)
checker.check("equal passes within the budget; a short chunk keeps only what it needs, the rest goes to the others",
              sum(lim) == 3000 and lim[0] == 300 and lim[1] == lim[2] == 1350)
checker.check("never above the budget, also when everything fits", cs.allot([100, 200], 1000) == [100, 200])

print("\nCandidate pool")
round1 = {"tool_results": [{"tool": "find_similar_incidents", "sources": [{"source": "description", "results": [
    {"post_mortem_id": "DAN-1", "position": 2, "best_chunk": {"chunk_id": "DAN-1-000"}, "passages": [{"chunk_id": "DAN-1-002", "normalized": {"sha256": "h2"}}]}]}]},
    {"tool": "search_inside_incidents", "requests": [{"post_mortem_id": "DAN-1", "deep_searches": [{"query_source": "fix", "retrieved": [
        {"position": 1, "chunk_id": "DAN-1-002", "outcome": "taken"}, {"position": 2, "chunk_id": "DAN-1-005", "outcome": "limit_n"}]}]}]}]}
round2 = {"tool_results": [], "refinement_search": {"sources": [{"source": "request", "results": [
    {"post_mortem_id": "DAN-1", "position": 1, "best_chunk": {"chunk_id": "DAN-1-007"}, "passages": []}]}]}}
pool = cs.candidate_pool([round1, round2], "DAN-1", ["DAN-1-002", "DAN-1-009"])
checker.check("unique chunks (dedup by id), summary chunk excluded, earlier rounds included, the chunks of C always in",
              sorted(pool) == ["DAN-1-002", "DAN-1-005", "DAN-1-007", "DAN-1-009"])
checker.check("occurrences are kept apart from unique chunks (DAN-1-002 retrieved twice: similar + deep)",
              len(pool["DAN-1-002"]["occurrences"]) == 2 and sum(len(e["occurrences"]) for e in pool.values()) == 5)

print("\nVariant D keeps the findings")


class FakeStore(cs.Store):
    def __init__(self, chunks, desc):
        self.chunks, self._desc, self.cache = chunks, desc, {}

    def description(self, text):
        return self._desc

    def load(self, ids):
        return {c: self.chunks[c] for c in ids}


texts = {f"DAN-1-{k:03d}": f"chunk {k} " + "word " * (100 + 20 * k) for k in range(1, 6)}
chunks = {c: {"section": f"S{k % 2}", "text": t, "sha256": ct.sha256(t), "vector": unit(1, k, k * k % 3)} for k, (c, t) in enumerate(texts.items(), 1)}
findings = [{"post_mortem_id": "DAN-1", "company": "Co", "title": "T", "summary": "Sum.", "deepened": True, "why": "W.",
             "passages": [{"section": "S1", "content": texts["DAN-1-001"], "query_source": "llm", "origin": "deep_search", "chunk_id": "DAN-1-001"},
                          {"section": "S0", "content": texts["DAN-1-002"], "query_source": "fix", "origin": "deep_search", "chunk_id": "DAN-1-002"}]},
            {"post_mortem_id": "DAN-2", "company": "Co", "title": "U", "summary": "Other.", "deepened": False}]
text_c, shown_c = fb.render(findings, presented=2)
pools = {"DAN-1": {c: {"occurrences": [{"where": "deep:fix"}], "trace_sha256": set(), "trace_text": None} for c in texts}}
store = FakeStore(chunks, unit(1, 5, 1))
d_findings, limits, log = cs.build_d(findings, 2, shown_c, pools, store, "desc")
checker.check("same findings, order, deepened flags, summaries and why; the non-deepened finding is untouched",
              [f["post_mortem_id"] for f in d_findings] == ["DAN-1", "DAN-2"] and d_findings[1] == findings[1]
              and all(d_findings[0][k] == findings[0][k] for k in ("summary", "why", "deepened", "company", "title")))
checker.check("D: the same number of chunks as C and limits within the finding budget",
              len(d_findings[0]["passages"]) == 2 and sum(limits.values()) <= log[0]["budget_chars"])
fill_findings, fill_limits, fill_log = cs.build_d(findings, 2, shown_c, pools, store, "desc", fill=True)
checker.check("D_fill: extra chunks only from the same MMR order, recorded, never above the budget",
              fill_log[0]["added_by_fill"] == [s["chunk_id"] for s in fill_log[0]["selected"][2:]] and sum(fill_limits.values()) <= fill_log[0]["budget_chars"])

print("\nNo causal label in the selection")
saved = cc.REFERENCE
cc.REFERENCE = Path("/nonexistent/causal_reference.json")
try:
    cs.build_d(findings, 2, shown_c, pools, store, "desc", fill=True)
    isolated = True
except Exception:  # noqa: BLE001
    isolated = False
finally:
    cc.REFERENCE = saved
code = "\n".join(line for f in (cs.mmr_select, cs.allot, cs.candidate_pool, cs.build_d) for line in inspect.getsource(f).splitlines()
                 if not line.strip().startswith(('"', "#")))
checker.check("selection works without the reference and does not use it nor the evaluator",
              isolated and not any(w in code for w in ("REFERENCE", "analyze", "causal_evidence", "evidence_status", "quote")))

print("\nThe evaluator recognizes evidence that was discarded in the captured run")
PM = "DAN-1"
quote_text = texts["DAN-1-005"].strip()[:60]
reference = {"schema_version": "2", "incidents": [{"incident_id": PM, "chunks": {c: {"normalized_sha256": ct.sha256(t)} for c, t in texts.items()},
             "elements": [{"element_id": f"{PM}.E01", "role": "mechanism", "importance": "essential", "evidence_status": "confirmed",
                           "hypothesis_expectation": "required", "parts": [{"part": "main", "description": "m"}],
                           "evidence": [{"chunk_id": "DAN-1-005", "start": 0, "end": len(quote_text), "quote": quote_text,
                                         "quote_sha256": ct.sha256(quote_text), "kind": "explanation", "part": "main"}]},
                          {"element_id": f"{PM}.E02", "role": "trigger", "importance": "essential", "evidence_status": "confirmed",
                           "hypothesis_expectation": "required", "parts": [{"part": "main", "description": "t"}],
                           "evidence": [{"chunk_id": "DAN-1-001", "start": 0, "end": 7, "quote": texts["DAN-1-001"][:7],
                                         "quote_sha256": ct.sha256(texts["DAN-1-001"][:7]), "kind": "explanation", "part": "main"}]}]}]}
research = {"mode": "text", "status": "complete", "ids": {"research_round": 1},
            "tool_results": [{"tool": "find_similar_incidents", "sources": [], "presented": [{"post_mortem_id": PM, "position": 1}]},
                             {"tool": "search_inside_incidents", "requests": [{"post_mortem_id": PM, "accepted": True, "deep_searches": [
                                 {"query_source": "fix", "retrieved": [{"position": 1, "chunk_id": "DAN-1-001", "outcome": "taken", "key": "k1"},
                                                                       {"position": 2, "chunk_id": "DAN-1-002", "outcome": "taken", "key": "k2"},
                                                                       {"position": 3, "chunk_id": "DAN-1-005", "outcome": "limit_n"}]}]}]}],
            "merge_passages": [{"post_mortem_id": PM, "kept": ["k1", "k2"], "dropped_max_passages": [], "dropped_same_text_as_similar": []}],
            "findings": [{"post_mortem_id": PM, "position": 1, "included": True, "deepened": True, "group": "deepened_now",
                          "passages": [{"position": 1, "key": "k1", "chunk_id": "DAN-1-001", "provenance_status": "resolved", "origin": "deep_search"},
                                       {"position": 2, "key": "k2", "chunk_id": "DAN-1-002", "provenance_status": "resolved", "origin": "deep_search"}]},
                         {"post_mortem_id": "DAN-2", "position": 2, "included": True, "deepened": False, "passages": []}],
            "provenance": {"k1": {"chunk_id": "DAN-1-001"}, "k2": {"chunk_id": "DAN-1-002"}}}
diagnosis = {"mode": "text", "status": "complete", "research_round": 1,
             "findings_text": {"limits": {"total": 30000}, "rendered": {"chars": 1}, "excluded_by_global_limit": [],
                               "findings": [{"post_mortem_id": PM, "included": True, "parts": [{"kind": "summary"}]},
                                            {"post_mortem_id": "DAN-2", "included": True, "parts": [{"kind": "summary"}]}]}}
env = {"schema_version": "2", "run_id": "r", "case": PM, "variation": "v", "research_round": 1, "agent_status": "ok"}
selection = {"research": {**env, "agent": "research", "record": research}, "diagnosis": {**env, "agent": "diagnosis", "record": diagnosis},
             "earlier_research": []}
original_research = copy.deepcopy(research)
d_find = copy.deepcopy(findings)
d_find[0]["passages"] = [{"section": "S1", "content": texts["DAN-1-002"], "query_source": "fix", "origin": "deep_search", "chunk_id": "DAN-1-002", "key": "exp4b3D:DAN-1-002"},
                         {"section": "S1", "content": texts["DAN-1-005"], "query_source": "fix", "origin": "deep_search", "chunk_id": "DAN-1-005", "key": "exp4b3D:DAN-1-005"}]
text_d, shown_d = fb.render(d_find, {(0, 0): 5000, (0, 1): 5000}, presented=2)
sel_d, _ = cs.counterfactual_records(selection, d_find, 2, shown_d, text_d, [{"post_mortem_id": PM, "d_chunks": ["DAN-1-002", "DAN-1-005"]}])
res = cc.analyze(reference, sel_d)
e01 = next(e for e in res["elements"] if e["element_id"] == f"{PM}.E01")["evidence"][0]
e02 = next(e for e in res["elements"] if e["element_id"] == f"{PM}.E02")["evidence"][0]
checker.check("a chunk discarded (limit_n) in the captured run and chosen by D is recognized as delivered",
              e01["outcome"] == "delivered" and e01["verified_in_trace"])
checker.check("a chunk of C not chosen by D is a selection loss (not_selected_4b3), never unknown",
              e02["outcome"] == "discarded_selection" and "not_selected_4b3" in e02["detail"])
checker.check("the copies are marked experimental and the original records are unchanged",
              sel_d["research"]["record"]["experimental"]["not_the_captured_selection"] and sel_d["diagnosis"]["record"]["experimental"]["not_a_model_call"]
              and research == original_research and "experimental" not in diagnosis
              and all(i.get("captured_outcome") is not None for e in sel_d["research"]["record"]["tool_results"] for r in e.get("requests") or []
                      for d in r["deep_searches"] for i in d["retrieved"]))

traces = sorted(fb.TRACES.glob("diagnosis_cases_*/*.jsonl"))
try:
    corpus = fb.Corpus() if traces else None
except Exception:  # noqa: BLE001
    corpus = None
if corpus is None:
    print("\n(integration skipped: no local text traces or no database)")
else:
    print("\nIntegration (read-only database, local embedding model, no model call)")
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in traces}
    result = cs.run(corpus, cs.Store(corpus))
    rounds = result["rounds"]
    checker.check("10 rounds, none skipped: C reproduces the 4B.1 hashes and coverage in every round",
                  len(rounds) == 10 and not result["skipped"])
    checker.check("the description embedding reproduces the captured similarities (max diff <= 1e-4)",
                  all(r["embedding_check"]["pairs"] > 0 and r["embedding_check"]["max_abs_diff"] <= 1e-4 for r in rounds))
    checker.check("no variant above 30,000 rendered characters; D_fill within +-2% of C in every round",
                  all(r[v]["rendered_chars"] <= fb.TOTAL for r in rounds for v in ("D", "D_fill"))
                  and all(r["D_fill"]["equivalence"]["within_tolerance"] for r in rounds))
    checker.check("non-equivalent D rounds are listed separately", set(result["non_equivalent_rounds"]["D"]) ==
                  {f"{r['case']} r{r['research_round']}" for r in rounds if not r["D"]["equivalence"]["equivalent"]})
    checker.check("the original traces are unchanged", before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in traces})

checker.finish()
