"""Test: the level 4A evaluator (agents/orchestration/experiments/causal_coverage_4a.py), offline.

Synthetic reference and traces in the shape of the real ones (text mode, schema 2). No LLM, no database.
If the real DAN-211 trace exists locally (it is not versioned), E03 and E04 must be summary_only.

Run from the repository root:
    python -m agents.orchestration.tests.test_causal_coverage
"""
import copy
import json
from pathlib import Path

from agents.diagnosis.prompts import _cut
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker

checker = Checker()
PM = "DAN-900"

# ---------------------------------------------------------------- synthetic corpus and reference

SUMMARY_TEXT = "Summary. The outage had two causes: lock contention and a slow log store. " + "Filler words here. " * 10
MECH_TEXT = ("Background paragraph about the cluster. " * 25 +  # ~1000 chars: the explanation starts after the 900 cut
             "The streaming code used one channel, so writes blocked under heavy reads and writes.")
REPEAT_TEXT = ("The freelist was rewritten on every append. " + "Padding sentence number one. " * 30 +
               "The freelist was rewritten on every append.")
UNICODE_TEXT = "Roblox’s   workload –\nexposed a “pathological”\n\n issue 🚀 in BoltDB that made it slow. " + "x" * 40
OTHER_TEXT = "An unrelated chunk of the same incident about the timeline. " * 3
TEXTS = {f"{PM}-001": SUMMARY_TEXT, f"{PM}-002": MECH_TEXT, f"{PM}-003": REPEAT_TEXT, f"{PM}-004": UNICODE_TEXT,
         f"{PM}-005": OTHER_TEXT}


def evidence(cid, quote, kind="explanation", part="main", occurrence=0):
    text = TEXTS[cid]
    start = -1
    for _ in range(occurrence + 1):
        start = text.index(quote, start + 1)
    return {"chunk_id": cid, "start": start, "end": start + len(quote), "quote": quote, "quote_sha256": cc.sha(quote),
            "kind": kind, "part": part}


def element(eid, parts, evs):
    return {"element_id": f"{PM}.{eid}", "role": "mechanism", "importance": "essential", "evidence_status": "confirmed",
            "hypothesis_expectation": "required", "parts": [{"part": p, "description": p} for p in parts], "evidence": evs}


REFERENCE = {"schema_version": "2", "incidents": [{
    "incident_id": PM, "chunks": {cid: {"normalized_sha256": cc.sha(t), "normalized_chars": len(t)} for cid, t in TEXTS.items()},
    "elements": [
        element("E01", ["a"], [evidence(f"{PM}-001", "The outage had two causes: lock contention and a slow log store.", "summary", None),
                               evidence(f"{PM}-002", "The streaming code used one channel, so writes blocked under heavy reads and writes.", part="a")]),
        element("E02", ["a", "b"], [evidence(f"{PM}-002", "Background paragraph about the cluster.", part="a"),          # alternative 1 of a
                                    evidence(f"{PM}-001", "Summary.", part="a"),                                         # alternative 2 of a
                                    evidence(f"{PM}-004", "issue 🚀 in BoltDB that made it slow.", part="b")]),         # complement b
        element("E03", ["main"], [evidence(f"{PM}-003", "The freelist was rewritten on every append.", occurrence=1)]),  # 2nd occurrence
        element("E04", ["main"], [evidence(f"{PM}-004", "workload –\nexposed a “pathological”")]),
    ]}]}


# ---------------------------------------------------------------- synthetic run (research + diagnosis records)

def key(cid):
    return f"key-{cid}"


