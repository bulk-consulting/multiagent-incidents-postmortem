"""Test: the experimental context capture does not change the Research agent, and it records what was given to it.

The model and rag/busca.py are fakes (the real tools.py bridge runs on top of the fake busca, so chunk_id comes from
the same records as in production). Every scenario runs in the three modes (off, metadata, text) and must give the
same messages to the model, the same searches, the same findings and the same decisions. No LLM, no database.

Run from the repository root:
    python -m agents.research.tests.test_context_trace_equivalence
"""
import copy
import json
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import AIMessage, ToolMessage

from agents.diagnosis import agent as diagnosis
from agents.research import agent, prompts, tools
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker
from rag import limite_llm

# Historical control (configuration A): the checks below assume the 10 + 5 consolidation and the 900-character cut of the
# legacy findings text; the production defaults are 10 + 10 and "dynamic" since 2026-12-02, so the control is explicit.
tools.EXTRA_FROM_LLM = 5
from agents.diagnosis import prompts as diagnosis_prompts  # noqa: E402
diagnosis_prompts.FINDINGS_BUDGET = "legacy"

checker = Checker()
limite_llm.LLM_RPM = 10_000
SECRET = "nvapi-SECRETVALUE123456"

# ---------------------------------------------------------------- fake rag/busca.py (busca-shaped records)

CALLS = threading.local()


def _calls():
    if not hasattr(CALLS, "log"):
        CALLS.log = []
    return CALLS.log


def _chunk(pm, n, content, sim, section=""):
    head = f"Company: Co{pm[-3:]} | Title: T | Category: C\n\n"
    return {"secao": section, "content": content, "similaridade": sim, "chunk_id": f"{pm}-{n:03d}",
            "conteudo_original": head + content + "  "}


def fake_buscar(query, n_docs, n_trechos, excluir=None):
    _calls().append(("buscar", query, n_docs, n_trechos, tuple(sorted(excluir or []))))
    query = re.sub(r"^\[[^\]]+\] ", "", query)  # the run token is not part of the fake scores or texts
    if "nothing" in query.lower():
        return []
    start = 0 if ("incident" in query.lower() or query.startswith("REQ")) else 10
    out = []
    for n in range(1, 41)[start:]:
        pm = f"DAN-{n:03d}"
        if pm in (excluir or []):
            continue
        sim = 0.9 - n / 100 - (len(query) % 7) / 1000
        out.append({"post_mortem_id": pm, "company": f"Company {n}", "title": f"Outage {n}", "url": None,
                    "resumo": f"Summary of incident {n}: a storage cluster failed after a change. " * 3,
                    "melhor_chunk": {"tipo": "texto", **_chunk(pm, 1, f"{pm} best chunk " + "b" * 230, sim)},
                    "similaridade": sim,
                    "detalhes": [_chunk(pm, 2, f"{pm} similar passage for {query[:20]} " + "s" * 260, sim - 0.01, "What happened")][:n_trechos]})
        if len(out) == n_docs:
            break
    return out


def fake_buscar_no_post_mortem(pm, consulta, n):
    _calls().append(("no_post_mortem", pm, consulta, n))
    q = (sum(map(ord, consulta)) % 50) / 10000
    chunks = [_chunk(pm, 10, f"{pm} cause: " + "c" * 1200, 0.70 - q, "Root cause"),          # long: cut at 900 later
              _chunk(pm, 11, "Short note.", 0.69 - q, "Note"),                                 # too short
              _chunk(pm, 12, f"{pm} cause: " + "c" * 1200 + " tail", 0.68 - q, "Root cause"),  # same first 300 chars
              _chunk(pm, 13, f"{pm} timeline: " + "t" * 400, 0.60 - q, "Timeline"),
              _chunk(pm, 14, f"{pm} fix: " + "f" * 400, 0.40 - q, "Remediation")]
    return [dict(c) for c in chunks[:n]]


tools.busca.buscar = fake_buscar
tools.busca.buscar_no_post_mortem = fake_buscar_no_post_mortem


# ---------------------------------------------------------------- fake model

def find(*queries):
    return {"name": "find_similar_incidents", "args": {"queries": list(queries)}}


