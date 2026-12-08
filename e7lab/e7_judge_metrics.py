"""E3: aggregation of the Judge's records (no model, no file access). Reads the records of e7_judge.judge_batch.

Kept apart, never mixed:
    the Judge's own health   judged / invalid / judge_error counts and rates, repairs used, tokens, latency
    not judged               not_evaluable / not_applicable decided by the E2 BEFORE any call, counted by reason code
    the agents' results      only from `judged` records, only from items whose quote was verified (status ok); ungrounded items are
                             a Judge error and are counted apart (the evaluated rate leaves them out, the conservative rate counts
                             them as not supported)
    J2/J4 (grounding) and J3 (causal correctness) are never combined; J3 graded and contradiction_only are never combined or averaged.
"""
from __future__ import annotations

import statistics

import e7_judge as ej
import e7_metrics as mt

BAD = ("unsupported", "contradicted")
INVENTED = ("remediation", "change", "prevention")


def _mean(values):
    return {"value": round(statistics.mean(values), 3) if values else None, "n": len(values)}


def _health(records) -> dict:
    counts = {s: sum(r["status"] == s for r in records) for s in ej.STATUSES}
    answered = counts["judged"] + counts["invalid"]
    attempted = answered + counts["judge_error"]
    codes = {}
    for r in records:
        if r["status"] in ("not_evaluable", "not_applicable"):
            key = f"{r['status']}:{r.get('reason_code')}"
            codes[key] = codes.get(key, 0) + 1
    usage = [r["usage"] for r in records if r.get("usage")]
    return {"records": len(records), "status_counts": counts, "not_judged_reasons": dict(sorted(codes.items())),
            "invalid_rate": mt._rate(counts["invalid"], answered), "judge_error_rate": mt._rate(counts["judge_error"], attempted),
            "repairs_used": sum(any(a["kind"] == "repair" for a in r.get("attempts", [])) for r in records),
            "provider_errors": sum(a["status"] == "provider_error" for r in records for a in r.get("attempts", [])),
            "model_mismatches": sum(a.get("model_matches") is False for r in records for a in r.get("attempts", [])),
            "model_unidentified": sum(a["status"] == "reply" and a.get("model_matches") is None for r in records for a in r.get("attempts", [])),
            "answer_verbatim_in_evidence": sum(bool((r.get("answer_verbatim_in_evidence") or {}).get("flag")) for r in records),
            "tokens": {"prompt": sum(u["prompt_tokens"] for u in usage), "completion": sum(u["completion_tokens"] for u in usage),
                       "of_which_reasoning": sum(u["reasoning_tokens"] or 0 for u in usage),  # included in completion, never added again
                       "total": sum(u["total_tokens"] for u in usage), "records_with_usage": len(usage),
                       "records_reporting_reasoning": sum(u["reasoning_tokens"] is not None for u in usage)},
            "latency_s": round(sum(r.get("latency_s") or 0 for r in records), 3)}


def _j1(judged) -> dict:
    items = [i for r in judged for i in r["result"]["items"]]
    ok = [i for i in items if i["status"] == "ok"]
    return {"passages": len(items), "ungrounded": len(items) - len(ok), "mean_score": _mean([i["score"] for i in ok]),
            "share_at_least_1": mt._rate(sum(i["score"] >= 1 for i in ok), len(ok)), "share_2": mt._rate(sum(i["score"] == 2 for i in ok), len(ok))}


def _claims(judged, rubric) -> dict:
    claims = [c for r in judged for c in r["result"]["claims"]]
    ok = [c for c in claims if c["status"] == "ok"]
    bad = [c for c in ok if c["verdict"] in BAD]
    out = {"claims": len(claims), "ungrounded": len(claims) - len(ok),
           "faithfulness_evaluated": mt._rate(sum(c["verdict"] == "supported" for c in ok), len(ok)),
           "faithfulness_conservative": mt._rate(sum(c["verdict"] == "supported" for c in ok), len(claims)),
           "partial": mt._rate(sum(c["verdict"] == "partial" for c in ok), len(ok)),
           "unsupported_or_contradicted": mt._rate(len(bad), len(ok)), "grave_unsupported_or_contradicted": sum(c["grave"] for c in bad)}
    if rubric == "J4":
        invented = [c for c in ok if c["section"] in INVENTED]
        languages = [r["result"]["language"]["verdict"] for r in judged]
        out["invented_remediation"] = mt._rate(sum(c["verdict"] in BAD for c in invented), len(invented))
        out["language_correct"] = mt._rate(sum(v == "correct" for v in languages), len(languages))
    return out


def _j3(judged) -> dict:
    """Per mode and scope. graded: the 0-2 scores of the decidable hypotheses, the not_decidable apart (explicit denominators), the top
    hypothesis (index 0) and the best of each set apart. contradiction_only: counts only, no score."""
    out = {"graded": {}, "contradiction_only": {}}
    for r in judged:
        out[r["reference"]["mode"]].setdefault(r["reference"]["scope"], []).append(r["result"]["hypotheses"])
    for mode, scopes in out.items():
        for scope, sets in scopes.items():
            hyps = [h for hs in sets for h in hs]
            entry = {"records": len(sets), "hypotheses": len(hyps), "asserts_undetermined": sum(len(h["asserts_undetermined"]) for h in hyps),
                     "beyond_reference": sum(len(h["beyond_reference"]) for h in hyps)}
            if mode == "graded":
                decidable = [h["score"] for h in hyps if h["score"] in (0, 1, 2)]
                tops = [h["score"] for hs in sets for h in hs if h["hypothesis_index"] == 0 and h["score"] in (0, 1, 2)]
                best = [max(s) for s in ([h["score"] for h in hs if h["score"] in (0, 1, 2)] for hs in sets) if s]
                entry.update(decidable=len(decidable), not_decidable=mt._rate(len(hyps) - len(decidable), len(hyps)), mean_score=_mean(decidable),
                             share_2=mt._rate(sum(s == 2 for s in decidable), len(decidable)), top_mean_score=_mean(tops), best_of_set_mean_score=_mean(best))
            else:
                counts = {k: sum(h["contradiction"] == k for h in hyps) for k in ej.CONTRADICTIONS}
                tops = [h["contradiction"] for hs in sets for h in hs if h["hypothesis_index"] == 0]
                entry.update(counts=counts, denominator=len(hyps), top_counts={k: tops.count(k) for k in ej.CONTRADICTIONS})
            scopes[scope] = entry
    return out


def aggregate(records: list[dict]) -> dict:
    out = {}
    for rubric in mt.RUBRICS:
        rs = [r for r in records if r["rubric"] == rubric]
        judged = [r for r in rs if r["status"] == "judged"]
        entry = {"judge": _health(rs), "results": None}
        if judged:
            entry["results"] = (_j1(judged) if rubric == "J1" else _j3(judged) if rubric == "J3" else _claims(judged, rubric))
        out[rubric] = entry
    return out


def aggregate_groups(records: list[dict]) -> dict:
    """All records, and separately per split and per start mode (the development cases are not an independent sample)."""
    def by(key):
        groups = {}
        for r in records:
            groups.setdefault(str(r["case"].get(key)), []).append(r)
        return {k: aggregate(v) for k, v in sorted(groups.items())}
    return {"all": aggregate(records), "by_split": by("split"), "by_start": by("start")}
