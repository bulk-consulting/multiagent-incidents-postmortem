"""Experimental capture of the context given to the agents (docs/E5_Orchestrated_Multi_Agent_System/E5_RAG_Context_Instrumentation_Plan.md).

Modes (chosen explicitly per run, never by a global setting):
    off       the default: nothing is captured
    metadata  IDs, scores, positions, reasons, hashes and sizes; no text (no queries, chunks, messages or answers)
    text      metadata plus the texts, redacted, written outside git (only the experiment runners can turn it on)

The capture never changes what the agents see: it reads values that already exist and works on copies. A failure
inside the capture is recorded (stage + error type) and marks the capture as incomplete; it is never raised into the
agent. Redaction works only on the copy that is recorded, and the hash of the ORIGINAL text is kept too.

No dependency on LangChain, LangGraph or the LLM provider (messages are read by duck typing).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

MODES = ("off", "metadata", "text")
SCHEMA_VERSION = "2"  # 2: provenance statuses, section as a text field, free ids/names from the model as text fields
REDACTION_VERSION = "2"  # "2" (2026-12-02): DEEPINFRA_API_KEY in the list and the keys exported in the process environment; "1" in older traces

# Known secret shapes (redaction rule set version REDACTION_VERSION)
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


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def text_field(text, mode: str) -> dict:
    """What is recorded about a text: always the SHA-256 and the size of the ORIGINAL; in text mode also the redacted
    copy, its hash and size when redaction changed it. A missing text is recorded as such."""
    if text is None:
        return {"missing": True}
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, sort_keys=True, default=str)
    out = {"sha256": sha256(text), "chars": len(text)}
    if mode == "text":
        redacted, changed = redact(text)
        out["redacted"] = changed
        if changed:
            out.update({"redacted_sha256": sha256(redacted), "redacted_chars": len(redacted)})
        out["text"] = redacted
    return out


# ---------------------------------------------------------------- configuration and identity

@dataclass(frozen=True)
class TraceConfig:
    """Mode and identity of one capture. ids: run_id, case, variation (the experimental input variant), agent,
    research_round (the agent's own refinement round), ... Built by the runners; the graph and the API never build one."""
    mode: str = "off"
    ids: dict = field(default_factory=dict)

    @property
    def on(self) -> bool:
        return self.mode != "off"

    def to_state(self) -> dict:
        return {"mode": self.mode, "ids": dict(self.ids)}


def experiment_config(mode: str, allow_text: bool = False, **ids) -> TraceConfig:
    """The only way to get a capture that is on. Text capture needs allow_text=True (the experiment runners)."""
    if mode not in MODES:
        raise ValueError(f"unknown context trace mode {mode!r}; expected one of {MODES}")
    if mode == "text" and not allow_text:
        raise ValueError("text capture is allowed only in the authorized experiment runners (allow_text=True)")
    return TraceConfig(mode, ids)


def config_from_state(value) -> TraceConfig:
    if not value:
        return TraceConfig()
    if isinstance(value, TraceConfig):
        return value
    return TraceConfig(value.get("mode", "off"), dict(value.get("ids") or {}))


# ---------------------------------------------------------------- identifiers that may come from the model

_ID = re.compile(r"[A-Z]{2,6}-\d{1,5}")            # incident ids (DAN-123); anything else is free text
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]{0,63}")  # tool names


def id_field(value, mode: str):
    """An incident id written by the model: kept as is when it has the shape of an id, else recorded as text."""
    return value if isinstance(value, str) and _ID.fullmatch(value) else text_field(value, mode)


def name_field(value, mode: str):
    """A tool name written by the model: kept as is when it is an identifier, else recorded as text."""
    return value if value is None or (isinstance(value, str) and _NAME.fullmatch(value)) else text_field(value, mode)


# ---------------------------------------------------------------- records