def deepen(*ids, why="same component and trigger"):
    return {"name": "search_inside_incidents",
            "args": {"searches": [{"post_mortem_id": i, "query": "replication lag cause", "why": why} for i in ids]}}


class FakeLLM:
    def __init__(self):
        self.scripts, self.sent, self.lock = {}, {}, threading.Lock()

    def script(self, token, answers):
        with self.lock:
            self.scripts[token], self.sent[token] = list(answers), []

    def invoke(self, history, **kw):
        token = next(t for t in self.scripts if t in history[1].content)
        with self.lock:
            self.sent[token].append(list(history))
            answer = self.scripts[token].pop(0) if self.scripts[token] else "Done."
        if isinstance(answer, AIMessage):
            return answer
        if isinstance(answer, dict):
            return AIMessage("", tool_calls=[{**answer, "id": f"{token}-{len(self.sent[token])}", "type": "tool_call"}])
        return AIMessage(answer)


FAKE = FakeLLM()
agent.llm_with_tools = lambda: FAKE


def run(token, answers, mode="off", previous=None, request="", description="Storage incident: reads fail."):
    FAKE.script(token, answers)
    _calls().clear()
    cfg = None if mode == "off" else ct.experiment_config(mode, allow_text=True, run_id="t", case=token,
                                                          variation="v1", research_round=2 if previous else 1)
    state = agent.run_agent(f"[{token}] {description}", ["reads fail"], request=request, previous=previous,
                            **({"trace_config": cfg} if cfg else {}))
    return state, FAKE.sent[token], list(_calls())


def sent_view(histories, token):
    """What the model received, comparable across modes (the token of each run is replaced)."""
    out = []
    for history in histories:
        out.append([(m.type, str(m.content).replace(token, "TOKEN"), json.dumps(getattr(m, "tool_calls", []), sort_keys=True).replace(token, "TOKEN"))
                    for m in history])
    return out


def functional(state, token):
    """The functional output, without timings (they differ between runs) and without the capture keys."""
    calls = [{k: v for k, v in c.items() if k not in ("seconds", "model_seconds")} for c in state["llm_calls"]]
    dump = json.dumps({"findings": state["findings"], "plan": state["plan"], "seen_ids": state["seen_ids"],
                       "search_log": state["search_log"], "llm_calls": calls, "deepened": state["deepened"]},
                      sort_keys=True, default=str)
    return dump.replace(token, "TOKEN")


SCENARIOS = {
    "search-then-deepen": [find("storage cluster failure", "disk outage", "third dropped query"), deepen("DAN-012", "DAN-003")],
    "reminder": [find("a"), find("b"), deepen("DAN-016")],
    "empty-answer-retry": [AIMessage(""), find("a"), deepen("DAN-001")],
    "malformed-retry": [AIMessage("", invalid_tool_calls=[{"name": "find_similar_incidents", "args": "{", "id": "x",
                                                         "error": "bad JSON", "type": "invalid_tool_call"}]),
                        find("a"), deepen("DAN-001")],
    "auto-deepen": [find("a"), "Nothing fits."],
}

print("1-4. The same messages, searches, findings and decisions in the three modes")
CODE = {"off": "of", "metadata": "md", "text": "tx"}  # run tokens of the same length (the size metrics count them)
results = {}
for name, answers in SCENARIOS.items():
    per_mode = {mode: run(f"{name}-{CODE[mode]}", copy.deepcopy(answers), mode) for mode in ct.MODES}
    results[name] = per_mode
    off_state, off_sent, off_calls = per_mode["off"]
    for mode in ("metadata", "text"):
        state, sent, calls = per_mode[mode]
        token, off_token = f"{name}-{CODE[mode]}", f"{name}-of"
        checker.check(f"{name} [{mode}]: same messages to the model (roles, order, content, tool calls)",
                      sent_view(sent, token) == sent_view(off_sent, off_token))
        checker.check(f"{name} [{mode}]: same calls to the search, same arguments",
                      [tuple(str(x).replace(token, "T") for x in c) for c in calls]
                      == [tuple(str(x).replace(off_token, "T") for x in c) for c in off_calls])
        checker.check(f"{name} [{mode}]: same findings, plan, seen_ids, search log, call metrics and decisions",
                      functional(state, token) == functional(off_state, off_token))

