"""Test: the provenance of the context trace never gives a wrong chunk_id silently.

passage_key (agents/shared/context_trace.py) is NOT based on the text or the chunk: incident, origin, query source,
hash of the query and the exact similarity. Two DIFFERENT chunks of the same incident, returned by the same query,
with the same origin and exactly the same similarity, get the same key. The real corpus has no chunk with the same
content or the same embedding inside one incident (read-only check, 01/12/2026), so this needs an exact float tie
between different embeddings; it is unlikely, not impossible. When it happens, the record must say "ambiguous" (or
resolve it with evidence), never pick one of the chunks without saying so.

Also checked: the same chunk in two rounds, the same chunk found by two queries, identical contents, the identity of
the passages that survive the deduplication, the keys the Diagnosis records, every provenance status (resolved,
resolved_by_content, ambiguous with no or several content matches, content_mismatch, chunk_id_missing, absent), the
merge of maps already marked ambiguous, and the Research <-> Diagnosis join (incident, round, position, key).

Only the capture functions run (no agent graph). No LLM, no database.

Run from the repository root:
    python -m agents.research.tests.test_passage_key_collision
"""
import json

from langchain_core.messages import AIMessage, ToolMessage

from agents.diagnosis import agent as diagnosis
from agents.research import agent, tools
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
CFG = ct.experiment_config("metadata", case="COLLISION", agent="research")
PM = "DAN-050"
QUERY = "disk full on the primary node"


def chunk(n, content, sim):
    """A chunk as rag/busca.py returns it (ETAPA2 / buscar_no_post_mortem)."""
    return {"secao": "", "content": content, "similaridade": sim, "chunk_id": f"{PM}-{n:03d}",
            "conteudo_original": f"Company: Co | Title: T\n\n{content}"}


def similar_passage(raw, query=QUERY):
    """The functional passage of the same chunk, as find_similar_incidents builds it."""
    return {**tools._passage(raw), "origin": "similar", "query": query}


def incident(chunks):
    return {"post_mortem_id": PM, "similarity": chunks[0]["similaridade"], "best_chunk": dict(chunks[0]),
            "passages": [dict(c) for c in chunks]}


def assemble(passages, provenance_events=(), previous=None, auto_trace=None):
    """The context record of a run whose only finding has `passages`; the provenance comes from tool events."""
    messages = []
    for k, provenance in enumerate(provenance_events):
        messages.append(AIMessage(content="", tool_calls=[{"name": "find_similar_incidents", "args": {}, "id": f"c{k}"}]))
        messages.append(ToolMessage(content="x", tool_call_id=f"c{k}", name="find_similar_incidents",
                                    artifact={"post_mortems": [], "context_trace": {"provenance": provenance}}))
    state = {"context_trace_cfg": {**CFG.to_state(), "previous_provenance": previous or {}}, "messages": messages}
    finding = {"post_mortem_id": PM, "deepened": False, "passages": passages}
    return agent._assemble_trace(CFG, state, [finding], None, None, auto_trace)


def attribution_ok(record, truth):
    """The chunk_id given to a passage is the right one, or there is none and the record says it is ambiguous."""
    if record["chunk_id"] is None:
        return bool(record.get("provenance_ambiguous"))
    return record["chunk_id"] == truth


# ---------------------------------------------------------------- 1. same query, same origin, same similarity

print("1. Two different chunks, same incident, same query, same origin, exactly the same similarity")
a = chunk(3, "The disk filled up because the log rotation was disabled after the upgrade. " * 4, 0.71234)
b = chunk(7, "Alerting on disk usage was missing, so nobody saw the volume reach 100%. " * 4, 0.71234)
key_a = ct.passage_key(PM, similar_passage(a))
key_b = ct.passage_key(PM, similar_passage(b))
checker.check("they get the SAME passage key (the key is not based on the chunk)", key_a == key_b)
provenance = {}
tools.source_record("description", None, QUERY, [incident([a, b])], "metadata", provenance)
entry = provenance[key_a]
checker.check("the provenance does not keep one of the two chunks as if it were the only one",
              entry.get("chunk_id") is None and entry.get("ambiguous") is True
              and sorted(c["chunk_id"] for c in entry.get("candidates", [])) == [a["chunk_id"], b["chunk_id"]])
record = assemble([similar_passage(a), similar_passage(b)], [provenance])
first, second = record["findings"][0]["passages"]
checker.check("in the findings, each passage gets its own chunk_id or is marked ambiguous (never the other chunk)",
              attribution_ok(first, a["chunk_id"]) and attribution_ok(second, b["chunk_id"]))
checker.check("different contents: the tie is resolved by the content hash, among the candidates of the key only",
              first["chunk_id"] == a["chunk_id"] and second["chunk_id"] == b["chunk_id"]
              and first.get("resolution") == second.get("resolution") == "content_sha256_among_candidates")