def passage_key(post_mortem_id: str, passage: dict) -> str:
    """Stable key of a passage, NOT based on its text: incident, origin, query source, hash of the query and the
    exact similarity returned by the search. Used to follow a chunk from retrieval to the findings and the Diagnosis
    without putting chunk_id in the functional findings."""
    parts = [post_mortem_id, passage.get("origin"), passage.get("query_source"),
             sha256(str(passage.get("query") or "")), repr(float(passage.get("similarity") or 0.0))]
    return sha256(json.dumps(parts))[:20]


def _candidate_identity(candidate: dict):
    """A chunk is identified by its chunk_id; without one (an old or partial record), by the hash of its content, so
    two different chunks without chunk_id are not merged into one."""
    chunk_id = candidate.get("chunk_id")
    return ("chunk_id", chunk_id) if chunk_id is not None else ("content_sha256", candidate.get("content_sha256"))


def add_provenance(provenance: dict, key: str, entry: dict) -> None:
    """Adds the chunk behind one passage key. The key does not identify the chunk (two different chunks of one
    incident, same query, origin and similarity, share it), so a key that already points to ANOTHER chunk is
    neither overwritten nor kept silently: it becomes ambiguous (chunk_id None) and keeps every candidate, each with
    the hash of its content. The same chunk seen again changes nothing. Entries already marked ambiguous (e.g. from
    an earlier round) are merged candidate by candidate."""
    current = provenance.get(key)
    incoming = entry.get("candidates") or [entry]
    if current is None and len(incoming) == 1:
        provenance[key] = dict(entry)
        return
    candidates = {}
    for candidate in ((current.get("candidates") or [current]) if current else []) + incoming:
        candidates.setdefault(_candidate_identity(candidate),
                              {k: v for k, v in candidate.items() if k not in ("candidates", "ambiguous")})
    if len(candidates) == 1:
        if current is None:
            provenance[key] = dict(next(iter(candidates.values())))
        return
    provenance[key] = {"post_mortem_id": (current or entry).get("post_mortem_id"), "chunk_id": None, "ambiguous": True,
                       "candidates": sorted(candidates.values(), key=lambda c: (str(c.get("chunk_id")),
                                                                               str(c.get("content_sha256"))))}


def merge_provenance(target: dict, source: dict | None) -> None:
    for key, entry in (source or {}).items():
        add_provenance(target, key, entry)


# provenance_status of a passage in the findings (a key that exists does not mean the chunk is known):
#   resolved             one candidate, with chunk_id, and its content hash matches the passage
#   resolved_by_content  the key is ambiguous; exactly one of ITS candidates has the passage's content hash
#   ambiguous            the key is ambiguous and the content hash matches none or more than one candidate
#   content_mismatch     one candidate, but its content hash is not the passage's (the real chunk was not recorded)
#   chunk_id_missing     the chunk was determined, but its record has no chunk_id
#   absent               no entry for the key
PROVENANCE_STATUSES = ("resolved", "resolved_by_content", "ambiguous", "content_mismatch", "chunk_id_missing", "absent")


def resolve_chunk(entry: dict | None, content) -> dict:
    """The chunk_id of one functional passage from its provenance entry (see PROVENANCE_STATUSES). chunk_id is given
    only when the identity is certain; the content hash is compared only with the candidates of the passage's key."""
    if entry is None:
        return {"chunk_id": None, "provenance_found": False, "provenance_status": "absent"}
    digest = sha256(content if isinstance(content, str) else "")
    if not entry.get("ambiguous"):
        if entry.get("content_sha256") not in (None, digest):
            return {"chunk_id": None, "provenance_found": True, "provenance_status": "content_mismatch"}
        chunk_id = entry.get("chunk_id")
        return {"chunk_id": chunk_id, "provenance_found": True,
                "provenance_status": "resolved" if chunk_id is not None else "chunk_id_missing"}
    candidates = entry.get("candidates") or []
    matches = [c for c in candidates if c.get("content_sha256") == digest]
    out = {"chunk_id": None, "provenance_found": True, "provenance_ambiguous": True,
           "candidate_chunk_ids": [c.get("chunk_id") for c in candidates], "content_matches": len(matches)}
    if len(matches) != 1:
        out.update({"provenance_status": "ambiguous", "resolution": None,
                    "ambiguity_reason": "no_content_match" if not matches else "multiple_content_matches"})
    elif matches[0].get("chunk_id") is None:
        out.update({"provenance_status": "chunk_id_missing", "resolution": "content_sha256_among_candidates"})
    else:
        out.update({"chunk_id": matches[0]["chunk_id"], "provenance_status": "resolved_by_content",
                    "resolution": "content_sha256_among_candidates"})
    return out