print("\n10. Default off: nothing new in the state")
off_state = results["search-then-deepen"]["off"][0]
checker.check("no capture keys when off", not {"context_trace", "context_events", "context_trace_cfg"} & set(off_state)
              and all("context_trace" not in (m.artifact or {}) for m in off_state["messages"] if isinstance(m, ToolMessage)))

print("\n6. The capture is not in what goes to the model client")
from langchain_nvidia_ai_endpoints import ChatNVIDIA  # noqa: E402
client = ChatNVIDIA(model="nvidia/nemotron-3.5-super-vl-120b-a12b", api_key="nvapi-offline-test")
text_state, text_sent, _ = results["search-then-deepen"]["text"]
_, body, _ = client._prepare_inputs_and_payload(text_sent[-1])
body_text = json.dumps(body)
checker.check("the request body of the last call has the tool result but no capture data",
              any(m["role"] == "tool" for m in body["messages"])
              and not any(w in body_text for w in ("context_trace", "chunk_id", "provenance", "conteudo_original")))

print("\n7. Metadata has no text")
meta_trace = results["search-then-deepen"]["metadata"][0]["context_trace"]
meta_json = json.dumps(meta_trace)
texts = ["Storage incident: reads fail", "storage cluster failure", "third dropped query", "replication lag cause",
         "same component and trigger", "similar passage", "cause: ccc", "Summary of incident"]
checker.check("no query, argument, chunk, summary or answer text in the metadata record", not any(t in meta_json for t in texts)
              and '"text":' not in meta_json)
checker.check("but the hashes and sizes are there", meta_trace["llm_calls"][0]["messages"][1]["content"]["chars"] > 0)
checker.check("the record is complete", meta_trace["status"] == "complete" and meta_trace["failures"] == [])

print("\nRecall: queries received, used and dropped; candidates presented and cut")
first_tool = next(e for e in meta_trace["tool_results"] if e["tool"] == "find_similar_incidents")
checker.check("3 queries received, 2 used, the 3rd dropped (reason recorded)",
              len(first_tool["queries"]["received"]) == 3 and first_tool["queries"]["used"] == [0, 1]
              and first_tool["queries"]["dropped"] == [2] and first_tool["queries"]["dropped_reason"] == "max_queries_per_call")
checker.check("the description search and the 2 queries, with positions, scores and chunk_ids",
              [s["source"] for s in first_tool["sources"]] == ["description", "query", "query"]
              and first_tool["sources"][0]["results"][0]["position"] == 1
              and first_tool["sources"][0]["results"][0]["best_chunk"]["chunk_id"] == "DAN-001-001")
checker.check("presented: 10 from the description + 5 extras, in order; the other extras cut with the reason",
              len(first_tool["presented"]) == 15 and first_tool["presented"][10]["post_mortem_id"] == "DAN-011"
              and first_tool["cut"] and all(c["reason"] == "extras_limit" for c in first_tool["cut"]))
checker.check("the tool result read by a later LLM call is marked consumed; the deep search result is not",
              first_tool["consumed_by_llm"] is True
              and next(e for e in meta_trace["tool_results"] if e["tool"] == "search_inside_incidents")["consumed_by_llm"] is False)

print("\n8. Text mode: content redacted on a copy")
red_state, red_sent, _ = run("redaction", [find("a"), deepen("DAN-012")], "text",
                             description=f"Storage incident with key {SECRET} in a log.")
red_json = json.dumps(red_state["context_trace"])
checker.check("the secret is not in the record", SECRET not in red_json and "[REDACTED]" in red_json)
checker.check("the model still received the original text (the capture changes nothing)", SECRET in red_sent[0][1].content)
checker.check("the description in the state is unchanged", SECRET in red_state["description"])

