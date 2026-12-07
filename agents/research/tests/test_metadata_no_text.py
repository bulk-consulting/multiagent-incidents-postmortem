"""Test: metadata capture has no free text from the corpus or the model, in the Research and Diagnosis records.

The fakes put recognizable free text everywhere the model or the corpus can write: queries, why, an incident id that
is not an id, an invalid tool call (name and arguments), section titles, summaries, passages, answers, a rejected
Diagnosis answer and its validation error. Every string of the metadata record must be a hash, an id, an enum-like
token without spaces, or one of the fixed notes of the code. In text mode the same texts are there, redacted.
No LLM, no database.

Run from the repository root:
    python -m agents.research.tests.test_metadata_no_text
"""
import json
import os
import re

from langchain_core.messages import AIMessage

from agents.diagnosis import agent as diagnosis
from agents.research import agent, tools
from agents.shared import context_trace as ct
from agents.shared import redaction
from agents.shared import llm_config
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
MARK = "zqx"  # every free text of the fakes contains it; ids, enums and hashes never do
SECRET = "nvapi-FAKEFAKEFAKE0000000000"


def chunk(pm, n, sim, section):
    content = f"{MARK} corpus passage {n} of {pm}: the volume filled up. " * 6
    return {"secao": f"{MARK} heading {n}", "content": content, "similaridade": sim, "chunk_id": f"{pm}-{n:03d}",
            "conteudo_original": f"Company: {MARK} Co | Title: {MARK} title\n\n{content}"}


def fake_buscar(query, n_docs, n_trechos, excluir=None):
    out = []
    for n in range(1, 25):
        pm = f"DAN-{n:03d}"
        if pm in (excluir or []):
            continue
        sim = round(0.8 - n / 100, 6)
        out.append({"post_mortem_id": pm, "company": f"{MARK} company {n}", "title": f"{MARK} title {n}", "url": None,
                    "resumo": f"{MARK} summary {n}: disk full on the primary. " * 2,
                    "melhor_chunk": {"tipo": "texto", **chunk(pm, 1, sim, "best")}, "similaridade": sim,
                    "detalhes": [chunk(pm, 2, round(sim - 0.01, 6), "similar")][:n_trechos]})
        if len(out) == n_docs:
            break
    return out


def fake_buscar_no_post_mortem(pm, query, n):
    return [chunk(pm, 10 + k, round(0.7 - k / 100, 6), "deep") for k in range(min(n, 4))]


tools.busca.buscar = fake_buscar
tools.busca.buscar_no_post_mortem = fake_buscar_no_post_mortem


class FakeLLM:
    def __init__(self):
        self.n = 0

    def invoke(self, history, **kw):
        self.n += 1
        if self.n == 1:
            return AIMessage("", tool_calls=[{"name": "find_similar_incidents", "id": "call-1", "type": "tool_call",
                                              "args": {"queries": [f"{MARK} query one", f"{MARK} query two"]}}],
                             invalid_tool_calls=[{"name": f"{MARK} not a tool name", "args": f"{MARK} broken args",
                                                  "id": "call-x", "error": f"{MARK} parse error", "type": "invalid_tool_call"}])
        if self.n == 2:
            return AIMessage("", tool_calls=[{"name": "search_inside_incidents", "id": "call-2", "type": "tool_call", "args": {
                "searches": [{"post_mortem_id": "DAN-001", "query": f"{MARK} deep query", "why": f"{MARK} because"},
                             {"post_mortem_id": f"{MARK} the storage one", "query": f"{MARK} q", "why": f"{MARK} w"}]}}])
        return AIMessage(f"{MARK} final words {SECRET}")


VALID = json.dumps({"hypotheses": [{"cause": f"{MARK} cause", "based_on": ["DAN-001"], "matches": f"{MARK} m",
                                    "differs": f"{MARK} d", "same_trigger": "yes", "same_component": "yes",
                                    "same_mechanism": "yes", "confidence": "medium"}],
                    "gaps": [f"{MARK} gap"], "search_request": f"{MARK} request", "questions_for_analyst": []})
