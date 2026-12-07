"""Test: the Research agent with the shared LLM configuration (agents/shared/llm_config.py, NVIDIA NIM only), end to end
against a FAKE HTTP server on loopback that plays NIM. Real code under test: agent.llm_with_tools(), agent._call_llm(), the
call log and the trace events. Offline: nothing leaves this machine (run under offline_guard), no real key, no corpus, no
database, no LLM.

Covers: NIM unchanged (same request as the pre-integration client, byte for byte), provider / model / endpoint host /
estimated_cost in the call log and the trace events (null when absent), the key nowhere in the records, no fallback:
LLM_PROVIDER=deepinfra (removed in step 3 of the E7 refactor) or an unknown provider is an error with no request, a provider
error that echoes a key is printed redacted. Until step 3 this suite was test_deepinfra_provider.py and also checked the
DeepInfra path and the whole-pipeline guard; until step 2, the manifests of the historical runners (both at the tag
e7-pre-refactor). The settings functions are checked in agents/shared/tests/test_llm_config.py.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.research.tests.test_nim_provider
"""
import contextlib
import io
import json
import os
import tempfile
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_var, None)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

from langchain_nvidia_ai_endpoints import ChatNVIDIA  # noqa: E402

from agents.research import agent, tools  # noqa: E402
from agents.shared import context_trace as ct  # noqa: E402
from agents.shared import redaction  # noqa: E402
from agents.shared import llm_config as lc  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402
from rag import limite_llm  # noqa: E402

checker = Checker()
limite_llm.LLM_RPM = 10_000
FAKE_NIM, FAKE_DI = "nvapi-FAKENIMKEY0000000000", "FAKE-DEEPINFRA-KEY-123456"  # FAKE_DI: a historical key, still redacted
NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
REQUESTS: list[dict] = []
SCRIPT: deque = deque()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        REQUESTS.append({"method": "POST", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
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
PORT = server.server_address[1]
HOST = f"127.0.0.1:{PORT}"


def answer(message, finish="stop", cost=None):
    usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    if cost is not None:
        usage["estimated_cost"] = cost
    return 200, {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                 "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}], "usage": usage}


TOOL_CALL = {"content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
    "name": "find_similar_incidents", "arguments": json.dumps({"queries": ["disk full"]})}}]}
HISTORY = [SystemMessage("system text"), HumanMessage("synthetic incident text")]

# the configuration of each scenario: a temporary .env for NIM (it points to the fake server) and a clean environment
TMP = Path(tempfile.mkdtemp(prefix="nim_provider_test_"))
(TMP / ".env").write_text(f"NVIDIA_API_KEY={FAKE_NIM}\nNVIDIA_BASE_URL=http://{HOST}/v1\nLLM_MODEL={NIM_MODEL}\n")
CONTROLLED = ("LLM_PROVIDER", "DEEPINFRA_API_KEY", "DEEPINFRA_BASE_URL", "DEEPINFRA_MODEL")
saved_env = {k: os.environ.get(k) for k in CONTROLLED}
saved_state = (lc.ENV_FILE, agent._llm, redaction._secret_values)


def scenario(**environ):
    """A clean environment with only these variables set; the Research client is built again on the next call."""
    for name in CONTROLLED:
        os.environ.pop(name, None)
    os.environ.update(environ)
    agent._llm = None
    redaction._secret_values = None


def call(history=HISTORY):
    """One real agent._call_llm; returns (the log of the call, the request the fake server saw)."""
    before = len(REQUESTS)
    _, info = agent._call_llm(history)
    return info, REQUESTS[-1], len(REQUESTS) - before