checker.check("the record stays complete (an ambiguity is data, not a capture failure)", record["status"] == "complete")

# ---------------------------------------------------------------- 2. identical contents

print("\n2. Two chunks with identical content (and so the same similarity)")
same = "The certificate expired and every TLS handshake to the API failed. " * 4
c, d = chunk(11, same, 0.65), chunk(12, same, 0.65)
provenance = {}
tools.source_record("description", None, QUERY, [incident([c, d])], "metadata", provenance)
record = assemble([similar_passage(c)], [provenance])
only = record["findings"][0]["passages"][0]
checker.check("nothing tells them apart: chunk_id None, ambiguous, both candidates listed",
              only["chunk_id"] is None and only.get("provenance_ambiguous") is True
              and sorted(only.get("candidate_chunk_ids", [])) == [c["chunk_id"], d["chunk_id"]])

# ---------------------------------------------------------------- 3. deep search (search_inside_incidents / auto-deepen)

print("\n3. Deep search: two different chunks with the same similarity, both taken")
originals = (tools.busca.buscar_no_post_mortem,)
e = chunk(20, "Root cause: the replication slot was never dropped, so WAL kept growing. " * 4, 0.5)
f = chunk(21, "Fix: we added a job that drops stale replication slots every hour. " * 4, 0.5)
g = chunk(22, "Fix: we added a job that drops stale replication slots every hour. " * 4, 0.49)  # same text as f
tools.busca.buscar_no_post_mortem = lambda pm, query, n: [dict(x) for x in (e, f, g)]
try:
    trace = []
    passages, _ = tools.passages_for_post_mortem(PM, "slot", set(), trace=trace, mode="metadata")
finally:
    tools.busca.buscar_no_post_mortem = originals[0]
llm_search = trace[0]
taken = [item for item in llm_search["retrieved"] if item["outcome"] == "taken"]
cause_search = trace[1]
checker.check("the LLM-query search took e and f (same similarity); g was left out by the limit of 2",
              [i["chunk_id"] for i in taken] == [e["chunk_id"], f["chunk_id"]]
              and next(i for i in llm_search["retrieved"] if i["chunk_id"] == g["chunk_id"])["outcome"] == "limit_n")
checker.check("dedup: in the cause search g (same text as f) is dropped as duplicate_content and gets no key",
              next(i for i in cause_search["retrieved"] if i["chunk_id"] == g["chunk_id"])["outcome"] == "duplicate_content"
              and all("key" not in i for i in cause_search["retrieved"]))
checker.check("e and f get the same key", taken[0]["key"] == taken[1]["key"])
deep = tools.deep_provenance(trace)
checker.check("deep_provenance does not keep the last one silently", deep[taken[0]["key"]].get("chunk_id") is None
              and deep[taken[0]["key"]].get("ambiguous") is True)
llm_passages = [p for p in passages if p["query_source"] == "llm"]
record = assemble(llm_passages, auto_trace=trace)
checker.check("in the findings: e -> e, f -> f (resolved by content among the candidates), never swapped",
              [p["chunk_id"] for p in record["findings"][0]["passages"]] == [e["chunk_id"], f["chunk_id"]])
checker.check("the passage dropped as a duplicate (g) is never given to a finding passage",
              all(p["chunk_id"] != g["chunk_id"] for p in record["findings"][0]["passages"]))

# ---------------------------------------------------------------- 4. no collision: the normal cases stay as they are

print("\n4. Cases that are not collisions")
h = chunk(30, "Timeline: at 10:02 the primary node stopped accepting writes. " * 4, 0.8)
other_query = "primary stopped accepting writes"
p1, p2 = {}, {}
tools.source_record("description", None, QUERY, [incident([h])], "metadata", p1)
tools.source_record("query", 0, other_query, [incident([dict(h, similaridade=0.83)])], "metadata", p2)
k1 = ct.passage_key(PM, similar_passage(h))
k2 = ct.passage_key(PM, similar_passage(dict(h, similaridade=0.83), other_query))
checker.check("the same chunk found by two queries: two keys, both pointing to the same chunk_id, no ambiguity",
              k1 != k2 and p1[k1]["chunk_id"] == p2[k2]["chunk_id"] == h["chunk_id"]
              and not p1[k1].get("ambiguous") and not p2[k2].get("ambiguous"))
record = assemble([similar_passage(h)], [p1], previous=dict(p1))
checker.check("the same chunk in two rounds (previous provenance + this round): one chunk_id, no ambiguity",
              record["findings"][0]["passages"][0]["chunk_id"] == h["chunk_id"]
              and not record["provenance"][k1].get("ambiguous"))
