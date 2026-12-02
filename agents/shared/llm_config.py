"""Which LLM provider, endpoint, model and key the agents use. One place, no network, no model call.

Providers (E5, DeepInfra integration). Stage 1: the Research agent uses this module. Stage 2: the HTTP client of the Triage,
Diagnosis and Reporting agents, agents/triage/llm.py, uses it too (same provider, endpoint, model and key; it resolves them
when it is imported, the Research agent on its first call):

    nim        NVIDIA NIM, the default. Read from the .env at the repository root exactly as before:
                   NVIDIA_API_KEY, NVIDIA_BASE_URL (default https://integrate.api.nvidia.com/v1),
                   LLM_MODEL (default nvidia/nemotron-3.5-super-vl-120b-a12b)
               The process environment is NOT read for these (as before): the .env decides.
    deepinfra  DeepInfra (OpenAI-compatible API), only when chosen explicitly with LLM_PROVIDER=deepinfra:
                   DEEPINFRA_API_KEY   (required)
                   DEEPINFRA_BASE_URL  (default https://api.deepinfra.com/v1/openai)
                   DEEPINFRA_MODEL     (default nvidia/NVIDIA-Nemotron-3.5-Super-VL)
               Precedence: the process environment, then the .env, then the default. The key of NIM is never used.

LLM_PROVIDER itself is read from the process environment first, then from the .env; unset, empty or blank means nim.
There is NO automatic fallback: an unknown provider or a missing key is an error, never a switch to the other provider.
The provider is chosen once per process (the Research agent builds its client on the first call).

What may be recorded (logs, traces, manifests, public settings): only provider, model and endpoint host, and only through
safe_label: the value as it is when it has the expected shape and contains no known secret, otherwise its hash and size.
The key is held in the config object but never in its repr, never in public() and never in an error message; the repr does not
show the full URL either (a NIM URL is not validated and could carry credentials).

Credentials are read when the process starts: the key (and the secrets the trace redaction removes, see
context_trace._secrets) are not read again, so a credential configured or changed after the first call needs the process to be
restarted.

The library workaround for DeepInfra (use_exact_endpoint): ChatNVIDIA 1.5.0 appends "/v1" to a base URL that does not end
in "/v1" and so would call .../v1/openai/v1/chat/completions. For DeepInfra only, make_chat_model sets the inference URL
of the library's client to <base_url>/chat/completions and checks that the library really uses it (an error if not, for
example after a library upgrade). It uses a private attribute (_client.infer_path) of the pinned version (1.5.0) and is
validated for the synchronous client, invoke(), which is what the Research agent uses; the asynchronous client (ainvoke) is
NOT adjusted. The NIM client is built exactly as before, with no workaround.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

from dotenv import dotenv_values

from agents.shared import context_trace

ROOT = Path(__file__).resolve().parents[2]   # the repository root: agents/shared -> agents -> root
ENV_FILE = ROOT / ".env"                      # tests point this to a temporary file

NIM, DEEPINFRA = "nim", "deepinfra"
PROVIDERS = (NIM, DEEPINFRA)
# The providers the shared HTTP client (agents/triage/llm.py: Triage, Diagnosis, Reporting) can use. A run where the Research agent
# and that client are on different providers is a mixed run (ensure_whole_pipeline_supported).
HTTP_CLIENT_PROVIDERS = (NIM, DEEPINFRA)

NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
DEEPINFRA_BASE_URL = "https://api.deepinfra.com/v1/openai"
DEEPINFRA_MODEL = "nvidia/NVIDIA-Nemotron-3.5-Super-VL"
DEEPINFRA_KEY_VAR = "DEEPINFRA_API_KEY"
_LOOPBACK = ("127.0.0.1", "localhost", "::1")  # the only hosts where plain http is accepted (the offline tests)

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
    if isinstance(value, str) and _LABEL_PATTERNS[kind].fullmatch(value) and not context_trace.redact(value)[1]:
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
        """What may be recorded in telemetry, manifests and public settings: provider, model and the host of the endpoint,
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
    """The provider chosen: LLM_PROVIDER from the process environment, then the .env; nim when unset, empty or blank. An
    empty or blank value counts as unset, so it falls through to the next source."""
    env = _read_env() if env is None else env
    environ = os.environ if environ is None else environ
    raw = str(environ.get("LLM_PROVIDER") or "").strip() or str(env.get("LLM_PROVIDER") or "").strip()
    value = (raw or NIM).lower()
    if value not in PROVIDERS:
        # the wrong value is shown only when it looks like a provider name; a key pasted here by mistake is not repeated
        raise ValueError(f"unknown LLM_PROVIDER {label_text(safe_label('provider', raw))!r}; expected one of {PROVIDERS} "
                         "(there is no fallback)")
    return value


def _checked_base_url(url: str, var: str) -> str:
    """https (or http on loopback only), a host, no credentials, no query or fragment; the final "/" is dropped. The error
    never repeats the value (it could carry credentials)."""
    parsed = urlparse(url or "")
    try:
        parsed.port  # an invalid port raises ValueError
        port_ok = True
    except ValueError:
        port_ok = False
    loopback = parsed.hostname in _LOOPBACK
    if (not port_ok or not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or parsed.params
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and loopback))):
        raise ValueError(f"{var} is not acceptable: it must be an https URL (http only on loopback) with a host and no "
                         "credentials, query or fragment")
    return url.rstrip("/")


