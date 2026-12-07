"""The LLM endpoint, model and key the agents use: NVIDIA NIM only. One place, no network, no model call.

Used by the Research agent (on its first call) and by the HTTP client of the Triage, Diagnosis and Reporting agents,
agents/triage/llm.py (when it is imported). Read from the .env at the repository root, as always:
    NVIDIA_API_KEY, NVIDIA_BASE_URL (default https://integrate.api.nvidia.com/v1),
    LLM_MODEL (default nvidia/nemotron-3.5-super-vl-120b-a12b)
The process environment is NOT read for these: the .env decides.

DeepInfra support was removed in step 3 of the E7 refactor (the experiments that used it are at the tag e7-pre-refactor).
LLM_PROVIDER is still read, from the process environment first, then from the .env, only to refuse a configuration that
asks for another provider: unset, empty, blank or "nim" (any case) means NIM; any other value, "deepinfra" included, is an
error, never a silent switch to NIM. The HTTP client reports it at the call (its import does not break); the Research
agent on its first call.

What may be recorded (logs, traces, public settings): only provider, model and endpoint host, and only through safe_label:
the value as it is when it has the expected shape and contains no known secret, otherwise its hash and size. The key is
held in the config object but never in its repr, never in public() and never in an error message; the repr does not show
the full URL either (the NIM URL is not validated and could carry credentials).

Credentials are read when the process starts: the key (and the secrets the redaction removes, see redaction._secrets) are
not read again, so a credential configured or changed after the first call needs the process to be restarted.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

from dotenv import dotenv_values

from agents.shared import context_trace, redaction

ROOT = Path(__file__).resolve().parents[2]   # the repository root: agents/shared -> agents -> root
ENV_FILE = ROOT / ".env"                      # tests point this to a temporary file

NIM = "nim"
NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

# What a configuration label may look like when it is recorded as it is.
_LABEL_PATTERNS = {"provider": re.compile(r"[a-z][a-z0-9_\-]{0,31}"),
                   "model": re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/\-]{0,119}"),
                   "endpoint_host": re.compile(r"[A-Za-z0-9.\-:]{1,100}")}
LABEL_KINDS = tuple(_LABEL_PATTERNS)


def _is_hash_record(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"sha256", "chars"} and isinstance(value["sha256"], str)
            and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is not None and isinstance(value["chars"], int)
            and not isinstance(value["chars"], bool))


def safe_label(kind: str, value):
    """A configuration value (provider, model or endpoint_host) in the form that may be recorded. The value itself when it has
    the expected shape and the redaction would not change it (no key inside); anything else (free text, a URL with
    credentials, a key) as its hash and size, never as the value. None stays None; a value that is already a hash record is
    returned as it is (the function can be applied twice)."""
    if value is None:
        return None
    if _is_hash_record(value):
        return {"sha256": value["sha256"], "chars": value["chars"]}
    if isinstance(value, str) and _LABEL_PATTERNS[kind].fullmatch(value) and not redaction.redact(value)[1]:
        return value
    return context_trace.text_field(str(value), "metadata")


def label_text(label) -> str:
    """A label (from safe_label) as text for messages: the value, or a note with the size when it was hidden."""
    if isinstance(label, str):
        return label
    return f"<hidden: {label['chars']} characters>" if isinstance(label, dict) else "<none>"


def endpoint_host_of(url: str | None) -> str:
    """host[:port] of an address (no scheme, no path, no credentials); empty when there is none."""
    parsed = urlparse(url or "")
    try:
        port = parsed.port
    except ValueError:
        port = None
    return (parsed.hostname or "") + (f":{port}" if port else "")


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    model: str
    api_key: Optional[str] = field(default=None, repr=False)  # never printed

    @property
    def endpoint_host(self) -> str:
        return endpoint_host_of(self.base_url)

    def public(self) -> dict:
        """What may be recorded in telemetry and public settings: provider, model and the host of the endpoint,
        each through safe_label. No key, no path, no credentials."""
        return {"provider": safe_label("provider", self.provider), "model": safe_label("model", self.model),
                "endpoint_host": safe_label("endpoint_host", self.endpoint_host)}

    def __repr__(self) -> str:
        shown = {k: label_text(v) for k, v in self.public().items()}
        return (f"LLMConfig(provider={shown['provider']!r}, endpoint_host={shown['endpoint_host']!r}, "
                f"model={shown['model']!r}, api_key=<hidden>)")


def _read_env() -> Mapping[str, Optional[str]]:
    return dotenv_values(ENV_FILE)


def provider_name(env: Mapping | None = None, environ: Mapping | None = None) -> str:
    """Always "nim". LLM_PROVIDER (the process environment, then the .env) may be unset, empty, blank or "nim"; an empty or
    blank value counts as unset, so it falls through to the next source. Any other value is refused: there is no fallback."""
    env = _read_env() if env is None else env
    environ = os.environ if environ is None else environ
    raw = str(environ.get("LLM_PROVIDER") or "").strip() or str(env.get("LLM_PROVIDER") or "").strip()
    if raw.lower() == "deepinfra":
        raise ValueError("LLM_PROVIDER=deepinfra is no longer supported: DeepInfra was removed from the agents (E7 refactor; "
                         "its experiments are at the tag e7-pre-refactor). Only 'nim' is supported, and there is no fallback "
                         "to it: remove LLM_PROVIDER or set it to nim")
    if (raw or NIM).lower() != NIM:
        # the wrong value is shown only when it looks like a provider name; a key pasted here by mistake is not repeated
        raise ValueError(f"unknown LLM_PROVIDER {label_text(safe_label('provider', raw))!r}; expected 'nim' "
                         "(there is no fallback)")
    return NIM


def resolve(env: Mapping | None = None, environ: Mapping | None = None, require_key: bool = True) -> LLMConfig:
    """The NIM configuration. env: the .env values (default: the file ENV_FILE); environ: the process environment (default
    os.environ), read only for LLM_PROVIDER. require_key=False is for telemetry, which never needs the key."""
    env = _read_env() if env is None else env
    environ = os.environ if environ is None else environ
    provider_name(env, environ)  # refuses a configuration that asks for another provider
    # exactly as agents/research/agent.py read it before this module existed: the .env only, KeyError without the key
    return LLMConfig(provider=NIM, base_url=env.get("NVIDIA_BASE_URL", NIM_BASE_URL), model=env.get("LLM_MODEL", NIM_MODEL),
                     api_key=env["NVIDIA_API_KEY"] if require_key else env.get("NVIDIA_API_KEY"))


def public_settings(env: Mapping | None = None, environ: Mapping | None = None) -> dict:
    """provider, model and endpoint_host (each through safe_label), for telemetry; needs no key and makes no call."""
    return resolve(env, environ, require_key=False).public()


def make_chat_model(config: LLMConfig, *, temperature, max_completion_tokens, timeout):
    """ChatNVIDIA for NIM. The arguments are the ones the Research agent always used; only the endpoint, the model and the
    key come from the configuration. Nothing is sent at construction."""
    from langchain_nvidia_ai_endpoints import ChatNVIDIA
    return ChatNVIDIA(model=config.model, api_key=config.api_key, base_url=config.base_url, temperature=temperature,
                      max_completion_tokens=max_completion_tokens, timeout=timeout)
