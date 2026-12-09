"""Support for test_request_snapshots.py: the boundaries the snapshots are taken at, chosen so that they survive the
E7 refactor (refactor/core-cleanup) unchanged.

    LLM   a fake OpenAI-compatible server on loopback (127.0.0.1, random port). Every agent reaches it over the network
          exactly as it reaches NVIDIA NIM: the HTTP client of Triage, Diagnosis and Reporting (httpx) and ChatNVIDIA of
          the Research agent. What is recorded is the JSON body really sent on the wire, so moving the client to another
          module, renaming functions or removing telemetry cannot hide a change in what the model receives.
    RAG   rag.busca.buscar / buscar_no_post_mortem / vetorizar replaced by a synthetic, deterministic corpus (no
          database, no embedding model). rag/ is out of the refactor's scope, so these names stay; every call and its
          arguments are recorded in order.
    graph agents.orchestration.graph.build_graph and agents.research.agent.run_agent, the public entry points.

The only place that knows how the clients are configured is point_clients_at() below: if the refactor changes the
configuration mechanism, only that function may be adapted, never the golden files.

Nothing here touches the real .env, the real database or the network outside this machine (the offline guard still
applies). The fake key is not a real key.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FAKE_KEY = "snapshot-fake-key-not-a-secret"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "request_snapshots"
BASELINE = "53b4c2de5c625d24d35f382745e67e5557f86ef8"

# ---------------------------------------------------------------- fake LLM server

REQUESTS: list[dict] = []          # every request received, in order
SCRIPTS: dict[str, deque] = {}      # agent -> answers to give, in order
UNSCRIPTED: list[dict] = []         # requests that had no scripted answer
_lock = threading.Lock()


def classify(body: dict | None) -> str:
    """Which agent sent the request: by the tools it offers, otherwise by the start of its system prompt."""
    if not isinstance(body, dict):
        return "unknown"
    names = [(t.get("function") or {}).get("name") for t in body.get("tools") or []]
    if "list_investigations" in names:
        return "triage"
    if "find_similar_incidents" in names or "search_inside_incidents" in names:
        return "research"
    messages = body.get("messages") or [{}]
    system = str(messages[0].get("content") or "") if messages[0].get("role") == "system" else ""
    if system.startswith("You are the diagnosis agent"):
        return "diagnosis"
    if system.startswith("You are the Reporting agent"):
        return "reporting"
    return "unknown"


def completion(message: dict) -> tuple[int, dict]:
    """A 200 answer in the OpenAI format with the given assistant message (fixed usage, no ids that vary)."""
    finish = "tool_calls" if message.get("tool_calls") else "stop"
    return 200, {"id": "chatcmpl-snapshot", "object": "chat.completion", "created": 0, "model": "snapshot",
                 "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silent
        pass

    def _read(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return {"__undecodable__": raw.decode("utf-8", "replace")}

    def _send(self, status, payload):
        data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain" if isinstance(payload, str) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method):
        body = self._read()
        agent = classify(body)
        with _lock:
            REQUESTS.append({"agent": agent, "method": method, "path": self.path, "body": body,
                             "authorization_ok": self.headers.get("Authorization") == f"Bearer {FAKE_KEY}"})
            queue = SCRIPTS.get(agent)
            item = queue.popleft() if queue else None
            if item is None:
                UNSCRIPTED.append({"agent": agent, "method": method, "path": self.path})
        if item is None:
            self._send(500, {"error": {"message": f"unscripted request from {agent}"}})
        elif isinstance(item, tuple):  # ("http", status, payload): an error answer
            self._send(item[1], item[2])
        else:
            self._send(*completion(item))

    def do_POST(self):
        self._handle("POST")

    def do_GET(self):
        self._handle("GET")


_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
threading.Thread(target=_server.serve_forever, daemon=True).start()
SERVER_ROOT = f"http://127.0.0.1:{_server.server_address[1]}"
SERVER_URL = f"{SERVER_ROOT}/v1"


def shutdown():
    _server.shutdown()


def point_clients_at(url: str = SERVER_URL) -> None:
    """Configure every LLM client of the agents to call the fake server, with the fake key. MUST run before any agent
    module is imported (the HTTP client reads its configuration at import time).

    Today: agents/shared/llm_config.py reads NVIDIA_API_KEY / NVIDIA_BASE_URL from the file ENV_FILE (the repository's
    .env), so ENV_FILE is pointed at a temporary file. LLM_MODEL is NOT set: the default model id is part of the snapshot.
    This is the one adapter the refactor may change; the golden files must not change with it."""
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy", "LLM_PROVIDER"):
        os.environ.pop(var, None)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    env_dir = Path(tempfile.mkdtemp(prefix="snapshot_env_"))
    env_file = env_dir / ".env"
    env_file.write_text(f"NVIDIA_API_KEY={FAKE_KEY}\nNVIDIA_BASE_URL={url}\n", encoding="utf-8")
    from agents.shared import llm_config
    llm_config.ENV_FILE = env_file


def script(**agents) -> None:
    """The answers of one scenario, per agent (a list each). Clears what was recorded before."""
    with _lock:
        REQUESTS.clear()
        UNSCRIPTED.clear()
        SCRIPTS.clear()
        SCRIPTS.update({agent: deque(items) for agent, items in agents.items()})


def leftover() -> dict:
    return {agent: len(queue) for agent, queue in SCRIPTS.items() if queue}


def tool_call(call_id: str, name: str, args) -> dict:
    """A tool call as the provider sends it: arguments as JSON text (or the raw text given, e.g. broken JSON)."""
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}


def say(content: str) -> dict:
    return {"content": content}


def call_tools(*calls, content=None) -> dict:
    return {"content": content, "tool_calls": list(calls)}


def http_error(status: int, payload, times: int = 1) -> list:
    return [("http", status, payload)] * times


# ---------------------------------------------------------------- synthetic RAG corpus

RAG_CALLS: list[dict] = []
_WORDS = ("request latency error queue replica primary failover cache node cluster deploy rollback config gateway "
          "certificate timeout retry backlog shard index lock lease leader election heartbeat partition packet route "
          "balancer pool connection thread memory heap disk volume quota throttle schedule batch cron clock drift "
          "token session upstream downstream alert pager metric dashboard probe health check canary region zone "
          "storage bucket object write read snapshot compaction migration schema version flag rollout operator").split()
TOPICS = [
    ("disk full on a replica", "Database"), ("dns resolution failure", "Config Errors"),
    ("expired tls certificate", "Config Errors"), ("database failover loop", "Database"),
    ("memory leak in a cache tier", "Conflicts"), ("bad config push to a gateway", "Config Errors"),
    ("clock skew broke token validation", "Time"), ("power loss in one zone", "Hardware/Power Failures"),
    ("network partition between regions", "Conflicts"), ("queue backlog after a deploy", "Conflicts"),
    ("object storage read errors", "Database"), ("leap second kernel bug", "Time"),
]
N_POST_MORTEMS = 36
SECTIONS = ("Impact", "Root cause", "Timeline", "Remediation", "Further details", "Action items", None)


def _hash(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def _text(seed: str, n_words: int) -> str:
    return " ".join(_WORDS[_hash(seed, i) % len(_WORDS)] for i in range(n_words))


def _post_mortem(n: int) -> dict:
    pm_id = f"SYN-{n:03d}"
    topic, category = TOPICS[n % len(TOPICS)]
    title = f"{topic.capitalize()} (synthetic case {n})"
    company = f"Synthetic Co {n % 9}"
    header = f"Company: {company} | Title: {title} | Category: {category}\n\n"
    chunks = []
    if n % 7 != 3:  # some post-mortems have no summary chunk
        summary = "Short note." if n % 5 == 0 else f"{topic.capitalize()}: " + _text(f"{pm_id}-summary", 45)
        chunks.append({"chunk_id": f"{pm_id}-000", "type": "summary", "raw": summary})
    for k in range(4 + n % 4):
        section = SECTIONS[k % len(SECTIONS)]
        if section == "Further details":
            body = "Further details here."  # shorter than MIN_PASSAGE_CHARS
        else:
            body = f"{topic}. " + _text(f"{pm_id}-{k}", 90 + _hash(pm_id, k) % 260)
        if section is None:
            raw = header + "REMEDIATION: " + body
        else:
            raw = header + f"## {section}\n" + body
        chunks.append({"chunk_id": f"{pm_id}-{k + 1:03d}", "type": "text", "raw": raw})
    if n % 4 == 1:  # an overlapping chunk: starts like the root-cause chunk (ingestion overlap)
        root = next(c for c in chunks if "## Root cause" in c["raw"])
        chunks.append({"chunk_id": f"{pm_id}-090", "type": "text", "raw": root["raw"] + " " + _text(f"{pm_id}-tail", 30)})
    return {"post_mortem_id": pm_id, "company": company, "title": title,
            "url": f"https://postmortems.example/{pm_id}", "topic": topic, "chunks": chunks}


CORPUS = [_post_mortem(n) for n in range(1, N_POST_MORTEMS + 1)]
BY_ID = {pm["post_mortem_id"]: pm for pm in CORPUS}


def _similarity(query: str, pm: dict, chunk: dict) -> float:
    base = 0.30 + 0.45 * (_hash(query, chunk["chunk_id"]) % 10_000) / 10_000
    bonus = 0.15 if set(query.lower().split()) & set(pm["topic"].split()) else 0.0
    return round(base + bonus, 4)


def _split(raw: str) -> tuple[str, str]:
    from rag import busca
    return busca._secao_e_texto(raw)


def _detail(pm: dict, chunk: dict, sim: float) -> dict:
    secao, texto = _split(chunk["raw"])
    return {"secao": secao, "content": texto, "similaridade": sim, "chunk_id": chunk["chunk_id"],
            "conteudo_original": chunk["raw"]}


def fake_buscar(pergunta: str, n_docs: int = 5, n_trechos: int = 2, excluir=None) -> list[dict]:
    """Same output shape as rag.busca.buscar (Portuguese keys, chunk_id, conteudo_original)."""
    with _lock:
        RAG_CALLS.append({"fn": "buscar", "pergunta": pergunta, "n_docs": n_docs, "n_trechos": n_trechos,
                          "excluir": list(excluir) if excluir is not None else None})
    excluded = set(excluir or [])
    ranked = []
    for pm in CORPUS:  # by id, then by similarity (stable), as the SQL DISTINCT ON + sorted
        if pm["post_mortem_id"] in excluded:
            continue
        scored = [(_similarity(pergunta, pm, c), c) for c in pm["chunks"]]
        best_sim, best = max(scored, key=lambda s: s[0])
        ranked.append((best_sim, best, pm, scored))
    ranked = sorted(ranked, key=lambda r: -r[0])[:n_docs]
    out = []
    for best_sim, best, pm, scored in ranked:
        summary = next((c["raw"] for c in pm["chunks"] if c["type"] == "summary"), None)
        texts = sorted([(s, c) for s, c in scored if c["type"] == "text"], key=lambda sc: -sc[0])[:n_trechos]
        secao, texto = _split(best["raw"])
        out.append({"post_mortem_id": pm["post_mortem_id"], "company": pm["company"], "title": pm["title"],
                    "url": pm["url"], "resumo": summary,
                    "melhor_chunk": {"tipo": "resumo" if best["type"] == "summary" else "texto", "secao": secao,
                                     "content": texto, "chunk_id": best["chunk_id"], "conteudo_original": best["raw"]},
                    "similaridade": best_sim, "detalhes": [_detail(pm, c, s) for s, c in texts]})
    return out


def fake_buscar_no_post_mortem(post_mortem_id: str, consulta: str, n: int = 2) -> list[dict]:
    with _lock:
        RAG_CALLS.append({"fn": "buscar_no_post_mortem", "post_mortem_id": post_mortem_id, "consulta": consulta, "n": n})
    pm = BY_ID.get(post_mortem_id)
    if pm is None:
        return []
    scored = sorted([(_similarity(consulta, pm, c), c) for c in pm["chunks"] if c["type"] == "text"],
                    key=lambda sc: -sc[0])[:n]
    return [_detail(pm, c, s) for s, c in scored]


def install_fake_rag() -> None:
    from rag import busca
    busca.buscar = fake_buscar
    busca.buscar_no_post_mortem = fake_buscar_no_post_mortem
    busca.vetorizar = lambda text: [0.0]  # the demo warms the model up: no model is loaded


# ---------------------------------------------------------------- determinism helpers

SLEEPS: list[float] = []


class no_waiting:
    """time.sleep does nothing inside the block (retries of the HTTP client, RetryPolicy and rag/limite_llm), and the
    calls-per-minute limit of rag/limite_llm cannot block. Restores both on exit."""

    def __enter__(self):
        from rag import limite_llm
        self._sleep, self._rpm = time.sleep, limite_llm.LLM_RPM
        time.sleep = lambda seconds: SLEEPS.append(seconds)
        limite_llm.LLM_RPM = 1_000_000
        return self

    def __exit__(self, *exc):
        from rag import limite_llm
        time.sleep, limite_llm.LLM_RPM = self._sleep, self._rpm
        return False


def normalize(value):
    """Replaces the random port of the fake server in any text (error messages can quote the URL)."""
    if isinstance(value, str):
        return value.replace(SERVER_ROOT, "http://fake-llm")
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    return value


def first_difference(expected, actual, path="$"):
    """The path and the two values of the first difference (dict key order ignored, list order kept); None if equal."""
    if type(expected) is not type(actual):
        return path, expected, actual
    if isinstance(expected, dict):
        for key in list(expected) + [k for k in actual if k not in expected]:
            if key not in expected or key not in actual:
                return f"{path}.{key}", expected.get(key, "<missing>"), actual.get(key, "<missing>")
            found = first_difference(expected[key], actual[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(expected, list):
        for k, (e, a) in enumerate(zip(expected, actual)):
            found = first_difference(e, a, f"{path}[{k}]")
            if found:
                return found
        if len(expected) != len(actual):
            return f"{path}.length", len(expected), len(actual)
        return None
    return None if expected == actual else (path, expected, actual)


def short(value, n=300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= n else text[:n] + " …"


def capture_console():
    """A rich Console that writes plain text to a buffer (for the demo's output)."""
    from rich.console import Console
    buffer = io.StringIO()
    return Console(file=buffer, width=110, color_system=None, force_terminal=False, legacy_windows=False), buffer