print("\n11. A chunk can be followed from retrieval to the findings and to the Diagnosis")
trace = text_state["context_trace"]
deep = next(e for e in trace["tool_results"] if e["tool"] == "search_inside_incidents")
retrieved = deep["requests"][0]["deep_searches"][0]["retrieved"]
outcomes = {r["chunk_id"]: r["outcome"] for r in retrieved}
checker.check("deep search: the long cause chunk taken, the short one too_short, the overlapping one duplicate_start_300",
              outcomes.get("DAN-012-010") == "taken" and outcomes.get("DAN-012-011") == "too_short"
              and outcomes.get("DAN-012-012") == "duplicate_start_300")
all_outcomes = [(s["query_source"], r["outcome"]) for s in deep["requests"][0]["deep_searches"] for r in s["retrieved"]]
checker.check("passages beyond the limit of a query are recorded as limit_n (here in the LLM query's search), and a "
              "chunk already taken by an earlier query as duplicate_content",
              ("llm", "limit_n") in all_outcomes and ("fix", "duplicate_content") in all_outcomes)
checker.check("the database content and the normalized text are both recorded (header removed)",
              retrieved[0]["transform"]["header_removed"] and retrieved[0]["original"]["chars"] > retrieved[0]["normalized"]["chars"])
f12 = next(f for f in trace["findings"] if f["post_mortem_id"] == "DAN-012")
cause = next(p for p in f12["passages"] if p["query_source"] == "cause" or p["chunk_id"] == "DAN-012-010")
checker.check("the finding's passage points to its chunk_id through the provenance (not through the text)",
              cause["chunk_id"] == "DAN-012-010" and cause["provenance_found"])
checker.check("every passage of the included findings has a provenance", all(p["provenance_found"] for f in trace["findings"]
                                                                             if f["included"] for p in f["passages"]))
checker.check("...and every one is resolved to a single chunk (no false ambiguity or content mismatch in a normal run)",
              all(p["provenance_status"] == "resolved" and p["chunk_id"] for f in trace["findings"] for p in f["passages"]))
excluded = [f for f in trace["findings"] if not f["included"]]
checker.check("findings beyond MAX_FINDINGS are listed as excluded, with the reason",
              excluded and all(f["excluded_reason"] == "max_findings" for f in excluded) and len(trace["findings"]) - len(excluded) == agent.MAX_FINDINGS)

d_cfg = ct.experiment_config("text", allow_text=True, run_id="t", case="search-then-deepen", agent="diagnosis")
diag_answer = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-012"], "matches": "m", "differs": "d",
                                          "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes",
                                          "confidence": "high"}], "gaps": [], "search_request": "x", "questions_for_analyst": []})
diagnosis.chat = lambda messages, **kw: {"role": "assistant", "content": diag_answer}
d_out = {}
diagnosis.run_agent("desc", {}, text_state["findings"], 1, 3, [], trace_config=d_cfg, trace_out=d_out)
part = next(p for f in d_out["findings_text"]["findings"] if f["post_mortem_id"] == "DAN-012" for p in f["parts"]
            if p["kind"] == "passage" and trace["provenance"].get(p.get("key"), {}).get("chunk_id") == "DAN-012-010")
checker.check("in the Diagnosis the same passage key resolves to DAN-012-010 and shows the 900-character cut",
              part["truncated"] and part["limit"] == 900 and part["normalized_chars"] > 900)

print("\nProvenance across rounds and the automatic deepening")
auto = results["auto-deepen"]["metadata"][0]["context_trace"]
checker.check("auto-deepen: the code's deep searches are recorded with their chunk_ids",
              auto["auto_deepen"] and auto["auto_deepen"]["deep_searches"][0]["retrieved"][0]["chunk_id"].startswith("DAN-001-")
              and all(p["provenance_found"] for f in auto["findings"] if f["included"] and f["deepened"] for p in f["passages"]))
first_round, _, _ = run("round1", [find("a"), deepen("DAN-012", "DAN-003")], "metadata")
second, _, _ = run("round2", [deepen("DAN-021")], "metadata", previous=first_round, request="REQ metadata")
earlier = [f for f in second["context_trace"]["findings"] if f["group"] == "earlier_rounds"]
checker.check("refinement: the findings kept from round 1 still resolve to their chunks (carried provenance)",
              earlier and all(p["provenance_found"] and p["provenance_status"] == "resolved" for f in earlier for p in f["passages"]))
