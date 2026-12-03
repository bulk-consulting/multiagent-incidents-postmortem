"""
Benchmark level 4B.1: effect of three formattings of the frozen findings on the causal evidence coverage.
Offline: no model call, no search; the corpus is read only (company, title, section and the text of findings that
the trace does not carry). The Diagnosis is NOT run: the variants are renderings evaluated with the unchanged 4A
evaluator (causal_coverage_4a.analyze) on explicitly experimental copies of the Diagnosis records.

    A  baseline: 900 characters per passage, 30,000 in total (the current code; its three hashes must match the
       captured ones, otherwise the case/round is not evaluated)
    B  2,000 characters per passage, the same global rule of the current code (findings beyond it are left out)
    C  the findings presented in A, unchanged summaries and why; the room left up to 30,000 rendered characters is
       given to the truncated passages in passes of equal integer slices, in rendering order; a passage that reaches
       its full text stops growing and its share goes to the others; ends when nothing can grow or no room is left

No variant reads the causal reference to decide how to format: the reference is loaded only to evaluate.

Usage (from the repository root, database up, read-only):
    multiagent_env/bin/python agents/orchestration/experiments/causal_format_4b1.py [--out results/causal_format_4b1_<date>.json]
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents.diagnosis import prompts as dp  # noqa: E402
from agents.orchestration.experiments import causal_coverage_4a as cc  # noqa: E402
from agents.orchestration.state import MAX_RESEARCH_ROUNDS  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402

# Reproducibility pin (2026-12-02): the captured runs used the legacy findings formatting; production now defaults to
# the dynamic budget (agents/diagnosis/prompts.FINDINGS_BUDGET). The replays must rebuild the legacy text (variant A).
dp.FINDINGS_BUDGET = "legacy"

TRACES = HERE / "context_traces"
RESULTS = HERE / "results"
TOTAL = dp.MAX_TOTAL_CHARS          # 30,000
A_LIMIT = dp.MAX_PASSAGE_CHARS      # 900
B_LIMIT = 2000
COVERAGE_RANK = {"absent": 0, "summary_only": 1, "partial": 2, "complete": 3}
QUOTE_RANK = {"not_retrieved": 0, "discarded_selection": 0, "discarded_merge": 0, "excluded_max_findings": 0,
              "not_deepened": 0, "excluded_global_limit": 0, "truncated": 1, "partially_kept": 2, "delivered": 3}


class ReplayError(ValueError):
    """The baseline of a case/round cannot be reproduced exactly; the case/round is not evaluated."""


# ---------------------------------------------------------------- rendering (local copy, limit per passage)

LABELS = {"cause": "about the cause", "fix": "about the fix", "llm": "found by a query"}


def render(findings: list[dict], limits: dict | None = None, default_limit: int = A_LIMIT, presented: int | None = None):
    """The findings text exactly as agents/diagnosis/prompts.findings_text builds it, with the passage limit given per
    (finding index, passage index). presented=None applies the global rule of the current code (the sum of the blocks
    must stay within MAX_TOTAL_CHARS); presented=n keeps exactly the first n findings (variant C) and the same note.
    Returns (text, shown) where shown[(k, j)] is the text shown for passage j of finding k."""
    limits = limits or {}
    blocks, total, shown = [], 0, {}
    for k, r in enumerate(findings):
        lines = [f"### {k + 1}. [{r['post_mortem_id']}] {r.get('company', '')} — {r.get('title', '')}",
                 f"Summary: {dp._cut(r.get('summary'), 600) or '(no summary)'}"]
        block_shown = {}
        if r.get("deepened"):
            if r.get("why"):
                lines.append(f"Why the research agent chose it: {dp._cut(r['why'], 300)}")
            for j, d in enumerate(r.get("passages", [])):
                text = dp._cut(d.get("content"), limits.get((k, j), default_limit))
                block_shown[(k, j)] = text
                lines.append(f"- Passage ({LABELS.get(d.get('query_source'), 'similar to the incident')}; "
                             f"section: {d.get('section') or 'none'}): {text}")
        else:
            lines.append("(not deepened: no passages)")
        block = "\n".join(lines)
        if (presented is None and total + len(block) > TOTAL) or (presented is not None and k >= presented):
            blocks.append(f"({len(findings) - k} more past incidents left out for length)")
            break
        blocks.append(block)
        total += len(block)
        shown.update(block_shown)
    return ("\n\n".join(blocks) if blocks else "(the research agent found no past incident)"), shown


def is_truncated(content: str, shown: str) -> bool:
    """A passage is truncated when the text shown is not its whole whitespace-normalized text."""
    return shown != " ".join((content or "").split())


def presented_count(findings: list[dict], shown: dict, text: str) -> int:
    """How many findings were rendered (the others are in the 'left out' note)."""
    return sum(1 for k, r in enumerate(findings) if text.find(f"### {k + 1}. [{r['post_mortem_id']}]") >= 0)


def distribute_c(findings: list[dict], presented: int, total: int = TOTAL, base_limit: int = A_LIMIT):
    """Variant C. Starts from A (base_limit for every passage, the first `presented` findings) and, in passes, gives
    each passage that can still grow an equal integer slice of the room left (total - rendered length). When the room
    is smaller than the number of passages, one character each goes to the first passages in rendering order. A grant
    that would pass the total is reduced to the room left and then halved until the rendered text fits (the cut stops
    at a word boundary, so a passage can grow by more than its grant); a passage that cannot grow by even one
    character without passing the total is frozen for the rest of the run. Uses only lengths: no reference, no content scoring. Returns (limits, passes)."""
    full = {(k, j): len(" ".join((d.get("content") or "").split()))
            for k, r in enumerate(findings[:presented]) if r.get("deepened") for j, d in enumerate(r.get("passages", []))}
    limits = {key: base_limit for key in full}
    frozen = set()
    length = lambda lim: len(render(findings, lim, presented=presented)[0])  # noqa: E731
    current = length(limits)
    if current > total:
        raise ReplayError(f"baseline already above the total ({current})")
    passes = 0
    while True:
        active = [key for key in sorted(full) if limits[key] < full[key] and key not in frozen]
        room = total - current
        if not active or room <= 0:
            break
        passes += 1
        share = room // len(active)
        targets = active if share > 0 else active[:room]
        share = max(share, 1)
        changed = False
        for key in targets:
            room = total - current
            if room <= 0:
                break
            grant = min(share, full[key] - limits[key], room)
            while grant > 0:  # the word-boundary cut can grow a passage by more than its grant: halve until it fits
                trial = {**limits, key: limits[key] + grant}
                trial_len = length(trial)
                if trial_len <= total:
                    limits, current, changed = trial, trial_len, True
                    break
                grant //= 2
            else:
                frozen.add(key)  # not even one more character fits without passing the total
        if not changed and all(key in frozen or limits[key] >= full[key] for key in active):
            break
    return limits, passes


# ---------------------------------------------------------------- reconstruction of the frozen findings

class Corpus:
    """Read-only access to the fields the traces do not carry (company, title, section, text by chunk_id)."""

    def __init__(self):
        import psycopg
        from dotenv import load_dotenv
        from rag.busca import _secao_e_texto
        load_dotenv(ROOT / ".env")
        self.con = psycopg.connect(os.environ["DATABASE_URL"])
        self.con.read_only = True
        self.split = _secao_e_texto

    def incident(self, pm: str):
        row = self.con.execute("select company, title from post_mortems where post_mortem_id = %s", (pm,)).fetchone()
        summary = self.con.execute("select content from chunk where post_mortem_id = %s and chunk_type = 'summary'", (pm,)).fetchone()
        return (row or (None, None)), (summary[0] if summary else None)

    def chunk(self, cid: str):
        row = self.con.execute("select content from chunk where chunk_id = %s", (cid,)).fetchone()
        return self.split(row[0]) if row else (None, None)


def reconstruct(selection: dict, row: dict, corpus) -> tuple[list[dict], dict]:
    """The findings given to the Diagnosis in this case/round, from the trace (text mode) and, for the fields it does
    not carry, the corpus by id. Raises ReplayError when a field is missing (nothing is filled by guess) and when the
    rendering does not reproduce the three captured hashes."""
    research, diagnosis = selection["research"]["record"], selection["diagnosis"]["record"]
    rnd = selection["research"]["research_round"]
    earlier = [e["record"] for e in selection["earlier_research"]] + [research]
    whys = {}
    for rec in earlier:
        for e in rec.get("tool_results", []):
            for rq in e.get("requests") or []:
                if rq.get("accepted") and (rq.get("why") or {}).get("text") is not None:
                    whys[rq["post_mortem_id"]] = rq["why"]["text"]
    parts_of = {f["post_mortem_id"]: f for f in diagnosis["findings_text"]["findings"]}
    findings, sources = [], Counter()
    for f in [x for x in research["findings"] if x.get("included")]:
        pm = f["post_mortem_id"]
        (company, title), summary_db = corpus.incident(pm)
        parts = (parts_of.get(pm) or {}).get("parts") or []
        s_part = next((p for p in parts if p["kind"] == "summary"), None)
        if s_part and "text" in s_part["original"]:
            summary = s_part["original"]["text"]
            sources["summary:trace"] += 1
        elif summary_db is not None:
            summary = summary_db
            sources["summary:corpus"] += 1
        else:
            raise ReplayError(f"{pm}: summary not available")
        item = {"post_mortem_id": pm, "company": company, "title": title, "summary": summary, "deepened": f.get("deepened")}
        if f.get("deepened"):
            w_part = next((p for p in parts if p["kind"] == "why"), None)
            if w_part and "text" in w_part["original"]:
                item["why"] = w_part["original"]["text"]
            elif pm in whys:
                item["why"] = whys[pm]
            else:
                raise ReplayError(f"{pm}: why not available")
            p_parts = [p for p in parts if p["kind"] == "passage"]
            passages = []
            for j, p in enumerate(f.get("passages", [])):
                section, normalized = corpus.chunk(p["chunk_id"]) if p.get("chunk_id") else (None, None)
                if j < len(p_parts) and "text" in p_parts[j]["original"]:
                    content = p_parts[j]["original"]["text"]
                    sources["passage:trace"] += 1
                elif normalized is not None and p.get("provenance_status") == "resolved":
                    content = normalized
                    sources["passage:corpus"] += 1
                else:
                    raise ReplayError(f"{pm} passage {j + 1}: content not available")
                passages.append({"section": section, "content": content, "query_source": p.get("query_source"),
                                 "origin": p.get("origin"), "key": p.get("key"), "chunk_id": p.get("chunk_id")})
            item["passages"] = passages
        findings.append(item)
    text_current = dp.findings_text(findings)
    requests = [row["rounds"][rnd - 1]["request"]] if row["rounds"][rnd - 1]["request"] else []
    user = dp.user_message(row["description"], row["triage"], findings, rnd, MAX_RESEARCH_ROUNDS, requests)
    hashes = {"findings_text": ct.sha256(text_current), "user_message": ct.sha256(user), "system_prompt": ct.sha256(dp.SYSTEM_PROMPT)}
    captured = {"findings_text": diagnosis["findings_text"]["rendered"]["sha256"], "user_message": diagnosis["prompt"]["user"]["sha256"],
                "system_prompt": diagnosis["prompt"]["system"]["sha256"]}
    differ = [k for k in hashes if hashes[k] != captured[k]]
    if differ:
        raise ReplayError(f"baseline hashes differ: {differ}")
    text_local, _ = render(findings)
    if text_local != text_current:
        raise ReplayError("the local rendering copy does not reproduce prompts.findings_text")
    if not user.endswith(text_current):
        raise ReplayError("the user message does not end with the findings text")
    return findings, {"hashes": hashes, "captured": captured, "replay_ok": True, "field_sources": dict(sources),
                      "user_prefix_chars": len(user) - len(text_current)}


# ---------------------------------------------------------------- experimental Diagnosis record and evaluation

def experimental_record(original: dict, findings: list[dict], text: str, shown: dict, variant: str) -> dict:
    """A COPY of the captured Diagnosis record with the findings text of the variant. It is marked experimental: it
    is not a model call, only what the Diagnosis would have received."""
    rec = copy.deepcopy(original)
    rec["experimental"] = {"variant": variant, "not_a_model_call": True, "source": "causal_format_4b1"}
    n = presented_count(findings, shown, text)
    by_pm = {f["post_mortem_id"]: f for f in original["findings_text"]["findings"]}
    out = []
    for k, r in enumerate(findings):
        pm = r["post_mortem_id"]
        if k >= n:
            out.append({"post_mortem_id": pm, "position": k + 1, "included": False, "excluded_reason": "max_total_chars"})
            continue
        base = copy.deepcopy(by_pm.get(pm) or {"post_mortem_id": pm, "parts": []})
        if not base.get("included", True) or not base.get("parts"):
            if r.get("deepened"):
                raise ReplayError(f"{pm}: presented in {variant} but without captured parts (not presented in A)")
        passages = [p for p in base.get("parts", []) if p["kind"] == "passage"]
        for j, part in enumerate(passages):
            new = shown[(k, j)]
            part["shown"] = ct.text_field(new, "text")
            part["truncated"] = is_truncated(r["passages"][j]["content"], new)
        base.update({"position": k + 1, "included": True})
        out.append(base)
    rec["findings_text"]["findings"] = out
    rec["findings_text"]["excluded_by_global_limit"] = [r["post_mortem_id"] for r in findings[n:]]
    rec["findings_text"]["rendered"] = {"sha256": ct.sha256(text), "chars": len(text)}
    return rec


def summarize(result: dict) -> dict:
    els = result["elements"]
    evs = [ev for e in els for ev in e["evidence"]]
    cov = lambda sel: dict(Counter(e["coverage"] for e in els if sel(e)))  # noqa: E731
    return {"quotes": dict(Counter(ev["outcome"] for ev in evs)),
            "elements": cov(lambda e: True), "essential": cov(lambda e: e["importance"] == "essential"),
            "required": cov(lambda e: e["hypothesis_expectation"] == "required")}


def compare(base: dict, other: dict) -> dict:
    """Element and quote transitions from base to other. unknown on either side is reported, never ranked."""
    transitions, gains, regressions, unknown = Counter(), [], [], []
    for eb, eo in zip(base["elements"], other["elements"]):
        a, b = eb["coverage"], eo["coverage"]
        if a != b:
            transitions[f"{a}->{b}"] += 1
            if "unknown" in (a, b):
                unknown.append(eb["element_id"])
            elif COVERAGE_RANK[b] > COVERAGE_RANK[a]:
                gains.append({"element_id": eb["element_id"], "from": a, "to": b, "importance": eb["importance"],
                              "hypothesis_expectation": eb["hypothesis_expectation"]})
            else:
                regressions.append({"element_id": eb["element_id"], "from": a, "to": b})
    q_gain = q_reg = 0
    for eb, eo in zip(base["elements"], other["elements"]):
        for qa, qb in zip(eb["evidence"], eo["evidence"]):
            ra, rb = QUOTE_RANK.get(qa["outcome"]), QUOTE_RANK.get(qb["outcome"])
            if ra is not None and rb is not None:
                q_gain += rb > ra
                q_reg += rb < ra
    return {"element_transitions": dict(transitions), "element_gains": gains, "element_regressions": regressions,
            "element_unknown_changes": unknown, "quote_gains": q_gain, "quote_regressions": q_reg}


def evaluate_round(reference: dict, selection: dict, row: dict, corpus) -> dict:
    """The three variants of one case/round."""
    findings, replay = reconstruct(selection, row, corpus)
    original = selection["diagnosis"]["record"]
    text_a, shown_a = render(findings)
    n_a = presented_count(findings, shown_a, text_a)
    renderings = {"A": (text_a, shown_a, {"passage_limit": A_LIMIT})}
    text_b, shown_b = render(findings, default_limit=B_LIMIT)
    renderings["B"] = (text_b, shown_b, {"passage_limit": B_LIMIT})
    limits_c, passes = distribute_c(findings, n_a)
    text_c, shown_c = render(findings, limits_c, presented=n_a)
    renderings["C"] = (text_c, shown_c, {"passage_limit": "dynamic", "passes": passes})
    out = {"case": selection["research"]["case"], "research_round": selection["research"]["research_round"],
           "run_id": selection["research"]["run_id"], "replay": replay, "variants": {}}
    evaluated = {}
    for name, (text, shown, params) in renderings.items():
        rec = experimental_record(original, findings, text, shown, name)
        sel = dict(selection, diagnosis=dict(selection["diagnosis"], record=rec))
        result = cc.analyze(reference, sel)
        evaluated[name] = result
        n = presented_count(findings, shown, text)
        passages = [(k, j) for (k, j) in shown if k < n]
        truncated = [key for key in passages if is_truncated(findings[key[0]]["passages"][key[1]]["content"], shown[key])]
        blocks_sum = sum(len(b) for b in text.split("\n\n") if not b.startswith("(") or not b.endswith("left out for length)"))
        out["variants"][name] = {
            "parameters": params, "findings_text_sha256": ct.sha256(text),
            "findings_presented": n, "findings_excluded_by_global_limit": [r["post_mortem_id"] for r in findings[n:]],
            "passages_presented": len(passages), "passages_truncated": len(truncated),
            "rendered_chars": len(text), "user_message_chars": replay["user_prefix_chars"] + len(text),
            "global_room_left": TOTAL - len(text), "blocks_chars": blocks_sum,
            **summarize(result),
            "elements_detail": {e["element_id"]: e["coverage"] for e in result["elements"]}}
    for x, y in (("A", "B"), ("A", "C"), ("B", "C")):
        out[f"{x}_vs_{y}"] = compare(evaluated[x], evaluated[y])
    return out


def aggregate(rounds: list[dict]) -> dict:
    agg = {}
    for v in ("A", "B", "C"):
        tot = {k: Counter() for k in ("quotes", "elements", "essential", "required")}
        chars = []
        for r in rounds:
            for k in tot:
                tot[k].update(r["variants"][v][k])
            chars.append(r["variants"][v]["rendered_chars"])
        agg[v] = {**{k: dict(c) for k, c in tot.items()}, "rendered_chars_total": sum(chars),
                  "findings_excluded": sum(len(r["variants"][v]["findings_excluded_by_global_limit"]) for r in rounds),
                  "passages_truncated": sum(r["variants"][v]["passages_truncated"] for r in rounds)}
    for x, y in (("A", "B"), ("A", "C"), ("B", "C")):
        t = Counter()
        for r in rounds:
            t.update(r[f"{x}_vs_{y}"]["element_transitions"])
        agg[f"{x}_vs_{y}"] = {"element_transitions": dict(t),
                              "element_gains": sum(len(r[f"{x}_vs_{y}"]["element_gains"]) for r in rounds),
                              "element_regressions": sum(len(r[f"{x}_vs_{y}"]["element_regressions"]) for r in rounds),
                              "quote_gains": sum(r[f"{x}_vs_{y}"]["quote_gains"] for r in rounds),
                              "quote_regressions": sum(r[f"{x}_vs_{y}"]["quote_regressions"] for r in rounds)}
    return agg


def run(corpus, traces_dir: Path = TRACES) -> dict:
    reference = json.loads(cc.REFERENCE.read_text())
    problems = cc.check_reference(reference)
    if problems:
        raise SystemExit(f"reference problems: {problems}")
    rounds, skipped = [], []
    for d in sorted(traces_dir.glob("diagnosis_cases_*")):
        path = next(d.glob("*.jsonl"))
        records, summary, integrity = cc.load_trace(path)
        if integrity or summary is None:
            skipped.append({"trace": d.name, "reason": integrity or ["no summary.json"]})
            continue
        results_rows = {r["case"]: r for r in json.loads((RESULTS / f"{d.name}.json").read_text())}
        for case in dict.fromkeys(r["case"] for r in records):
            for rnd in sorted({r["research_round"] for r in records if r["case"] == case}):
                try:
                    sel = cc.select_records(records, case, rnd)
                    r = evaluate_round(reference, sel, results_rows[case], corpus)
                    r["trace"] = d.name
                    rounds.append(r)
                except (ReplayError, cc.SelectionError) as error:
                    skipped.append({"trace": d.name, "case": case, "round": rnd, "reason": str(error)})
    last = {}
    for r in rounds:
        if r["research_round"] >= last.get(r["case"], {"research_round": 0})["research_round"]:
            last[r["case"]] = r
    return {
        "benchmark": "4B.1 formatting (offline, no model call)", "created": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "parameters": {"total": TOTAL, "A_passage_limit": A_LIMIT, "B_passage_limit": B_LIMIT, "summary_limit": 600, "why_limit": 300,
                       "C_rule": "A's presented findings; room up to the total in passes of equal integer slices, rendering order"},
        "reference": {"path": str(cc.REFERENCE.relative_to(ROOT)), "sha256": ct.sha256(cc.REFERENCE.read_text()),
                      "schema_version": reference["schema_version"]},
        "skipped": skipped, "rounds": rounds,
        "groups": {"first_rounds": aggregate([r for r in rounds if r["research_round"] == 1]),
                   "refinement_rounds": aggregate([r for r in rounds if r["research_round"] > 1]),
                   "last_round_per_case": aggregate(list(last.values()))},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=RESULTS / f"causal_format_4b1_{datetime.now():%Y-%m-%d_%H%M%S}.json")
    a = ap.parse_args()
    result = run(Corpus())
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"rounds evaluated: {len(result['rounds'])}, skipped: {result['skipped'] or 'none'}")
    for group, agg in result["groups"].items():
        print(f"\n== {group}")
        for v in ("A", "B", "C"):
            g = agg[v]
            print(f"  {v}: elements {g['elements']} | essential {g['essential']} | required {g['required']} | quotes {g['quotes']} "
                  f"| chars {g['rendered_chars_total']} | excluded findings {g['findings_excluded']} | truncated passages {g['passages_truncated']}")
        for c in ("A_vs_B", "A_vs_C", "B_vs_C"):
            print(f"  {c}: {agg[c]}")
    print(f"\nsaved to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
