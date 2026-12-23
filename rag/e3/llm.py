"""
LLM client of E3 on NVIDIA NIM (API in the OpenAI format). The model is LLM_MODEL from .env (today Nemotron 3.5
super-vl; until 11/17, GPT-OSS-20B, which left NIM).

Configuration in the .env file at the repository root (outside git):
    NVIDIA_API_KEY=nvapi-...
    NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
    LLM_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b

Two functions:
    chat(messages)                                   free text answer
    structured(messages, name, description, schema)  JSON answer that follows the schema

The structured answer uses a mandatory tool (tool_choice). In the tests of 2026-11-09 it was the only way that
worked with that model on NIM: response_format with json_schema returned broken JSON, and guided_json was ignored.

Connection test (deliverable 3.2), from the repository root:
    python rag/e3/llm.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the repository root, to find rag/rate_limit.py
from rag import rate_limit  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
_env = dotenv_values(ROOT / ".env")

BASE_URL = _env.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
MODEL = _env.get("LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")

# The free NIM plan has a queue: in the tests, each call took 2 to 2.5 minutes.
TIMEOUT = httpx.Timeout(15.0, read=300.0)


class LLMError(Exception):
    """Unexpected HTTP answer from NIM."""


class TemporaryLLMError(LLMError):
    """Error worth trying again (429 or 5xx)."""


class InvalidResponse(Exception):
    """The model answered, but not in the requested format."""


# Exceptions worth a new attempt (used in the RetryPolicy of the graph).
# Note: LangGraph's default_retry_on does not try again on timeout errors.
RETRYABLE = (httpx.TimeoutException, httpx.TransportError, TemporaryLLMError, InvalidResponse)


def chat(messages: list[dict], max_tokens: int = 1024, temperature: float = 1.0) -> dict:
    """Simple call. Returns {"content", "reasoning", "usage", "seconds"}."""
    t = time.time()
    body = _post({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})
    msg = body["choices"][0]["message"]
    return {"content": msg.get("content") or "", "reasoning": msg.get("reasoning_content") or "",
            "usage": body.get("usage") or {}, "seconds": round(time.time() - t, 1)}


def structured(messages: list[dict], name: str, description: str, schema: dict,
               max_tokens: int = 8192, temperature: float = 1.0) -> dict:
    # 8192: nemotron-3.5-super-vl reasons before answering; with 2048, 6 of 12 E3 answers stopped at the token limit
    # (finish_reason=length) before calling the tool (test of 2026-11-18).
    """Forces the model to "call" the tool `name` and returns the arguments already parsed from JSON.

    Returns {"data", "reasoning", "usage", "seconds"}. If the answer does not come in the requested format, raises
    InvalidResponse (the graph tries again).
    """
    t = time.time()
    body = _post({"messages": messages, "max_tokens": max_tokens, "temperature": temperature,
                  "tools": [{"type": "function",
                             "function": {"name": name, "description": description, "parameters": schema}}],
                  "tool_choice": {"type": "function", "function": {"name": name}}})
    choice = body["choices"][0]
    msg = choice["message"]
    calls = msg.get("tool_calls") or []
    if not calls:
        raise InvalidResponse(f"no tool call (finish_reason={choice.get('finish_reason')}): "
                              f"{(msg.get('content') or '')[:200]!r}")
    try:
        data = json.loads(calls[0]["function"]["arguments"])
    except (json.JSONDecodeError, KeyError) as e:
        raise InvalidResponse(f"the arguments are not valid JSON: {e}") from e
    missing = [field for field in schema.get("required", []) if field not in data]
    if missing:
        raise InvalidResponse(f"required fields missing: {missing}")
    return {"data": data, "reasoning": msg.get("reasoning_content") or "",
            "usage": body.get("usage") or {}, "seconds": round(time.time() - t, 1)}


def _post(payload: dict) -> dict:
    """One call to NIM, at the pace of rate_limit (LLM_RPM per minute and long wait on 429)."""
    return rate_limit.call(lambda: _post_once(payload), label="rag")


def _post_once(payload: dict) -> dict:
    key = _env.get("NVIDIA_API_KEY")
    if not key:
        raise LLMError(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")
    r = httpx.post(f"{BASE_URL}/chat/completions", json={"model": MODEL, **payload},
                   headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT)
    if r.status_code == 429 or r.status_code >= 500:
        raise TemporaryLLMError(f"HTTP {r.status_code}: {r.text[:200]}")
    if r.status_code != 200:
        raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
    try:
        body = r.json()
    except ValueError as e:
        raise TemporaryLLMError(f"HTTP 200 with a body that is not JSON: {r.text[:200]!r}") from e
    # NIM has returned HTTP 200 without "choices" (an error body); treated as a temporary failure.
    if not isinstance(body, dict) or not body.get("choices"):
        raise TemporaryLLMError(f"HTTP 200 without 'choices': {json.dumps(body, ensure_ascii=False)[:300]}")
    return body


if __name__ == "__main__":
    print(f"model: {MODEL} at {BASE_URL}")
    print("calling NIM...")
    r = chat([{"role": "user", "content": "Which number is larger, 9.11 or 9.8? Answer in one sentence."}])
    print(f"answer ({r['seconds']}s, {r['usage'].get('total_tokens')} tokens): {r['content']}")