def run(passages=(f"{PM}-001", f"{PM}-002", f"{PM}-003", f"{PM}-004"), included=True, deepened=True, global_excluded=False,
        status="complete", provenance_status="resolved", case=PM, research_round=1, run_id="r1", deep_outcomes=None,
        merge_dropped=(), retrieved=None, group="deepened_now", carried=None, diagnosis_round=None, text=None):
    texts = dict(TEXTS, **(text or {}))
    retrieved = list(passages) if retrieved is None else list(retrieved)
    deep_outcomes = deep_outcomes or {}
    research = {
        "mode": "text", "status": status, "ids": {"research_round": research_round},
        "tool_results": [
            {"tool": "find_similar_incidents", "sources": [{"source": "description", "query_index": None, "results": [
                {"post_mortem_id": PM, "position": 3, "best_chunk": {"chunk_id": f"{PM}-001", "normalized": {"sha256": cc.sha(texts[f"{PM}-001"])}},
                 "passages": []}]}],
             "presented": [{"post_mortem_id": PM, "position": 3}]},
            {"tool": "search_inside_incidents", "requests": [{"post_mortem_id": PM, "accepted": True, "deep_searches": [
                {"query_source": "llm", "retrieved": [
                    {"position": n, "chunk_id": cid, "outcome": deep_outcomes.get(cid, "taken"),
                     **({"key": key(cid)} if deep_outcomes.get(cid, "taken") == "taken" else {}),
                     "normalized": {"sha256": cc.sha(texts[cid])}} for n, cid in enumerate(retrieved, 1)]}]}]}],
        "merge_passages": [{"post_mortem_id": PM, "kept": [key(c) for c in passages if c not in merge_dropped],
                            "dropped_max_passages": [key(c) for c in merge_dropped], "dropped_same_text_as_similar": []}],
        "findings": [{"post_mortem_id": PM, "position": 1, "included": included, "deepened": deepened, "group": group,
                      **({} if included else {"excluded_reason": "max_findings"}),
                      "passages": [{"position": n, "key": key(cid), "chunk_id": None if provenance_status == "ambiguous" else cid,
                                    "provenance_status": provenance_status,
                                    **({"candidate_chunk_ids": [cid, "OTHER"]} if provenance_status == "ambiguous" else {}),
                                    "origin": "deep_search"}
                                   for n, cid in enumerate([c for c in passages if c not in merge_dropped], 1)]}],
        "provenance": carried if carried is not None else {key(c): {"chunk_id": c} for c in passages},
    }
    parts = [{"kind": "summary", "normalized_chars": 20, "truncated": False}]
    for cid in [c for c in passages if c not in merge_dropped] if (included and deepened) else []:
        parts.append({"kind": "passage", "key": key(cid), "original": ct.text_field(texts[cid], "text"),
                      "shown": ct.text_field(_cut(texts[cid], 900), "text"),
                      "normalized_chars": len(" ".join(texts[cid].split())), "truncated": len(" ".join(texts[cid].split())) > 900})
    d_findings = [] if not included else [{"post_mortem_id": PM, "included": not global_excluded, "parts": [] if global_excluded else parts}]
    diagnosis = {"mode": "text", "status": "complete", "research_round": diagnosis_round or research_round,
                 "findings_text": {"limits": {"total": 30000}, "rendered": {"chars": 1000},
                                   "excluded_by_global_limit": [PM] if global_excluded else [], "findings": d_findings}}
    env = {"schema_version": "2", "run_id": run_id, "case": case, "variation": "v", "research_round": research_round, "agent_status": "ok"}
    return [{**env, "agent": "research", "record": research}, {**env, "agent": "diagnosis", "record": diagnosis}]


def analyze(records, **kw):
    return cc.analyze(REFERENCE, cc.select_records(records, PM, **kw))


def el(result, eid):
    return next(e for e in result["elements"] if e["element_id"] == f"{PM}.{eid}")


print("Reference: structure")
checker.check("the synthetic reference is consistent", cc.check_reference(REFERENCE) == [])
broken = copy.deepcopy(REFERENCE)
broken["incidents"][0]["elements"][0]["evidence"][0]["quote_sha256"] = "0" * 64
broken["incidents"][0]["elements"][1]["evidence"][2]["end"] += 1
checker.check("a wrong quote hash and a wrong offset are both reported", len(cc.check_reference(broken)) == 2)
no_expl = copy.deepcopy(REFERENCE)
no_expl["incidents"][0]["elements"][0]["evidence"][1]["kind"] = "summary"
checker.check("a part without an explanation evidence is reported", any("has no explanation" in p for p in cc.check_reference(no_expl)))

print("\nSummary versus full mechanism")
base = analyze(run())
checker.check("E01: summary delivered, the explanation starts after the 900 cut -> summary_only",
              el(base, "E01")["coverage"] == "summary_only" and el(base, "E01")["evidence"][1]["outcome"] == "truncated")
checker.check("...while best_outcome still says delivered (a quote, not the element)", el(base, "E01")["best_outcome"] == "delivered")
short_mech = run(text={f"{PM}-002": "The streaming code used one channel, so writes blocked under heavy reads and writes."})
ref_short = copy.deepcopy(REFERENCE)
ref_short["incidents"][0]["chunks"][f"{PM}-002"]["normalized_sha256"] = cc.sha("The streaming code used one channel, so writes blocked under heavy reads and writes.")
ev = ref_short["incidents"][0]["elements"][0]["evidence"][1]
ev["start"], ev["end"] = 0, len(ev["quote"])
full = cc.analyze(ref_short, cc.select_records(short_mech, PM))
checker.check("with the explanation inside the cut: complete", el(full, "E01")["coverage"] == "complete")

