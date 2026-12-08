"""Offline tests of e7_dbguard (the read-only protection of the PostgreSQL connections of a REAL run). No database, no network: the
connections are simulated (a stand-in `psycopg` module whose server computes `default_transaction_read_only` from the startup options, as
PostgreSQL does: the LAST `-c` wins). The negative controls are the point: a server that ignores the option, a verification that fails, an
option in the DSN or in the caller's arguments that tries to turn the mode off, a missing DSN, a refused connection. NOTHING here shows that the
real server behaves like the stand-in: that is checked by the preflight at the start of every real run (see the README).

Run:  <venv python> -I -B e7lab/tests/test_dbguard.py
"""
import json
import re
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import psycopg as real_psycopg  # noqa: E402

import e7_dbguard as g  # noqa: E402
from e7_check import Checker  # noqa: E402

checker = Checker()
SECRET = "s3cretpw-xyz"
URL = f"postgresql://user:{SECRET}@db.example.invalid:5432/app"


class TxStatus:
    IDLE, INTRANS = "idle", "in transaction"


class Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class Info:
    server_version = 160004


class Conn:
    """A stand-in connection: the server side is `Server`; `execute` answers the two current_setting reads from the startup options."""

    def __init__(self, options, server, autocommit=False, row_factory=None):
        self.server, self.autocommit, self.row_factory = server, autocommit, row_factory
        self.options, self.closed, self.rolled_back, self.statements, self.in_tx = options, False, 0, [], False
        self._read_only = None
        self.info = Info()

    @property
    def read_only(self):
        return self._read_only

    @read_only.setter
    def read_only(self, value):
        if self.in_tx:
            raise RuntimeError("cannot change read_only inside a transaction")
        self._read_only = value

    def execute(self, sql):
        self.statements.append(sql)
        if self.server.fail_check:
            raise OSError("the verification statement failed")
        self.in_tx = not self.autocommit
        value = self.server.effective(self.options)
        row = (value, value)
        if self.server.report_off:
            row = ("off", "off")
        if self.row_factory == "dict":
            row = {"default_transaction_read_only": row[0], "transaction_read_only": row[1]}
        return Cursor(row)

    def rollback(self):
        self.rolled_back += 1
        self.in_tx = False

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Server:
    def __init__(self, ignore_option=False, fail_check=False, report_off=False, refuse=False):
        self.ignore_option, self.fail_check, self.report_off, self.refuse = ignore_option, fail_check, report_off, refuse
        self.opened = []

    def effective(self, options):
        if self.ignore_option:
            return "off"
        value = "off"  # the server default of this stand-in
        for match in re.finditer(r"-c\s+default_transaction_read_only=(\w+)", options or ""):
            value = match.group(1)  # the last -c wins, as in PostgreSQL
        return value


class FakeConnection:
    server = None

    @classmethod
    def connect(cls, conninfo="", **kwargs):
        if cls.server.refuse:
            raise real_psycopg.OperationalError("connection refused")
        base = real_psycopg.conninfo.conninfo_to_dict(conninfo or "")
        options = kwargs.get("options") if "options" in kwargs else base.get("options")
        conn = Conn(options, cls.server, autocommit=kwargs.get("autocommit", False), row_factory="dict" if kwargs.get("row_factory") else None)
        cls.server.opened.append({"conninfo": conninfo, "kwargs": dict(kwargs), "options": options, "conn": conn})
        return conn


class FakeAsync:
    @classmethod
    def connect(cls, *args, **kwargs):
        raise AssertionError("the real async connect must never be reached")


def fresh(**server_kw):
    """A stand-in psycopg module (its own Connection subclass each time, the real conninfo parser) with the guard NOT installed."""
    g.uninstall()
    server = Server(**server_kw)
    connection_cls = type("Connection", (FakeConnection,), {"server": server})
    module = type(sys)("fake_psycopg")
    module.Connection, module.AsyncConnection = connection_cls, FakeAsync
    module.connect = connection_cls.connect
    module.conninfo = real_psycopg.conninfo
    module.__version__ = "0.test"
    return module, server


def violation(call):
    try:
        call()
    except g.ReadOnlyViolation:
        return True
    except BaseException:  # noqa: BLE001
        return False
    return False


print("1. The protection is imposed on the connection and verified on it")
m, s = fresh()
g.install(m)
conn = m.connect(URL)
opened = s.opened[0]
checker.check("both psycopg entries are replaced; the guard says they are still in place", g.installed() and g.still_guarded() and m.connect.__func__ is m.Connection.connect.__func__)
checker.check("the read-only option is in the startup options of the connection the system gets", opened["kwargs"]["options"] == g.OPTION and conn.options == g.OPTION)
checker.check("the connection is verified on itself before it is handed over: both settings read as `on`, the transaction of the check rolled back",
              conn.statements and "default_transaction_read_only" in conn.statements[0] and "transaction_read_only" in conn.statements[0] and conn.rolled_back == 1 and not conn.in_tx)
