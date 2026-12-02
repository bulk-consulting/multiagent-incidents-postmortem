"""
Benchmark level 3a (offline): the candidate list the Research agent reads before deciding what to deepen.

    A  the current representation (prompts.found_incidents_text / refinement candidates_text), rebuilt from the
       corpus and checked against the captured hash of the message
    B  A + "Most similar passage: <first 300 characters>" of the best TEXT chunk retrieved for every candidate (the
       first similar passage when the best chunk was the summary), the rule and size already used in refinements.
       Candidates, order and summaries unchanged. The snippet never depends on the causal reference or the case id.

Measured: characters per list, cumulative context (added characters x LLM calls that received the message),
annotated quotes of the expected incident fully/partially visible in its added snippet (evaluation only: the
reference is read after the snippets are built), essential/required elements represented by them, retrieved evidence
still unavailable after the cut, and snippets redundant with the summary (>= 50% of their words already in it; fixed
before measuring). Summary coverage is not measured here (summaries are not annotated).

No LLM, no search; read-only database. Usage (repository root):
    multiagent_env/bin/python agents/orchestration/experiments/candidate_representation_3a.py [--out results/...json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.orchestration.experiments import causal_format_4b1 as fb  # noqa: E402
from agents.research import prompts as rp  # noqa: E402
from agents.shared.context_trace import sha256 as sha  # noqa: E402

SNIPPET = 300
REDUNDANT = 0.5
WORD = re.compile(r"[a-z0-9]{4,}")


def words(text: str) -> set[str]:
    return set(WORD.findall((text or "").lower()))


class Corpus(fb.Corpus):
    def incident(self, pm):
        (company, title), summary = super().incident(pm)
        return {"post_mortem_id": pm, "company": company, "title": title, "summary": summary or ""}

    def text(self, cid):
        return self.chunk(cid)[1]


def versions(sources: list[dict], pm: str) -> list[tuple[int, dict, dict]]:
    """(source index, source, result) of every search that returned incident pm, in source order."""
    return [(k, s, r) for k, s in enumerate(sources) for r in s.get("results", []) if r.get("post_mortem_id") == pm]


def snippet_chunk(result: dict, first_passage_of: dict | None = None) -> str | None:
    """The best TEXT chunk of a search result (its first similar passage when the best chunk is the summary)."""
    best = (result.get("best_chunk") or {}).get("chunk_id")
    if best and not best.endswith("-000"):
        return best
    passage = first_passage_of or ((result.get("passages") or [{}])[0])
    return passage.get("chunk_id")


def find_similar_lists(rec: dict) -> list[dict]:
    out = []
    for e in rec.get("tool_results", []):
        if e["tool"] != "find_similar_incidents":
            continue
        sources = e.get("sources", [])
        chosen = {}
        for pm in [p["post_mortem_id"] for p in e["presented"]]:
            vs = versions(sources, pm)
            desc = [v for v in vs if v[1].get("source") == "description"]
            if e.get("first_call") and desc:  # guaranteed: the description's version
                chosen[pm] = desc[0][2]
            else:  # the LLM queries' version with the highest similarity (first on ties)
                queries = [v for v in vs if v[1].get("source") == "query"] or vs
                chosen[pm] = max(queries, key=lambda v: (v[2]["similarity"], -v[0]))[2]
        out.append({"kind": "find_similar_incidents", "event": e, "presented": [p["post_mortem_id"] for p in e["presented"]],
                    "snippet_chunks": {pm: snippet_chunk(chosen[pm]) for pm in chosen}, "sources": sources})
    return out


def refinement_list(rec: dict) -> dict | None:
    rs = rec.get("refinement_search")
    if not rs:
        return None
    sources = rs.get("sources", [])
    chunks = {}
    for pm in [p["post_mortem_id"] for p in rs["presented"]]:
        vs = versions(sources, pm)
        first = vs[0][2]
        best = max(vs, key=lambda v: (v[2]["similarity"], -v[0]))[2]  # merged: the higher-similarity version wins
        chunks[pm] = snippet_chunk(best, (first.get("passages") or [{}])[0])
    return {"kind": "refinement", "presented": [p["post_mortem_id"] for p in rs["presented"]], "snippet_chunks": chunks, "sources": sources}


def calls_receiving(rec: dict, tool_call_id: str | None) -> int:
    if tool_call_id is None:  # refinement message: the first user message of every LLM call of the round
        return len(rec.get("llm_calls", []))
    return sum(1 for c in rec.get("llm_calls", []) if any(m.get("tool_call_id") == tool_call_id for m in c.get("messages", [])))


def evaluate_list(item, rec, env, row, corpus, reference) -> dict:
    case = env["case"]
    rows = [corpus.incident(pm) for pm in item["presented"]]
    snippets = {pm: (corpus.text(cid)[:SNIPPET] if cid else None) for pm, cid in item["snippet_chunks"].items()}
    if item["kind"] == "find_similar_incidents":
        text_a = rp.found_incidents_text(rows)
        captured = item["event"]["message_produced"]["sha256"]
        blocks = []
        for r in rows:
            lines = rp._incident_block(r)
            if snippets.get(r["post_mortem_id"]):
                lines.append(f"Most similar passage: {snippets[r['post_mortem_id']]}")
            blocks.append("\n".join(lines))
        text_b = "\n\n".join(blocks) + "\n\nTo see the cause and the fix of one of them, use search_inside_incidents."
        calls = calls_receiving(rec, item["event"].get("tool_call_id"))
    else:
        cands = []
        for r in rows:
            cid = item["snippet_chunks"][r["post_mortem_id"]]
            cands.append({**r, "best_chunk": {"type": "text", "content": corpus.text(cid) if cid else ""}, "passages": []})
        request = row["rounds"][env["research_round"] - 1]["request"] if "rounds" in row else ""
        text_a = rp.refinement_message(row.get("description") or row.get("text"), row["triage"]["symptoms"] if "triage" in row else row["symptoms"], request, cands)
        captured = rec["llm_calls"][0]["messages"][1]["content"]["sha256"]
        text_b = text_a  # rebuilt below with a snippet for every candidate
        short = {r["post_mortem_id"] for r in rows if len(r["summary"].strip()) < rp.MIN_SUMMARY_CHARS}
        for r in rows:
            pm = r["post_mortem_id"]
            if pm not in short and snippets.get(pm):
                block = "\n".join(rp._incident_block(r, item["presented"].index(pm) + 1))
                text_b = text_b.replace(block, block + f"\nMost similar passage: {snippets[pm]}", 1)
        calls = calls_receiving(rec, None)
    out = {"case": case, "research_round": env["research_round"], "trace": env["run_id"], "mode": rec.get("mode"), "kind": item["kind"],
           "first_call": item.get("event", {}).get("first_call"), "candidates": len(rows), "A_hash_matches": sha(text_a) == captured,
           "A_chars": len(text_a), "B_chars": len(text_b), "added_chars": len(text_b) - len(text_a), "llm_calls_receiving": calls,
           "cumulative_added_chars": (len(text_b) - len(text_a)) * calls}
    red = [pm for pm in snippets if snippets[pm] and len(words(snippets[pm])) and
           len(words(snippets[pm]) & words(next(r["summary"] for r in rows if r["post_mortem_id"] == pm))) / len(words(snippets[pm])) >= REDUNDANT]
    out["snippets_redundant_with_summary"] = len(red)
    out["snippets_without_text_chunk"] = sum(1 for v in snippets.values() if not v)
    # evaluation only (after building the snippets): the expected incident
    inc = next((i for i in reference["incidents"] if i["incident_id"] == case), None)
    if inc is not None and case in item["presented"]:
        cid = item["snippet_chunks"][case]
        stage = {snippet_chunk(r) for _, _, r in versions(item["sources"], case)} | \
                {p.get("chunk_id") for _, _, r in versions(item["sources"], case) for p in r.get("passages", [])}
        outcomes_per_el, visible, partial, unavailable = [], 0, 0, 0
        for el in inc["elements"]:
            outs = []
            for ev in el["evidence"]:
                if ev["chunk_id"] == cid and ev["end"] <= SNIPPET:
                    o = "delivered"; visible += 1
                elif ev["chunk_id"] == cid and ev["start"] < SNIPPET:
                    o = "partially_kept"; partial += 1
                else:
                    o = "not_retrieved" if ev["chunk_id"] not in stage else "truncated"
                    unavailable += ev["chunk_id"] in stage
                outs.append(o)
            outcomes_per_el.append((el, cc.element_coverage(el, outs)["coverage"]))
        if cid and sha(corpus.text(cid)) != inc["chunks"].get(cid, {}).get("normalized_sha256", sha(corpus.text(cid))):
            raise ValueError(f"{cid}: corpus text differs from the reference")
        cov = lambda sel: dict(Counter(c for el, c in outcomes_per_el if sel(el)))  # noqa: E731
        out["expected"] = {"position": item["presented"].index(case) + 1, "snippet_chunk": cid,
                           "snippet_redundant_with_summary": case in red,
                           "quotes_fully_visible_in_snippet": visible, "quotes_partially_visible": partial,
                           "quotes_in_candidate_stage_chunks_not_visible": unavailable, "quotes_total": sum(len(el["evidence"]) for el in inc["elements"]),
                           "elements_by_snippet": cov(lambda el: True), "essential_by_snippet": cov(lambda el: el["importance"] == "essential"),
                           "required_by_snippet": cov(lambda el: el.get("hypothesis_expectation") == "required"),
                           "summary_chars": len(next(r["summary"] for r in rows if r["post_mortem_id"] == case).strip())}
    elif inc is not None:
        out["expected"] = {"position": None, "note": "expected incident not in this list (not retrieved, or excluded as already seen)"}
    return out


def run(corpus) -> dict:
    reference = json.loads(cc.REFERENCE.read_text())
    lists = []
    for d in sorted(fb.TRACES.glob("*")):
        if not d.is_dir() or d.name.startswith("causal_") or not list(d.glob("*.jsonl")):
            continue
        records, summary, problems = cc.load_trace(next(d.glob("*.jsonl")))
        if problems or summary is None:
            raise SystemExit(f"{d.name}: {problems or 'no summary'}")
        results = json.loads((fb.RESULTS / f"{d.name}.json").read_text())
        for env in records:
            if env.get("agent") != "research":
                continue
            rec = env["record"]
            row = next(r for r in results if r["case"] == env["case"] and (r.get("round", 1) == int(str(env.get("variation", "")).split("|")[0].split("_")[-1] or 1)))
            items = find_similar_lists(rec) + ([refinement_list(rec)] if refinement_list(rec) else [])
            for item in items:
                lists.append(evaluate_list(item, rec, env, row, corpus, reference))
    return {"benchmark": "3a candidate representation A x B (offline)", "created": datetime.now().isoformat(timespec="seconds"),
            "parameters": {"snippet_chars": SNIPPET, "redundant_word_overlap": REDUNDANT},
            "reference": {"path": str(cc.REFERENCE.relative_to(ROOT)), "sha256": sha(cc.REFERENCE.read_text())}, "lists": lists}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=HERE / "results" / f"candidate_representation_3a_{datetime.now():%Y-%m-%d}.json")
    a = ap.parse_args()
    result = run(Corpus())
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    for x in result["lists"]:
        e = x.get("expected") or {}
        print(f"{x['case']} r{x['research_round']} {x['mode']:8} {x['kind'][:12]:12} first={x['first_call']} hashA {x['A_hash_matches']} "
              f"chars A {x['A_chars']} B {x['B_chars']} (+{x['added_chars']}, x{x['llm_calls_receiving']} calls = +{x['cumulative_added_chars']}) "
              f"redundant {x['snippets_redundant_with_summary']}/{x['candidates']} | exp pos {e.get('position')} full {e.get('quotes_fully_visible_in_snippet')} "
              f"part {e.get('quotes_partially_visible')} stage-not-visible {e.get('quotes_in_candidate_stage_chunks_not_visible')} "
              f"ess {e.get('essential_by_snippet')} req {e.get('required_by_snippet')} red {e.get('snippet_redundant_with_summary')}")
    print(f"saved to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
