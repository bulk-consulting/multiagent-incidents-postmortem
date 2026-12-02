"""Test: is the installed ChatNVIDIA (langchain-nvidia-ai-endpoints, in multiagent_env) compatible with a DeepInfra-style
OpenAI endpoint? It talks to a FAKE HTTP server on loopback (127.0.0.1, random port) that plays the DeepInfra endpoint with a
made-up key and synthetic answers. Nothing leaves the machine: no real key, no corpus data, no LLM, no database. Run it under
agents/shared/offline_guard.py (the command below), which blocks every non-loopback connection and fails the run if one is
attempted.

It is a compatibility check of the LIBRARY, not of the project's clients (nothing in agents/ is imported or changed). What it
validates:
    URL really used, authentication header, model id, temperature and max_tokens, tools and tool_choice on the wire, the whole
    tool cycle (tool request -> tool result -> final answer), reasoning_content, usage_metadata / finish_reason /
    estimated_cost, the extra fields the library sends, and how an HTTP 429 looks to rag/limite_llm.eh_429.

Two kinds of lines:
    PASS/FAIL  checks. Some are CHARACTERIZATIONS: they assert what this version of the library is observed to do (for example
               that it rewrites the base URL), so that a library upgrade that changes the behaviour is noticed.
    INFO       facts that are printed, not asserted (for example where estimated_cost can be read).

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.research.tests.test_chatnvidia_compat_fake_deepinfra
"""
import json
import os
import threading
import warnings
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from agents.triage.tests.checks import Checker
from rag import limite_llm

# the fake server is on loopback: no proxy may be used to reach it
for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_var, None)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

from langchain_nvidia_ai_endpoints import ChatNVIDIA  # noqa: E402  (after the proxy variables are set)

checker = Checker()
FAKE_KEY = "FAKE-DEEPINFRA-KEY-0000"
MODEL = "nvidia/NVIDIA-Nemotron-3.5-Super-VL"   # the DeepInfra identifier (note the capital letters)
REQUESTS: list[dict] = []                       # everything the fake server received
SCRIPT: deque = deque()                         # (status, body) to answer, in order


