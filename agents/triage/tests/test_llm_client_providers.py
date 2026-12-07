"""Test: the shared HTTP client (agents/triage/llm.py: Triage, Diagnosis, Reporting) with NIM and DeepInfra, against a FAKE
server on loopback. Offline: nothing leaves this machine (run under offline_guard), no real key, no model call.

Covers: NIM requests byte for byte equal to the pre-integration client; DeepInfra on <base>/chat/completions with its own key
and model and the reasoning switch translated (chat_template_kwargs.enable_thinking=False -> reasoning_effort="none"); no
fallback; Reply(dict) (the metadata is an attribute, never a key: JSON, equality, copies, the history); the capture of tokens,
reasoning tokens, cost, finish reason, times, provider/model/host (null when the provider did not send them); the Diagnosis
agent's per-call, per-round and per-execution totals and its trace; compatibility with fake clients that return a plain dict;
keys never in an error or a record; the manifests (historical settings kept for NIM, provider fields otherwise, the mixed
provider guard only when the two clients differ).

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.triage.tests.test_llm_client_providers
"""
import copy
import json
import os
import pickle
import socket
import tempfile
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_var, None)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

import httpx  # noqa: E402

from agents.triage import agent as triage_agent  # noqa: E402
from agents.triage import llm  # noqa: E402

# Importing the experiment runners below (run_triage_scenarios) wraps triage_agent.call_llm_model with the rate limiter, on
# purpose and for the experiments only; the identity of the production binding is therefore read BEFORE those imports.
TRIAGE_CLIENT_AT_IMPORT = triage_agent.call_llm_model

from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as c4  # noqa: E402
from agents.orchestration.experiments import run_integrated_rag_eval as rie  # noqa: E402
from agents.reporting import llm as reporting_llm  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402
from agents.shared import redaction  # noqa: E402
from agents.shared import llm_config as lc  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402
from rag import limite_llm  # noqa: E402

checker = Checker()
limite_llm.LLM_RPM = 10_000
FAKE_NIM, FAKE_DI = "nvapi-FAKENIMKEY0000000000", "FAKE-DEEPINFRA-KEY-123456"
NIM_MODEL, DI_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/NVIDIA-Nemotron-3.5-Super-VL"
REQUESTS: list[dict] = []
SCRIPT: deque = deque()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        REQUESTS.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "raw": raw,
                         "body": json.loads(raw)})
        status, payload = SCRIPT.popleft() if SCRIPT else (500, {"error": "unscripted"})
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
HOST = f"127.0.0.1:{server.server_address[1]}"


def answer(message, finish="stop", usage="default"):
    """A scripted 200 answer. usage: "default" = 100/20/120; a dict = that usage object; None = no usage at all."""
    body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}]}
    if usage == "default":
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    if usage is not None:
        body["usage"] = usage
    return 200, body


NIM_ENV = {"NVIDIA_API_KEY": FAKE_NIM, "NVIDIA_BASE_URL": f"http://{HOST}/v1", "LLM_MODEL": NIM_MODEL}
DI_ENVIRON = {"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_BASE_URL": f"http://{HOST}/v1/openai",
              "DEEPINFRA_MODEL": DI_MODEL}
CLIENT_NAMES = ("PROVIDER", "API_KEY", "BASE_URL", "MODEL", "CONFIG_ERROR", "WAIT_SECONDS")
saved_client = {name: getattr(llm, name) for name in CLIENT_NAMES}
CONTROLLED = ("LLM_PROVIDER", "DEEPINFRA_API_KEY", "DEEPINFRA_BASE_URL", "DEEPINFRA_MODEL", "NVIDIA_API_KEY")
saved_env = {k: os.environ.get(k) for k in CONTROLLED}
saved_state = (lc.ENV_FILE, redaction._secret_values, diagnosis.chat)
ORIGINAL_CHAT = diagnosis.chat
TMP = Path(tempfile.mkdtemp(prefix="llm_client_providers_test_"))
(TMP / ".env").write_text(f"NVIDIA_API_KEY={FAKE_NIM}\nNVIDIA_BASE_URL=http://{HOST}/v1\nLLM_MODEL={NIM_MODEL}\n")


