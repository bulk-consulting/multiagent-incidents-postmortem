"""Test: agents/shared/offline_guard.py blocks connections outside this machine, whatever .env says. Only
documentation addresses that cannot be reached (203.0.113.0/24, TEST-NET-3, and the reserved .invalid domain) are
used, so even a broken guard never reaches the LLM endpoint.

Run from the repository root:
    python -m agents.shared.tests.test_offline_guard
"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from agents.shared import offline_guard as og
from agents.triage.tests.checks import Checker

checker = Checker()
og.install()
og.install()  # idempotent
UNREACHABLE = "203.0.113.10"


def blocked(fn):
    t0 = time.time()
    try:
        fn()
    except og.ExternalCallBlocked:
        return time.time() - t0 < 5
    except Exception as error:  # any other error means the call got past the guard
        print(f"    (not blocked by the guard: {type(error).__name__}: {error})")
        return False
    return False


print("Blocked")
checker.check("a raw socket to an external address", blocked(lambda: socket.create_connection((UNREACHABLE, 443), timeout=3)))
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
checker.check("socket.connect and connect_ex to an external address",
              blocked(lambda: s.connect((UNREACHABLE, 443))) and blocked(lambda: s.connect_ex((UNREACHABLE, 443))))
s.close()
checker.check("resolving an external name (DNS is already an external call)", blocked(lambda: socket.getaddrinfo("example.invalid", 443)))

import httpx  # noqa: E402
import requests  # noqa: E402

checker.check("httpx (the Triage, Diagnosis and Reporting client) fails at once, not as a retried transport error",
              blocked(lambda: httpx.get(f"https://{UNREACHABLE}/v1/models", timeout=3)))
checker.check("requests", blocked(lambda: requests.get(f"https://{UNREACHABLE}/v1/models", timeout=3)))

from agents.shared import llm_client as llm  # noqa: E402

# A made-up key, set only in this process: the client gets as far as opening the connection whether or not a .env with a real
# key exists (NIM reads the key from the .env only, never from the process environment), and no real key is ever used here.
saved = llm.API_KEY, llm.BASE_URL, llm.WAIT_SECONDS
llm.API_KEY, llm.BASE_URL, llm.WAIT_SECONDS = "offline-guard-fake-key-not-a-secret", f"https://{UNREACHABLE}/v1", 0
try:
    checker.check("the shared LLM client (fake key, unreachable URL) is blocked at the first attempt",
                  blocked(lambda: llm.call_llm_model([{"role": "user", "content": "x"}], max_tokens=1)))
finally:
    llm.API_KEY, llm.BASE_URL, llm.WAIT_SECONDS = saved


def chat_nvidia():
    from langchain_nvidia_ai_endpoints import ChatNVIDIA
    ChatNVIDIA(model="m", api_key="x", base_url=f"https://{UNREACHABLE}/v1", timeout=3).invoke("x")


checker.check("the Research client (ChatNVIDIA, requests/aiohttp underneath) is blocked", blocked(chat_nvidia))
checker.check("every attempt is recorded; the environment flag and the Hugging Face offline mode are set",
              len(og.BLOCKED) >= 7 and os.environ.get(og.ENV_FLAG) == "1" and os.environ.get("HF_HUB_OFFLINE") == "1")

print("\nAllowed")
server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server.bind(("127.0.0.1", 0))
server.listen(1)
threading.Thread(target=lambda: server.accept()[0].close(), daemon=True).start()
try:
    socket.create_connection(("127.0.0.1", server.getsockname()[1]), timeout=3).close()
    socket.getaddrinfo("localhost", 5432)
    local_ok = True
except Exception as error:
    print(f"    {type(error).__name__}: {error}")
    local_ok = False
server.close()
checker.check("loopback connections and the name localhost (the local database)", local_ok)

print("\nThe guard runner")
tmp = Path(tempfile.mkdtemp())
(tmp / "swallows_block.py").write_text(
    "import socket\ntry:\n    socket.create_connection(('203.0.113.10', 443), timeout=3)\nexcept Exception:\n    pass\n")
(tmp / "clean.py").write_text("print('ok')\n")
(tmp / "imports_guard.py").write_text("from agents.shared import offline_guard\n" + (tmp / "swallows_block.py").read_text())
env = {**os.environ, "PYTHONPATH": f"{tmp}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"}
env.pop(og.ENV_FLAG, None)
run = lambda m: subprocess.run([sys.executable, "-m", "agents.shared.offline_guard", m], env=env, capture_output=True, text=True, timeout=60)
checker.check("a suite that catches the blocked call still fails the run (exit 3)", run("swallows_block").returncode == 3)
checker.check("... also when the suite imports the guard itself (one module, one list of attempts)", run("imports_guard").returncode == 3)
checker.check("a suite without network calls passes (exit 0)", run("clean").returncode == 0)

from agents import run_offline_tests as rot  # noqa: E402

suites = rot.offline_suites()
checker.check("the offline regression excludes the 5 real-LLM integration suites and keeps the others",
              not rot.INTEGRATION & set(suites) and len(rot.INTEGRATION) == 5 and "agents.shared.tests.test_offline_guard" in suites
              and "agents.research.tests.test_consolidation_10_10" in suites)

# the attempts above were on purpose (documentation addresses only): they are removed so the runner does not fail this
# suite; any other blocked attempt stays and fails it
og.BLOCKED[:] = [b for b in og.BLOCKED if not b.startswith((UNREACHABLE, "example.invalid"))]
checker.check("no blocked attempt other than the intentional ones", og.BLOCKED == [])
checker.finish()