def link_passages(research_record: dict, diagnosis_record: dict) -> list[dict]:
    """Joins what the Diagnosis received with the Research record of the SAME round: by incident, round, position of
    the passage and passage_key. Each row says whether the key at that position is the same on both sides; the
    chunk_id and provenance_status come from the Research record (the Diagnosis never picks a chunk)."""
    r_round = (research_record.get("ids") or {}).get("research_round")
    d_round = diagnosis_record.get("research_round")
    if r_round is not None and d_round is not None and r_round != d_round:
        raise ValueError(f"research round {r_round} is not the diagnosis round {d_round}")
    included = [f for f in research_record.get("findings", []) if f.get("included")]
    rows = []
    for index, received in enumerate(diagnosis_record.get("findings_received", [])):
        research = included[index] if index < len(included) else None
        same_incident = research is not None and research["post_mortem_id"] == received["post_mortem_id"]
        passages = research["passages"] if same_incident else []
        for position, key in enumerate(received.get("passage_keys", []), 1):
            match = passages[position - 1] if position <= len(passages) else None
            linked = match is not None and match["key"] == key
            rows.append({"post_mortem_id": received["post_mortem_id"], "research_round": d_round, "position": position,
                         "passage_key": key, "linked": linked,
                         "chunk_id": match.get("chunk_id") if linked else None,
                         "provenance_status": match.get("provenance_status") if linked else "absent"})
    return rows


def chunk_record(raw: dict, mode: str) -> dict:
    """A chunk as returned by rag/busca.py: chunk_id, similarity, the content stored in the database (original) and
    the text after _secao_e_texto (header removed, stripped), with the transformations applied."""
    original = raw.get("conteudo_original")
    normalized = raw.get("content")
    out = {"chunk_id": raw.get("chunk_id"), "similarity": raw.get("similaridade", raw.get("similarity")),
           "section": text_field(raw.get("secao", raw.get("section")), mode)}  # a corpus heading: text, not metadata
    if original is not None:
        out["original"] = text_field(original, mode)
        out["transform"] = {"header_removed": original.lstrip().startswith("Company: "),
                            "changed": original != normalized}
    out["normalized"] = text_field(normalized, mode)
    return out


def message_record(message, mode: str) -> dict:
    """One message as passed to the LLM client (LangChain message or {"role", "content"} dict). The artifact of a
    tool message is never recorded (it is not sent to the model)."""
    if isinstance(message, dict):
        out = {"role": message.get("role"), "content": text_field(message.get("content"), mode)}
        calls = message.get("tool_calls") or []
    else:
        out = {"role": getattr(message, "type", type(message).__name__), "content": text_field(message.content, mode)}
        if getattr(message, "name", None):
            out["name"] = message.name
        if getattr(message, "tool_call_id", None):
            out["tool_call_id"] = message.tool_call_id
        calls = getattr(message, "tool_calls", None) or []
        invalid = getattr(message, "invalid_tool_calls", None) or []
        if invalid:
            out["invalid_tool_calls"] = [{"name": name_field(c.get("name"), mode), "args": text_field(c.get("args"), mode),
                                          "error": text_field(str(c.get("error")), mode)} for c in invalid]
    if calls:
        out["tool_calls"] = [{"name": name_field(c.get("name") or (c.get("function") or {}).get("name"), mode),
                              "id": c.get("id"),  # provider id, joins with tool_call_id
                              "args": text_field(c.get("args", (c.get("function") or {}).get("arguments")), mode)}
                             for c in calls]
    return out


