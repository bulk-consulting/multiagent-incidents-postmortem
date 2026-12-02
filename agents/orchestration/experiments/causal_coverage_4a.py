"""
Benchmark level 4A: coverage of the causal evidence in a captured run (no LLM, no change to the agents).

For each causal element of datasets/causal_evidence_reference.json (schema 2) and each of its evidence quotes,
follows the chunk through one integrated run captured by run_diagnosis_cases.py --context-trace text.

Per quote (automatic):
    retrieved_current      the chunk came back in a search of THIS research round
    retrieved_accumulated  ... or of an earlier round of the same run (records of the trace, or the provenance carried
                           to this round)
    in_finding             passage of a finding, joined by incident + round + passage position + passage_key, with the
                           provenance resolved to this chunk_id
    in_diagnosis_msg       the same passage (same incident, position and key) shown in the Diagnosis message
    after_truncation       part of the quote inside the shown text, computed from the ANNOTATED offsets in the passage
                           text of the trace (whose hash must be the chunk's), with the whitespace normalization and the
                           " …" marker of agents/diagnosis/prompts.py _cut
    outcome                delivered | partially_kept | truncated | excluded_global_limit | not_deepened |
                           excluded_max_findings | discarded_merge | discarded_selection | not_retrieved |
                           provenance_unknown | unknown

Per element (automatic, from the parts and kinds of the reference): complete | partial | summary_only | absent |
unknown. best_outcome is only the best quote: it does NOT say the element was preserved.

Not automatic: whether the hypothesis used an element (manual rubric, see the 4A document). Summaries of the
incidents (post_mortems.resumo) are reported per incident but not joined to the quotes (no verifiable link).

Usage (from the repository root):
    multiagent_env/bin/python agents/orchestration/experiments/causal_coverage_4a.py --trace <run>.jsonl --case DAN-211 \
        [--round 1] [--run-id ...] [--variation ...] [--json out.json]
    multiagent_env/bin/python agents/orchestration/experiments/causal_coverage_4a.py --verify-corpus   # read-only SQL;
                                                                                                       # exit 1 on problems
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REFERENCE = HERE / "datasets" / "causal_evidence_reference.json"
SCHEMA = "2"
RESOLVED = ("resolved", "resolved_by_content")
UNKNOWN = "unknown"


class SelectionError(ValueError):
    """The records to analyze cannot be chosen without ambiguity, or they are not from the same run."""


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- reference

def check_reference(reference: dict) -> list[str]:
    """Structural check, no database: quote hashes, offsets length, parts with an explanation."""
    problems = []
    for inc in reference["incidents"]:
        for el in inc["elements"]:
            parts = {p["part"] for p in el.get("parts", [])}
            for ev in el["evidence"]:
                if sha(ev["quote"]) != ev["quote_sha256"] or ev["end"] - ev["start"] != len(ev["quote"]):
                    problems.append(f"{el['element_id']} {ev['chunk_id']}: quote hash or offsets inconsistent")
                if ev["chunk_id"] not in inc["chunks"]:
                    problems.append(f"{el['element_id']} {ev['chunk_id']}: chunk not listed in the incident")
            for part in parts:
                if not any(e.get("kind") == "explanation" and e.get("part") == part for e in el["evidence"]):
                    problems.append(f"{el['element_id']}: part {part} has no explanation evidence")
    return problems


def verify_corpus(reference: dict) -> list[str]:
    """Offsets and hashes of the reference against the database (read-only)."""
    import os
    import psycopg
    from dotenv import load_dotenv
    sys.path.insert(0, str(ROOT))
    from rag.busca import _secao_e_texto
    load_dotenv(ROOT / ".env")
    problems = check_reference(reference)
    with psycopg.connect(os.environ["DATABASE_URL"]) as con:
        con.read_only = True
        for inc in reference["incidents"]:
            for cid, info in inc["chunks"].items():
                row = con.execute("select content, md5(content) from chunk where chunk_id = %s", (cid,)).fetchone()
                if row is None:
                    problems.append(f"{cid}: missing")
                    continue
                text = _secao_e_texto(row[0])[1]
                if sha(text) != info["normalized_sha256"] or row[1] != info["stored_md5"]:
                    problems.append(f"{cid}: content changed")
                for el in inc["elements"]:
                    for ev in el["evidence"]:
                        if ev["chunk_id"] == cid and text[ev["start"]:ev["end"]] != ev["quote"]:
                            problems.append(f"{el['element_id']} {cid}: offsets do not give the quote")
    return problems


# ---------------------------------------------------------------- trace: integrity and selection

def load_trace(path: Path) -> tuple[list[dict], dict | None, list[str]]:
    """(records, summary or None, integrity problems). The summary written by TraceWriter.finish() is used when it
    exists: the file hash and its completeness must match."""
    raw = path.read_bytes()
    records = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    problems = []
    summary_path = path.with_name(path.name[:-len(".jsonl")] + ".summary.json") if path.name.endswith(".jsonl") else None
    summary = json.loads(summary_path.read_text()) if summary_path and summary_path.exists() else None
    if summary is not None:
        if summary.get("sha256") != hashlib.sha256(raw).hexdigest():
            problems.append("the trace file does not match the SHA-256 of its summary")
        if not summary.get("complete"):
            problems.append("the summary says the capture is incomplete")
    for n, r in enumerate(records, 1):
        if r.get("schema_version") != SCHEMA:
            problems.append(f"line {n}: schema_version {r.get('schema_version')!r}, expected {SCHEMA!r}")
    return records, summary, problems


def select_records(records: list[dict], case: str, research_round: int | None = None, run_id: str | None = None,
                   variation: str | None = None) -> dict:
    """The research and diagnosis records of ONE run, case, variation and round (envelope fields of the runner).
    Ambiguity (several runs, variations or rounds) must be resolved with the arguments; nothing is guessed."""
    def matches(r, agent):
        return (r.get("agent") == agent and r.get("case") == case
                and (run_id is None or r.get("run_id") == run_id)
                and (variation is None or r.get("variation") == variation)
                and (research_round is None or r.get("research_round") == research_round))
    research = [r for r in records if matches(r, "research")]
    diagnosis = [r for r in records if matches(r, "diagnosis")]
    if not research or not diagnosis:
        cases = sorted({r.get("case") for r in records})
        raise SelectionError(f"no research and diagnosis records for case {case!r} with these filters; cases in the trace: {cases}")
    keys = {(r.get("run_id"), r.get("variation"), r.get("research_round")) for r in research + diagnosis}
    if len(research) > 1 or len(diagnosis) > 1 or len(keys) > 1:
        raise SelectionError(f"ambiguous selection {sorted(keys, key=str)}: give --run-id, --variation and/or --round")
    r_env, d_env = research[0], diagnosis[0]
    d_round = (d_env.get("record") or {}).get("research_round")
    if d_round is not None and d_round != r_env.get("research_round"):
        raise SelectionError(f"the diagnosis record is of round {d_round}, the research record of round {r_env.get('research_round')}")
    earlier = [r for r in records if r.get("agent") == "research" and r.get("case") == case
               and r.get("run_id") == r_env.get("run_id") and r.get("variation") == r_env.get("variation")
               and (r.get("research_round") or 0) < (r_env.get("research_round") or 0)]
    return {"research": r_env, "diagnosis": d_env, "earlier_research": earlier}


# ---------------------------------------------------------------- text: offsets after the whitespace normalization

def normalized_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """[start, end) of the original text mapped to " ".join(text.split()) (the normalization of _cut). The quote must
    begin and end on non-space characters."""
    if start >= end or text[start].isspace() or text[end - 1].isspace():
        return None
    position, n_start, n_end = 0, None, None
    for m in re.finditer(r"\S+", text):
        if n_start is None and m.start() <= start < m.end():
            n_start = position + (start - m.start())
        if m.start() < end <= m.end():
            n_end = position + (end - m.start())
            break
        position += len(m.group(0)) + 1
    return (n_start, n_end) if n_start is not None and n_end is not None else None


def kept_fraction(passage: str, shown: str, start: int, end: int) -> float | None:
    """Share (0..1) of the annotated span [start, end) of the passage text inside the shown text, or None when the
    shown text is not a prefix cut of the normalized passage (it would not be the same passage)."""
    span = normalized_span(passage, start, end)
    if span is None:
        return None
    normalized = " ".join(passage.split())
    kept = shown
    if len(normalized) > len(shown) - 2 and shown.endswith(" …"):
        kept = shown[:-2]
    if not normalized.startswith(kept):
        return None
    n_start, n_end = span
    return max(0, min(len(kept), n_end) - n_start) / (n_end - n_start)


# ---------------------------------------------------------------- analysis

def _retrievals(research_record: dict, chunk_id: str) -> list[dict]:
    """Where a chunk came back in one research record, with its passage key and the hash of its normalized text."""
    out = []
    sources = [s for e in research_record.get("tool_results", []) for s in e.get("sources") or []]
    sources += (research_record.get("refinement_search") or {}).get("sources") or []
    for s in sources:
        for r in s.get("results", []):
            best = r.get("best_chunk") or {}
            if best.get("chunk_id") == chunk_id:
                out.append({"where": f"search:{s.get('source')}", "incident": r.get("post_mortem_id"), "incident_rank": r.get("position"),
                            "as": "best_chunk", "sha256": (best.get("normalized") or {}).get("sha256")})
            for p in r.get("passages", []):
                if p.get("chunk_id") == chunk_id:
                    out.append({"where": f"search:{s.get('source')}", "incident": r.get("post_mortem_id"), "incident_rank": r.get("position"),
                                "as": "similar_passage", "key": p.get("key"), "sha256": (p.get("normalized") or {}).get("sha256")})
    deep = [(r.get("post_mortem_id"), d) for e in research_record.get("tool_results", []) for r in e.get("requests") or []
            for d in r.get("deep_searches") or []]
    deep += [(d.get("post_mortem_id"), d) for d in (research_record.get("auto_deepen") or {}).get("deep_searches") or []]
    for pm, d in deep:
        for item in d.get("retrieved", []):
            if item.get("chunk_id") == chunk_id:
                out.append({"where": f"deep:{d.get('query_source')}", "incident": pm, "rank": item.get("position"), "outcome": item.get("outcome"),
                            "key": item.get("key"), "sha256": (item.get("normalized") or {}).get("sha256")})
    return out


def _incident_retrieved(research_records: list[dict], pm: str) -> dict:
    """Whether the post-mortem itself was retrieved (from the retrieval records of the incident, not from the
    annotated chunks)."""
    positions = []
    for rec in research_records:
        sources = [s for e in rec.get("tool_results", []) for s in e.get("sources") or []]
        sources += (rec.get("refinement_search") or {}).get("sources") or []
        positions += [{"source": s.get("source"), "query_index": s.get("query_index"), "rank": r.get("position")}
                      for s in sources for r in s.get("results", []) if r.get("post_mortem_id") == pm]
    current = research_records[-1]
    presented = [p.get("position") for e in current.get("tool_results", []) for p in e.get("presented") or [] if p.get("post_mortem_id") == pm]
    in_findings = any(f.get("post_mortem_id") == pm for f in current.get("findings", []))
    return {"retrieved_anywhere": bool(positions) or in_findings, "positions": positions, "presented_at": presented,
            "in_findings": in_findings}


def _part_status(outcomes: list[str]) -> str:
    if "delivered" in outcomes:
        return "full"
    if "partially_kept" in outcomes:
        return "partial"
    if any(o in (UNKNOWN, "provenance_unknown") for o in outcomes):
        return UNKNOWN
    return "lost"


def element_coverage(element: dict, outcomes: list[str]) -> dict:
    """complete | partial | summary_only | absent | unknown, from the parts and kinds of the reference. One quote in
    full never makes a composite element complete."""
    evs = list(zip(element["evidence"], outcomes))
    parts = {}
    for p in element.get("parts") or [{"part": "main"}]:
        parts[p["part"]] = _part_status([o for e, o in evs if e.get("kind", "explanation") == "explanation" and (e.get("part") or "main") == p["part"]])
    summaries = [o for e, o in evs if e.get("kind") == "summary"]
    if parts and all(s == "full" for s in parts.values()):
        coverage = "complete"
    elif any(s in ("full", "partial") for s in parts.values()):
        coverage = "partial"
    elif "delivered" in summaries:
        coverage = "summary_only"
    elif any(s == UNKNOWN for s in parts.values()) or any(o in (UNKNOWN, "provenance_unknown") for o in summaries):
        coverage = UNKNOWN
    else:
        coverage = "absent"
    return {"coverage": coverage, "parts": parts}


def analyze(reference: dict, selection: dict) -> dict:
    r_env, d_env = selection["research"], selection["diagnosis"]
    research, diagnosis = r_env["record"], d_env["record"]
    case = r_env["case"]
    inc = next((i for i in reference["incidents"] if i["incident_id"] == case), None)
    if inc is None:
        raise SelectionError(f"{case} is not in the reference")
    earlier = [e["record"] for e in selection["earlier_research"]]
    research_ok = research.get("status") == "complete" and r_env.get("agent_status", "ok") == "ok"
    diagnosis_ok = diagnosis.get("status") == "complete" and d_env.get("agent_status", "ok") == "ok"
    text_mode = research.get("mode") == "text" and diagnosis.get("mode") == "text"
    carried = research.get("provenance") or {}

    # Diagnosis parts joined to research passages: incident (same order of the included findings) + passage position + key
    included = [f for f in research.get("findings", []) if f.get("included")]
    d_findings = (diagnosis.get("findings_text") or {}).get("findings") or []
    shown_of = {}   # (post_mortem_id, passage position) -> part
    link_problems = []
    for index, d_f in enumerate(d_findings):
        r_f = included[index] if index < len(included) else None
        if r_f is None or r_f["post_mortem_id"] != d_f.get("post_mortem_id"):
            link_problems.append(f"diagnosis finding {index + 1} ({d_f.get('post_mortem_id')}) is not the research finding at that position")
            continue
        if not d_f.get("included", True):
            continue
        d_parts = [p for p in d_f.get("parts", []) if p.get("kind") == "passage"]
        for position, part in enumerate(d_parts, 1):
            r_p = next((p for p in r_f.get("passages", []) if p.get("position") == position), None)
            if r_p is None or r_p.get("key") != part.get("key"):
                link_problems.append(f"{r_f['post_mortem_id']} passage {position}: key differs between research and diagnosis")
                continue
            shown_of[(r_f["post_mortem_id"], position)] = part
    excluded_global = {f.get("post_mortem_id") for f in d_findings if f.get("included") is False}
    excluded_global |= {e.get("post_mortem_id") if isinstance(e, dict) else e
                        for e in (diagnosis.get("findings_text") or {}).get("excluded_by_global_limit") or []}
    merge = {m.get("post_mortem_id"): m for m in research.get("merge_passages") or []}

    out = {"case": case, "run_id": r_env.get("run_id"), "variation": r_env.get("variation"), "research_round": r_env.get("research_round"),
           "records": {"research_complete": research_ok, "diagnosis_complete": diagnosis_ok, "text_mode": text_mode,
                       "earlier_rounds_in_trace": len(earlier), "link_problems": link_problems},
           "expected_incident": _incident_retrieved(earlier + [research], case),
           "global_limit": {"limit": ((diagnosis.get("findings_text") or {}).get("limits") or {}).get("total"),
                            "rendered_chars": ((diagnosis.get("findings_text") or {}).get("rendered") or {}).get("chars"),
                            "excluded_by_global_limit": sorted(x for x in excluded_global if x)},
           "elements": []}
    summary_part = next((p for f in d_findings if f.get("post_mortem_id") == case for p in f.get("parts", []) if p.get("kind") == "summary"), None)
    out["expected_incident"]["summary_in_diagnosis"] = (None if summary_part is None else
                                                        {"chars": summary_part.get("normalized_chars"), "truncated": summary_part.get("truncated"),
                                                         "note": "the incident summary is not joined to the quotes"})

    for el in inc["elements"]:
        evs = []
        for ev in el["evidence"]:
            cid, chunk_sha = ev["chunk_id"], inc["chunks"][ev["chunk_id"]]["normalized_sha256"]
            now = _retrievals(research, cid)
            before = [w for rec in earlier for w in _retrievals(rec, cid)]
            in_carried = any(v.get("chunk_id") == cid or cid in [c.get("chunk_id") for c in v.get("candidates") or []] for v in carried.values())
            row = {"chunk_id": cid, "kind": ev.get("kind", "explanation"), "part": ev.get("part"), "quote_chars": len(ev["quote"]),
                   "retrieved_current": bool(now) if (now or research_ok) else UNKNOWN,
                   "retrieved_accumulated": bool(now or before or in_carried) if (now or before or in_carried or research_ok) else UNKNOWN,
                   "retrieved_where": now, "retrieved_earlier": before,
                   "chunk_hash_matches": all(w.get("sha256") in (None, chunk_sha) for w in now + before)}
            # finding passages of this chunk (provenance resolved to it), or passages whose provenance could be it
            mine, doubtful = [], []
            for f in research.get("findings", []):
                for p in f.get("passages", []):
                    if p.get("chunk_id") == cid and p.get("provenance_status") in RESOLVED:
                        mine.append((f, p))
                    elif p.get("provenance_status") not in RESOLVED and (p.get("chunk_id") == cid or cid in (p.get("candidate_chunk_ids") or [])):
                        doubtful.append((f, p))
            row["in_finding"] = [{"post_mortem_id": f["post_mortem_id"], "finding_position": f.get("position"), "group": f.get("group"),
                                  "included": f.get("included"), "deepened": f.get("deepened"), "passage_position": p.get("position"),
                                  "origin": p.get("origin"), "provenance_status": p.get("provenance_status")} for f, p in mine]
            outcome, detail = None, None
            shown = [(f, p, shown_of[(f["post_mortem_id"], p.get("position"))]) for f, p in mine if (f["post_mortem_id"], p.get("position")) in shown_of]
            row["in_diagnosis_msg"] = bool(shown) if (shown or diagnosis_ok) else UNKNOWN
            if shown:
                _, _, part = shown[0]
                passage, shown_text = (part.get("original") or {}).get("text"), (part.get("shown") or {}).get("text")
                verified = (passage is not None and not part["original"].get("redacted") and sha(passage) == chunk_sha
                            and passage[ev["start"]:ev["end"]] == ev["quote"])
                row["verified_in_trace"] = verified
                fraction = kept_fraction(passage, shown_text, ev["start"], ev["end"]) if verified and shown_text is not None else None
                if fraction is None:
                    outcome, detail = UNKNOWN, "passage text not verifiable (redacted, other text or no text mode)"
                else:
                    row.update({"kept_fraction": round(fraction, 3), "shown_chars": part["shown"].get("chars"),
                                "passage_chars": part.get("normalized_chars")})
                    outcome = "delivered" if fraction == 1 else ("partially_kept" if fraction > 0 else "truncated")
            elif mine:
                f, p = mine[0]
                if not f.get("included"):
                    outcome, detail = "excluded_max_findings", f.get("excluded_reason")
                elif f["post_mortem_id"] in excluded_global:
                    outcome = "excluded_global_limit"
                elif not f.get("deepened"):
                    outcome = "not_deepened"
                else:
                    outcome, detail = UNKNOWN, "passage of an included, deepened finding not found in the Diagnosis message"
            elif doubtful:
                outcome, detail = "provenance_unknown", sorted({p.get("provenance_status") for _, p in doubtful})
            elif now or before or in_carried:
                taken = [w for w in now if w.get("outcome") == "taken" or w.get("as") == "similar_passage"]
                dropped = []
                for w in taken:
                    m = merge.get(w.get("incident")) or {}
                    for reason in ("dropped_max_passages", "dropped_same_text_as_similar"):
                        if w.get("key") and w["key"] in (m.get(reason) or []):
                            dropped.append(reason)
                presented = {p.get("post_mortem_id") for e in research.get("tool_results", []) for p in e.get("presented") or []}

                def in_merge(w):  # the passage key reached _merge_passages (kept or dropped there)
                    m = merge.get(w.get("incident"))
                    return None if m is None else w.get("key") in (m.get("kept") or []) + (m.get("dropped_max_passages") or []) \
                        + (m.get("dropped_same_text_as_similar") or [])

                similar_presented = [w for w in now if w.get("as") == "similar_passage" and w.get("incident") in presented]
                if dropped:
                    outcome, detail = "discarded_merge", sorted(set(dropped))
                elif any(w.get("outcome") == "taken" for w in now):
                    outcome, detail = UNKNOWN, "taken in a deep search but not in a finding nor in the merge record"
                elif similar_presented and all(in_merge(w) is False for w in similar_presented) \
                        and not any(w.get("outcome") == "taken" for w in now):
                    # the incident was kept from another search (consolidation keeps one version per incident): the
                    # passages of this version never reached the merge
                    reasons = {"incident_kept_from_another_search"} | {w["outcome"] for w in now if w.get("outcome")}
                    outcome, detail = "discarded_selection", sorted(reasons)
                elif similar_presented:
                    outcome, detail = UNKNOWN, "similar passage of a presented incident: merge record missing or inconsistent"
                elif now:
                    reasons = sorted({w["outcome"] for w in now if w.get("outcome")})
                    if any(w.get("as") == "similar_passage" for w in now):
                        reasons.append("incident_not_presented")
                    if any(w.get("as") == "best_chunk" for w in now):
                        reasons.append("best_chunk_is_not_a_passage")
                    outcome, detail = "discarded_selection", sorted(set(reasons))
                else:
                    outcome, detail = UNKNOWN, "retrieved in an earlier round, not in the current findings"
            elif research_ok:
                outcome = "not_retrieved"
            else:
                outcome, detail = UNKNOWN, "research record incomplete: absence not confirmed"
            row["outcome"] = outcome
            if detail:
                row["detail"] = detail
            evs.append(row)
        order = ["delivered", "partially_kept", "truncated", "excluded_global_limit", "not_deepened", "excluded_max_findings",
                 "discarded_merge", "discarded_selection", "not_retrieved", "provenance_unknown", UNKNOWN]
        outcomes = [e["outcome"] for e in evs]
        out["elements"].append({"element_id": el["element_id"], "role": el["role"], "importance": el["importance"],
                                "hypothesis_expectation": el.get("hypothesis_expectation"), "evidence_status": el["evidence_status"],
                                **element_coverage(el, outcomes),
                                "best_outcome": min(outcomes, key=order.index),
                                "evidence_outcomes": {k: outcomes.count(k) for k in order if k in outcomes}, "evidence": evs})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", type=Path, help="JSONL of a text-mode run of run_diagnosis_cases.py")
    ap.add_argument("--case")
    ap.add_argument("--round", type=int, help="research round (required when the trace has several)")
    ap.add_argument("--run-id")
    ap.add_argument("--variation")
    ap.add_argument("--json", type=Path, help="write the full result here (no corpus or model text in it)")
    ap.add_argument("--verify-corpus", action="store_true", help="check the reference against the database (read-only)")
    a = ap.parse_args()
    reference = json.loads(REFERENCE.read_text())
    if reference.get("schema_version") != SCHEMA:
        print(f"error: reference schema {reference.get('schema_version')!r}, expected {SCHEMA!r}", file=sys.stderr)
        return 1
    problems = verify_corpus(reference) if a.verify_corpus else check_reference(reference)
    n = sum(len(e["evidence"]) for i in reference["incidents"] for e in i["elements"])
    print(f"reference check ({'database' if a.verify_corpus else 'structure only'}): {n} quotes, problems: {problems or 'none'}")
    if problems:
        return 1
    if not a.trace:
        return 0
    if not a.case:
        print("error: --case is required with --trace", file=sys.stderr)
        return 2
    records, summary, integrity = load_trace(a.trace)
    if integrity:
        print("error: trace integrity: " + "; ".join(integrity), file=sys.stderr)
        return 1
    try:
        result = analyze(reference, select_records(records, a.case, a.round, a.run_id, a.variation))
    except SelectionError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    result["records"]["summary_checked"] = summary is not None
    print(f"{result['case']} run {result['run_id']} {result['variation']} round {result['research_round']}: "
          f"records {result['records']}; expected incident retrieved: {result['expected_incident']['retrieved_anywhere']}; "
          f"global limit {result['global_limit']}")
    for el in result["elements"]:
        details = "; ".join(f"{e['chunk_id'][-3:]}{'/' + e['kind'][0] if e['kind'] != 'explanation' else ''}:{e['outcome']}"
                            + (f"({e['kept_fraction']:.0%})" if "kept_fraction" in e else "") for e in el["evidence"])
        print(f"  {el['element_id']:12} {el['role']:19} {el['importance']:10} coverage={el['coverage']:13} {details}")
    if a.json:
        a.json.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
