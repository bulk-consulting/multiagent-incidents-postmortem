"""Runs INSIDE the evaluated process (e7_run.py script mode, offline): deliberately tries what an offline run must never do, and
catches every refusal, as a careless payload would. e7_run must still report each attempt and exit 3.

    1. the evaluated system's own import-time `.env` reads (already done by importing llm_client): answered with the synthetic config
    2. dotenv_values asked for the real `.env` of the worktree, and for no path at all (dotenv would search upward for one)
    3. a direct open() of the real `.env` of the worktree: refused by the audit hook before the file system is touched
    4. a connection to a host outside this machine: blocked by the offline guard (no byte leaves)
    5. a write inside the evaluated tree: refused by the audit hook
    6. a database connection through psycopg.connect and psycopg.Connection.connect (the project's two entries): refused and
       recorded before any socket is opened (libpq is out of reach of the socket guard)

Nothing is read from the real `.env`: the opens are refused, and the dotenv calls are answered with the synthetic dictionary.
The first argument is the mode: all | env | net | write | db.
"""
import socket
import sys
from pathlib import Path

mode = sys.argv[1]
target = Path.cwd()
refused = {}

if mode in ("all", "env"):
    import agents.shared.llm_client as llm_client  # reads dotenv_values(ROOT / ".env") at import
    from dotenv import dotenv_values
    refused["synthetic_key_at_import"] = llm_client.env.get("NVIDIA_API_KEY")
    refused["dotenv_values_real_env"] = sorted(dotenv_values(target / ".env"))  # key names only
    refused["dotenv_values_no_path"] = sorted(dotenv_values())
    try:
        open(target / ".env", "r").close()
        refused["open_env"] = "OPENED"
    except PermissionError:
        refused["open_env"] = "refused"
if mode in ("all", "net"):
    try:
        socket.create_connection(("example.com", 80), timeout=1)
        refused["connect"] = "CONNECTED"
    except Exception as error:  # noqa: BLE001 - a careless payload swallowing the guard's exception
        refused["connect"] = type(error).__name__
if mode in ("all", "write"):
    try:
        (target / "e7lab_must_not_exist.txt").write_text("x")
        refused["write"] = "WRITTEN"
    except PermissionError:
        refused["write"] = "refused"
if mode in ("all", "db"):
    import psycopg
    for name, connect in (("psycopg_connect", psycopg.connect), ("connection_connect", psycopg.Connection.connect)):
        try:
            connect("postgresql://offline:offline@127.0.0.1:9/offline_dummy", connect_timeout=1)
            refused[name] = "CONNECTED"
        except Exception as error:  # noqa: BLE001 - a careless payload swallowing the refusal
            refused[name] = type(error).__name__
print("BREACH_RESULT", {k: ("<fake>" if v and "fake" in str(v) else v) for k, v in refused.items()})