checker.check("connection.read_only is True afterwards (every transaction the system begins is BEGIN READ ONLY)", conn.read_only is True and not conn.closed)
first = g.summary()["first_verification"]
checker.check("the first verification is recorded with the values read, autocommit and the server version, and counted per entry",
              first == {"entry": "Connection.connect", "default_transaction_read_only": "on", "transaction_read_only": "on", "autocommit": False, "server_version": 160004}
              and g.summary()["connections_verified"] == 1 and g.summary()["by_entry"] == {"Connection.connect": 1})
conn2 = m.Connection.connect(URL, autocommit=True, prepare_threshold=0, row_factory=dict)
checker.check("the other entry (Connection.connect, autocommit, dict rows, as the state saver calls it) is guarded and verified too",
              s.opened[1]["kwargs"]["options"] == g.OPTION and s.opened[1]["kwargs"]["autocommit"] is True and conn2.read_only is True and g.summary()["connections_verified"] == 2)
checker.check("the provenance never holds the DSN, the password or the host",
              SECRET not in g.summary_json() and "db.example.invalid" not in g.summary_json() and "user:" not in g.summary_json())
try:
    g.install(m)
    second = False
except RuntimeError:
    second = True
checker.check("a second install is refused (the guard cannot be stacked or swapped by accident)", second)

print("\n2. Options that try to turn the mode off lose: the read-only option is appended LAST and the other options are kept")
for label, url, kwargs in (("the DSN carries default_transaction_read_only=off", URL + "?options=-c%20default_transaction_read_only%3Doff", {}),
                           ("the caller passes options= with it off", URL, {"options": "-c default_transaction_read_only=off"}),
                           ("the caller's other options are kept", URL, {"options": "-c search_path=incidents"})):
    m, s = fresh()
    g.install(m)
    c = m.connect(url, **kwargs)
    opt = s.opened[0]["kwargs"]["options"]
    checker.check(f"[{label}] imposed options end with the read-only option and the server reads `on`",
                  opt.endswith(g.OPTION) and s.effective(opt) == "on" and not c.closed and c.read_only is True)
checker.check("... the caller's own option is still there", "-c search_path=incidents" in s.opened[0]["kwargs"]["options"])
m, s = fresh()
g.install(m)
m.connect(URL + "?options=-c%20search_path%3Dx")
checker.check("... and so is one that came in the DSN", s.opened[0]["kwargs"]["options"].startswith("-c search_path=x") and s.opened[0]["kwargs"]["options"].endswith(g.OPTION))
real_dsn_options = g.merged_options(real_psycopg, URL + "?options=-c%20statement_timeout%3D5", {})
checker.check("[the real psycopg parser] the DSN's options are merged by the real psycopg.conninfo", real_dsn_options == "-c statement_timeout=5 " + g.OPTION)
try:
    g.merged_options(real_psycopg, "foo bar baz", {})
    invalid = False
except real_psycopg.Error:
    invalid = True
checker.check("... an invalid DSN raises psycopg's own error before anything is opened", invalid)

print("\n3. Negative controls: when the protection cannot be imposed or verified, no connection is handed over")
for label, kw in (("the server ignores the option (reads off)", {"ignore_option": True}), ("the server reports off", {"report_off": True})):
    m, s = fresh(**kw)
    g.install(m)
    raised = violation(lambda: m.connect(URL))
    checker.check(f"[{label}] ReadOnlyViolation, the connection is closed, the refusal is recorded (kind not_read_only)",
                  raised and s.opened[0]["conn"].closed and g.summary()["refusals"][0]["kind"] == "not_read_only" and g.summary()["connections_verified"] == 0)
m, s = fresh(fail_check=True)
g.install(m)
raised = violation(lambda: m.connect(URL))
checker.check("[the verification statement itself fails] refused (verification_failed), closed", raised and s.opened[0]["conn"].closed and g.summary()["refusals"][0]["kind"] == "verification_failed")
checker.check("... only the error TYPE is kept: no message, no DSN", "the verification statement failed" not in g.summary_json() and SECRET not in g.summary_json())
m, s = fresh(ignore_option=True)
g.install(m)
swallowed = False
try:
    try:
        m.connect(URL)
    except Exception:  # noqa: BLE001 - what the runner and the retry policies do
        swallowed = True
except g.ReadOnlyViolation:
    pass
