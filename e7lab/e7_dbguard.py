"""Read-only PostgreSQL for the REAL runs of the lab (`e7_run.py cases`). Lab only: nothing of the evaluated system changes.

The evaluated system opens its connections itself, one per call: `psycopg.connect(os.environ["DATABASE_URL"])` in rag/busca.py (the two
searches) and `Connection.connect(...)` in orchestration/run.py (the state saver, which the E7 runner does not use: it runs with an
InMemorySaver). The lab does not touch those files. Before any project module is imported, `install()` replaces the two psycopg entries
(`psycopg.connect` and `psycopg.Connection.connect`) by a wrapper that, for EVERY connection the system opens:

    1. imposes the read-only mode in the connection's startup options (`-c default_transaction_read_only=on`, appended AFTER any option the
       caller or the DSN already carried, so it is the last word; the caller's other options are kept);
    2. VERIFIES it on that very connection, before the system runs a single statement of its own: `current_setting('default_transaction_read_only')`
       and `current_setting('transaction_read_only')` must both be `on` (the check is a read: no write is ever attempted, on the real database
       or anywhere), then rolls back whatever the check opened;
    3. sets `connection.read_only = True`, so every transaction the system begins is a `BEGIN READ ONLY` (belt and braces: the server refuses a write
       even if a session `SET` turned the default off);
    4. refuses the connection (it is closed, `ReadOnlyViolation` is raised) when the option cannot be imposed or the value is not `on`.

`ReadOnlyViolation` is a BaseException on purpose: the runner's `except Exception` and the retry policies do not swallow it, so the run stops.
Every refusal is also kept in STATE (`e7_run` turns a non-empty list into the breach exit code). `preflight()` opens one guarded connection
BEFORE the first case: if the protection cannot be imposed or verified the run ends before any investigation. `summary()` is what goes into the
run's provenance: counts, the first verification (values, autocommit, server version), the preflight and the refusals. It never holds the DSN, a
password or a host. The AsyncConnection entry is refused (the system does not use it, and it would escape the check).

Limits: what this proves is the state of each connection the system OPENED through psycopg; a connection opened by another library or by libpq
directly would not pass through here (the system uses none). The protection is the database's own read-only mode, not a revoked privilege: a
role without write rights would be a second layer, outside the lab's reach.
"""
from __future__ import annotations

import inspect
import json

OPTION = "-c default_transaction_read_only=on"
STATE: dict = {"installed": False, "verified": 0, "by_entry": {}, "first": None, "refusals": [], "preflight": None, "psycopg_version": None,
               "guarded": None}
_ORIGINAL: dict = {}


class ReadOnlyViolation(BaseException):
    """The read-only mode could not be imposed or verified on a connection. Not an Exception: nothing in the evaluated system's handlers catches it."""


def _refuse(kind: str, entry: str, detail: str | None = None):
    STATE["refusals"].append({"kind": kind, "entry": entry, **({"detail": detail} if detail else {})})
    raise ReadOnlyViolation(f"e7lab: database read-only protection: {kind} ({entry})")


def installed() -> bool:
    return STATE["installed"]


def merged_options(psycopg, conninfo, kwargs) -> str:
    """The options of the connection (the caller's `options=` wins over the DSN's, as libpq does) with the read-only option LAST. An invalid DSN
    raises psycopg's own error here, before anything is opened."""
    base = psycopg.conninfo.conninfo_to_dict(conninfo or "")
    own = kwargs.get("options") if "options" in kwargs else base.get("options")
    return ((own or "").strip() + " " + OPTION).strip()


def _values(row) -> list:
    return [str(v) for v in (row.values() if isinstance(row, dict) else row)]


def verify(conn, entry: str) -> dict:
    """On the connection just opened: both settings read from the server must be `on`; then the connection's read_only attribute is set."""
    try:
        row = conn.execute("SELECT current_setting('default_transaction_read_only'), current_setting('transaction_read_only')").fetchone()
        conn.rollback()  # the check must leave no transaction open (the system may set attributes next)
        values = _values(row)
    except Exception as error:  # noqa: BLE001 - whatever failed, the connection is not proven read-only
        _close(conn)
        _refuse("verification_failed", entry, type(error).__name__)
    if values != ["on", "on"]:
        _close(conn)
        _refuse("not_read_only", entry, "default_transaction_read_only=%s transaction_read_only=%s" % (values[0] if values else "?", values[1] if len(values) > 1 else "?"))
    try:
        conn.read_only = True
    except Exception as error:  # noqa: BLE001
        _close(conn)
        _refuse("read_only_attribute_refused", entry, type(error).__name__)
    info = getattr(conn, "info", None)
    return {"entry": entry, "default_transaction_read_only": values[0], "transaction_read_only": values[1], "autocommit": bool(getattr(conn, "autocommit", False)),
            "server_version": getattr(info, "server_version", None)}