checker.check("auto-deepen and round 2: every passage resolved (status 'resolved', chunk_id set)",
              all(p["provenance_status"] == "resolved" and p["chunk_id"] for rec in (auto, second["context_trace"])
                  for f in rec["findings"] for p in f["passages"]))
checker.check("refinement_search is recorded (sources, presented, cut)", second["context_trace"]["refinement_search"]["sources"][0]["source"] == "request")

print("\n13. Missing tokens and retries")
empty = results["empty-answer-retry"]["metadata"][0]["context_trace"]["llm_calls"]
checker.check("the empty answer is the 1st attempt, retry_reason 'empty', and the 2nd attempt follows",
              empty[0]["retry_reason"] == "empty" and empty[0]["attempt_in_node"] == 1 and empty[1]["attempt_in_node"] == 2)
checker.check("tokens not sent by the client are null, not zero", all(c["usage"] is None for c in empty))
malformed = results["malformed-retry"]["metadata"][0]["context_trace"]["llm_calls"]
checker.check("the malformed answer is recorded with its invalid tool call and retry_reason 'malformed'",
              malformed[0]["retry_reason"] == "malformed" and malformed[0]["response"]["invalid_tool_calls"])
checker.check("the messages captured are the ones passed (the 2nd attempt includes the notice)",
              len(malformed[1]["messages"]) == len(malformed[0]["messages"]) + 1)

print("\n12. A failure in the capture changes nothing and is reported")
original_chunk_record = ct.chunk_record
ct.chunk_record = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    fail_state, fail_sent, _ = run("failure-md", [find("a"), deepen("DAN-012")], "metadata")
finally:
    ct.chunk_record = original_chunk_record
ok_state, ok_sent, _ = run("failure-of", [find("a"), deepen("DAN-012")], "off")
checker.check("same findings and messages as without the capture", functional(fail_state, "failure-md") == functional(ok_state, "failure-of")
              and sent_view(fail_sent, "failure-md") == sent_view(ok_sent, "failure-of"))
checker.check("the record says incomplete and lists the failed stages (type only, no message)",
              fail_state["context_trace"]["status"] == "incomplete"
              and {f["stage"] for f in fail_state["context_trace"]["failures"]} >= {"find_similar_incidents"}
              and all(set(f) == {"stage", "error_type"} for f in fail_state["context_trace"]["failures"]))

print("\n9. Runs in parallel with different modes do not mix")
jobs = [(f"par-{k}", ["off", "metadata", "text"][k % 3]) for k in range(9)]
with ThreadPoolExecutor(max_workers=3) as pool:
    par = list(pool.map(lambda j: (j, run(j[0], [find("a"), deepen("DAN-012")], j[1])), jobs))
checker.check("each run has its own record (or none when off), with its own case id",
              all(("context_trace" not in st) if mode == "off" else st["context_trace"]["ids"]["case"] == token
                  for (token, mode), (st, _, _) in par))

print("\nThe runner writes the record outside git and references it in the row")
from agents.orchestration.experiments import run_research_scenarios as scenarios  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    writer = ct.TraceWriter(tmp, "runner-test")
    FAKE.script("runner", [find("a"), deepen("DAN-012")])
    row = scenarios.run_one({"case": "DAN-012", "round": 1, "symptoms": ["s"], "trigger": None, "input": "concat",
                             "text": "[runner] Storage incident: reads fail."}, "legacy", "metadata", writer, "runner-test")
    line = json.loads(writer.path.read_text().splitlines()[0])
    checker.check("row: reference to the file and line, status complete; file: the record with its ids",
                  row["context_trace"]["line"] == 1 and row["context_trace"]["status"] == "complete"
                  and line["record"]["agent"] == "research" and line["case"] == "DAN-012")
    checker.check("the trace directory protects itself from git", (writer.directory / ".gitignore").read_text().strip().endswith("*"))
FAKE.script("runner-off", [find("a"), deepen("DAN-012")])
row_off = scenarios.run_one({"case": "DAN-012", "round": 1, "symptoms": ["s"], "trigger": None, "input": "concat",
                             "text": "[runner-off] Storage incident: reads fail."})
checker.check("without the option the row has no capture field", "context_trace" not in row_off)

checker.finish()