# fixed notes written by the code (not corpus or model text)
NOTES = {"messages passed to the LangChain client, before its serialization",
         "the candidates go into the first message of the round (see llm_calls)",
         "messages passed to call_llm_model, before the HTTP request",
         "HTTP retries inside call_llm_model and waits of rag/limite_llm are not visible here", diagnosis.TOKENS_NOTE}


def run(mode):
    agent.llm_with_tools = lambda fake=FakeLLM(): fake
    cfg = ct.experiment_config(mode, allow_text=True, run_id="r", case="DAN-001", agent="research", research_round=1)
    description = f"{MARK} description of the incident {SECRET}"
    state = agent.run_agent(description, [f"{MARK} symptom"], trace_config=cfg)
    answers = [f"{MARK} not JSON at all", VALID]
    diagnosis.chat = lambda messages, **kw: {"role": "assistant", "content": answers.pop(0)}
    out = {}
    diagnosis.run_agent(description, {"affected_service": f"{MARK} service"}, state["findings"], 1, 3, [],
                        trace_config=ct.experiment_config(mode, allow_text=True, agent="diagnosis"), trace_out=out)
    return state["context_trace"], out


def strings(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from strings(v, f"{path}.{k}")
    elif isinstance(value, list):
        for v in value:
            yield from strings(v, path + "[]")
    elif isinstance(value, str):
        yield path, value


# The one string with a "/" that a record may carry: the model name of the call log. It comes from the configuration (llm_config),
# not from the model's answers, and it is allowed ONLY at this path and ONLY when it equals the configured value.
CONFIGURED_MODEL = llm_config.public_settings()["model"]
MODEL_PATH = ".llm_calls[].model"


def allowed(text, path=""):
    return (re.fullmatch(r"[0-9a-f]{20}|[0-9a-f]{64}", text) or re.fullmatch(r"[A-Za-z0-9_.:|\-]{0,64}", text)
            or text in NOTES or re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:]+", text)
            or (path == MODEL_PATH and text == CONFIGURED_MODEL))


research, diag = run("metadata")
print("Metadata: no free text")
for name, record in (("research", research), ("diagnosis", diag)):
    raw = json.dumps(record, ensure_ascii=False)
    checker.check(f"{name}: the record is complete", record.get("status") == "complete")
    checker.check(f"{name}: no free text of the fakes anywhere (queries, why, ids, tool names, sections, passages, answers, errors)",
                  MARK not in raw)
    checker.check(f"{name}: no secret and no 'text' field", SECRET not in raw and '"text":' not in raw)
    leftovers = sorted({(p, s[:50]) for p, s in strings(record) if not allowed(s, p)})
    checker.check(f"{name}: every string is a hash, an id, an enum-like token or a fixed note", not leftovers)
    for p, s in leftovers[:10]:
        print(f"      left: {p} = {s!r}")
ignored = [r for e in research["tool_results"] for r in e.get("requests") or [] if not r.get("accepted")]
checker.check("the incident 'id' invented by the model is recorded as hash and size (the real id DAN-001 stays an id)",
              ignored and isinstance(ignored[0]["post_mortem_id"], dict) and ignored[0]["post_mortem_id"]["sha256"]
              and any(r.get("post_mortem_id") == "DAN-001" for e in research["tool_results"] for r in e.get("requests") or []))
invalid = [c for call in research["llm_calls"] for c in call["response"].get("invalid_tool_calls", [])]
checker.check("an invalid tool call: name, arguments and error as hash and size",
              invalid and all(isinstance(invalid[0][k], dict) and invalid[0][k]["sha256"] for k in ("name", "args", "error")))
