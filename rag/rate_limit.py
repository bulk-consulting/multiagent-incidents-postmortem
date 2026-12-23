"""
Pace of the calls to the LLM on the free NVIDIA NIM.

The account panel at build.nvidia.com shows "Your API Rate Limit: Up to 40 rpm". The "up to" is real: on 2026-11-18
we got 429 (Too Many Requests) at ~10–15 calls per minute, when the model was heavily used. So there are two
protections, valid for all calls of the process (all threads):

    1. pace: at most LLM_RPM calls in any 60 s window (default 10; configurable in .env). With 20 there were still
       many 429 on the afternoon of 2026-11-18.
       If the next call would pass the limit, it waits for its turn.
    2. long wait on 429: 30 s, 60 s, 120 s, 120 s, 120 s (with a bit of randomness), up to 6 attempts. The NIM limit
       is per minute; waiting 15 s, as before, was not enough.

Usage:
    from rag import rate_limit
    answer = rate_limit.call(lambda: client.invoke(messages))
"""
from __future__ import annotations

import random
import threading
import time
from collections import deque
from pathlib import Path

from dotenv import dotenv_values

_env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
LLM_RPM = int(_env.get("LLM_RPM") or 10)
WAITS_429 = (30, 60, 120, 120, 120)  # seconds between the attempts after a 429

_lock = threading.Lock()
_calls: deque[float] = deque()  # times of the calls of the last 60 s window


def call(function, label: str = "LLM"):
    """Calls `function()` keeping the pace and, on a 429, waits and tries again.
    Other errors are raised at once (the caller decides whether to try again)."""
    for attempt in range(len(WAITS_429) + 1):
        wait_turn()
        try:
            return function()
        except Exception as error:  # noqa: BLE001 - only the 429 is handled here
            if not is_429(error) or attempt == len(WAITS_429):
                raise
            wait = WAITS_429[attempt] * random.uniform(0.9, 1.2)
            print(f"[{label}] 429 (NIM limit); waiting {wait:.0f}s before attempt {attempt + 2}", flush=True)
            time.sleep(wait)


def wait_turn() -> float:
    """Blocks until the next call fits in the LLM_RPM calls per minute. Returns how long it waited (s)."""
    waited = 0.0
    while True:
        with _lock:
            now = time.monotonic()
            while _calls and now - _calls[0] >= 60:
                _calls.popleft()
            if len(_calls) < LLM_RPM:
                _calls.append(now)
                return waited
            remaining = 60 - (now - _calls[0]) + 0.05
        time.sleep(remaining)
        waited += remaining


def is_429(error: BaseException) -> bool:
    """ChatNVIDIA raises Exception("[429] Too Many Requests ..."); rag/e3/llm.py raises "HTTP 429: ..."."""
    text = str(error)
    return "[429]" in text or "HTTP 429" in text or "Too Many Requests" in text
