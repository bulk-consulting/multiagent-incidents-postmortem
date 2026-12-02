"""Offline guard: blocks every network connection outside this machine (the LLM endpoint included) for the rest of the
process. Used by the offline regression (agents/run_offline_tests.py); a blocked attempt raises ExternalCallBlocked
at once, before any byte leaves the machine, and is recorded so the regression fails.

Why at the socket level: the LLM clients read the key and the endpoint from .env (load_dotenv and similar), so
replacing NVIDIA_API_KEY in the environment does not stop a real call. Every Python client (httpx, requests,
langchain) opens its connection through the socket module, whatever the configuration says.

Allowed: loopback (127.0.0.0/8, ::1, "localhost") and Unix sockets: the local database of the read-only checks.
Limitation: C libraries that open sockets themselves (libpq, behind psycopg) do not go through this module; they only
reach the local database configured in .env. ExternalCallBlocked is not an OSError, so the clients' retry loops
(which retry on transport errors) do not catch it: the test stops at the first attempt.

Usage:
    python -m agents.shared.offline_guard <module> [args]   # runs <module> as __main__ with the guard installed
    from agents.shared import offline_guard; offline_guard.install()
"""
from __future__ import annotations

import ipaddress
import os
import runpy
import socket
import sys

ENV_FLAG = "INCIDENT_COPILOT_OFFLINE"   # set by install(): child processes started by a test can check it
BLOCKED: list[str] = []                 # the attempts blocked in this process ("host:port")
_installed = False


class ExternalCallBlocked(RuntimeError):
    """A network connection outside this machine was attempted during an offline run."""


def _is_local(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).strip("[]").lower()
    if host in ("", "localhost", "localhost.localdomain") or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False  # a name that is not localhost: resolving it is already an external call (DNS)


def _block(host, port):
    where = f"{host}:{port}"
    BLOCKED.append(where)
    print(f"[offline_guard] BLOCKED external connection to {where}", file=sys.stderr, flush=True)
    raise ExternalCallBlocked(f"offline run: external connection to {where} blocked (no real LLM or network calls)")


def install() -> None:
    """Idempotent. Patches socket.getaddrinfo, socket.create_connection and socket.socket.connect/connect_ex."""
    global _installed
    if _installed:
        return
    original_getaddrinfo = socket.getaddrinfo
    original_create_connection = socket.create_connection
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def getaddrinfo(host, port, *args, **kwargs):
        if not _is_local(host):
            _block(host, port)
        return original_getaddrinfo(host, port, *args, **kwargs)

    def create_connection(address, *args, **kwargs):
        if not _is_local(address[0]):
            _block(*address[:2])
        return original_create_connection(address, *args, **kwargs)

    def _check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
            _block(*address[:2])

    def connect(self, address):
        _check(self, address)
        return original_connect(self, address)

    def connect_ex(self, address):
        _check(self, address)
        return original_connect_ex(self, address)

    # the embedding model is in the local Hugging Face cache: no version check on the hub (set before any import)
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    socket.getaddrinfo = getaddrinfo
    socket.create_connection = create_connection
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    os.environ[ENV_FLAG] = "1"
    _installed = True


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    # the imported module, not this __main__ copy: a test that imports the guard must share the same patches and the
    # same BLOCKED list (python -m runs this file as a second module object)
    from agents.shared import offline_guard as guard
    guard.install()
    module = sys.argv[1]
    sys.argv = [module] + sys.argv[2:]
    code = 0
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
    if guard.BLOCKED:  # even if the test caught the exception, the run is not offline
        print(f"[offline_guard] {len(guard.BLOCKED)} external connection attempt(s) blocked: {sorted(set(guard.BLOCKED))}",
              file=sys.stderr, flush=True)
        return 3
    return code


if __name__ == "__main__":
    sys.exit(main())