print("\nComplementary and alternative evidence")
checker.check("E02: part a by one of two alternatives, part b by its complement -> complete",
              el(base, "E02")["coverage"] == "complete" and el(base, "E02")["parts"] == {"a": "full", "b": "full"})
no_b = analyze(run(passages=(f"{PM}-001", f"{PM}-002", f"{PM}-003")))
checker.check("without the complement of part b: partial (a full, b lost)",
              el(no_b, "E02")["coverage"] == "partial" and el(no_b, "E02")["parts"]["b"] == "lost")

print("\nWrong case, round or run")
for kwargs, word in (({"research_round": 2}, "no research"), ({"run_id": "other"}, "no research")):
    try:
        analyze(run(), **kwargs)
        message = ""
    except cc.SelectionError as error:
        message = str(error)
    checker.check(f"filters {kwargs}: refused ({word})", word in message)
try:
    cc.select_records(run(case="DAN-901"), PM)
    message = ""
except cc.SelectionError as error:
    message = str(error)
checker.check("another case is never analyzed silently", "DAN-901" in message)
two_rounds = run() + run(research_round=2, group="earlier_rounds")
try:
    cc.select_records(two_rounds, PM)
    message = ""
except cc.SelectionError as error:
    message = str(error)
checker.check("several rounds without --round: ambiguous, refused", "ambiguous" in message)
mixed = [run()[0], run(diagnosis_round=2)[1]]
try:
    cc.select_records(mixed, PM)
    message = ""
except cc.SelectionError as error:
    message = str(error)
checker.check("diagnosis record of another round than the research record: refused", "round" in message)

print("\nIncomplete capture")
incomplete = analyze(run(passages=(), retrieved=(), status="incomplete"))
checker.check("research record incomplete and nothing found (001 is only a best chunk): unknown, never a confirmed not_retrieved",
              {e["outcome"] for x in incomplete["elements"] for e in x["evidence"] if e["chunk_id"] != f"{PM}-001"} == {"unknown"}
              and {x["coverage"] for x in incomplete["elements"]} == {"unknown"})
complete_none = analyze(run(passages=(), retrieved=()))
checker.check("complete record and nothing found: not_retrieved and absent",
              {e["outcome"] for x in complete_none["elements"] for e in x["evidence"] if e["chunk_id"] != f"{PM}-001"} == {"not_retrieved"}
              and {e.get("detail")[0] for x in complete_none["elements"] for e in x["evidence"] if e["chunk_id"] == f"{PM}-001"}
              == {"best_chunk_is_not_a_passage"}
              and {x["coverage"] for x in complete_none["elements"]} == {"absent"})

print("\nRepeated quote, offsets and hashes")
checker.check("E03 is annotated on the 2nd occurrence (after the cut): truncated, although the 1st occurrence is shown",
              el(base, "E03")["evidence"][0]["outcome"] == "truncated" and REPEAT_TEXT.find("The freelist") < 900 < el(base, "E03")["evidence"][0]["quote_chars"] + REFERENCE["incidents"][0]["elements"][2]["evidence"][0]["start"])
changed = analyze(run(text={f"{PM}-004": UNICODE_TEXT.replace("slow", "fast")}))
checker.check("passage text in the trace with another hash than the chunk: unknown, not delivered",
              el(changed, "E04")["evidence"][0]["outcome"] == "unknown" and el(changed, "E04")["evidence"][0]["verified_in_trace"] is False)

print("\nUnicode and whitespace")
span = cc.normalized_span(UNICODE_TEXT, REFERENCE["incidents"][0]["elements"][3]["evidence"][0]["start"],
                          REFERENCE["incidents"][0]["elements"][3]["evidence"][0]["end"])
normalized = " ".join(UNICODE_TEXT.split())
checker.check("the span maps across repeated spaces, line breaks, curly quotes, dashes and emoji",
              span is not None and normalized[span[0]:span[1]] == "workload – exposed a “pathological”")
checker.check("E04 delivered in full", el(base, "E04")["evidence"][0]["outcome"] == "delivered")
long_text = "é" * 880 + " ponto final do mecanismo aqui."
checker.check("a quote crossing the cut keeps a fraction (multibyte characters counted as characters)",
              0 < cc.kept_fraction(long_text, _cut(long_text, 900), 881, len(long_text)) < 1)

