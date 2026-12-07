"""Minimal HTTP client for the LLM used by the Triage, Diagnosis and Reporting agents.

One function: call_llm_model(messages, tools=None) -> the model's reply (a Reply: a dict with the model's message).

Provider (E5, DeepInfra integration, stage 2): the same configuration as the Research agent, agents/shared/llm_config.py.
    nim        NVIDIA NIM, the default (NVIDIA_API_KEY, NVIDIA_BASE_URL, LLM_MODEL, read from the .env as always).
    deepinfra  only with LLM_PROVIDER=deepinfra (DEEPINFRA_API_KEY, DEEPINFRA_BASE_URL, DEEPINFRA_MODEL).
There is NO automatic fallback: a missing key or an unknown provider is an error at the call, never a switch of provider.
The provider is chosen when this module is imported (the constants below); a configuration that cannot be read does not break
the import, it makes the call fail with the reason (the message never repeats a configuration value).

The key goes in the .env file at the repository root (it is not in git):
    NVIDIA_API_KEY=nvapi-...
"""
import math
import time
from pathlib import Path
from typing import Optional

import httpx
from dotenv import dotenv_values

from agents.shared import context_trace, llm_config, redaction

# The repository root: from this file, go up 2 folders (triage -> agents -> root).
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
    PROVIDER, API_KEY, BASE_URL, MODEL = _config.provider, _config.api_key, _config.base_url, _config.model
else:  # shown as before (NIM values from the .env) but never used: the call raises CONFIG_ERROR
    PROVIDER, API_KEY = None, None
    BASE_URL = env.get("NVIDIA_BASE_URL", llm_config.NIM_BASE_URL)
    MODEL = env.get("LLM_MODEL", llm_config.NIM_MODEL)


def use_config(config) -> None:
    """Point the client at another llm_config.LLMConfig (the offline tests, with a fake server on loopback). The same
    constants the module has at import; nothing is sent."""
    global PROVIDER, API_KEY, BASE_URL, MODEL, CONFIG_ERROR
    PROVIDER, API_KEY, BASE_URL, MODEL, CONFIG_ERROR = config.provider, config.api_key, config.base_url, config.model, None


def public() -> dict:
    """provider, model and endpoint_host of this client, each through llm_config.safe_label (what may be recorded). Never
    the key, never the path."""
    return {"provider": llm_config.safe_label("provider", PROVIDER), "model": llm_config.safe_label("model", MODEL),
            "endpoint_host": llm_config.safe_label("endpoint_host", llm_config.endpoint_host_of(BASE_URL))}


def manifest_fields() -> dict:
    """What a manifest adds about this client: EMPTY for NIM (the settings and hashes of the historical experiments stay as
    they were), provider / model / endpoint_host for another provider."""
    return {} if PROVIDER in (None, llm_config.NIM) else public()


# The free NIM plan has a queue: one call can take a couple of minutes.
TIMEOUT = httpx.Timeout(15.0, read=300.0)

# The free plan also fails sometimes (busy server, timeouts), so we try a few times.
ATTEMPTS = 3
WAIT_SECONDS = 15


class Reply(dict):
    """The model's message (exactly the dict the client always returned) plus the metadata of the call in the attribute
    `meta`. The metadata is NOT a key: json.dumps(reply), == with a plain dict, dict(reply), copies and the messages history
    see only the message. meta is None when the reply was not built by the client (for example a fake in a test).

    meta (a plain dict; a value the provider did not send is None, never a presumed zero):
        provider, model, endpoint_host   through llm_config.safe_label
        usage            {"input_tokens", "output_tokens", "total_tokens"} as the provider counted them, or None when the
                         answer had no usage at all
        input_tokens, output_tokens, total_tokens, reasoning_tokens, estimated_cost   flat copies (None when unknown)
        finish_reason    "stop", "length", "tool_calls"... (None when absent or not a short plain word)
        seconds          the successful HTTP request; total_seconds: the whole call with the retries and waits; attempts
    """

    def __init__(self, message=(), meta=None):
        super().__init__(message)
        self.meta = meta


def call_meta(reply) -> Optional[dict]:
    """The metadata of a reply, or None (a plain dict from a fake client has none)."""
    meta = getattr(reply, "meta", None)
    return meta if isinstance(meta, dict) else None


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    return value if ok else None


def _finish_reason(choice):
    value = choice.get("finish_reason") if isinstance(choice, dict) else None
    return value if isinstance(value, str) and context_trace.name_field(value, "metadata") == value else None