try:
    lc.ENV_FILE = TMP / ".env"

    print("NIM (the default): the same request as before")
    scenario()
    SCRIPT.append(answer(TOOL_CALL, finish="tool_calls"))
    info_nim, req_nim, n = call()
    body = req_nim["body"]
    checker.check("one request, to <NVIDIA_BASE_URL>/chat/completions with the NIM key", n == 1 and req_nim["path"] == "/v1/chat/completions"
                  and req_nim["headers"]["authorization"] == f"Bearer {FAKE_NIM}", f"{req_nim['path']} {req_nim['headers'].get('authorization')}")
    checker.check("model, temperature, max_tokens, tools and tool_choice as the agent always sent them",
                  body["model"] == NIM_MODEL and body["temperature"] == agent.TEMPERATURE == 1.0 and body["max_tokens"] == agent.MAX_TOKENS == 4096
                  and [t["function"]["name"] for t in body["tools"]] == [t.name for t in tools.TOOLS] and body["tool_choice"] == "auto")
    checker.check("no reasoning or provider-specific field is added", not ({"reasoning_effort", "chat_template_kwargs"} & set(body)), str(sorted(body)))
    legacy = ChatNVIDIA(model=NIM_MODEL, api_key=FAKE_NIM, base_url=f"http://{HOST}/v1", temperature=agent.TEMPERATURE,
                        max_completion_tokens=agent.MAX_TOKENS, timeout=agent.TIMEOUT).bind_tools(tools.TOOLS, tool_choice="auto")
    SCRIPT.append(answer(TOOL_CALL, finish="tool_calls"))
    legacy.invoke(HISTORY)
    old = REQUESTS[-1]
    same_headers = {k: v for k, v in req_nim["headers"].items() if k not in ("host",)} == {k: v for k, v in old["headers"].items() if k not in ("host",)}
    checker.check("the request is IDENTICAL to the one of the client built the old way (body, path and headers)",
                  req_nim["body"] == old["body"] and req_nim["path"] == old["path"] and same_headers,
                  f"{req_nim['body'] == old['body']} {req_nim['path'] == old['path']} {same_headers}")
    checker.check("the call log: provider nim, the model, the endpoint host, tokens, finish_reason; estimated_cost null (NIM sends none)",
                  (info_nim["provider"], info_nim["model"], info_nim["endpoint_host"]) == ("nim", NIM_MODEL, HOST)
                  and info_nim["usage"]["total_tokens"] == 120 and info_nim["finish_reason"] == "tool_calls"
                  and info_nim["estimated_cost"] is None and info_nim["tool_calls"][0]["name"] == "find_similar_incidents")

    print("\nestimated_cost: kept when a number, null when absent")
    cases = {"absent": None, "zero": 0, "number": 0.5, "text": "n/a", "bool": True, "no token_usage": "skip"}
    got = {}
    for label, value in cases.items():
        meta = {} if value == "skip" else {"token_usage": {"estimated_cost": value}} if value is not None else {"token_usage": {}}
        got[label] = agent._estimated_cost(AIMessage(content="", response_metadata=meta))
    checker.check("a number (including 0) is kept; absent, text, a boolean and a missing token_usage are null",
                  got == {"absent": None, "zero": 0, "number": 0.5, "text": None, "bool": None, "no token_usage": None}, str(got))
    checker.check("a message without response_metadata gives null", agent._estimated_cost(AIMessage(content="")) is None)
    scenario()
    SCRIPT.append(answer({"content": "ok"}, cost=0.00123))
    info_cost, _, _ = call()
    checker.check("an answer that does carry estimated_cost: the number in the log", info_cost["estimated_cost"] == 0.00123)

    print("\nTrace events and the run log")
    cfg = ct.experiment_config("metadata")
    event = agent._llm_call_events(cfg, [(HISTORY, AIMessage(content="ok"), None)], [info_cost], 0, "legacy", ())[0]
    checker.check("the trace event of the call has provider, model, endpoint host and estimated_cost next to the usage",
                  (event["provider"], event["model"], event["endpoint_host"], event["estimated_cost"])
                  == ("nim", NIM_MODEL, HOST, 0.00123) and event["usage"] == info_cost["usage"])
    checker.check("no key in the trace event or in the call log",
                  FAKE_NIM not in json.dumps([event, info_cost, info_nim], default=str))

    print("\nNo fallback")
    scenario(LLM_PROVIDER="deepinfra", DEEPINFRA_API_KEY=FAKE_DI)  # a valid NIM key IS in the .env
    before = len(REQUESTS)
    try:
        agent.llm_with_tools()
        outcome = "no error"
    except ValueError as error:
        outcome = str(error)
    checker.check("LLM_PROVIDER=deepinfra: an error that says it was removed, with NO request sent (not to NIM either), no client built",
                  "no longer supported" in outcome and "no fallback" in outcome and FAKE_NIM not in outcome and FAKE_DI not in outcome
                  and len(REQUESTS) == before and agent._llm is None, outcome)
    scenario(LLM_PROVIDER="somewhere-else")
    try:
        agent.llm_with_tools()
        outcome = "no error"
    except ValueError as error:
        outcome = str(error)
    checker.check("an unknown provider is an error, with no request", "no fallback" in outcome and len(REQUESTS) == before, outcome)

    print("\nA provider error that echoes the key: printed redacted, raised unchanged")
    scenario(DEEPINFRA_API_KEY=FAKE_DI)  # the historical key, exported: still a secret for the redaction
    leak = ConnectionError(f"upstream: invalid credential {FAKE_DI} for https://example.test/v1")
    agent._llm = SimpleNamespace(invoke=lambda history: (_ for _ in ()).throw(leak))
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            agent._call_llm(HISTORY)
        raised = None
    except ConnectionError as error:
        raised = error
    checker.check("the exception is the same object, unchanged (the retries and the 429 recognition see what they always saw)",
                  raised is leak and FAKE_DI in str(raised) and limite_llm.eh_429(Exception("[429] Too Many Requests")))
    checker.check("what the agent prints about the failure has the key removed", "[agent] failed" in out.getvalue()
                  and FAKE_DI not in out.getvalue() and "[REDACTED]" in out.getvalue(), out.getvalue())
    agent._llm = None

    from agents.shared import offline_guard
    checker.check("offline guard: nothing outside this machine was attempted", offline_guard.BLOCKED == [], str(offline_guard.BLOCKED))
finally:
    server.shutdown()
    lc.ENV_FILE, agent._llm, redaction._secret_values = saved_state
    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

checker.finish()