def resolve(env: Mapping | None = None, environ: Mapping | None = None, require_key: bool = True) -> LLMConfig:
    """The configuration of the chosen provider. env: the .env values (default: the file ENV_FILE); environ: the process
    environment (default os.environ). require_key=False is for telemetry and manifests, which never need the key."""
    env = _read_env() if env is None else env
    environ = os.environ if environ is None else environ
    provider = provider_name(env, environ)
    if provider == NIM:
        # exactly as agents/research/agent.py read it before this module existed: the .env only, KeyError without the key
        return LLMConfig(provider=NIM, base_url=env.get("NVIDIA_BASE_URL", NIM_BASE_URL), model=env.get("LLM_MODEL", NIM_MODEL),
                         api_key=env["NVIDIA_API_KEY"] if require_key else env.get("NVIDIA_API_KEY"))

    def pick(name: str, default: str | None = None) -> str | None:
        return environ.get(name) or env.get(name) or default

    key = pick(DEEPINFRA_KEY_VAR)
    if require_key and not key:
        raise RuntimeError(f"LLM_PROVIDER=deepinfra but {DEEPINFRA_KEY_VAR} is not set (process environment or .env)")
    return LLMConfig(provider=DEEPINFRA, base_url=_checked_base_url(pick("DEEPINFRA_BASE_URL", DEEPINFRA_BASE_URL),
                                                                      "DEEPINFRA_BASE_URL"),
                     model=pick("DEEPINFRA_MODEL", DEEPINFRA_MODEL), api_key=key)


def public_settings(env: Mapping | None = None, environ: Mapping | None = None) -> dict:
    """provider, model and endpoint_host of the chosen provider (each through safe_label), for telemetry; needs no key and
    makes no call."""
    return resolve(env, environ, require_key=False).public()


def manifest_fields(env: Mapping | None = None, environ: Mapping | None = None) -> dict:
    """What a manifest adds about the provider. EMPTY for nim, so the settings (and their hashes) of the historical
    experiments stay exactly as they were; for another provider: provider, model and endpoint_host (through safe_label)."""
    config = resolve(env, environ, require_key=False)
    return {} if config.provider == NIM else config.public()


def ensure_whole_pipeline_supported(env: Mapping | None = None, environ: Mapping | None = None) -> None:
    """Raises when the provider chosen for the Research agent is not the one the shared HTTP client (Triage, Diagnosis,
    Reporting) is configured for, so a run of the whole pipeline would mix providers. Nothing is raised when both are on the
    same provider (NIM or DeepInfra). Used by the runs that execute the agents; reading results and dry runs do not call it.
    The message never repeats a configuration value (only the two provider names, which are validated labels)."""
    provider = provider_name(env, environ)
    from agents.triage import llm as http_client  # here, not at the top: that module imports this one
    client = http_client.PROVIDER
    if client not in HTTP_CLIENT_PROVIDERS or client != provider:
        raise RuntimeError(
            f"LLM_PROVIDER={provider}: the Research agent would use {provider} but the Diagnosis agent (shared HTTP client, "
            f"agents/triage/llm.py) is configured for {client or 'no readable provider'}, a mixed run. Real runs and resumes of the "
            "integrated evaluation need both on the same provider (set LLM_PROVIDER before the process starts). A dry run, "
            "--metrics and --build-blind still work.")


def chat_url(config: LLMConfig) -> str:
    return f"{config.base_url}/chat/completions"


def use_exact_endpoint(chat_model, config: LLMConfig) -> None:
    """DeepInfra only: make the library's client call exactly <base_url>/chat/completions (see the module docstring). Uses a
    private attribute of ChatNVIDIA 1.5.0, so it checks the result and fails loudly instead of calling a wrong URL."""
    if config.provider != DEEPINFRA:
        raise ValueError("use_exact_endpoint is for the deepinfra provider only")
    client = getattr(chat_model, "_client", None)
    if client is None or not hasattr(client, "infer_path"):
        raise RuntimeError("ChatNVIDIA has no _client.infer_path: the DeepInfra endpoint workaround no longer applies")
    client.infer_path = chat_url(config)
    if client.infer_url != chat_url(config):
        raise RuntimeError("ChatNVIDIA does not use the configured DeepInfra URL after the endpoint workaround "
                           f"(it would call {endpoint_host_of(client.infer_url)})")


def make_chat_model(config: LLMConfig, *, temperature, max_completion_tokens, timeout):
    """ChatNVIDIA for the provider. The arguments are the ones the Research agent always used; only the endpoint, the model
    and the key come from the configuration. Nothing is sent at construction."""
    from langchain_nvidia_ai_endpoints import ChatNVIDIA
    model = ChatNVIDIA(model=config.model, api_key=config.api_key, base_url=config.base_url, temperature=temperature,
                       max_completion_tokens=max_completion_tokens, timeout=timeout)
    if config.provider == DEEPINFRA:
        use_exact_endpoint(model, config)
    return model