class Capture:
    """Collects events of one agent run and the failures of the capture itself."""

    def __init__(self, cfg: TraceConfig):
        self.cfg = cfg
        self.events: list[dict] = []
        self.failures: list[dict] = []

    def add(self, event: dict) -> None:
        self.events.append(event)

    def safe(self, stage: str, fn):
        """Runs a capture step; a failure is recorded (stage + error type only, no message) and returns None."""
        try:
            return fn()
        except Exception as error:  # noqa: BLE001 - the capture must never break the agent
            self.failures.append({"stage": stage, "error_type": type(error).__name__})
            return None


def failure(stage: str, error: BaseException) -> dict:
    return {"stage": stage, "error_type": type(error).__name__}


# ---------------------------------------------------------------- persistence (experiment runners)

DEFAULT_MAX_BYTES = 200 * 1024 * 1024  # 200 MiB per trace file; no rotation
_IGNORE_TEXT = "# context traces: never versioned\n*\n"
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}")


class TraceDirError(ValueError):
    """The trace directory or file cannot be used safely; raised by TraceWriter before any model call."""


def _git(cwd: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_top(directory: Path) -> Path | None:
    """Top of the git work tree that contains `directory` (it may not exist yet), or None outside any repository."""
    anchor = directory
    while not anchor.exists():
        anchor = anchor.parent
    try:
        result = _git(anchor, "rev-parse", "--show-toplevel")
    except OSError:  # no git executable: refuse only if a repository is visible
        if any((parent / ".git").exists() for parent in [anchor, *anchor.parents]):
            raise TraceDirError(f"{directory} is inside a git repository, but git is not available to check it")
        return None
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 else None


def _related(entry: Path) -> bool:
    """Files that belong to the captures: our own .gitignore, trace files and their summaries."""
    if entry.name == ".gitignore":
        return entry.is_file() and entry.read_text(errors="replace") == _IGNORE_TEXT
    return entry.is_file() and (entry.name.endswith(".jsonl") or entry.name.endswith(".summary.json"))


def _create_exclusive(path: Path, data: bytes = b"") -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # 0600: only the user (where supported)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


class TraceWriter:
    """One JSONL file per experiment run. Everything is checked in __init__, so the runners build the writer before
    the first model call:
      - the directory path is resolved; it must be a directory (or not exist yet);
      - inside a git repository: no tracked file under the directory, the trace path must be ignored by git and must
        not be tracked; an existing .gitignore is never changed;
      - a .gitignore with "*" is created only in a new directory or one holding only capture files;
      - outside a repository any directory works (no .gitignore is added next to unrelated files);
      - the trace file is created exclusively (0600): an existing run_id is refused, nothing is appended to it.
    Writes are limited to max_bytes (UTF-8, newline included), checked under the lock: a record that does not fit
    is not written (no partial line) and SizeLimit is recorded. Failures never raise from write() or summary()."""

    def __init__(self, directory: str | Path, run_id: str, max_bytes: int = DEFAULT_MAX_BYTES):
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise TraceDirError(f"invalid run_id {run_id!r} (letters, digits, '_', '-', '.')")
        self.directory = Path(directory).expanduser().resolve()
        if self.directory.exists() and not self.directory.is_dir():
            raise TraceDirError(f"{self.directory} exists and is not a directory")
        self.path = self.directory / f"{run_id}.jsonl"
        self.summary_path = self.directory / f"{run_id}.summary.json"
        top = _git_top(self.directory)
        if top is not None:
            tracked = _git(top, "ls-files", "--", str(self.directory)).stdout.split()
            if tracked:
                raise TraceDirError(f"{self.directory} contains files tracked by git ({len(tracked)}); choose another directory")
        new = not self.directory.exists()
        if new:
            self.directory.mkdir(parents=True, mode=0o700)
        ignore = self.directory / ".gitignore"
        if not ignore.exists() and all(_related(e) for e in self.directory.iterdir()):
            _create_exclusive(ignore, _IGNORE_TEXT.encode())
        if top is not None:
            if _git(top, "check-ignore", "-q", "--", str(self.path)).returncode != 0:
                raise TraceDirError(f"git would not ignore {self.path} (an existing .gitignore or unrelated files in "
                                    f"{self.directory}); use a new directory or one ignored by git")
            if _git(top, "ls-files", "--error-unmatch", "--", str(self.path)).returncode == 0:
                raise TraceDirError(f"{self.path} is tracked by git")
        if self.summary_path.exists():
            raise TraceDirError(f"run_id {run_id!r} already exists in {self.directory} (summary found); not reused")
        try:
            _create_exclusive(self.path)
        except FileExistsError:
            raise TraceDirError(f"run_id {run_id!r} already exists in {self.directory}; a trace file is never reused") from None
        self.max_bytes = max_bytes
        self.bytes = 0
        self.lines = 0
        self.write_failures: list[dict] = []
        self.summary_failures: list[dict] = []
        self._lock = threading.Lock()

    def write(self, record: dict) -> int | None:
        """Appends one record; returns its line number (1-based) or None if it was not written."""
        try:
            data = (json.dumps({"schema_version": SCHEMA_VERSION, "redaction_version": REDACTION_VERSION,
                                "written_at": time.strftime("%Y-%m-%dT%H:%M:%S"), **record},
                               ensure_ascii=False, default=str) + "\n").encode("utf-8")
        except Exception as error:  # noqa: BLE001
            with self._lock:
                self.write_failures.append(failure("write", error))
            return None
        with self._lock:
            if self.bytes + len(data) > self.max_bytes:
                self.write_failures.append({"stage": "write", "error_type": "SizeLimit"})
                return None
            try:
                with self.path.open("ab") as f:
                    f.write(data)
            except Exception as error:  # noqa: BLE001
                self.write_failures.append(failure("write", error))
                return None
            self.bytes += len(data)
            self.lines += 1
            return self.lines

    def summary(self) -> dict:
        """Records, bytes, SHA-256 and completeness of the file. A failure reading it is recorded, never raised."""
        digest = size = None
        try:
            content = self.path.read_bytes()
            digest, size = hashlib.sha256(content).hexdigest(), len(content)
        except Exception as error:  # noqa: BLE001
            self.summary_failures.append(failure("summary_read", error))
        return {"file": str(self.path), "lines": self.lines, "bytes_written": self.bytes, "size_bytes": size,
                "max_bytes": self.max_bytes, "sha256": digest,
                "complete": not self.write_failures and not self.summary_failures and size == self.bytes,
                "write_failures": list(self.write_failures), "summary_failures": list(self.summary_failures)}

    def finish(self) -> dict:
        """The final summary, also written next to the trace (<run_id>.summary.json, created exclusively)."""
        summary = self.summary()
        try:
            _create_exclusive(self.summary_path, (json.dumps(summary, indent=1) + "\n").encode("utf-8"))
            summary["summary_file"] = str(self.summary_path)
        except Exception as error:  # noqa: BLE001
            summary["summary_file"] = None
            summary["complete"] = False
            summary["summary_failures"] = summary["summary_failures"] + [failure("summary_write", error)]
        return summary


def persist(writer: TraceWriter, envelope: dict, record: dict | None, agent_error: BaseException | None = None) -> dict:
    """Writes one capture and returns the reference the runners save in the results. Three failures, kept apart:
      agent_status "failed"        the agent raised (its functional result is handled by the runner as before)
      record_status "incomplete"   the capture itself failed (or produced no record)
      persisted false              the record could not be written (write() returned None)
    status is "complete" only when none of them happened."""
    if not record:
        record = {"status": "incomplete", "failures": [{"stage": "missing_record", "error_type": None}]}
    agent = {"agent_status": "failed", "agent_error_type": type(agent_error).__name__} if agent_error else {"agent_status": "ok"}
    line = writer.write({**envelope, **agent, "record": record})
    record_status = record.get("status") or "incomplete"
    return {"line": line, "persisted": line is not None, **agent, "record_status": record_status,
            "status": "complete" if line is not None and not agent_error and record_status == "complete" else "incomplete"}