print("\nAmbiguous provenance")
amb = analyze(run(provenance_status="ambiguous"))
checker.check("finding passages with ambiguous provenance: provenance_unknown, element unknown",
              el(amb, "E03")["evidence"][0]["outcome"] == "provenance_unknown" and el(amb, "E03")["coverage"] == "unknown")

print("\nEvidence kept from an earlier round")
earlier = run(research_round=1)
current = run(research_round=2, retrieved=(), group="earlier_rounds")
kept = analyze(earlier + current, research_round=2)
e04 = el(kept, "E04")["evidence"][0]
checker.check("round 2 without a new search: retrieved_current false, retrieved_accumulated true, delivered",
              e04["retrieved_current"] is False and e04["retrieved_accumulated"] is True and e04["outcome"] == "delivered")
only_carried = analyze(run(research_round=2, retrieved=(), group="earlier_rounds"), research_round=2)
checker.check("...also when only the carried provenance shows it (earlier records not in the trace)",
              el(only_carried, "E04")["evidence"][0]["retrieved_accumulated"] is True
              and el(only_carried, "E04")["evidence"][0]["outcome"] == "delivered")

print("\nExclusions by the different limits")
checker.check("finding beyond MAX_FINDINGS: excluded_max_findings",
              el(analyze(run(included=False)), "E04")["evidence"][0]["outcome"] == "excluded_max_findings")
checker.check("finding not deepened: not_deepened", el(analyze(run(deepened=False)), "E04")["evidence"][0]["outcome"] == "not_deepened")
checker.check("finding left out by the global limit of the Diagnosis: excluded_global_limit",
              el(analyze(run(global_excluded=True)), "E04")["evidence"][0]["outcome"] == "excluded_global_limit")
sel = analyze(run(passages=(f"{PM}-001", f"{PM}-002", f"{PM}-003"), retrieved=TEXTS.keys(), deep_outcomes={f"{PM}-004": "limit_n"}))
checker.check("deep search limit: discarded_selection with the reason",
              el(sel, "E04")["evidence"][0]["outcome"] == "discarded_selection" and el(sel, "E04")["evidence"][0]["detail"] == ["limit_n"])
mrg = analyze(run(merge_dropped=(f"{PM}-004",)))
checker.check("dropped in the merge of passages: discarded_merge with the reason",
              el(mrg, "E04")["evidence"][0]["outcome"] == "discarded_merge"
              and el(mrg, "E04")["evidence"][0]["detail"] == ["dropped_max_passages"])

print("\nIncident retrieved without the annotated chunks")
other = analyze(run(passages=(f"{PM}-005",), retrieved=(f"{PM}-005",)))
checker.check("the post-mortem counts as retrieved (from its retrieval records), the annotated quotes are not_retrieved",
              other["expected_incident"]["retrieved_anywhere"] is True
              and {e["outcome"] for x in other["elements"] for e in x["evidence"] if e["chunk_id"] != f"{PM}-001"} == {"not_retrieved"})

print("\nTrace integrity")
tmp = Path(__import__("tempfile").mkdtemp())
path = tmp / "run.jsonl"
path.write_text("\n".join(json.dumps(r) for r in run()) + "\n")
(tmp / "run.summary.json").write_text(json.dumps({"sha256": "0" * 64, "complete": True}))
_, _, problems = cc.load_trace(path)
checker.check("a trace whose hash differs from its summary is refused", any("SHA-256" in p for p in problems))
(tmp / "run.summary.json").write_text(json.dumps({"sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest(), "complete": False}))
_, _, problems = cc.load_trace(path)
checker.check("a summary saying incomplete is refused", any("incomplete" in p for p in problems))
old = [dict(r, schema_version="1") for r in run()]
path.write_text("\n".join(json.dumps(r) for r in old) + "\n")
(tmp / "run.summary.json").unlink()
_, _, problems = cc.load_trace(path)
checker.check("records of another schema are refused", any("schema_version" in p for p in problems))

real = Path(cc.HERE / "context_traces" / "diagnosis_cases_2026-12-01_225008_loop" / "diagnosis_cases_2026-12-01_225008_loop.jsonl")
if real.exists():
    print("\nReal DAN-211 trace (local, not versioned)")
    records, _, problems = cc.load_trace(real)
    result = cc.analyze(json.loads(cc.REFERENCE.read_text()), cc.select_records(records, "DAN-211"))
    cov = {e["element_id"]: e["coverage"] for e in result["elements"]}
    checker.check("DAN-211.E03 and E04 are summary_only", not problems and cov["DAN-211.E03"] == cov["DAN-211.E04"] == "summary_only")
else:
    print("\n(real DAN-211 trace not present: reference check skipped)")

checker.finish()