def info(text):
    print(f"  INFO  {text}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silent
        pass

    def _record(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = None
        REQUESTS.append({"method": method, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                         "body": body})

    def _answer(self, status, payload):
        data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain" if isinstance(payload, str) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self._record("POST")
        self._answer(*(SCRIPT.popleft() if SCRIPT else (500, {"error": "unscripted request"})))

    def do_GET(self):
        self._record("GET")
        self._answer(404, {"error": "no GET expected"})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
ROOT = f"http://127.0.0.1:{server.server_address[1]}"
BASE = f"{ROOT}/v1/openai"                      # the shape of DeepInfra's base URL (https://api.deepinfra.com/v1/openai)


def completion(message, finish="stop", usage="default"):
    body = {"id": "chatcmpl-synthetic", "object": "chat.completion", "created": 0, "model": MODEL,
            "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}]}
    if usage == "default":
        usage = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150, "estimated_cost": 0.00123}
    if usage is not None:
        body["usage"] = usage
    return 200, body


def ask(model, messages, **kwargs):
    """One call; returns (the answer, the single request it made)."""
    before = len(REQUESTS)
    answer = model.invoke(messages, **kwargs)
    return answer, REQUESTS[-1], len(REQUESTS) - before


def build(**extra):
    """ChatNVIDIA as agents/research/agent.py builds it (same arguments, fake key and endpoint)."""
    return ChatNVIDIA(model=MODEL, api_key=FAKE_KEY, base_url=BASE, temperature=1.0, max_completion_tokens=4096, timeout=15,
                      **extra)


def find_key(obj, key, path=""):
    """Where `key` appears in a nested structure (dicts and lists); [] if nowhere."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                found.append(path + "/" + k)
            found += find_key(v, key, path + "/" + str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += find_key(v, key, path + f"[{i}]")
    return found


class Search(BaseModel):
    post_mortem_id: str = Field(description="an incident id such as DAN-000")
    why: str = Field(description="why this incident")


class SearchArgs(BaseModel):
    searches: list[Search] = Field(description="the incidents to look inside")


@tool
def find_similar_incidents(queries: list[str]) -> str:
    """Searches past incidents with short search-style queries."""
    return "unused"


@tool(args_schema=SearchArgs)
def search_inside_incidents(searches) -> str:
    """Looks inside the chosen incidents."""
    return "unused"


MESSAGES = [SystemMessage("You are a test assistant."), HumanMessage("Synthetic incident: disk full on a replica.")]

try:
    print("Construction (no request may be made)")
    with warnings.catch_warnings(record=True) as built_warnings:
        warnings.simplefilter("always")
        as_built = build()
    checker.check("building ChatNVIDIA with a non-NVIDIA base_url sends nothing (no model listing, no telemetry)",
                  len(REQUESTS) == 0, f"{len(REQUESTS)} request(s): {[r['path'] for r in REQUESTS]}")
    checker.check("the model identifier is kept exactly (capital letters included)", as_built.model == MODEL, as_built.model)
    info(f"warnings at construction: {[str(w.message)[:120] for w in built_warnings] or 'none'}")
    info(f"max_tokens default of the object: {as_built.max_tokens} (the project passes max_completion_tokens=4096)")

    print("\nURL: the base_url is rewritten by the library")
    SCRIPT.append(completion({"content": "ok"}))
    _, request, count = ask(as_built, MESSAGES)
    info(f"base_url given: {BASE}  ->  the library keeps: {as_built.base_url}")
    info(f"path really requested: {request['path']}")
    checker.check("CHARACTERIZATION: the library appends /v1 to a base_url that does not end in /v1, so the DeepInfra base "
                  "(.../v1/openai) becomes .../v1/openai/v1/chat/completions (not the endpoint DeepInfra serves)",
                  request["path"] == "/v1/openai/v1/chat/completions", request["path"])
    checker.check("one request per call, no hidden retry", count == 1, str(count))

    print("\nWorkaround: set the inference URL explicitly on the library's client")
    llm = build()
    llm._client.infer_path = f"{BASE}/chat/completions"   # a full URL: str.format finds no placeholder to replace
    SCRIPT.append(completion({"content": "Resposta final.", "reasoning_content": "pensando sobre o disco"}))
    reply, request, count = ask(llm, MESSAGES)
    body = request["body"]
    checker.check("the request goes to exactly <base>/chat/completions (the DeepInfra URL shape)",
                  request["method"] == "POST" and request["path"] == "/v1/openai/chat/completions", request["path"])
    checker.check("authentication: Authorization: Bearer <the key given>",
                  request["headers"].get("authorization") == f"Bearer {FAKE_KEY}", str(request["headers"].get("authorization")))
    checker.check("the key is only in the header (not in the body, not in a query string)",
                  FAKE_KEY not in json.dumps(body) and "?" not in request["path"])
    info(f"headers sent: { {k: v for k, v in request['headers'].items() if k not in ('authorization',)} }")
    checker.check("model identifier on the wire is exactly the DeepInfra one", body["model"] == MODEL, str(body.get("model")))
    checker.check("temperature 1.0 on the wire", body["temperature"] == 1.0, str(body.get("temperature")))
    checker.check("max_completion_tokens=4096 is sent as max_tokens=4096 (and not as max_completion_tokens)",
                  body.get("max_tokens") == 4096 and "max_completion_tokens" not in body, str(sorted(body)))
    checker.check("messages in the OpenAI format (system, user)",
                  [m["role"] for m in body["messages"]] == ["system", "user"] and body["messages"][1]["content"] == MESSAGES[1].content)
    checker.check("not streaming", not body.get("stream"), str(body.get("stream")))
    unwanted = {"seed", "top_p", "stop", "stream_options", "chat_template_kwargs", "reasoning_effort", "nvext", "tools",
                "tool_choice"}
    checker.check("no NVIDIA-specific or unrequested field is sent by default", not (set(body) & unwanted),
                  str(sorted(set(body) & unwanted)))
    info(f"every top-level field of the body: {sorted(body)}")

    print("\nReasoning and usage in the answer")
    checker.check("the visible content is only the final answer", reply.content == "Resposta final.", repr(reply.content))
    checker.check("reasoning_content goes to additional_kwargs['reasoning_content'], not to the content",
                  reply.additional_kwargs.get("reasoning_content") == "pensando sobre o disco")
    checker.check("usage_metadata: input, output and total tokens as the provider counted them",
                  reply.usage_metadata and (reply.usage_metadata["input_tokens"], reply.usage_metadata["output_tokens"],
                                            reply.usage_metadata["total_tokens"]) == (120, 30, 150), str(reply.usage_metadata))
    checker.check("finish_reason in response_metadata", (reply.response_metadata or {}).get("finish_reason") == "stop",
                  str(reply.response_metadata))
    where = (find_key(reply.response_metadata, "estimated_cost") + find_key(reply.additional_kwargs, "estimated_cost")
             + find_key(dict(reply.usage_metadata or {}), "estimated_cost"))
    info(f"estimated_cost on the AIMessage: {where or 'NOT present (only the three token counts are kept)'}")
    try:
        raw_cost = llm._client.last_response.json()["usage"]["estimated_cost"]
        info(f"estimated_cost on the last raw response (llm._client.last_response, a private attribute): {raw_cost}")
    except Exception as error:  # noqa: BLE001
        info(f"estimated_cost not reachable on llm._client.last_response: {type(error).__name__}")
    info(f"response_metadata keys: {sorted(reply.response_metadata or {})}")

    SCRIPT.append(completion({"content": "Outra resposta.", "reasoning": "campo reasoning"}))
    reply_b, _, _ = ask(llm, MESSAGES)
    checker.check("a provider that names the field 'reasoning' (not 'reasoning_content') is also kept out of the content",
                  reply_b.content == "Outra resposta." and "campo reasoning" in json.dumps(reply_b.additional_kwargs, ensure_ascii=False))
    SCRIPT.append(completion({"content": "Sem uso."}, usage=None))
    reply_c, _, _ = ask(llm, MESSAGES)
    checker.check("an answer with no usage gives usage_metadata None (unknown, not zero)", not reply_c.usage_metadata,
                  str(reply_c.usage_metadata))

    print("\nreasoning_effort (the DeepInfra way to switch the reasoning off)")
    off = build(model_kwargs={"reasoning_effort": "none"})
    off._client.infer_path = f"{BASE}/chat/completions"
    SCRIPT.append(completion({"content": "Sem raciocínio."}))
    _, request, _ = ask(off, MESSAGES)
    checker.check("model_kwargs={'reasoning_effort': 'none'} reaches the body as a top-level field",
                  request["body"].get("reasoning_effort") == "none", str(sorted(request["body"])))
    checker.check("nothing else changes in the body",
                  set(request["body"]) - {"reasoning_effort"} == set(body), str(sorted(set(request["body"]) ^ set(body))))

    print("\nTools: serialization and tool_choice")
    tooled = llm.bind_tools([find_similar_incidents, search_inside_incidents], tool_choice="auto")
    SCRIPT.append(completion({"content": None, "reasoning_content": "preciso buscar incidentes parecidos",
                              "tool_calls": [{"id": "call_abc", "type": "function",
                                              "function": {"name": "find_similar_incidents",
                                                           "arguments": json.dumps({"queries": ["disk full", "replica lag"]})}}]},
                             finish="tool_calls"))
    first, request, _ = ask(tooled, MESSAGES)
    sent = request["body"]
    names = [t.get("function", {}).get("name") for t in sent.get("tools", [])]
    checker.check("two tools in the OpenAI format (type function, name, description, JSON schema parameters)",
                  names == ["find_similar_incidents", "search_inside_incidents"]
                  and all(t["type"] == "function" and t["function"].get("description") and t["function"].get("parameters")
                          for t in sent["tools"]), str(sent.get("tools"))[:300])
    nested = json.dumps(sent["tools"][1]["function"]["parameters"])
    checker.check("the nested schema (list of objects with post_mortem_id and why) is serialized", "post_mortem_id" in nested
                  and "why" in nested and '"array"' in nested, nested[:200])
    checker.check('tool_choice "auto" on the wire', sent.get("tool_choice") == "auto", str(sent.get("tool_choice")))
    info(f"'strict' on the tools: {[t['function'].get('strict', 'absent') for t in sent['tools']]} "
         "(DeepInfra must accept it; confirm in the real validation)")
    checker.check("the other settings are the same as without tools", sent["model"] == MODEL and sent["max_tokens"] == 4096
                  and sent["temperature"] == 1.0)
    checker.check("the tool request is parsed: name, arguments (a dict) and id",
                  len(first.tool_calls) == 1 and first.tool_calls[0]["name"] == "find_similar_incidents"
                  and first.tool_calls[0]["args"] == {"queries": ["disk full", "replica lag"]}
                  and first.tool_calls[0]["id"] == "call_abc", str(first.tool_calls))
    checker.check("finish_reason 'tool_calls' and no invalid tool calls",
                  (first.response_metadata or {}).get("finish_reason") == "tool_calls" and not first.invalid_tool_calls)
    checker.check("usage_metadata of the tool-request answer", first.usage_metadata and first.usage_metadata["total_tokens"] == 150)

    print("\nTools: the whole cycle (tool request -> tool result -> final answer)")
    history = MESSAGES + [first, ToolMessage(content="3 incidents found", tool_call_id="call_abc", name="find_similar_incidents")]
    SCRIPT.append(completion({"content": "Os incidentes parecidos são DAN-A e DAN-B."},
                             usage={"prompt_tokens": 200, "completion_tokens": 20, "total_tokens": 220, "estimated_cost": 0.002}))
    final, request, _ = ask(tooled, history)
    roles = [m["role"] for m in request["body"]["messages"]]
    assistant, tool_msg = request["body"]["messages"][2], request["body"]["messages"][3]
    checker.check("the second request carries system, user, the assistant's tool request and the tool result",
                  roles == ["system", "user", "assistant", "tool"], str(roles))
    checker.check("the assistant message keeps the raw tool_calls (same id, arguments as a JSON string) and content None",
                  assistant.get("content") is None and assistant["tool_calls"][0]["id"] == "call_abc"
                  and isinstance(assistant["tool_calls"][0]["function"]["arguments"], str), str(assistant)[:300])
    checker.check("the tool result goes back as role tool with the tool_call_id and the text",
                  tool_msg["tool_call_id"] == "call_abc" and tool_msg["content"] == "3 incidents found", str(tool_msg))
    info(f"fields of the assistant message sent back: {sorted(assistant)}")
    checker.check("CHARACTERIZATION: the reasoning_content received is sent back inside the assistant message (the provider "
                  "must accept or ignore it; confirm in the real validation)",
                  assistant.get("reasoning_content") == "preciso buscar incidentes parecidos", str(sorted(assistant)))
    checker.check("final answer: text, no tool call, finish_reason stop, usage of this call only",
                  final.content == "Os incidentes parecidos são DAN-A e DAN-B." and not final.tool_calls
                  and (final.response_metadata or {}).get("finish_reason") == "stop"
                  and final.usage_metadata["total_tokens"] == 220, str(final.usage_metadata))

    print("\nMalformed tool call")
    SCRIPT.append(completion({"content": None, "tool_calls": [{"id": "call_bad", "type": "function",
                                                               "function": {"name": "find_similar_incidents",
                                                                            "arguments": "{not json"}}]}, finish="tool_calls"))
    bad, _, _ = ask(tooled, MESSAGES)
    checker.check("broken JSON arguments become invalid_tool_calls (the agent's retry path), not an exception",
                  not bad.tool_calls and len(bad.invalid_tool_calls) == 1, f"{bad.tool_calls} / {bad.invalid_tool_calls}")

    print("\nHTTP errors as the project's retry layer sees them")
    errors = {}
    for label, status, payload in (("429 json", 429, {"error": {"message": "Rate limit exceeded", "type": "rate_limit"}}),
                                   ("429 text", 429, "Too Many Requests"), ("401", 401, {"error": {"message": "invalid api key"}}),
                                   ("503", 503, {"error": {"message": "overloaded"}})):
        SCRIPT.append((status, payload))
        before = len(REQUESTS)
        try:
            llm.invoke(MESSAGES)
            errors[label] = (None, len(REQUESTS) - before)
        except Exception as error:  # noqa: BLE001
            errors[label] = (error, len(REQUESTS) - before)
    for label, (error, count) in errors.items():
        info(f"{label}: {type(error).__name__ if error else 'no exception'}: {str(error)[:110]!r}")
    checker.check("every error status raises an exception, with one request only (ChatNVIDIA does not retry by itself)",
                  all(e is not None and n == 1 for e, n in errors.values()), str({k: (type(e).__name__, n) for k, (e, n) in errors.items()}))
    checker.check("a 429 with a JSON body is recognised by rag/limite_llm.eh_429 (so the long waits apply)",
                  errors["429 json"][0] is not None and limite_llm.eh_429(errors["429 json"][0]), str(errors["429 json"][0]))
    checker.check("a 429 with a plain-text body is recognised too",
                  errors["429 text"][0] is not None and limite_llm.eh_429(errors["429 text"][0]), str(errors["429 text"][0]))
    checker.check("a 401 is not mistaken for a 429", errors["401"][0] is not None and not limite_llm.eh_429(errors["401"][0]))

    print("\nOnly the expected requests reached the fake server")
    chat_paths = {"/v1/openai/chat/completions", "/v1/openai/v1/chat/completions"}
    checker.check("every request was a POST to a chat/completions path (no model listing, no other endpoint)",
                  all(r["method"] == "POST" and r["path"] in chat_paths for r in REQUESTS),
                  str([(r["method"], r["path"]) for r in REQUESTS if r["method"] != "POST" or r["path"] not in chat_paths]))
    checker.check("no real key ever left the process: only the fake key was sent",
                  all(r["headers"].get("authorization") == f"Bearer {FAKE_KEY}" for r in REQUESTS))
    checker.check("every scripted answer was used", not SCRIPT, f"{len(SCRIPT)} left")
    from agents.shared import offline_guard
    checker.check("offline guard: no connection outside this machine was attempted", offline_guard.BLOCKED == [],
                  str(offline_guard.BLOCKED))
finally:
    server.shutdown()

checker.finish()
