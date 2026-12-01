"""
Benchmark of the current RAG, levels 1 and 2 (docs/E5_Orchestrated_Multi_Agent_System/E5_RAG_Retrieval_Benchmark.md).

Level 1: for every logged text (the 36 scenario descriptions, the LLM queries of the 9 isolated runs of A, C and D,
         including the 3rd queries the tool dropped, and the questions of the E2 suite used in E4), the full ranking
         of the corpus with the RAG's own search (rag/busca.py: vetorizar + ETAPA1), and the position of the expected
         post-mortem.
Level 2: replay of how find_similar_incidents builds the list shown to the model (agents/research/tools.py rules,
         copied in rag_benchmark_lib.py), validated against the logs, and offline counterfactual strategies for the
         FIRST search of each round (more extras, union by similarity, RRF, the dropped 3rd query).

Read-only: the database is only read; no LLM is called; the agents, rag/busca.py and tools.py are not changed.
The alternative strategies exist only here.

Usage (from the repository root, database up):
    multiagent_env/bin/python -I agents/orchestration/experiments/run_rag_retrieval_benchmark.py            # all
    multiagent_env/bin/python -I agents/orchestration/experiments/run_rag_retrieval_benchmark.py \\
        --cases DAN-197,DAN-104 --configs A --runs 1 --e4 none --out /tmp/smoke.json        # small smoke test
Output: agents/orchestration/experiments/results/rag_retrieval_benchmark_<date>.json (or --out)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.orchestration.experiments import rag_benchmark_lib as lib  # noqa: E402

RESULTS = HERE / "results"
RUNS = {
    "A": ["research_scenarios_2026-12-01_1452_hybrid_rewrite.json", "research_scenarios_2026-12-01_1510_hybrid_rewrite.json",
          "research_scenarios_2026-12-01_1518_hybrid_rewrite.json"],
    "C": ["research_scenarios_2026-12-01_1614_hybrid_rewrite_conditional.json",
          "research_scenarios_2026-12-01_1622_hybrid_rewrite_conditional.json",
          "research_scenarios_2026-12-01_1631_hybrid_rewrite_conditional.json"],
    "D": ["research_scenarios_2026-12-01_1720_hybrid_rewrite_conditional_procedural.json",
          "research_scenarios_2026-12-01_1729_hybrid_rewrite_conditional_procedural.json",
          "research_scenarios_2026-12-01_1737_hybrid_rewrite_conditional_procedural.json"],
}
E4_QUESTIONS = ROOT / "datasets" / "danluu-ingestion" / "evaluation" / "questions.json"
E5_CASES = ["DAN-004", "DAN-017", "DAN-018", "DAN-104", "DAN-116", "DAN-121", "DAN-125", "DAN-145", "DAN-154",
            "DAN-164", "DAN-197", "DAN-211"]
STRATEGIES = lib.STRATEGIES  # name -> (description, budget, score type)
# Files whose content defines the benchmark (SHA-256 and git status go in the metadata)
CODE_FILES = ["agents/orchestration/experiments/rag_benchmark_lib.py",
              "agents/orchestration/experiments/run_rag_retrieval_benchmark.py",
              "agents/orchestration/tests/test_rag_benchmark.py"]
REFERENCE_FILES = ["rag/busca.py", "agents/research/tools.py", "agents/research/prompts.py"]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- inputs

def load_inputs(configs, cases, n_runs, e4_mode):
    """Level 1 observations and level 2 rounds, from the logs. Nothing is generated."""
    descriptions, queries, rounds = {}, [], []
    for config in configs:
        for run_index, name in enumerate(RUNS[config][:n_runs], 1):
            for row in json.loads((RESULTS / name).read_text()):
                if cases and row["case"] not in cases:
                    continue
                descriptions[(row["round"], row["case"])] = row["text"]
                calls = []
                find_index = 0
                for call in row["llm_call_details"]:
                    for tool_call in call["tool_calls"]:
                        if tool_call["name"] != "find_similar_incidents":
                            continue
                        find_index += 1
                        used, dropped = lib.split_queries(tool_call["args"].get("queries", []))
                        calls.append({"used": used, "dropped": dropped, "call": call["call"], "find_call": find_index})
                        for position, text in enumerate(used + dropped, 1):
                            queries.append({"source": "llm_executed" if position <= len(used) else "llm_dropped",
                                            "config": config, "run": f"{config}{run_index}", "file": name,
                                            "case": row["case"], "round": row["round"], "call": call["call"],
                                            "find_call": find_index, "query_position": position, "text": text,
                                            "expected": [row["case"]]})
                rounds.append({"config": config, "run": f"{config}{run_index}", "file": name, "case": row["case"],
                               "round": row["round"], "description": row["text"], "calls": calls,
                               "logged_found": row["found"], "logged_found_position": row["found_position"]})
    observations = [{"source": "description", "config": "all", "run": "all", "case": case, "round": rnd, "call": None,
                     "find_call": None, "query_position": None, "text": text, "expected": [case]}
                    for (rnd, case), text in sorted(descriptions.items(), key=lambda kv: (kv[0][1], kv[0][0]))]
    observations += queries
    if e4_mode != "none":
        e4 = json.loads(E4_QUESTIONS.read_text())["perguntas"]
        for q in e4:
            expected = q.get("esperado") or []
            if not expected or (e4_mode == "symptom" and q.get("tipo") != "sintoma"):
                continue
            observations.append({"source": "e4_question", "config": "e4", "run": "e4", "case": expected[0],
                                 "round": None, "call": None, "find_call": None, "query_position": None,
                                 "text": q["pergunta"], "expected": expected, "e4_id": q["id"], "e4_type": q.get("tipo"),
                                 "e4_target_in_e5": bool(set(expected) & set(E5_CASES))})
    return observations, rounds


# ---------------------------------------------------------------- the RAG's own search (read-only)

class Searcher:
    """Full rankings with rag/busca.py (same model, prefix and SQL), cached by exact text."""

    def __init__(self):
        import psycopg
        from pgvector.psycopg import register_vector
        from rag import busca
        self.busca = busca
        self.con = psycopg.connect(os.environ["DATABASE_URL"])
        self.con.read_only = True
        register_vector(self.con)
        self.cache: dict[str, dict] = {}
        busca.vetorizar("warm-up")  # loads the model before any timing (as run_research_scenarios.py does)

    def ranking(self, text: str) -> dict:
        key = text_key(text)
        if key not in self.cache:
            t0 = time.perf_counter()
            vector = self.busca.vetorizar(text)
            t1 = time.perf_counter()
            rows = self.con.execute(self.busca.ETAPA1, {"q": vector, "excluir": []}).fetchall()
            t2 = time.perf_counter()
            ordered = lib.order_ranking([(self._short(r[0]), float(r[7])) for r in rows])
            self.cache[key] = {"text": text, "ranking": ordered, "vectorize_s": round(t1 - t0, 4),
                               "search_s": round(t2 - t1, 4)}
        return self.cache[key]

    @staticmethod
    def _short(pm_id: str) -> str:
        return pm_id.split(":", 1)[-1]

    def metadata(self, with_embedding_fingerprint: bool) -> dict:
        con = self.con
        meta = {
            "post_mortems": con.execute("select count(*) from post_mortems").fetchone()[0],
            "chunks": dict(con.execute("select chunk_type, count(*) from chunk group by 1").fetchall()),
            "corpus_fingerprint_md5": con.execute(
                "select md5(string_agg(chunk_id || '|' || post_mortem_id || '|' || chunk_type || '|' || md5(content), "
                "E'\\n' order by chunk_id)) from chunk").fetchone()[0],
            "post_mortems_fingerprint_md5": con.execute(
                "select md5(string_agg(post_mortem_id || '|' || company || '|' || title || '|' || category, "
                "E'\\n' order by post_mortem_id)) from post_mortems").fetchone()[0],
        }
        if with_embedding_fingerprint:
            meta["embeddings_fingerprint_md5"] = con.execute(
                "select md5(string_agg(md5(embedding::text), '' order by chunk_id)) from chunk").fetchone()[0]
        return meta

    def incident_texts(self) -> dict[str, dict]:
        """company, title and summary of every post-mortem (for the size of the text shown to the model)."""
        rows = self.con.execute("select p.post_mortem_id, p.company, p.title, coalesce(s.content, '') from post_mortems p "
                                "left join chunk s on s.post_mortem_id = p.post_mortem_id and s.chunk_type = 'summary'").fetchall()
        return {self._short(r[0]): {"post_mortem_id": self._short(r[0]), "company": r[1], "title": r[2], "summary": r[3]}
                for r in rows}


def model_metadata(busca) -> dict:
    import torch
    meta = {"model": busca.MODELO, "query_prefix": busca.PREFIXO_PERGUNTA, "normalize_embeddings": True,
            "max_seq_length": 1024, "device": "cuda" if torch.cuda.is_available() else "cpu",
            "dtype": "model default" if torch.cuda.is_available() else "float32", "torch": torch.__version__}
    try:
        import sentence_transformers
        meta["sentence_transformers"] = sentence_transformers.__version__
    except Exception:  # noqa: BLE001
        pass
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    ref = hub / f"models--{busca.MODELO.replace('/', '--')}" / "refs" / "main"
    meta["model_revision"] = ref.read_text().strip() if ref.exists() else None
    return meta


def git_metadata() -> dict:
    def run(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        except Exception:  # noqa: BLE001
            return None
    status = run("status", "--porcelain", "--untracked-files=no")
    relevant = run("status", "--porcelain", "--untracked-files=all", "--", *CODE_FILES, *REFERENCE_FILES) or ""
    file_status = {line[3:]: line[:2] for line in relevant.splitlines() if line}
    return {"commit": run("rev-parse", "HEAD"), "tracked_changes": bool(status),
            # "??" = untracked, " M" = modified, absent = committed and unchanged
            "relevant_files_status": {path: file_status.get(path, "clean") for path in CODE_FILES + REFERENCE_FILES},
            "untracked_relevant_files": sorted(path for path, code in file_status.items() if code == "??"),
            "code_sha256": {path: sha256_file(ROOT / path) for path in CODE_FILES if (ROOT / path).exists()},
            "reference_sha256": {path: sha256_file(ROOT / path) for path in REFERENCE_FILES}}


# ---------------------------------------------------------------- level 1

def level1(observations, searcher, corpus_size):
    records = []
    for obs in observations:
        result = searcher.ranking(obs["text"])
        ranking = result["ranking"]
        ranks = [lib.rank_of(ranking, e) for e in obs["expected"]]
        hits = [r for r in ranks if r]
        rank = min(hits) if hits else None
        target = obs["expected"][ranks.index(rank)] if rank else obs["expected"][0]
        sim = lib.similarity_of(ranking, target)
        top1, top10 = ranking[0][1], ranking[min(9, len(ranking) - 1)][1]
        records.append({**{k: v for k, v in obs.items() if k != "text"}, "text_key": text_key(obs["text"]),
                        "rank": rank, "sim_expected": sim, "sim_top1": top1, "sim_top10": top10,
                        "gap_top1": None if sim is None else round(top1 - sim, 4),
                        "gap_top10": None if sim is None else round(top10 - sim, 4)})
    return records, summarize_level1(records, corpus_size)


def summarize_level1(records, corpus_size):
    def summary(rows):
        ranks = [r["rank"] for r in rows]
        out = lib.summarize_ranks(ranks, missing=corpus_size + 1)
        out["macro_by_case"] = {"recall@10": lib.macro_by_case(rows, "rank", lambda v: lib.recall_at(v, 10)),
                                "mrr": lib.macro_by_case(rows, "rank", lib.mrr)} if rows else {}
        out["cases"] = len({r["case"] for r in rows})
        out["unique_texts"] = len({r["text_key"] for r in rows})
        return out
    groups = {}
    for source in sorted({r["source"] for r in records}):
        rows = [r for r in records if r["source"] == source]
        groups[source] = summary(rows)
        if source.startswith("llm"):
            for config in sorted({r["config"] for r in rows}):
                groups[f"{source}|{config}"] = summary([r for r in rows if r["config"] == config])
    for source in ("description", "llm_executed"):
        for rnd in sorted({r["round"] for r in records if r["source"] == source}):
            groups[f"{source}|round{rnd}"] = summary([r for r in records if r["source"] == source and r["round"] == rnd])
    e4 = [r for r in records if r["source"] == "e4_question"]
    if e4:
        groups["e4|target_in_e5"] = summary([r for r in e4 if r["e4_target_in_e5"]])
        groups["e4|target_not_in_e5"] = summary([r for r in e4 if not r["e4_target_in_e5"]])
        for kind in sorted({r["e4_type"] for r in e4}):
            groups[f"e4|{kind}"] = summary([r for r in e4 if r["e4_type"] == kind])
    per_case = {}
    for case in sorted({r["case"] for r in records if r["source"] != "e4_question"}):
        per_case[case] = {source: summary([r for r in records if r["case"] == case and r["source"] == source])
                          for source in ("description", "llm_executed", "llm_dropped")
                          if any(r["case"] == case and r["source"] == source for r in records)}
    return {"groups": groups, "per_case": per_case}


# ---------------------------------------------------------------- level 2

def level2(rounds, searcher, incidents):
    from agents.research import prompts  # the formatter the agent uses (found_incidents_text)

    def context_chars(rows):
        return len(prompts.found_incidents_text([incidents[pm_id] for pm_id, _ in rows if pm_id in incidents]))

    records = []
    for rnd in rounds:
        case = rnd["case"]
        description = searcher.ranking(rnd["description"])
        calls = [[searcher.ranking(q)["ranking"] for q in call["used"]] for call in rnd["calls"]]
        replay = lib.replay_round(description["ranking"], calls)
        first = replay["steps"][0] if replay["steps"] else None
        accumulated_position = lib.rank_of(replay["accumulated"], case)
        first_position = lib.rank_of(first["presented"], case) if first else None
        texts = [rnd["description"]] + (rnd["calls"][0]["used"] if rnd["calls"] else [])
        replay_calls = []
        for k, (call, step) in enumerate(zip(rnd["calls"], replay["steps"])):
            entry = {"find_call": call["find_call"], "llm_call": call["call"], "kind": "first" if k == 0 else "later",
                     "score_type": "cosine", "query_text_keys": [text_key(q) for q in call["used"]],
                     "dropped_query_text_keys": [text_key(q) for q in call["dropped"]],
                     "per_query_top10": [lib.serialize_ranking(lst) for lst in step["per_query"]],
                     "merged": lib.serialize_ranking(step["merged"]), "presented": lib.serialize_ranking(step["presented"])}
            if k == 0:
                entry.update({"description_text_key": text_key(rnd["description"]),
                              "guaranteed": lib.serialize_ranking(step["guaranteed"]),
                              "extras": lib.serialize_ranking(step["extras"])})
            replay_calls.append(entry)
        latency = sum(searcher.ranking(t)["vectorize_s"] + searcher.ranking(t)["search_s"] for t in texts)
        record = {
            "config": rnd["config"], "run": rnd["run"], "case": case, "round": rnd["round"],
            "find_calls": len(rnd["calls"]), "dropped_queries_first_call": len(rnd["calls"][0]["dropped"]) if rnd["calls"] else 0,
            "logged_found": rnd["logged_found"], "logged_found_position": rnd["logged_found_position"],
            "replay_accumulated_position": accumulated_position, "replay_first_position": first_position,
            "agrees_found": bool(accumulated_position) == bool(rnd["logged_found"]),
            "agrees_position": (accumulated_position or 0) == (rnd["logged_found_position"] or 0),
            "replay_calls": replay_calls, "replay_accumulated": lib.serialize_ranking(replay["accumulated"]),
            "first_call": None,
        }
        if first:
            raw = any(lib.rank_of(lst, case) for lst in [first["guaranteed"], *first["per_query"]])
            record["first_call"] = {
                "description_top10_ids": [p for p, _ in first["guaranteed"]],
                "per_query_top10_ids": [[p for p, _ in lst] for lst in first["per_query"]],
                "union_size": len(first["union"]), "merged_extras_ids": [p for p, _ in first["extras"]],
                "presented_ids": [p for p, _ in first["presented"]],
                "raw_recall": raw, "reason": lib.exclusion_reason(first, case),
                "extras_needed": lib.extras_needed(first, case),
                "context_chars": context_chars(first["presented"]), "latency_s": round(latency, 3),
            }
            desc_r, query_r = description["ranking"], calls[0]
            strategies = lib.run_strategies(desc_r, query_r)
            record["strategies"] = {name: {"present": bool(lib.rank_of(rows, case)), "position": lib.rank_of(rows, case),
                                           "n": len(rows), "context_chars": context_chars(rows),
                                           "score_type": STRATEGIES[name][2], "candidates": lib.serialize_ranking(rows)}
                                    for name, rows in strategies.items()}
            dropped = rnd["calls"][0]["dropped"]
            if dropped:  # the dropped 3rd query, evaluated apart (the baseline rule with up to 3 queries)
                with_third = query_r + [searcher.ranking(q)["ranking"] for q in dropped[:1]]
                rows = lib.strategy_desc_extra(desc_r, with_third, 10, 5)
                third_raw = lib.rank_of(lib.top_k(searcher.ranking(dropped[0])["ranking"], 10), case)
                record["third_query"] = {"present": bool(lib.rank_of(rows, case)), "position": lib.rank_of(rows, case),
                                         "third_query_rank_in_top10": third_raw, "score_type": "cosine",
                                         "third_query_text_key": text_key(dropped[0]),
                                         "candidates": lib.serialize_ranking(rows)}
        records.append(record)
    return records, summarize_level2(records)


def summarize_level2(records):
    with_first = [r for r in records if r["first_call"]]
    out = {
        "rounds": len(records),
        "validation": {
            "found_agrees": sum(r["agrees_found"] for r in records),
            "position_agrees": sum(r["agrees_position"] for r in records),
            "disagreements": [{k: r[k] for k in ("run", "case", "round", "logged_found", "logged_found_position",
                                                  "replay_accumulated_position", "replay_first_position")}
                              for r in records if not (r["agrees_found"] and r["agrees_position"])],
            "found_only_after_first_search": sum(1 for r in records if r["replay_accumulated_position"] and not r["replay_first_position"]),
        },
        "first_call_reasons": {}, "strategies": {}, "third_query": {},
    }
    for r in with_first:
        reason = r["first_call"]["reason"].split(" (")[0]
        out["first_call_reasons"][reason] = out["first_call_reasons"].get(reason, 0) + 1
    out["first_call_raw_recall"] = sum(r["first_call"]["raw_recall"] for r in with_first)
    baseline = {(r["run"], r["case"], r["round"]): r["strategies"]["baseline_10+5"]["present"] for r in with_first}
    for name, (label, budget, score_type) in STRATEGIES.items():
        present = [r["strategies"][name]["present"] for r in with_first]
        positions = [r["strategies"][name]["position"] for r in with_first if r["strategies"][name]["position"]]
        gains, losses = {}, {}
        for r in with_first:
            now, before = r["strategies"][name]["present"], baseline[(r["run"], r["case"], r["round"])]
            if now and not before:
                gains[r["case"]] = gains.get(r["case"], 0) + 1
            if before and not now:
                losses[r["case"]] = losses.get(r["case"], 0) + 1
        out["strategies"][name] = {
            "label": label, "budget": budget, "score_type": score_type, "present": sum(present), "of": len(present),
            "present_macro_by_case": lib.macro_by_case([{"case": r["case"], "v": r["strategies"][name]["present"]} for r in with_first],
                                                       "v", lambda v: sum(v) / len(v)) if with_first else None,
            "median_position_when_present": statistics.median(positions) if positions else None,
            "mean_candidates": statistics.mean(r["strategies"][name]["n"] for r in with_first) if with_first else None,
            "mean_context_chars": statistics.mean(r["strategies"][name]["context_chars"] for r in with_first) if with_first else None,
            "gains_vs_baseline_by_case": gains, "losses_vs_baseline_by_case": losses,
        }
    third = [r for r in with_first if "third_query" in r]
    out["third_query"] = {"rounds_with_dropped_query": len(third),
                          "baseline_present": sum(baseline[(r["run"], r["case"], r["round"])] for r in third),
                          "with_third_present": sum(r["third_query"]["present"] for r in third),
                          "third_query_has_expected_in_top10": sum(1 for r in third if r["third_query"]["third_query_rank_in_top10"])}
    extras = [r["first_call"]["extras_needed"] for r in with_first if r["first_call"]["extras_needed"]]
    out["extras_needed_distribution"] = {str(k): extras.count(k) for k in sorted(set(extras))}
    per_case = {}
    for case in sorted({r["case"] for r in with_first}):
        rows = [r for r in with_first if r["case"] == case]
        per_case[case] = {name: f"{sum(r['strategies'][name]['present'] for r in rows)}/{len(rows)}" for name in STRATEGIES}
    out["per_case_presence"] = per_case
    return out


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--configs", default="A,C,D")
    ap.add_argument("--cases", default="", help="comma-separated, e.g. DAN-197,DAN-104 (default: all 12)")
    ap.add_argument("--runs", type=int, default=3, help="how many runs of each configuration (1-3)")
    ap.add_argument("--e4", choices=["all", "symptom", "none"], default="all", help="questions of the E2 suite (E4)")
    ap.add_argument("--no-embedding-fingerprint", action="store_true", help="skip the md5 of every embedding")
    ap.add_argument("--out", default="", help="output file (default: results/rag_retrieval_benchmark_<date>.json)")
    a = ap.parse_args()
    configs = [c for c in a.configs.split(",") if c]
    cases = {c for c in a.cases.split(",") if c}
    started = datetime.now()
    observations, rounds = load_inputs(configs, cases, a.runs, a.e4)
    searcher = Searcher()
    corpus = searcher.metadata(not a.no_embedding_fingerprint)
    incidents = searcher.incident_texts()
    l1_records, l1_summary = level1(observations, searcher, corpus["post_mortems"])
    l2_records, l2_summary = level2(rounds, searcher, incidents)
    files = [RESULTS / f for c in configs for f in RUNS[c][:a.runs]] + ([E4_QUESTIONS] if a.e4 != "none" else [])
    out = {
        "metadata": {
            "date": started.isoformat(timespec="seconds"), "seconds": round((datetime.now() - started).total_seconds(), 1),
            "git": git_metadata(), "python": platform.python_version(), "embedding": model_metadata(searcher.busca),
            "corpus": corpus, "inputs": {str(p.relative_to(ROOT)): sha256_file(p) for p in files},
            "params": {"configs": configs, "cases": sorted(cases) or "all", "runs": a.runs, "e4": a.e4,
                       "n_docs_per_query": lib.N_DOCS_PER_QUERY, "extra_from_llm": lib.EXTRA_FROM_LLM,
                       "max_queries_per_call": lib.MAX_QUERIES_PER_CALL, "rrf_k": lib.RRF_K,
                       "strategies": {k: {"label": v[0], "budget": v[1], "score_type": v[2]} for k, v in STRATEGIES.items()}},
            "latency_scope": "vectorize + ETAPA1 per text; excludes the second step of rag/busca.py (ETAPA2, the "
                             "passages of each incident), which production also runs",
            "expected_ids": "with several expected IDs, a hit means at least one of them (not the share of all)",
            "ties": "production order: ETAPA1 rows by post_mortem_id, then stable sort by -similarity",
            "note": "Level 2 strategies change only the FIRST search; later LLM queries reacted to the historical "
                    "lists, so the replay is a limited counterfactual, not a prediction of a real agent run.",
        },
        "level1": {"summary": l1_summary, "records": l1_records},
        "level2": {"summary": l2_summary, "records": l2_records},
        # ranking: every post-mortem with the score as returned by the search (offline replays need nothing else);
        # top30: rounded, for quick inspection
        "texts": {k: {"text": v["text"], "vectorize_s": v["vectorize_s"], "search_s": v["search_s"],
                      "ranking": lib.serialize_ranking(v["ranking"]),
                      "top30": [[p, round(s, 4)] for p, s in v["ranking"][:30]]} for k, v in searcher.cache.items()},
    }
    path = Path(a.out) if a.out else RESULTS / f"rag_retrieval_benchmark_{started:%Y-%m-%d_%H%M}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))  # compact: full rankings inside
    print_summary(out)
    print(f"\nsaved to {path}")


def print_summary(out):
    g = out["level1"]["summary"]["groups"]
    print("LEVEL 1 (micro over observations; macro = mean over incidents)")
    for name, s in g.items():
        print(f"  {name:28} n={s['n']:4} cases={s['cases']:2} R@1={s['recall@1']:.2f} R@5={s['recall@5']:.2f} "
              f"R@10={s['recall@10']:.2f} R@20={s['recall@20']:.2f} MRR={s['mrr']:.3f} med={s['median_rank']} "
              f"| macro R@10={s['macro_by_case'].get('recall@10', float('nan')):.2f}")
    s2 = out["level2"]["summary"]
    v = s2["validation"]
    print(f"\nLEVEL 2: {s2['rounds']} rounds | replay agrees with the logs: found {v['found_agrees']}, accumulated "
          f"position {v['position_agrees']} | found only after the 1st search: {v['found_only_after_first_search']}")
    print(f"  1st search: raw recall {s2['first_call_raw_recall']} | reasons {s2['first_call_reasons']}")
    for name, s in s2["strategies"].items():
        print(f"  {name:14} present {s['present']}/{s['of']} (macro {s['present_macro_by_case']:.2f}) "
              f"cands {s['mean_candidates']:.1f} ctx {s['mean_context_chars']:.0f} chars | +{s['gains_vs_baseline_by_case']} "
              f"-{s['losses_vs_baseline_by_case']}")
    print(f"  3rd query: {s2['third_query']}")


if __name__ == "__main__":
    main()