def _close(conn) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001, S110 - already refused; nothing else to do with it
        pass


def install(psycopg=None) -> None:
    """Replaces the connection entries. BEFORE any project module is imported (they call `psycopg.connect` at use time, so a later install also
    works for them, but the lab installs first). A second install is refused."""
    if psycopg is None:
        import psycopg
    if STATE["installed"]:
        raise RuntimeError("e7_dbguard: already installed")
    original = psycopg.Connection.connect.__func__
    _ORIGINAL.update(module=psycopg, connection_connect=inspect.getattr_static(psycopg.Connection, "connect"), module_connect=psycopg.connect,
                     async_connect=getattr(getattr(psycopg, "AsyncConnection", None), "connect", None))

    def guarded(cls, conninfo="", **kwargs):
        entry = f"{cls.__name__}.connect"
        options = merged_options(psycopg, conninfo, kwargs)
        conn = original(cls, conninfo, **{**kwargs, "options": options})
        record = verify(conn, entry)
        STATE["verified"] += 1
        STATE["by_entry"][entry] = STATE["by_entry"].get(entry, 0) + 1
        STATE["first"] = STATE["first"] or record
        return conn

    psycopg.Connection.connect = classmethod(guarded)
    psycopg.connect = psycopg.Connection.connect
    if getattr(psycopg, "AsyncConnection", None) is not None:
        def refuse_async(cls, *args, **kwargs):
            _refuse("async_connection_not_supported", f"{cls.__name__}.connect")
        psycopg.AsyncConnection.connect = classmethod(refuse_async)
    STATE.update(installed=True, psycopg_version=getattr(psycopg, "__version__", None), guarded=guarded)


def uninstall() -> None:
    """For the tests only: puts the original entries back and clears the state."""
    psycopg = _ORIGINAL.get("module")
    if psycopg is not None:
        psycopg.Connection.connect = _ORIGINAL["connection_connect"]
        psycopg.connect = _ORIGINAL["module_connect"]
        if _ORIGINAL.get("async_connect") is not None:
            psycopg.AsyncConnection.connect = _ORIGINAL["async_connect"]
    _ORIGINAL.clear()
    STATE.update(installed=False, verified=0, by_entry={}, first=None, refusals=[], preflight=None, psycopg_version=None, guarded=None)


def preflight(environ, psycopg=None) -> dict:
    """One guarded connection before the first investigation: it must open and verify. Anything else ends the run here."""
    if psycopg is None:
        import psycopg
    if not STATE["installed"]:
        _refuse("not_installed", "preflight")
    url = environ.get("DATABASE_URL")
    if not url:
        _refuse("no_database_url", "preflight")
    if psycopg.connect.__func__ is not psycopg.Connection.connect.__func__:
        _refuse("entries_differ", "preflight")
    before = STATE["verified"]
    try:
        conn = psycopg.connect(url, connect_timeout=15)
    except ReadOnlyViolation:
        raise
    except Exception as error:  # noqa: BLE001 - the connection itself failed: nothing proven, nothing to investigate with
        _refuse("preflight_connection_failed", "preflight", type(error).__name__)
    _close(conn)
    if STATE["verified"] != before + 1:
        _refuse("preflight_not_verified", "preflight")
    STATE["preflight"] = {"ok": True, "verification": STATE["first"]}
    return STATE["preflight"]


def still_guarded() -> bool:
    psycopg = _ORIGINAL.get("module")
    return bool(psycopg is not None and STATE["installed"] and psycopg.Connection.connect.__func__ is STATE["guarded"]
                and psycopg.connect.__func__ is STATE["guarded"])


def summary() -> dict:
    """The provenance of the protection: what was imposed, what was verified, what was refused. No DSN, password or host."""
    return {"installed": STATE["installed"], "mechanism": "psycopg entries replaced in the lab process; startup option imposed and "
            "`default_transaction_read_only` + `transaction_read_only` read back from the server on each connection; connection.read_only=True",
            "option": OPTION, "psycopg_version": STATE["psycopg_version"], "connections_verified": STATE["verified"], "by_entry": dict(STATE["by_entry"]),
            "first_verification": STATE["first"], "preflight": STATE["preflight"], "refusals": list(STATE["refusals"]), "entries_still_guarded": still_guarded()}


def summary_json() -> str:
    return json.dumps(summary(), sort_keys=True)