def _build_meta(data, choice, seconds: float, total_seconds: float, attempts: int) -> dict:
    """The metadata of one answered call from the raw JSON (OpenAI-compatible: usage.prompt_tokens, completion_tokens,
    total_tokens, completion_tokens_details.reasoning_tokens; DeepInfra adds usage.estimated_cost)."""
    raw = data.get("usage") if isinstance(data, dict) else None
    raw = raw if isinstance(raw, dict) else None
    details = raw.get("completion_tokens_details") if raw else None
    details = details if isinstance(details, dict) else {}
    tokens = {"input_tokens": _count(raw.get("prompt_tokens")) if raw else None,
              "output_tokens": _count(raw.get("completion_tokens")) if raw else None,
              "total_tokens": _count(raw.get("total_tokens")) if raw else None}
    reasoning = _count(details.get("reasoning_tokens"))
    if reasoning is None and raw:
        reasoning = _count(raw.get("reasoning_tokens"))
    return {**public(), "usage": tokens if raw is not None else None, **tokens, "reasoning_tokens": reasoning,
            "estimated_cost": _number(raw.get("estimated_cost")) if raw else None, "finish_reason": _finish_reason(choice),
            "seconds": round(seconds, 3), "total_seconds": round(total_seconds, 3), "attempts": attempts}


USAGE_FIELDS = ("input_tokens", "output_tokens", "total_tokens", "reasoning_tokens", "estimated_cost", "seconds")


def summarize_calls(metas) -> dict:
    """Totals of a list of call metadata (None = a call without metadata). Per field:
        total          the sum when EVERY call has the value, otherwise None (an unknown is not a zero)
        known          the sum of the calls that have it (None when none has it): consumption that is certainly there
        calls_known / calls_unknown   how many calls have it / lack it
    plus calls, calls_with_metadata and calls_without_metadata."""
    metas = list(metas)
    out = {"calls": len(metas), "calls_with_metadata": sum(1 for m in metas if isinstance(m, dict))}
    out["calls_without_metadata"] = out["calls"] - out["calls_with_metadata"]
    for field in USAGE_FIELDS:
        values = [m.get(field) if isinstance(m, dict) else None for m in metas]
        known = [v for v in values if v is not None]
        total = sum(known)
        total = round(total, 10) if isinstance(total, float) else total
        out[field] = {"total": total if metas and len(known) == len(metas) else None,
                      "known": total if known else None, "calls_known": len(known), "calls_unknown": len(values) - len(known)}
    return out


def _deepinfra_options(options: dict) -> dict:
    """The NIM way to turn the reasoning off, chat_template_kwargs={"enable_thinking": False}, as DeepInfra wants it:
    reasoning_effort="none". An explicit reasoning_effort wins. enable_thinking=True sends nothing (the provider default). Any
    other chat_template_kwargs has no translation and is an error, never silently dropped."""
    out = dict(options)
    kwargs = out.pop("chat_template_kwargs", None)
    if kwargs is None:
        return out
    if not isinstance(kwargs, dict) or set(kwargs) - {"enable_thinking"}:
        raise ValueError("chat_template_kwargs has no DeepInfra translation except enable_thinking")
    if kwargs.get("enable_thinking") is False:
        out.setdefault("reasoning_effort", "none")
    return out


def _safe(text) -> str:
    """Text for an error message with the known secrets removed (a provider can echo what it received)."""
    return redaction.redact(str(text))[0]


def call_llm_model(messages: list, tools: Optional[list] = None, max_tokens: int = 2048,
                   temperature: Optional[float] = None, **options) -> Reply:  # the model's message (a dict)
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

    The result is a Reply: this dict, with the metadata of the call (tokens, cost, finish reason, time, provider) in its
    attribute `meta` (see Reply). A caller that only reads the dict is not affected.

    The Triage agent only passes `messages` and `tools`. The other parameters are used by the Diagnosis
    agent and by the experiments:
      temperature: None keeps the model's default.
      options: other fields for the request, passed as they are (e.g. top_p=0.95, or
               chat_template_kwargs={"enable_thinking": False} to turn the model's reasoning off). For DeepInfra,
               enable_thinking=False is sent as reasoning_effort="none" (see _deepinfra_options).
    """
    if CONFIG_ERROR:
        raise RuntimeError(f"LLM configuration error ({CONFIG_ERROR}); there is no fallback to another provider")
    if not API_KEY:
        if PROVIDER == llm_config.DEEPINFRA:
            raise RuntimeError(f"{llm_config.DEEPINFRA_KEY_VAR} not found (process environment or {ROOT / '.env'})")
        raise RuntimeError(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")

    # The request body: the model, the conversation and the extra options.
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        body["temperature"] = temperature
    # adds every extra option to the body (nothing, for the Triage agent); DeepInfra: the reasoning switch is translated
    body.update(_deepinfra_options(options) if PROVIDER == llm_config.DEEPINFRA else options)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"  # the model decides if it needs a tool

    problem = ""
    started = time.perf_counter()
    for attempt in range(1, ATTEMPTS + 1):
        # 1. Send the request. Timeouts and network problems raise an error: we note it and try again.
        request_start = time.perf_counter()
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
            seconds = time.perf_counter() - request_start
            data = response.json()
            choices = data.get("choices")
            if choices:
                try:
                    meta = _build_meta(data, choices[0], seconds, time.perf_counter() - started, attempt)
                except Exception:  # noqa: BLE001 - the metadata never breaks an answered call: unknown (None)
                    meta = None
                return Reply(choices[0]["message"], meta)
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


# The Diagnosis and Reporting agents also use this function, with its old name "chat".
chat = call_llm_model
