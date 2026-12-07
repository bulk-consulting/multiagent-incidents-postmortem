"""Test: the Research agent with the shared provider configuration (agents/shared/llm_config.py), end to end against a FAKE
HTTP server on loopback that plays NIM and DeepInfra. Real code under test: agent.llm_with_tools(), agent._call_llm(),
the call log and the trace events. Offline: nothing leaves this machine (run under offline_guard), no real key, no corpus,
no database, no LLM.

Covers: NIM unchanged (same request as the pre-integration client, byte for byte), DeepInfra on exactly <base>/chat/completions
with its own key and model and the same inference parameters, no fallback, provider / model / endpoint host / estimated_cost
in the call log and the trace events (null when absent), the key nowhere in the records, and the manifests: the historical
settings for NIM, provider fields only for another provider.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.research.tests.test_deepinfra_provider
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

from agents.orchestration.experiments import run_integrated_rag_eval as rie  # noqa: E402
from agents.orchestration.experiments import run_research_scenarios as rrs  # noqa: E402
from agents.orchestration.experiments import run_selection_replay_5 as rs5  # noqa: E402
from agents.research import agent, tools  # noqa: E402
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
TMP = Path(tempfile.mkdtemp(prefix="deepinfra_provider_test_"))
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


def llm_config_guard():
    return lc.ensure_whole_pipeline_supported()


DI_ENV = {"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_BASE_URL": f"http://{HOST}/v1/openai"}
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

    print("\nDeepInfra (explicit)")
    scenario(**DI_ENV)
    SCRIPT.append(answer(TOOL_CALL, finish="tool_calls", cost=0.00123))
    info_di, req_di, n = call()
    bdi = req_di["body"]
    checker.check("one request, to exactly <DEEPINFRA_BASE_URL>/chat/completions (no extra /v1) with the DeepInfra key only",
                  n == 1 and req_di["path"] == "/v1/openai/chat/completions"
                  and req_di["headers"]["authorization"] == f"Bearer {FAKE_DI}" and FAKE_NIM not in json.dumps(req_di), req_di["path"])
    checker.check("the DeepInfra model on the wire", bdi["model"] == DI_MODEL, str(bdi.get("model")))
    checker.check("the inference parameters are the same as with NIM (temperature, max_tokens, tools, tool_choice; no reasoning field)",
                  {k: v for k, v in bdi.items() if k != "model"} == {k: v for k, v in body.items() if k != "model"},
                  str(sorted(set(bdi) ^ set(body))))
    checker.check("the call log: provider deepinfra, model, host, tokens and estimated_cost",
                  (info_di["provider"], info_di["model"], info_di["endpoint_host"]) == ("deepinfra", DI_MODEL, HOST)
                  and info_di["usage"]["total_tokens"] == 120 and info_di["estimated_cost"] == 0.00123, str(info_di.get("estimated_cost")))
    checker.check("neither key is in the call log", FAKE_DI not in json.dumps(info_di, default=str) and FAKE_NIM not in json.dumps(info_di, default=str))
    scenario(**{**DI_ENV, "DEEPINFRA_MODEL": "other/model-from-process-env"})
    SCRIPT.append(answer({"content": "ok"}))
    info_m, req_m, _ = call()
    checker.check("DEEPINFRA_MODEL from the process environment is used (and recorded)",
                  req_m["body"]["model"] == "other/model-from-process-env" and info_m["model"] == "other/model-from-process-env")

    print("\nestimated_cost: kept when a number, null when absent")
    cases = {"absent": None, "zero": 0, "number": 0.5, "text": "n/a", "bool": True, "no token_usage": "skip"}
    got = {}
    for label, value in cases.items():
        meta = {} if value == "skip" else {"token_usage": {"estimated_cost": value}} if value is not None else {"token_usage": {}}
        got[label] = agent._estimated_cost(AIMessage(content="", response_metadata=meta))
    checker.check("a number (including 0) is kept; absent, text, a boolean and a missing token_usage are null",
                  got == {"absent": None, "zero": 0, "number": 0.5, "text": None, "bool": None, "no token_usage": None}, str(got))
    checker.check("a message without response_metadata gives null", agent._estimated_cost(AIMessage(content="")) is None)
    scenario(**DI_ENV)
    SCRIPT.append(answer({"content": "ok"}))  # no estimated_cost in the usage
    info_nocost, _, _ = call()
    checker.check("DeepInfra answer without estimated_cost: null in the log (not 0)", info_nocost["estimated_cost"] is None)

    print("\nTrace events and the run log")
    cfg = ct.experiment_config("metadata")
    event = agent._llm_call_events(cfg, [(HISTORY, AIMessage(content="ok"), None)], [info_di], 0, "legacy", ())[0]
    checker.check("the trace event of the call has provider, model, endpoint host and estimated_cost next to the usage",
                  (event["provider"], event["model"], event["endpoint_host"], event["estimated_cost"])
                  == ("deepinfra", DI_MODEL, HOST, 0.00123) and event["usage"] == info_di["usage"])
    checker.check("no key in the trace event", FAKE_DI not in json.dumps(event, default=str))
    checker.check("run_research_scenarios saves the new fields of each call (null for an older log)",
                  {"estimated_cost", "provider", "model", "endpoint_host"} <= set(rrs.CALL_FIELDS)
                  and rrs.call_details({"llm_calls": [{"usage": None}]})[0]["estimated_cost"] is None
                  and rrs.call_details({"llm_calls": [info_di]})[0]["provider"] == "deepinfra")

    print("\nNo fallback")
    scenario(LLM_PROVIDER="deepinfra", DEEPINFRA_BASE_URL=DI_ENV["DEEPINFRA_BASE_URL"])  # no key; a valid NIM key IS in the .env
    before = len(REQUESTS)
    try:
        agent.llm_with_tools()
        outcome = "no error"
    except RuntimeError as error:
        outcome = str(error)
    checker.check("DeepInfra without its key: an error that names the variable, with NO request sent (not to NIM either)",
                  "DEEPINFRA_API_KEY" in outcome and FAKE_NIM not in outcome and len(REQUESTS) == before, outcome)
    scenario(LLM_PROVIDER="somewhere-else")
    try:
        agent.llm_with_tools()
        outcome = "no error"
    except ValueError as error:
        outcome = str(error)
    checker.check("an unknown provider is an error, with no request", "no fallback" in outcome and len(REQUESTS) == before, outcome)
    scenario(**DI_ENV)
    SCRIPT.append(answer({"content": "ok"}))
    call()
    scenario(**DI_ENV)
    SCRIPT.append((503, {"error": {"message": "overloaded"}}))
    before = len(REQUESTS)
    try:
        agent._llm = None
        agent.llm_with_tools().invoke(HISTORY)
    except Exception:  # noqa: BLE001
        pass
    checker.check("a failing DeepInfra call is not retried on NIM: every request went to the DeepInfra path",
                  all(r["path"] == "/v1/openai/chat/completions" for r in REQUESTS[before:]) and len(REQUESTS) - before == 1)

    print("\nManifests")
    HISTORICAL_RESEARCH = ["model", "temperature", "max_tokens", "timeout", "max_llm_calls", "max_find_similar", "prompt_mode",
                           "n_refinement_candidates", "max_findings", "max_queries_per_call", "n_docs_per_query",
                           "max_post_mortems_per_call"]
    scenario()
    nim_settings, nim_replay = rie.settings(), rs5.settings()
    checker.check("NIM: the settings of the integrated evaluation have exactly the historical Research keys (the hashes of the "
                  "historical runs still match)", list(nim_settings["research"]) == HISTORICAL_RESEARCH, str(list(nim_settings["research"])))
    checker.check("NIM: the selection replay settings have no provider fields",
                  not ({"provider", "endpoint_host"} & set(nim_replay)) and list(nim_replay)[0] == "model")
    scenario(**DI_ENV)
    di_settings, di_replay = rie.settings(), rs5.settings()
    expect = {"provider": "deepinfra", "model": DI_MODEL, "endpoint_host": HOST}
    checker.check("DeepInfra: provider, model and endpoint host are in the Research settings, and the model is DeepInfra's",
                  all(di_settings["research"].get(k) == v for k, v in expect.items()), str(di_settings["research"]))
    checker.check("DeepInfra: the same in the selection replay settings", all(di_replay.get(k) == v for k, v in expect.items()))
    checker.check("a DeepInfra run cannot match a NIM manifest (different settings hash)",
                  rie.sha(json.dumps(di_settings, sort_keys=True, default=str)) != rie.sha(json.dumps(nim_settings, sort_keys=True, default=str)))
    checker.check("no key in any manifest", FAKE_DI not in json.dumps([di_settings, di_replay], default=str)
                  and FAKE_NIM not in json.dumps([nim_settings, nim_replay], default=str))

    print("\nManifests: hostile configuration values are hidden, in every settings function")
    for label, model in (("free text", f"free text {FAKE_DI}"), ("a URL with credentials", "https://user:SECRETPW@evil.example/model"),
                         ("the exported key itself", FAKE_DI)):
        scenario(**{**DI_ENV, "DEEPINFRA_MODEL": model})
        h_settings, h_replay = rie.settings(), rs5.settings()
        shown = json.dumps([h_settings, h_replay], default=str)
        records = [h_settings["research"]["model"], h_replay["model"], h_settings["providers"]["research"]["model"]]
        checker.check(f"DEEPINFRA_MODEL = {label}: hash and size in the integrated evaluation and in the selection replay settings, "
                      "and the key and the text are nowhere",
                      all(isinstance(r, dict) and set(r) == {"sha256", "chars"} for r in records)
                      and FAKE_DI not in shown and "SECRETPW" not in shown and "evil.example" not in shown and "free text" not in shown)
    scenario(**{**DI_ENV, "DEEPINFRA_BASE_URL": "https://user:SECRETPW@evil.example/v1/openai"})
    try:
        rie.settings()
        outcome = "no error"
    except ValueError as error:
        outcome = str(error)
    checker.check("a DeepInfra address with credentials stops the settings, and the error repeats neither the address nor the password",
                  "DEEPINFRA_BASE_URL" in outcome and "SECRETPW" not in outcome and "evil.example" not in outcome, outcome)
    scenario()
    from agents.triage import llm as http_client
    HISTORICAL_DIAGNOSIS = ["model", "temperature", "max_tokens", "options", "max_turns", "llm_attempts", "max_passage_chars", "max_total_chars"]
    pure = rie.settings()
    checker.check("pure NIM: no provider block and the Diagnosis settings have exactly the historical keys",
                  "providers" not in pure and list(pure["diagnosis"]) == HISTORICAL_DIAGNOSIS, str(list(pure["diagnosis"])))
    scenario(**DI_ENV)
    mixed = rie.settings()
    split = mixed["providers"]
    checker.check("Research DeepInfra + Diagnosis NIM: the settings say so, with both providers, models and hosts and mixed = True",
                  split["mixed"] is True and split["research"] == {"provider": "deepinfra", "model": DI_MODEL, "endpoint_host": HOST}
                  and split["diagnosis"] == {"provider": "nim", "model": http_client.MODEL,
                                             "endpoint_host": http_client.BASE_URL.split("//")[1].split("/")[0]}, str(split))
    checker.check("...and the Diagnosis block carries its own provider and host (not only the absence of one)",
                  mixed["diagnosis"]["provider"] == "nim" and mixed["diagnosis"]["endpoint_host"] == split["diagnosis"]["endpoint_host"]
                  and mixed["diagnosis"]["model"] == http_client.MODEL)

    print("\nMixed providers: no real run and no resume; dry runs and reading still work")
    res, tr = TMP / "guard_results", TMP / "guard_traces"
    res.mkdir()
    for label, call_run in (("the integrated evaluation", lambda: rie.run(rie.plan_jobs(), "integrated_rag_eval_guard", res, tr)),
                            ("the skills evaluation", lambda: rie.run(rie.plan_skills_jobs(), "integrated_rag_eval_skills_guard", res, tr))):
        try:
            call_run()
            outcome = "no error"
        except RuntimeError as error:
            outcome = str(error)
        checker.check(f"{label}: a real run (and so a resume) is refused with a clear message, before any file is written",
                      "mixed run" in outcome and "Diagnosis" in outcome and "dry run" in outcome and FAKE_DI not in outcome
                      and list(res.iterdir()) == [] and not tr.exists(), outcome)
    rag_dry = rie.dry_run(results_dir=res)
    skills_dry = rie.dry_run_skills(results_dir=res)
    checker.check("the dry runs still work and show the mixed providers and that a real run is blocked",
                  rag_dry["providers"]["mixed"] is True and skills_dry["providers"]["mixed"] is True
                  and "blocked" in rag_dry["real_run"] and "blocked" in skills_dry["real_run"])
    checker.check("the dry-run manifests carry the provider block",
                  all(json.loads(f.read_text())["settings"]["providers"]["mixed"] for f in res.glob("*dryrun_manifest*.json")) and len(list(res.glob("*dryrun*"))) == 2)
    checker.check("reading results works: the control status and the manifest reader do not raise",
                  rie.control_status(res)["available"] is False and rie.read_manifest("integrated_rag_eval_nothing", res) == {})
    scenario()
    checker.check("pure NIM: the guard does nothing and the dry runs have no provider fields",
                  llm_config_guard() is None and "providers" not in rie.dry_run(results_dir=res) and "providers" not in rie.dry_run_skills(results_dir=res))

    print("\nA provider error that echoes the key: printed redacted, raised unchanged")
    scenario(**DI_ENV)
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