moved = {k1: {**p1[k1], "chunk_id": f"{PM}-099"}}  # same key, another chunk in an earlier round
record = assemble([similar_passage(h)], [p1], previous=moved)
checker.check("same key with another chunk in an earlier round: not overwritten silently (ambiguous or resolved by content)",
              attribution_ok(record["findings"][0]["passages"][0], h["chunk_id"])
              and record["provenance"][k1].get("ambiguous") is True)

# ---------------------------------------------------------------- 5. the Diagnosis records the same keys

print("\n5. The Diagnosis records the keys of the passages it received")
findings = [{"post_mortem_id": PM, "company": "Co", "title": "T", "summary": "s", "deepened": True,
             "passages": [similar_passage(a), similar_passage(b), *llm_passages]}]
answer = json.dumps({"hypotheses": [], "gaps": [], "search_request": "", "questions_for_analyst": []})
diagnosis.chat = lambda messages, **kw: {"role": "assistant", "content": answer}
out = {}
diagnosis.run_agent("Current incident.", {}, findings, 1, 3, [], trace_config=ct.experiment_config("metadata"), trace_out=out)
received = out["findings_received"][0]["passage_keys"]
provenance_ab = {}
tools.source_record("description", None, QUERY, [incident([a, b])], "metadata", provenance_ab)
research = assemble(findings[0]["passages"], [provenance_ab], auto_trace=trace)
checker.check("the Diagnosis keys are the Research keys, passage by passage (the join is by key and position)",
              received == [p["key"] for p in research["findings"][0]["passages"]])
checker.check("the Diagnosis record has no chunk_id of its own (it cannot pick a chunk for an ambiguous key)",
              "chunk_id" not in json.dumps(out))

# ---------------------------------------------------------------- 6. provenance statuses (a key is not an identity)

print("\n6. Found, resolved, ambiguous, absent: every status, each one for its own reason")


def entry(chunk_id, content, **extra):
    return {"post_mortem_id": PM, "chunk_id": chunk_id, "origin": "similar", "content_sha256": ct.sha256(content), **extra}


x_text, y_text, z_text = "content x " * 30, "content y " * 30, "content z " * 30
amb = {}
ct.add_provenance(amb, "k", entry("C-1", x_text))
ct.add_provenance(amb, "k", entry("C-2", y_text))
statuses = {
    "absent": ct.resolve_chunk(None, x_text),
    "resolved": ct.resolve_chunk(entry("C-1", x_text), x_text),
    "resolved_by_content": ct.resolve_chunk(amb["k"], y_text),
    "no_match": ct.resolve_chunk(amb["k"], z_text),
    "content_mismatch": ct.resolve_chunk(entry("C-1", x_text), z_text),
    "chunk_id_missing": ct.resolve_chunk(entry(None, x_text), x_text),
}
checker.check("absent: no entry, no chunk_id", statuses["absent"] == {"chunk_id": None, "provenance_found": False,
                                                                      "provenance_status": "absent"})
checker.check("resolved: one candidate with chunk_id and the same content",
              statuses["resolved"]["provenance_status"] == "resolved" and statuses["resolved"]["chunk_id"] == "C-1")
checker.check("resolved_by_content: ambiguous key, exactly one of its candidates has the content hash",
              statuses["resolved_by_content"]["chunk_id"] == "C-2"
              and statuses["resolved_by_content"]["provenance_status"] == "resolved_by_content")
checker.check("no candidate has the content hash: ambiguous, chunk_id None, reason no_content_match",
              statuses["no_match"]["chunk_id"] is None and statuses["no_match"]["provenance_status"] == "ambiguous"
              and statuses["no_match"]["ambiguity_reason"] == "no_content_match" and statuses["no_match"]["content_matches"] == 0)
checker.check("one candidate but another content: content_mismatch, chunk_id None (the entry is found, not resolved)",
              statuses["content_mismatch"]["chunk_id"] is None and statuses["content_mismatch"]["provenance_found"] is True
              and statuses["content_mismatch"]["provenance_status"] == "content_mismatch")
checker.check("chunk determined but without chunk_id: chunk_id_missing",
              statuses["chunk_id_missing"]["chunk_id"] is None
              and statuses["chunk_id_missing"]["provenance_status"] == "chunk_id_missing")
checker.check("every status is one of PROVENANCE_STATUSES",
              {v["provenance_status"] for v in statuses.values()} <= set(ct.PROVENANCE_STATUSES))

two = {}
ct.add_provenance(two, "k", entry("C-3", x_text))
ct.add_provenance(two, "k", entry("C-4", x_text))  # same content, other chunk
multi = ct.resolve_chunk(two["k"], x_text)
checker.check("more than one candidate has the content hash: ambiguous, reason multiple_content_matches",
              multi["chunk_id"] is None and multi["provenance_status"] == "ambiguous"
              and multi["ambiguity_reason"] == "multiple_content_matches" and multi["content_matches"] == 2)