def use_nim():
    llm.use_config(lc.resolve(env=NIM_ENV, environ={}))


def use_deepinfra(**changes):
    llm.use_config(lc.resolve(env={}, environ={**DI_ENVIRON, **changes}, require_key=False))


def environment(**environ):
    """A clean process environment with only these controlled variables (the research side of the manifests)."""
    for name in CONTROLLED:
        os.environ.pop(name, None)
    os.environ.update(environ)
    redaction._secret_values = None  # the redaction list is read again


def legacy_body(model, messages, tools=None, max_tokens=2048, temperature=None, **options):
    """The request body of the client before the integration (copied from its code, as the reference)."""
    body = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        body["temperature"] = temperature
    body.update(options)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    return body


def sent_once(call):
    """Run the call; return (its result, the one request the server saw)."""
    before = len(REQUESTS)
    result = call()
    assert len(REQUESTS) == before + 1, f"{len(REQUESTS) - before} requests"
    return result, REQUESTS[-1]


def raises(exc, fn):
    try:
        fn()
    except exc as error:
        return True, str(error)
    return False, "no error"


MESSAGES = [{"role": "system", "content": "system text"}, {"role": "user", "content": "synthetic incident text, não ASCII ç"}]
TOOLS = [{"type": "function", "function": {"name": "list_investigations", "description": "d",
                                           "parameters": {"type": "object", "properties": {}}}}]
TOOL_MESSAGE = {"content": None, "tool_calls": [{"id": "call_1", "type": "function",
                                                  "function": {"name": "list_investigations", "arguments": "{}"}}]}
NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}
llm.WAIT_SECONDS = 0  # no waiting between the attempts in the tests