checker.check("a handler `except Exception` (the runner's, the retry policies') does NOT swallow the refusal: it is a BaseException", not swallowed and not issubclass(g.ReadOnlyViolation, Exception))
m, s = fresh(refuse=True)
g.install(m)
try:
    m.connect(URL)
    err = None
except real_psycopg.OperationalError as e:
    err = e
checker.check("a connection the server refuses is psycopg's own error, never counted as verified", err is not None and g.summary()["connections_verified"] == 0 and not g.summary()["refusals"])
m, s = fresh()
g.install(m)
checker.check("the async entry is refused (the system does not use it; it would escape the check)", violation(lambda: m.AsyncConnection.connect(URL)) and g.summary()["refusals"][0]["kind"] == "async_connection_not_supported")
m, s = fresh()
g.install(m)
m.connect(URL)
m.Connection.connect = classmethod(lambda cls, *a, **k: None)  # something replaces the entry during the run
checker.check("an entry replaced during the run is detected (still_guarded False)", not g.still_guarded())

print("\n4. The preflight: one guarded connection before the first investigation")
m, s = fresh()
g.install(m)
pre = g.preflight({"DATABASE_URL": URL}, m)
checker.check("the preflight opens ONE connection, it is verified, the result is in the provenance",
              pre["ok"] and len(s.opened) == 1 and s.opened[0]["conn"].closed and g.summary()["preflight"]["verification"]["transaction_read_only"] == "on" and g.summary()["connections_verified"] == 1)
m, s = fresh()
g.install(m)
checker.check("no DATABASE_URL: refused before any connection is opened", violation(lambda: g.preflight({}, m)) and not s.opened and g.summary()["refusals"][0]["kind"] == "no_database_url")
m, s = fresh(ignore_option=True)
g.install(m)
checker.check("the option is not effective: the preflight refuses, so the run ends BEFORE the first case", violation(lambda: g.preflight({"DATABASE_URL": URL}, m)) and g.summary()["preflight"] is None)
m, s = fresh(refuse=True)
g.install(m)
checker.check("the server cannot be reached: refused (preflight_connection_failed), error type only",
              violation(lambda: g.preflight({"DATABASE_URL": URL}, m)) and g.summary()["refusals"][0] == {"kind": "preflight_connection_failed", "entry": "preflight", "detail": "OperationalError"})
g.uninstall()
checker.check("preflight without install is refused", violation(lambda: g.preflight({"DATABASE_URL": URL}, fresh()[0])))

print("\n5. The real psycopg entries (no connection is made: the DSN points to a closed local port)")
g.uninstall()
original_entry = real_psycopg.Connection.__dict__["connect"]
original_module_entry = real_psycopg.connect
g.install()
checker.check("installed on the real module: both entries replaced", g.installed() and g.still_guarded() and real_psycopg.Connection.__dict__["connect"] is not original_entry)
try:
    real_psycopg.connect("postgresql://u:p@127.0.0.1:9/none", connect_timeout=2)
    outcome = "connected"
except real_psycopg.OperationalError:
    outcome = "operational_error"
except BaseException as e:  # noqa: BLE001
    outcome = type(e).__name__
checker.check("a connection the system would open goes through the guard: here it fails to connect (psycopg's error, nothing verified, nothing refused)",
              outcome == "operational_error" and g.summary()["connections_verified"] == 0 and not g.summary()["refusals"])
g.uninstall()
checker.check("uninstall puts the original entries back", real_psycopg.Connection.__dict__["connect"] is original_entry and real_psycopg.connect == original_module_entry and not g.installed())

print("\n6. The wiring in e7_run (cases mode only) and the code left alone")
src = (LAB / "e7_run.py").read_text(encoding="utf-8")
install_at = src.index("e7_dbguard.install()")
checker.check("e7_run installs the guard in the cases mode, BEFORE the project's modules are imported (before `from agents.shared.redaction`)",
              'args.mode == "cases"' in src[install_at - 400:install_at] and install_at < src.index("from agents.shared.redaction import redact"))
checker.check("e7_run runs the preflight BEFORE the case loop, and only when the guard is installed (script mode keeps its offline block)",
              src.index("e7_dbguard.preflight(os.environ)") < src.index("for ordinal, case_id in enumerate(cases):") and "if e7_dbguard.installed():" in src)
checker.check("the protection goes into the results (`run.db_guard`) and into the run's summary; a refusal is a breach (exit code 3)",
              '"db_guard": e7_dbguard.summary()' in src and 'breach["db_guard_refusals"]' in src and 'breach["db_guard_refusals"]:' in src)
checker.check("the guard module writes nothing and opens no file", not re.search(r"\bopen\(|write_text|\.write\(|os\.environ\[", (LAB / "e7_dbguard.py").read_text(encoding="utf-8").split('"""', 2)[2]))
checker.finish()
