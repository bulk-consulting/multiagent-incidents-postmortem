"""Test: the shared HTTP client (agents/shared/llm_client.py: Triage, Diagnosis, Reporting) with NVIDIA NIM, against a FAKE
server on loopback. Offline: nothing leaves this machine (run under offline_guard), no real key, no model call.

Covers: NIM requests byte for byte equal to the pre-integration client; the reply is the model's message as a plain dict;
the retries and the errors; the Diagnosis agent through the client (retries of invalid answers, the same result as with a
fake client that returns a plain dict); keys never in an error; no fallback: a missing key, an unreadable configuration or
LLM_PROVIDER=deepinfra (removed in step 3 of the E7 refactor) make the call fail before any request, and the import does
not break. The waits between the retries are in test_llm_retry_policy.py (simulated clock).

Until step 6 of the E7 refactor this suite was agents/triage/tests/test_llm_client_providers.py, the client was
agents/triage/llm.py, and the suite also checked the call metadata (Reply.meta, call_meta, summarize_calls, public()); until
step 4 the Diagnosis telemetry and trace; until step 3 the DeepInfra path; until step 2 the manifests of the historical
runners (all at the tag e7-pre-refactor).

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_llm_client
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_var, None)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

import httpx  # noqa: E402

from agents.shared import llm_client as llm  # noqa: E402
from agents.triage import agent as triage_agent  # noqa: E402

# The identity of the production binding, read before anything else is imported (the historical runners, removed in step 2 of
# the E7 refactor, wrapped triage_agent.call_llm_model on import; nothing in this branch does).
TRIAGE_CLIENT_AT_IMPORT = triage_agent.call_llm_model

from agents.diagnosis import agent as diagnosis  # noqa: E402
from agents.reporting import agent as reporting_agent  # noqa: E402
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
CLIENT_NAMES = ("API_KEY", "BASE_URL", "MODEL", "CONFIG_ERROR", "WAIT_SECONDS")
saved_client = {name: getattr(llm, name) for name in CLIENT_NAMES}
CONTROLLED = ("LLM_PROVIDER", "DEEPINFRA_API_KEY", "DEEPINFRA_BASE_URL", "DEEPINFRA_MODEL", "NVIDIA_API_KEY")
saved_env = {k: os.environ.get(k) for k in CONTROLLED}
saved_state = (lc.ENV_FILE, redaction._secret_values, diagnosis.call_llm_model)
ORIGINAL_CALL = diagnosis.call_llm_model
TMP = Path(tempfile.mkdtemp(prefix="llm_client_providers_test_"))
(TMP / ".env").write_text(f"NVIDIA_API_KEY={FAKE_NIM}\nNVIDIA_BASE_URL=http://{HOST}/v1\nLLM_MODEL={NIM_MODEL}\n")


def use_nim(**changes):
    """Point the client at the fake server: the constants it reads at import, from a NIM configuration."""
    config = lc.resolve(env={**NIM_ENV, **changes}, environ={}, require_key=False)
    llm.API_KEY, llm.BASE_URL, llm.MODEL, llm.CONFIG_ERROR = config.api_key, config.base_url, config.model, None


def environment(**environ):
    """A clean process environment with only these controlled variables."""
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
    checker.check("the constants and the function used by the agents and the tests are there",
                  all(hasattr(llm, n) for n in ("call_llm_model", "MODEL", "BASE_URL", "API_KEY", "TIMEOUT", "ATTEMPTS",
                                                "WAIT_SECONDS", "ROOT", "env"))
                  and llm.ATTEMPTS == 3 and saved_client["WAIT_SECONDS"] == 15 and llm.TIMEOUT == httpx.Timeout(15.0, read=300.0))
    checker.check("the call metadata and the old alias are gone (Reply, call_meta, summarize_calls, public, use_config, chat)",
                  not any(hasattr(llm, n) for n in ("Reply", "call_meta", "summarize_calls", "USAGE_FIELDS", "public",
                                                    "use_config", "chat", "PROVIDER")))
    checker.check("Triage, Diagnosis and Reporting use this very function",
                  TRIAGE_CLIENT_AT_IMPORT is llm.call_llm_model and diagnosis.call_llm_model is llm.call_llm_model
                  and reporting_agent.call_llm_model is llm.call_llm_model)
    production = [p for folder in ("diagnosis", "reporting") for p in (Path(__file__).resolve().parents[2] / folder).glob("*.py")]
    checker.check("no production module of the Diagnosis or the Reporting imports from agents.triage",
                  production and not any("agents.triage" in p.read_text(encoding="utf-8") for p in production))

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

    SCRIPT.append(answer(TOOL_MESSAGE, finish="tool_calls"))
    reply, _ = sent_once(lambda: llm.call_llm_model(MESSAGES, tools=TOOLS, max_tokens=4096, temperature=0, **NO_THINKING))
    checker.check("the tool call comes back as the model's message", reply == TOOL_MESSAGE | {"role": "assistant"})
    callers_options = {"chat_template_kwargs": {"enable_thinking": False}}
    SCRIPT.append(answer({"content": "ok"}))
    llm.call_llm_model(MESSAGES, **callers_options)
    checker.check("the caller's options are not modified", callers_options == NO_THINKING)

    print("\nThe reply: the model's message, a plain dict")
    use_nim()
    message = {"role": "assistant", "content": "the answer", "reasoning_content": "thought"}
    SCRIPT.append(answer({"content": "the answer", "reasoning_content": "thought"}, finish="stop",
                         usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                                "completion_tokens_details": {"reasoning_tokens": 7}, "estimated_cost": 0.00123}))
    reply, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
    checker.check("a plain dict equal to the message, with exactly its keys (nothing of usage, cost or finish reason)",
                  type(reply) is dict and reply == message and set(reply) == set(message))
    history = list(MESSAGES)
    history.append(reply)
    checker.check("it can go into the messages history, and the JSON of the history is the one of the plain message",
                  json.dumps(history) == json.dumps([*MESSAGES, message]))

    print("\nRetries and errors")
    SCRIPT.extend([(500, {"error": "busy"}), (429, {"error": "slow down"}), answer({"content": "after retries"})])
    before = len(REQUESTS)
    r_retry = llm.call_llm_model(MESSAGES)
    checker.check("retries as before (500 then 429 then 200: 3 requests)",
                  len(REQUESTS) - before == 3 and r_retry["content"] == "after retries")
    SCRIPT.append((401, {"error": "bad key"}))
    before = len(REQUESTS)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a 401 stops at once (one request) with the HTTP status in the error", ok and len(REQUESTS) - before == 1 and "HTTP 401" in message, message)
    SCRIPT.extend([(500, {})] * 3)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("three failures end with the same error as before", ok and "failed 3 times" in message, message)

    print("\nThe Diagnosis agent through the client")
    FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "diagnosis" / "tests" / "fixtures" / "findings_text_reference.json").read_text())
    FINDINGS = FIXTURE["global_limit"]["findings"]
    VALID = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-020"], "matches": "m", "differs": "d", "same_trigger": "yes",
                                        "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}],
                        "gaps": ["g"], "search_request": "s", "questions_for_analyst": []})
    INVALID = "this is not JSON"
    U1 = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    U2 = {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}

    def run_diagnosis():
        return diagnosis.run_agent("Current incident.", {"affected_service": "db"}, FINDINGS, 1, 3, [])

    use_nim()
    diagnosis.call_llm_model = ORIGINAL_CALL
    sent_fake = []

    def fake_dict_chat(messages, **kw):
        sent_fake.append(json.dumps(messages))
        return {"role": "assistant", "content": [INVALID, VALID][len(sent_fake) - 1]}

    diagnosis.call_llm_model = fake_dict_chat
    plain = run_diagnosis()
    diagnosis.call_llm_model = ORIGINAL_CALL
    SCRIPT.extend([answer({"content": INVALID}, usage=U1), answer({"content": VALID}, finish="stop", usage=U2)])
    before = len(REQUESTS)
    real = run_diagnosis()
    checker.check("an invalid answer costs a second call (2 requests)", len(REQUESTS) - before == 2)
    checker.check("the functional result is the same with the real client and with a fake one: result, history and messages sent",
                  real[0].model_dump() == plain[0].model_dump() and real[1] == plain[1]
                  and [json.dumps(r["body"]["messages"]) for r in REQUESTS[before:]] == sent_fake)
    SCRIPT.extend([answer({"content": INVALID}, usage=U1) for _ in range(3)])
    before = len(REQUESTS)
    ok, message = raises(RuntimeError, run_diagnosis)
    checker.check("a round that fails after 3 invalid answers: 3 requests, then the agent's error",
                  ok and len(REQUESTS) - before == 3 and "did not produce a valid answer in 3 turns" in message, message)

    print("\nThe reply is dict(message), as Reply(dict) made it until step 6 (f90af94)")
    # Reply.__init__ was dict.__init__(message): a dict is copied, an empty list or a list of pairs becomes a dict, and a value
    # that dict() refuses fails at once (not retried). The expected values were measured on the client of f90af94.
    use_nim()
    shapes = {"a dict": ({"role": "assistant", "content": "x"}, {"role": "assistant", "content": "x"}),
              "an empty dict": ({}, {}),
              "an empty list": ([], {}),
              "a list of pairs": ([["role", "assistant"], ["content", "x"]], {"role": "assistant", "content": "x"}),
              "a list of 2-character strings": (["ab", "cd"], {"a": "b", "c": "d"}),
              "a dict with tool calls": ({"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
                                         {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]})}
    for label, (message, expected) in shapes.items():
        SCRIPT.append((200, {"choices": [{"index": 0, "message": message}]}))
        reply, _ = sent_once(lambda: llm.call_llm_model(MESSAGES))
        checker.check(f"message = {label}: a plain dict, {expected!r}", type(reply) is dict and reply == expected, repr(reply))
    for label, message, error_type in (("None", None, TypeError), ("a number", 5, TypeError), ("a boolean", True, TypeError),
                                       ("a string", "text", ValueError), ("a list of dicts", [{"a": 1}], ValueError)):
        SCRIPT.append((200, {"choices": [{"index": 0, "message": message}]}))
        before = len(REQUESTS)
        try:
            outcome = llm.call_llm_model(MESSAGES)
        except Exception as error:  # noqa: BLE001
            outcome = error
        checker.check(f"message = {label}: {error_type.__name__} at once, one request, no retry",
                      type(outcome) is error_type and len(REQUESTS) - before == 1, repr(outcome))
    SCRIPT.append((200, {"choices": [{"index": 0}]}))
    before = len(REQUESTS)
    ok, message = raises(KeyError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a choice without 'message': KeyError at once, one request", ok and len(REQUESTS) - before == 1, message)

    print("\nThe Reporting agent through the client (the review case of step 6)")
    from agents.reporting.tests.fixtures import good_report_for, load_fixture
    report_state = load_fixture("gitlab_diagnosis_en")
    good_report = good_report_for(report_state).model_dump_json()
    SCRIPT.extend([(200, {"choices": [{"index": 0, "message": []}]}),
                   answer({"content": good_report})])
    before = len(REQUESTS)
    report, report_messages, attempts, report_problems = reporting_agent.run_reporting_agent(report_state)
    checker.check("message = [] first, a valid report second: the empty answer is a problem, the second attempt is accepted "
                  "(2 requests), as at f90af94", len(REQUESTS) - before == 2 and attempts == 2 and report_problems == []
                  and report.kind == "diagnosis" and report_messages[2] == {"role": "assistant", "content": ""},
                  f"{len(REQUESTS) - before} requests, attempts {attempts}, problems {report_problems}")
    SCRIPT.extend([(200, {"choices": [{"index": 0, "message": [["role", "assistant"], ["content", good_report]]}]})])
    report, _, attempts, report_problems = reporting_agent.run_reporting_agent(report_state)
    checker.check("message = a list of pairs holding a valid report: accepted at the first attempt, as at f90af94",
                  attempts == 1 and report_problems == [] and report.kind == "diagnosis")

    print("\nSecurity: no fallback, and no key in an error or a record")
    use_nim(NVIDIA_API_KEY="")
    before = len(REQUESTS)
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("NIM without its key: an error that names the variable, no request",
                  ok and "NVIDIA_API_KEY" in message and len(REQUESTS) == before and llm.API_KEY in (None, ""), message)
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
    os.environ["LLM_PROVIDER"] = "deepinfra"
    config, error = llm._load_config()
    del os.environ["LLM_PROVIDER"]
    checker.check("LLM_PROVIDER=deepinfra (with the NIM .env at hand): no configuration, the reason says it was removed",
                  config is None and "no longer supported" in error and FAKE_NIM not in error, str(error))
    # The real import, in a new process: the configuration is read when agents/shared/llm_client.py is imported. The .env points
    # to this fake server with a valid NIM key, so a silent fallback to NIM would show up as a request here.
    probe = (
        "import json, sys\n"
        "from agents.shared import llm_config\n"
        "llm_config.ENV_FILE = __import__('pathlib').Path(sys.argv[1])\n"
        "from agents.shared import llm_client as llm\n"
        "try:\n"
        "    llm.call_llm_model([{'role': 'user', 'content': 'x'}])\n"
        "    outcome = 'no error'\n"
        "except RuntimeError as error:\n"
        "    outcome = str(error)\n"
        "print(json.dumps({'config_error': bool(llm.CONFIG_ERROR), 'api_key': llm.API_KEY, 'outcome': outcome}))\n")
    child_env = {k: v for k, v in os.environ.items() if k not in CONTROLLED}
    child_env.update(LLM_PROVIDER="deepinfra", DEEPINFRA_API_KEY=FAKE_DI, PYTHONPATH=str(Path(__file__).resolve().parents[3]))
    before = len(REQUESTS)
    child = subprocess.run([sys.executable, "-c", probe, str(TMP / ".env")], capture_output=True, text=True, env=child_env,
                           cwd=Path(__file__).resolve().parents[3], timeout=120)
    seen = json.loads(child.stdout.strip().splitlines()[-1]) if child.returncode == 0 and child.stdout.strip() else {}
    checker.check("importing the client with LLM_PROVIDER=deepinfra works; the call fails before any request, with no fallback to NIM",
                  seen.get("config_error") is True and seen.get("api_key") is None and len(REQUESTS) == before
                  and "no longer supported" in seen.get("outcome", "") and "no fallback" in seen.get("outcome", "")
                  and FAKE_NIM not in child.stdout + child.stderr and FAKE_DI not in child.stdout + child.stderr,
                  f"rc={child.returncode} {child.stdout[-300:]} {child.stderr[-300:]}")
    use_nim()
    SCRIPT.append((400, {"error": {"message": f"invalid credential {FAKE_DI} and {FAKE_NIM}"}}))
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a provider error that echoes the keys is raised with them removed",
                  ok and "HTTP 400" in message and FAKE_DI not in message and FAKE_NIM not in message and "[REDACTED]" in message, message)
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    closed_port = free.getsockname()[1]
    free.close()
    use_nim(NVIDIA_BASE_URL=f"http://127.0.0.1:{closed_port}/v1")
    ok, message = raises(RuntimeError, lambda: llm.call_llm_model(MESSAGES))
    checker.check("a network failure is retried and reported without the keys", ok and "failed 3 times" in message
                  and FAKE_DI not in message and FAKE_NIM not in message, message)

    from agents.shared import offline_guard
    checker.check("offline guard: nothing outside this machine was attempted", offline_guard.BLOCKED == [], str(offline_guard.BLOCKED))
finally:
    server.shutdown()
    for name, value in saved_client.items():
        setattr(llm, name, value)
    lc.ENV_FILE, redaction._secret_values, diagnosis.call_llm_model = saved_state
    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

checker.finish()