try:
    lc.ENV_FILE = TMP / ".env"
    environment(DEEPINFRA_API_KEY=FAKE_DI, NVIDIA_API_KEY=FAKE_NIM)  # both keys exported: both are redacted

    print("The module keeps its interface")
    checker.check("constants and functions used by the agents, the runners and the tests are still there",
                  all(hasattr(llm, n) for n in ("call_llm_model", "chat", "MODEL", "BASE_URL", "API_KEY", "TIMEOUT", "ATTEMPTS",
                                                "WAIT_SECONDS", "ROOT", "env"))
                  and llm.chat is llm.call_llm_model and llm.ATTEMPTS == 3 and saved_client["WAIT_SECONDS"] == 15
                  and llm.TIMEOUT == httpx.Timeout(15.0, read=300.0))
    checker.check("Triage, Diagnosis and Reporting use this very function",
                  TRIAGE_CLIENT_AT_IMPORT is llm.call_llm_model and diagnosis.chat is llm.call_llm_model
                  and reporting_llm.chat is llm.call_llm_model)

    print("\nNIM: the request is the one of the client before the integration")
    use_nim()
    cases = {"Triage (messages and tools)": dict(tools=TOOLS), "plain call": {},
             "Diagnosis settings": dict(max_tokens=4096, temperature=0, **NO_THINKING),
             "Reporting-like": dict(max_tokens=8192, temperature=0.2, **NO_THINKING),
             "extra option and zero temperature": dict(temperature=0, top_p=0.95), "tools and options": dict(tools=TOOLS, temperature=0.3, top_p=0.9)}
    for label, kwargs in cases.items():
        SCRIPT.append(answer({"content": "ok"}))
        reply, req = sent_once(lambda kwargs=kwargs: llm.call_llm_model(MESSAGES, **kwargs))
        expected = httpx.Request("POST", f"http://{HOST}/v1/chat/completions", json=legacy_body(NIM_MODEL, MESSAGES, **kwargs))
        checker.check(f"{label}: same path, same body bytes, same authorization",
                      req["path"] == "/v1/chat/completions" and req["raw"] == expected.content
                      and req["headers"]["authorization"] == f"Bearer {FAKE_NIM}", f"{req['path']} {req['raw'][:120]}")
    SCRIPT.append(answer({"content": "ok"}))
    _, req = sent_once(lambda: llm.call_llm_model(MESSAGES, max_tokens=4096, temperature=0, **NO_THINKING))
    checker.check("(Diagnosis settings, again) the NIM body has chat_template_kwargs and no reasoning_effort",
                  req["body"]["chat_template_kwargs"] == NO_THINKING["chat_template_kwargs"]
                  and "reasoning_effort" not in req["body"], str(req["body"]))

    print("\nDeepInfra: its endpoint, key and model; the reasoning switch translated")
    use_deepinfra()
    SCRIPT.append(answer(TOOL_MESSAGE, finish="tool_calls"))
    reply, req = sent_once(lambda: llm.call_llm_model(MESSAGES, tools=TOOLS, max_tokens=4096, temperature=0, **NO_THINKING))
    body = req["body"]
    checker.check("one request, to <DEEPINFRA_BASE_URL>/chat/completions, with the DeepInfra key only",
                  req["path"] == "/v1/openai/chat/completions" and req["headers"]["authorization"] == f"Bearer {FAKE_DI}"
                  and FAKE_NIM.encode() not in req["raw"] and FAKE_NIM not in json.dumps(req["headers"]))
    checker.check("model, temperature, max_tokens, messages, tools and tool_choice as for NIM",
                  body["model"] == DI_MODEL and body["temperature"] == 0 and body["max_tokens"] == 4096
                  and body["messages"] == MESSAGES and body["tools"] == TOOLS and body["tool_choice"] == "auto")
    checker.check('chat_template_kwargs.enable_thinking=False becomes reasoning_effort="none" (and chat_template_kwargs is not sent)',
                  body.get("reasoning_effort") == "none" and "chat_template_kwargs" not in body, str(sorted(body)))
    checker.check("the tool call comes back as the model's message", reply == TOOL_MESSAGE | {"role": "assistant"})
    for label, kwargs, expected in (("enable_thinking=True sends nothing about reasoning", {"chat_template_kwargs": {"enable_thinking": True}}, None),
                                    ("no switch, no reasoning field", {}, None),
                                    ("an explicit reasoning_effort wins", {**NO_THINKING, "reasoning_effort": "low"}, "low"),
                                    ("other options are sent as they are", {"top_p": 0.95, **NO_THINKING}, "none")):
        SCRIPT.append(answer({"content": "ok"}))
        _, req = sent_once(lambda kwargs=kwargs: llm.call_llm_model(MESSAGES, **kwargs))
        checker.check(label, req["body"].get("reasoning_effort") == expected and "chat_template_kwargs" not in req["body"]
                      and (req["body"].get("top_p") == 0.95 if "top_p" in kwargs else True), str(req["body"]))
    before = len(REQUESTS)
    ok, message = raises(ValueError, lambda: llm.call_llm_model(MESSAGES, chat_template_kwargs={"enable_thinking": False, "x": 1}))
    checker.check("a chat_template_kwargs without a DeepInfra translation is an error, before any request",
                  ok and len(REQUESTS) == before and "enable_thinking" in message, message)
    callers_options = {"chat_template_kwargs": {"enable_thinking": False}}
    use_deepinfra()
    SCRIPT.append(answer({"content": "ok"}))
    llm.call_llm_model(MESSAGES, **callers_options)
    checker.check("the caller's options are not modified by the translation", callers_options == NO_THINKING)

    print("\nReply(dict): the message is the dict, the metadata an attribute")
    use_nim()
    message = {"role": "assistant", "content": "the answer", "reasoning_content": "thought"}
    SCRIPT.append(answer({"content": "the answer", "reasoning_content": "thought"}, finish="stop",
                         usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                                "completion_tokens_details": {"reasoning_tokens": 7}, "estimated_cost": 0.00123}))
    reply, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    checker.check("a Reply is a dict equal to the plain message, with exactly its keys (no metadata key)",
                  type(reply) is llm.Reply and isinstance(reply, dict) and reply == message and set(reply) == set(message)
                  and "meta" not in reply and dict(reply) == message and type(dict(reply)) is dict)
    checker.check("json.dumps of the reply and of a history that holds it are those of the plain message",
                  json.dumps(reply) == json.dumps(message) and json.dumps([*MESSAGES, reply]) == json.dumps([*MESSAGES, message]))
    history = list(MESSAGES)
    history.append(reply)
    checker.check("it can go into the messages history, and the next request carries only the message",
                  history[-1] is reply and json.loads(json.dumps(history))[-1] == message)
    clone, deep, pick = copy.copy(reply), copy.deepcopy(reply), pickle.loads(pickle.dumps(reply))
    checker.check("copy, deepcopy and pickle keep the message and the metadata",
                  all(type(c) is llm.Reply and c == message and c.meta == reply.meta for c in (clone, deep, pick)) and deep.meta is not reply.meta)
    checker.check("a hand-built Reply without metadata has meta None; a plain dict has no metadata (call_meta is None)",
                  llm.Reply(message).meta is None and llm.call_meta(llm.Reply(message)) is None and llm.call_meta(message) is None
                  and llm.call_meta(reply) is reply.meta)

    print("\nMetadata of one call")
    m = reply.meta
    checker.check("tokens in, out and total, reasoning tokens, estimated cost and finish reason as the provider sent them",
                  (m["input_tokens"], m["output_tokens"], m["total_tokens"], m["reasoning_tokens"], m["estimated_cost"], m["finish_reason"])
                  == (100, 20, 120, 7, 0.00123, "stop")
                  and m["usage"] == {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}, str(m))
    checker.check("provider, model and endpoint host (labels), time of the request and of the call, attempts",
                  (m["provider"], m["model"], m["endpoint_host"]) == ("nim", NIM_MODEL, HOST) and m["attempts"] == 1
                  and isinstance(m["seconds"], float) and 0 <= m["seconds"] <= m["total_seconds"], str(m))
    checker.check("the metadata holds no key and no URL", FAKE_NIM not in json.dumps(m) and "http" not in json.dumps(m))
    SCRIPT.append(answer({"content": "x"}, usage=None))
    r_none, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    SCRIPT.append(answer({"content": "x"}, usage={"total_tokens": 9}))
    r_part, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    SCRIPT.append(answer({"content": "x"}, finish="a long and odd reason with spaces", usage={
        "prompt_tokens": True, "completion_tokens": -3, "total_tokens": "12", "estimated_cost": "free"}))
    r_bad, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    unknown = ("usage", "input_tokens", "output_tokens", "total_tokens", "reasoning_tokens", "estimated_cost")
    checker.check("an answer without usage: every count is null (never zero), the finish reason and the times are still there",
                  all(r_none.meta[k] is None for k in unknown) and r_none.meta["finish_reason"] == "stop" and r_none.meta["seconds"] >= 0)
    checker.check("an answer with only the total: the other counts stay null",
                  r_part.meta["total_tokens"] == 9 and all(r_part.meta[k] is None for k in unknown[1:3] + unknown[4:])
                  and r_part.meta["usage"] == {"input_tokens": None, "output_tokens": None, "total_tokens": 9})
    checker.check("values that are not counts or numbers (bool, negative, text), and a finish reason that is not a plain word, are null",
                  all(r_bad.meta[k] is None for k in unknown[1:]) and r_bad.meta["finish_reason"] is None, str(r_bad.meta))
    SCRIPT.extend([(500, {"error": "busy"}), (429, {"error": "slow down"}), answer({"content": "after retries"})])
    before = len(REQUESTS)
    r_retry = llm.call_llm_model(MESSAGES)
    checker.check("retries as before (500 then 429 then 200: 3 requests); the metadata says 3 attempts",
                  len(REQUESTS) - before == 3 and r_retry["content"] == "after retries" and r_retry.meta["attempts"] == 3)
    SCRIPT.append((401, {"error": "bad key"}))
    before = len(REQUESTS)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a 401 stops at once (one request) with the HTTP status in the error", ok and len(REQUESTS) - before == 1 and "HTTP 401" in message, message)
    SCRIPT.extend([(500, {})] * 3)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("three failures end with the same error as before", ok and "failed 3 times" in message, message)
    use_deepinfra()
    SCRIPT.append(answer({"content": "x"}, usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "estimated_cost": 0.0004}))
    r_di, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    checker.check("DeepInfra: provider, model, host and cost in the metadata",
                  (r_di.meta["provider"], r_di.meta["model"], r_di.meta["endpoint_host"], r_di.meta["estimated_cost"])
                  == ("deepinfra", DI_MODEL, HOST, 0.0004) and r_di.meta["reasoning_tokens"] is None)

    print("\nTotals: known and unavailable consumption are told apart")
    a = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "reasoning_tokens": 7, "estimated_cost": 0.001, "seconds": 1.0}
    b = {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60, "reasoning_tokens": 3, "estimated_cost": 0.002, "seconds": 2.0}
    both = llm.summarize_calls([a, b])
    checker.check("every call known: totals are sums",
                  both["calls"] == 2 and both["calls_without_metadata"] == 0 and both["total_tokens"]["total"] == 180
                  and both["reasoning_tokens"]["total"] == 10 and abs(both["estimated_cost"]["total"] - 0.003) < 1e-12
                  and both["input_tokens"]["calls_unknown"] == 0)
    mixed = llm.summarize_calls([a, None, {**b, "estimated_cost": None}])
    checker.check("a call without metadata or without a value: the total is null, the known part is still reported",
                  mixed["calls"] == 3 and mixed["calls_with_metadata"] == 2 and mixed["calls_without_metadata"] == 1
                  and mixed["total_tokens"] == {"total": None, "known": 180, "calls_known": 2, "calls_unknown": 1}
                  and mixed["estimated_cost"]["total"] is None and mixed["estimated_cost"]["known"] == 0.001)
    empty, nothing = llm.summarize_calls([]), llm.summarize_calls([None, None])
    checker.check("no call, or no metadata at all: null, never zero",
                  empty["calls"] == 0 and nothing["calls"] == 2 and nothing["calls_without_metadata"] == 2
                  and all(x[f]["total"] is None and x[f]["known"] is None for x in (empty, nothing) for f in llm.USAGE_FIELDS))

    print("\nThe Diagnosis agent: calls, rounds and traces")
    FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "diagnosis" / "tests" / "fixtures" / "findings_text_reference.json").read_text())
    FINDINGS = FIXTURE["global_limit"]["findings"]
    VALID = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-020"], "matches": "m", "differs": "d", "same_trigger": "yes",
                                        "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}],
                        "gaps": ["g"], "search_request": "s", "questions_for_analyst": []})
    INVALID = "this is not JSON"
    U1 = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120, "completion_tokens_details": {"reasoning_tokens": 7},
          "estimated_cost": 0.001}
    U2 = {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60, "completion_tokens_details": {"reasoning_tokens": 3},
          "estimated_cost": 0.002}

    def run_diagnosis(trace="off", telemetry=True):
        out, tel = {}, {}
        kwargs = {}
        if trace != "off":
            kwargs.update(trace_config=ct.experiment_config(trace, allow_text=True, case="X", agent="diagnosis"), trace_out=out)
        if telemetry:
            kwargs["telemetry_out"] = tel
        result, messages = diagnosis.run_agent("Current incident.", {"affected_service": "db"}, FINDINGS, 1, 3, [], **kwargs)
        return result, messages, out, tel

    use_nim()
    diagnosis.chat = ORIGINAL_CHAT
    sent_fake = []

    def fake_dict_chat(messages, **kw):
        sent_fake.append(json.dumps(messages))
        return {"role": "assistant", "content": [INVALID, VALID][len(sent_fake) - 1]}

    diagnosis.chat = fake_dict_chat
    plain = run_diagnosis("metadata")
    diagnosis.chat = ORIGINAL_CHAT
    SCRIPT.extend([answer({"content": INVALID}, usage=U1), answer({"content": VALID}, finish="stop", usage=U2)])
    before = len(REQUESTS)
    real = run_diagnosis("metadata")
    checker.check("an invalid answer costs a second call, and both are recorded (2 requests, 2 entries)",
                  len(REQUESTS) - before == 2 and len(real[3]["llm_calls"]) == 2 and real[3]["usage"]["calls"] == 2)
    checker.check("the functional result is the same with a real Reply and with a fake plain dict: result, history and messages sent",
                  real[0].model_dump() == plain[0].model_dump() and real[1] == plain[1]
                  and [json.dumps(r["body"]["messages"]) for r in REQUESTS[before:]] == sent_fake)
    u = real[3]["usage"]
    checker.check("totals of the round: tokens, reasoning tokens and cost, all known",
                  u["input_tokens"]["total"] == 150 and u["output_tokens"]["total"] == 30 and u["total_tokens"]["total"] == 180
                  and u["reasoning_tokens"]["total"] == 10 and abs(u["estimated_cost"]["total"] - 0.003) < 1e-12
                  and u["calls_without_metadata"] == 0)
    turns = real[2]["turns"]
    checker.check("the trace of each turn carries that call's usage, finish reason, reasoning tokens, cost, provider and host (reusing the "
                  "existing fields), and the totals",
                  [t["usage"]["total_tokens"] for t in turns] == [120, 60] and [t["reasoning_tokens"] for t in turns] == [7, 3]
                  and [t["estimated_cost"] for t in turns] == [0.001, 0.002] and all(t["finish_reason"] == "stop" for t in turns)
                  and all((t["provider"], t["endpoint_host"]) == ("nim", HOST) for t in turns)
                  and real[2]["usage_total"]["total_tokens"]["total"] == 180 and real[2]["status"] == "complete")
    checker.check("a fake client without metadata: the trace keeps null usage with the old note, and the totals are unknown",
                  all(t["usage"] is None and "call_llm_model" in t["usage_note"] for t in plain[2]["turns"])
                  and plain[3]["usage"]["calls_without_metadata"] == 2 and plain[3]["usage"]["total_tokens"]["total"] is None
                  and plain[3]["llm_calls"] == [None, None])
    SCRIPT.extend([answer({"content": INVALID}, usage=U1), answer({"content": VALID}, usage=None)])
    partial = run_diagnosis()
    p = partial[3]["usage"]
    checker.check("a call without usage: the round total is unknown (null) but the known consumption is kept",
                  p["total_tokens"] == {"total": None, "known": 120, "calls_known": 1, "calls_unknown": 1})
    SCRIPT.extend([answer({"content": INVALID}, usage=U1), answer({"content": VALID}, usage=U2)])
    silent = run_diagnosis(telemetry=False)
    checker.check("without trace_config the telemetry is still filled (and nothing is traced); without telemetry_out the result is the same",
                  partial[2] == {} and partial[3]["usage"]["calls"] == 2 and silent[3] == {} and silent[0].model_dump() == real[0].model_dump()
                  and silent[1] == real[1])
    SCRIPT.extend([answer({"content": INVALID}, usage=U1) for _ in range(3)])
    tel_failed = {}
    ok, _ = raises(RuntimeError, lambda: diagnosis.run_agent("Current incident.", {"affected_service": "db"}, FINDINGS, 1, 3, [],
                                                            telemetry_out=tel_failed))
    checker.check("a round that fails after 3 invalid answers still records its 3 calls",
                  ok and tel_failed["usage"]["calls"] == 3 and tel_failed["usage"]["total_tokens"]["total"] == 360)
    SCRIPT.extend([answer({"content": INVALID}, usage=U1), answer({"content": VALID}, usage=U2)])
    original_summarize = diagnosis.summarize_calls
    diagnosis.summarize_calls = lambda metas: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        broken = run_diagnosis("metadata")
    finally:
        diagnosis.summarize_calls = original_summarize
    checker.check("a failure of the telemetry changes nothing (same result and history, the capture is still complete)",
                  broken[0].model_dump() == real[0].model_dump() and broken[1] == real[1] and broken[2]["status"] == "complete")
    mix_replies = iter([llm.Reply({"role": "assistant", "content": INVALID}, {**a, "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}, "provider": "nim"}),
                        {"role": "assistant", "content": VALID}])
    diagnosis.chat = lambda messages, **kw: next(mix_replies)
    mixed_run = run_diagnosis("metadata")
    diagnosis.chat = ORIGINAL_CHAT
    checker.check("one reply with metadata and one plain dict: both work, the total is unknown and the known part is that of the first",
                  mixed_run[3]["usage"]["total_tokens"] == {"total": None, "known": 120, "calls_known": 1, "calls_unknown": 1}
                  and [t["usage"] is None for t in mixed_run[2]["turns"]] == [False, True])

    print("\nDiagnosis on DeepInfra")
    use_deepinfra()
    SCRIPT.extend([answer({"content": VALID}, usage=U1)])
    before = len(REQUESTS)
    di_run = run_diagnosis()
    req = REQUESTS[before]
    checker.check("the Diagnosis agent's real options go out as reasoning_effort none, temperature 0, 4096 tokens, on the DeepInfra path",
                  req["path"] == "/v1/openai/chat/completions" and req["body"]["reasoning_effort"] == "none"
                  and "chat_template_kwargs" not in req["body"] and req["body"]["temperature"] == diagnosis.TEMPERATURE == 0
                  and req["body"]["max_tokens"] == diagnosis.MAX_TOKENS == 4096 and req["body"]["model"] == DI_MODEL
                  and di_run[0].model_dump() == real[0].model_dump())
    checker.check("the call is recorded as DeepInfra", di_run[3]["llm_calls"][0]["provider"] == "deepinfra"
                  and di_run[3]["llm_calls"][0]["endpoint_host"] == HOST)

    print("\nSecurity: no fallback, and no key in an error or a record")
    use_deepinfra(DEEPINFRA_API_KEY="")
    before = len(REQUESTS)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("DeepInfra without its key: an error that names the variable, no request, and the NIM key is not used",
                  ok and "DEEPINFRA_API_KEY" in message and len(REQUESTS) == before and FAKE_NIM not in message and llm.API_KEY in (None, ""), message)
    llm.CONFIG_ERROR = "ValueError: unknown LLM_PROVIDER"
    llm.API_KEY = FAKE_NIM
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a configuration that could not be read makes the call fail, with a key at hand and without a request (no fallback)",
                  ok and "no fallback" in message and len(REQUESTS) == before and FAKE_NIM not in message, message)
    os.environ["LLM_PROVIDER"] = FAKE_DI  # a key pasted into the provider setting by mistake
    config, error = llm._load_config()
    del os.environ["LLM_PROVIDER"]
    checker.check("an unreadable provider setting is reported without repeating it, and does not break the import",
                  config is None and error and FAKE_DI not in error, str(error))
    use_deepinfra()
    SCRIPT.append((400, {"error": {"message": f"invalid credential {FAKE_DI} and {FAKE_NIM}"}}))
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a provider error that echoes the keys is raised with them removed",
                  ok and "HTTP 400" in message and FAKE_DI not in message and FAKE_NIM not in message and "[REDACTED]" in message, message)
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    closed_port = free.getsockname()[1]
    free.close()
    use_deepinfra(DEEPINFRA_BASE_URL=f"http://127.0.0.1:{closed_port}/v1/openai")
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a network failure is retried and reported without the keys", ok and "failed 3 times" in message
                  and FAKE_DI not in message and FAKE_NIM not in message, message)
    use_deepinfra()
    records = json.dumps([llm.public(), llm.manifest_fields(), real[2], real[3], di_run[3], r_di.meta], default=str)
    checker.check("provider records (public, manifest fields, traces, telemetry) hold no key", FAKE_DI not in records and FAKE_NIM not in records)
    checker.check("llm.public() and manifest_fields(): NIM has no manifest fields, DeepInfra has provider, model and host",
                  (use_nim() or llm.manifest_fields()) == {} and llm.public() == {"provider": "nim", "model": NIM_MODEL, "endpoint_host": HOST}
                  and (use_deepinfra() or llm.manifest_fields()) == {"provider": "deepinfra", "model": DI_MODEL, "endpoint_host": HOST})
    hostile = lc.LLMConfig(provider="deepinfra", base_url=f"http://{HOST}/v1", model=f"free text {FAKE_DI}", api_key=FAKE_DI)
    llm.use_config(hostile)
    pub = llm.public()
    checker.check("a hostile model value is recorded as hash and size, never as the text or the key",
                  isinstance(pub["model"], dict) and set(pub["model"]) == {"sha256", "chars"} and FAKE_DI not in json.dumps(pub))

    print("\nManifests")
    stored_4b2 = json.loads((rie.RESULTS / "causal_diagnosis_4b2_2026-12-02.manifest.json").read_text())
    stored_rie = rie.read_manifest("integrated_rag_eval_2026-12-02")
    use_nim()
    environment()
    nim_settings = rie.settings()
    checker.check("pure NIM: no provider block, and the Diagnosis settings keep exactly the historical keys",
                  rie.provider_split() is None and "providers" not in nim_settings
                  and list(nim_settings["diagnosis"]) == list(stored_rie["settings"]["diagnosis"]))
    checker.check("pure NIM: the 4B.2 settings are exactly those of its historical manifest (so its hashes are unchanged)",
                  c4.settings() == stored_4b2["settings"], f"{c4.settings()} {stored_4b2['settings']}")
    checker.check("the historical manifest is read as before and its settings hash still matches its settings",
                  stored_rie["settings_sha256"] == rie.sha(json.dumps(stored_rie["settings"], sort_keys=True, default=str))
                  and "providers" not in stored_rie["settings"] and rie.providers_note({"settings": nim_settings}) == {})
    environment(**DI_ENVIRON)
    use_deepinfra()
    split_settings = rie.settings()
    split = split_settings["providers"]
    checker.check("both clients on DeepInfra: each agent is identified, and it is not mixed",
                  split["mixed"] is False and split["research"] == {"provider": "deepinfra", "model": DI_MODEL, "endpoint_host": HOST}
                  and split["diagnosis"] == {"provider": "deepinfra", "model": DI_MODEL, "endpoint_host": HOST}
                  and split_settings["diagnosis"]["provider"] == "deepinfra" and split_settings["research"]["provider"] == "deepinfra")
    checker.check("the settings hash differs from the NIM one, and the 4B.2 settings carry the provider",
                  rie.sha(json.dumps(split_settings, sort_keys=True, default=str)) != rie.sha(json.dumps(nim_settings, sort_keys=True, default=str))
                  and c4.settings()["provider"] == "deepinfra" and c4.settings()["endpoint_host"] == HOST)
    checker.check("same provider on both sides: the guard lets the run go, and a dry run says nothing about blocking",
                  lc.ensure_whole_pipeline_supported() is None and "real_run" not in rie.providers_note({"settings": split_settings})
                  and rie.providers_note({"settings": split_settings})["providers"]["mixed"] is False)
    use_nim()
    ok, message = raises(RuntimeError, lc.ensure_whole_pipeline_supported)
    mixed_settings = rie.settings()
    checker.check("Research on DeepInfra and the Diagnosis client on NIM: mixed, blocked, and the message repeats no value",
                  ok and "mixed run" in message and FAKE_DI not in message and "https://" not in message and mixed_settings["providers"]["mixed"] is True
                  and rie.providers_note({"settings": mixed_settings})["real_run"].startswith("blocked"), message)
    environment()
    use_deepinfra()
    ok, message = raises(RuntimeError, lc.ensure_whole_pipeline_supported)
    checker.check("Research on NIM and the Diagnosis client on DeepInfra: mixed too", ok and "mixed run" in message
                  and rie.settings()["providers"]["mixed"] is True)
    use_nim()
    checker.check("pure NIM again: the guard does nothing", lc.ensure_whole_pipeline_supported() is None)

    from agents.shared import offline_guard
    checker.check("offline guard: nothing outside this machine was attempted", offline_guard.BLOCKED == [], str(offline_guard.BLOCKED))
finally:
    server.shutdown()
    for name, value in saved_client.items():
        setattr(llm, name, value)
    lc.ENV_FILE, redaction._secret_values, diagnosis.chat = saved_state
    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

checker.finish()
