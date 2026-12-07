"""Minimal HTTP client for the LLM used by the Triage, Diagnosis and Reporting agents (the Research agent uses ChatNVIDIA,
see agents/research/agent.py).

One function: call_llm_model(messages, tools=None) -> the model's reply message (a dict).

NVIDIA NIM only, with the same configuration as the Research agent, agents/shared/llm_config.py (NVIDIA_API_KEY,
NVIDIA_BASE_URL, LLM_MODEL, read from the .env as always). It is read when this module is imported (the constants below).
A configuration that cannot be read, or that asks for another provider (LLM_PROVIDER=deepinfra: DeepInfra was removed in
the E7 refactor), does not break the import: it makes the call fail with the reason, before any request and never with a
switch to NIM (the message never repeats a configuration value). A missing key is an error at the call too.

Moved from agents/triage/llm.py in step 6 of the E7 refactor, without the call metadata (Reply.meta, call_meta,
summarize_calls) that only the experiments read; the request, the retries and the errors are the same.

The key goes in the .env file at the repository root (it is not in git):
    NVIDIA_API_KEY=nvapi-...
"""
import time
from pathlib import Path
from typing import Optional

import httpx
from dotenv import dotenv_values

from agents.shared import llm_config, redaction

# The repository root: from this file, go up 2 folders (shared -> agents -> root).
ROOT = Path(__file__).resolve().parents[2]
env = dotenv_values(ROOT / ".env")


def _load_config():
    """(config, None), or (None, the reason) when the provider settings cannot be read. No key is required here."""
    try:
        return llm_config.resolve(require_key=False), None
    except Exception as error:  # noqa: BLE001 - reported at the call; llm_config errors never repeat a value
        return None, f"{type(error).__name__}: {error}"


_config, CONFIG_ERROR = _load_config()
if _config is not None:
    API_KEY, BASE_URL, MODEL = _config.api_key, _config.base_url, _config.model
else:  # shown as before (NIM values from the .env) but never used: the call raises CONFIG_ERROR
    API_KEY = None
    BASE_URL = env.get("NVIDIA_BASE_URL", llm_config.NIM_BASE_URL)
    MODEL = env.get("LLM_MODEL", llm_config.NIM_MODEL)


# The free NIM plan has a queue: one call can take a couple of minutes.
TIMEOUT = httpx.Timeout(15.0, read=300.0)

# The free plan also fails sometimes (busy server, timeouts), so we try a few times.
ATTEMPTS = 3
WAIT_SECONDS = 15


def _safe(text) -> str:
    """Text for an error message with the known secrets removed (a provider can echo what it received)."""
    return redaction.redact(str(text))[0]


def call_llm_model(messages: list, tools: Optional[list] = None, max_tokens: int = 2048,
                   temperature: Optional[float] = None, **options) -> dict:
    """Send the messages history to the model and return its reply message.

    NVIDIA returns a big JSON (with ids, token counts, etc.). We only return the part that matters, the
    model's message. It comes in one of two shapes:

      The model answers with text:
        {"role": "assistant", "content": '{"enough_information": true, ...}'}

      The model asks for a tool (no text, or very little):
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "call_1", "type": "function",
                         "function": {"name": "list_investigations", "arguments": '{"service": "checkout"}'}}]}

    With the reasoning on, it can also have "reasoning_content" (what the model "thought"); we do not use it.

    The Triage agent only passes `messages` and `tools`. The other parameters are used by the Diagnosis
    and Reporting agents:
      temperature: None keeps the model's default.
      options: other fields for the request, passed as they are (e.g. top_p=0.95, or
               chat_template_kwargs={"enable_thinking": False} to turn the model's reasoning off).
    """
    if CONFIG_ERROR:
        raise RuntimeError(f"LLM configuration error ({CONFIG_ERROR}); there is no fallback to another provider")
    if not API_KEY:
        raise RuntimeError(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")

    # The request body: the model, the conversation and the extra options.
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        body["temperature"] = temperature
    body.update(options)  # adds every extra option to the body (nothing, for the Triage agent)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"  # the model decides if it needs a tool

    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        # 1. Send the request. Timeouts and network problems raise an error: we note it and try again.
        try:
            response = httpx.post(
                f"{BASE_URL}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {API_KEY}"},
                timeout=TIMEOUT,
            )
        except httpx.TransportError as error:
            response = None
            problem = _safe(f"network problem: {error}")

        # 2. NVIDIA answered with success (200): return the model's message.
        if response is not None and response.status_code == 200:
            choices = response.json().get("choices")
            if choices:
                # dict(...) is the conversion Reply(dict) made until f90af94: [] becomes {}, a list of pairs a dict,
                # and a value dict() refuses (None, a number, a string) fails here at once, without a retry.
                return dict(choices[0]["message"])
            problem = "HTTP 200 but the answer has no 'choices'"

        # 3. NVIDIA answered with an error. Only "too many requests" (429) and server errors (500 or more)
        #    are worth trying again. Any other error (for example 401, a wrong key) stops here.
        elif response is not None:
            problem = f"HTTP {response.status_code}: {_safe(response.text)[:300]}"
            if response.status_code != 429 and response.status_code < 500:
                raise RuntimeError(problem)

        # 4. Wait a little before the next attempt.
        if attempt < ATTEMPTS:
            time.sleep(WAIT_SECONDS)

    raise RuntimeError(f"The model call failed {ATTEMPTS} times. Last problem: {problem}")