nones = {}
ct.add_provenance(nones, "k", entry(None, x_text))
ct.add_provenance(nones, "k", entry(None, y_text))
checker.check("two different chunks without chunk_id are not merged into one: the key is ambiguous with 2 candidates",
              nones["k"].get("ambiguous") is True and len(nones["k"]["candidates"]) == 2)
missing = ct.resolve_chunk(nones["k"], y_text)
checker.check("...and the content picks the candidate, which still has no chunk_id: chunk_id_missing, not resolved",
              missing["chunk_id"] is None and missing["provenance_status"] == "chunk_id_missing")
same_none = {}
ct.add_provenance(same_none, "k", entry(None, x_text))
ct.add_provenance(same_none, "k", entry(None, x_text))
checker.check("the same chunk without chunk_id seen twice stays one entry (not ambiguous)",
              not same_none["k"].get("ambiguous"))

print("\n7. Merging provenance maps already marked ambiguous (earlier rounds)")
round1 = {}
ct.add_provenance(round1, "k", entry("C-1", x_text))
ct.add_provenance(round1, "k", entry("C-2", y_text))
round2 = {}
ct.add_provenance(round2, "k", entry("C-2", y_text))
ct.add_provenance(round2, "k", entry("C-5", z_text))
merged = {}
ct.merge_provenance(merged, round1)
ct.merge_provenance(merged, round2)
checker.check("ambiguous + ambiguous: the union of the candidates, each once (C-1, C-2, C-5)",
              merged["k"]["ambiguous"] and [c["chunk_id"] for c in merged["k"]["candidates"]] == ["C-1", "C-2", "C-5"])
merged_single = {}
ct.merge_provenance(merged_single, round1)
ct.merge_provenance(merged_single, {"k": entry("C-1", x_text)})
checker.check("ambiguous + one of its candidates again: still ambiguous, nothing lost or added",
              merged_single["k"]["ambiguous"] and len(merged_single["k"]["candidates"]) == 2)
into_empty = {}
ct.merge_provenance(into_empty, {"k": round1["k"]})
checker.check("an ambiguous entry carried into an empty map stays ambiguous",
              into_empty["k"].get("ambiguous") is True and len(into_empty["k"]["candidates"]) == 2)
reverse = {}
ct.merge_provenance(reverse, round2)
ct.merge_provenance(reverse, round1)
checker.check("merge order does not matter for the candidates", reverse["k"]["candidates"] == merged["k"]["candidates"])
record = assemble([similar_passage(a)], [provenance_ab], previous=round1)
checker.check("assembled with an earlier ambiguous map under another key: this round's passages keep their own status",
              record["findings"][0]["passages"][0]["chunk_id"] == a["chunk_id"]
              and record["findings"][0]["passages"][0]["provenance_status"] == "resolved_by_content"
              and record["provenance"]["k"]["ambiguous"])

print("\n8. Research <-> Diagnosis: joined by incident, round, passage position and passage_key")
research_r1 = assemble(findings[0]["passages"], [provenance_ab], auto_trace=trace)
research_r1["ids"]["research_round"] = 1
diag_r1 = dict(out, research_round=1)
links = ct.link_passages(research_r1, diag_r1)
checker.check("one row per passage the Diagnosis received, all linked, positions 1..n",
              len(links) == len(findings[0]["passages"]) and all(l["linked"] for l in links)
              and [l["position"] for l in links] == list(range(1, len(links) + 1)))
checker.check("the chunk_id and status come from the Research record (a -> a, b -> b, e -> e, f -> f)",
              [l["chunk_id"] for l in links] == [a["chunk_id"], b["chunk_id"], e["chunk_id"], f["chunk_id"]]
              and {l["provenance_status"] for l in links} == {"resolved_by_content"} and all(l["research_round"] == 1 for l in links))
swapped = json.loads(json.dumps(diag_r1))
keys = swapped["findings_received"][0]["passage_keys"]
keys[0], keys[2] = keys[2], keys[0]
bad = ct.link_passages(research_r1, swapped)
checker.check("a key at another position is not linked (chunk_id None, status absent): position matters, not only the key",
              not bad[0]["linked"] and bad[0]["chunk_id"] is None and bad[0]["provenance_status"] == "absent")
other_incident = json.loads(json.dumps(diag_r1))
other_incident["findings_received"][0]["post_mortem_id"] = "DAN-999"
checker.check("another incident at the same position is not linked",
              not any(l["linked"] for l in ct.link_passages(research_r1, other_incident)))
try:
    ct.link_passages(research_r1, dict(diag_r1, research_round=2))
    refused = False
except ValueError:
    refused = True
checker.check("records of different rounds are refused", refused)

checker.finish()