sections = [p["section"] for e in research["tool_results"] for s in e.get("sources") or [] for r in s["results"] for p in r["passages"]]
checker.check("section titles of the chunks: hash and size", sections and all(set(x) == {"sha256", "chars"} for x in sections))
checker.check("the Diagnosis validation error message: hash and size, with the error type",
              diag["turns"][0]["validation"]["error_type"] and set(diag["turns"][0]["validation"]["message"]) == {"sha256", "chars"})

print("\nConfiguration labels (provider, model, endpoint host): from the configuration, never free text")
calls = research["llm_calls"]
checker.check("every call carries the configured provider, model and endpoint host, as they are",
              calls and all((c["provider"], c["model"], c["endpoint_host"])
                            == tuple(llm_config.public_settings()[k] for k in ("provider", "model", "endpoint_host")) for c in calls))
checker.check("an arbitrary string with a '/' is NOT allowed by the check at any other path, or at the model path with another value",
              not allowed("some/other-model", MODEL_PATH) and not allowed(CONFIGURED_MODEL, ".llm_calls[].provider")
              and not allowed(f"{MARK}/free text", MODEL_PATH))
real_settings, real_secrets = llm_config.public_settings, redaction._secret_values
saved_key = os.environ.get("DEEPINFRA_API_KEY")
try:
    KEY = "FAKE-DEEPINFRA-KEY-123456"
    hostile = {
        "free text, a secret and a URL with credentials": {
            "provider": f"{MARK} not a provider", "model": f"{MARK} model with spaces {SECRET}",
            "endpoint_host": f"https://user:{SECRET}@evil.example/{MARK}"},
        "a model name that is the exported key": {"provider": "deepinfra", "model": KEY, "endpoint_host": "api.deepinfra.com"},
    }
    for label, settings in hostile.items():
        os.environ["DEEPINFRA_API_KEY"], redaction._secret_values = KEY, None
        llm_config.public_settings = lambda settings=settings: settings
        hostile_research, _ = run("metadata")
        raw_h = json.dumps(hostile_research, ensure_ascii=False)
        calls_h = hostile_research["llm_calls"]
        checker.check(f"{label}: neither the text, the secret nor the key is in the record", MARK not in raw_h and SECRET not in raw_h and KEY not in raw_h)
        checker.check(f"{label}: each unsafe value is recorded as its hash and size only",
                      calls_h and all(isinstance(c[k], dict) and set(c[k]) == {"sha256", "chars"}
                                      for c in calls_h for k in (("provider", "model", "endpoint_host") if label.startswith("free")
                                                                 else ("model",))))
        checker.check(f"{label}: the leftovers check still passes (no unexpected string anywhere)",
                      not [(p, s[:40]) for p, s in strings(hostile_research) if not allowed(s, p)])
    llm_config.public_settings = lambda: (_ for _ in ()).throw(RuntimeError("unreadable configuration"))
    broken, _ = run("metadata")
    checker.check("an unreadable configuration is recorded as unknown (null) and does not break the call",
                  broken["llm_calls"] and all((c["provider"], c["model"], c["endpoint_host"]) == (None, None, None) for c in broken["llm_calls"]))
finally:
    llm_config.public_settings, redaction._secret_values = real_settings, real_secrets
    if saved_key is None:
        os.environ.pop("DEEPINFRA_API_KEY", None)
    else:
        os.environ["DEEPINFRA_API_KEY"] = saved_key

research_text, diag_text = run("text")
print("\nText mode: the texts are there, redacted")
raw = json.dumps([research_text, diag_text], ensure_ascii=False)
checker.check("the free texts are recorded", f"{MARK} heading" in raw and f"{MARK} because" in raw and f"{MARK} the storage one" in raw
              and f"{MARK} not JSON at all" in raw)
checker.check("the secret is redacted everywhere", SECRET not in raw and "[REDACTED]" in raw)
text_sections = [p["section"] for e in research_text["tool_results"] for s in e.get("sources") or [] for r in s["results"] for p in r["passages"]]
checker.check("section titles in text mode: the (redacted) text with its hash", all(x["text"].startswith(MARK) and x["sha256"] for x in text_sections))

checker.finish()
