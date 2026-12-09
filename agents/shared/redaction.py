"""Removing secrets from a text before it is shown, logged or stored (error messages, logs, the trace of the graph). Moved
from agents/shared/context_trace.py in step 1 of the E7 refactor, unchanged (that module, the experimental context capture,
was removed in step 6).

Only copies are changed: the caller keeps the original (an exception is raised unchanged, so the retry policies and the
recognition of HTTP 429 still read the original text).

Known limits: only the shapes below and the values of the keys listed are recognized; a secret of another shape, or of a
key that is not in the list, is not.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

# Known secret shapes (rule set "2", 2026-12-02: with DEEPINFRA_API_KEY and the keys exported in the process environment)
_PATTERNS = [
    re.compile(r"nvapi-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{16,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/=]{8,}"),
    re.compile(r"(?i)\bAuthorization\s*:\s*\S+"),
    re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s:/@]+:)[^\s@/]+@"),  # user:password@ in URLs (keeps the user)
]
# Only these keys are loaded (from the .env and from the process environment), and only to be removed from the texts (never
# stored, never written). They are read ONCE per process, on the first redaction: a key configured or changed afterwards needs a restart.
_SECRET_ENV_KEYS = ("NVIDIA_API_KEY", "DEEPINFRA_API_KEY", "POSTGRES_PASSWORD", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN",
                    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")
_secret_values: list[str] | None = None
_secret_lock = threading.Lock()


def _secrets() -> list[str]:
    global _secret_values
    with _secret_lock:
        if _secret_values is None:
            values = []
            try:
                from dotenv import dotenv_values
                env = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
                values = [env[k] for k in _SECRET_ENV_KEYS if env.get(k) and len(env[k]) >= 6]
                url = env.get("DATABASE_URL") or ""
                match = re.match(r"^[a-z][a-z0-9+.\-]*://[^:/@]+:([^@]+)@", url)
                if match and len(match.group(1)) >= 4:
                    values.append(match.group(1))
            except Exception:  # noqa: BLE001 - no .env: only the patterns and the exported variables apply
                values = []
            # keys exported in the process environment (DeepInfra's is normally set there) are secrets too
            values += [os.environ[k] for k in _SECRET_ENV_KEYS if len(os.environ.get(k) or "") >= 6]
            _secret_values = sorted(set(values), key=len, reverse=True)
        return _secret_values


def redact(text: str) -> tuple[str, bool]:
    """(copy with the secrets replaced by [REDACTED], whether anything was replaced). The input is not changed."""
    redacted = text
    for value in _secrets():
        redacted = redacted.replace(value, "[REDACTED]")
    for pattern in _PATTERNS:
        redacted = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "[REDACTED]" + ("@" if m.groups() else ""),
                               redacted)
    return redacted, redacted != text
