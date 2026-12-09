"""Test: the waiting and retry policy of every LLM call, with a simulated clock. No LLM, no network, no real wait.

The policy is the one the agents had before step 6 of the E7 refactor; this suite was written first, against that code,
and must give the same results after the HTTP client moved to agents/shared/llm_client.py. It does not define a policy.

    HTTP client (Triage, Diagnosis, Reporting)   ATTEMPTS = 3 requests, WAIT_SECONDS = 15 between them, timeout 15 s to
                                                 connect / 300 s to read; retried: network errors (timeouts included),
                                                 HTTP 429, HTTP 5xx, HTTP 200 without "choices"; any other 4xx at once
    rag/limite_llm.py (Diagnosis, Research)      at most LLM_RPM calls in any 60 s window (the next one waits its turn);
                                                 on a 429, waits 30, 60, 120, 120, 120 s (x a random factor in 0.9-1.2),
                                                 up to 6 tries; any other error at once
    Diagnosis    limite_llm around the HTTP client: a 429 that lasts gives 6 x 3 = 18 requests
    Triage, Reporting   the HTTP client alone (no limite_llm)
    Research     limite_llm around ChatNVIDIA, and the RetryPolicy of its agent node (3 attempts, 15 s, x2, jitter)

time.sleep, time.monotonic (rag/limite_llm) and random.uniform are replaced by a fake clock; httpx.post by a script.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_llm_retry_policy
"""
import time

import httpx

from agents.diagnosis import agent as diagnosis_agent
from agents.reporting import agent as reporting_agent
from agents.research import agent as research_agent
from agents.triage import agent as triage_agent
from agents.shared import llm_client as client
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
URL = "http://fake-llm.invalid/v1"
OK = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}


class Clock:
    """The fake time: sleep() only moves the clock forward and records the wait."""

    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds

    def monotonic(self):
        return self.now


class Script:
    """httpx.post replaced: each request takes the next outcome (a status and a body, or an exception)."""

    def __init__(self, outcomes):
        self.outcomes, self.requests = list(outcomes), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append({"url": url, "timeout": timeout, "at": CLOCK.now})
        outcome = self.outcomes.pop(0) if self.outcomes else (500, {"error": "unscripted"})
        if isinstance(outcome, BaseException):
            raise outcome
        status, body = outcome
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


CLOCK = Clock()
saved = (time.sleep, time.monotonic, httpx.post, limite_llm.random.uniform, limite_llm.LLM_RPM,
         client.API_KEY, client.BASE_URL, client.CONFIG_ERROR)
FACTORS = []  # the arguments of every random.uniform call of limite_llm


def uniform(low, high):
    FACTORS.append((low, high))
    return 1.0


def fresh(outcomes, rpm=1_000_000):
    """A clean clock, a new script and an empty calls-per-minute window."""
    global CLOCK
    CLOCK = Clock()
    time.sleep, time.monotonic = CLOCK.sleep, CLOCK.monotonic
    script = Script(outcomes)
    httpx.post = script.post
    limite_llm._chamadas.clear()
    limite_llm.LLM_RPM = rpm
    FACTORS.clear()
    return script


def outcome_of(function):
    try:
        return function(), None
    except Exception as error:  # noqa: BLE001
        return None, error


def call():
    return client.call_llm_model([{"role": "user", "content": "x"}])


try:
    client.API_KEY, client.BASE_URL, client.CONFIG_ERROR = "fake-key-not-a-secret", URL, None
    limite_llm.random.uniform = uniform

    print("HTTP client: the constants")
    checker.check("ATTEMPTS = 3 and WAIT_SECONDS = 15", client.ATTEMPTS == 3 and client.WAIT_SECONDS == 15)
    checker.check("timeout: 15 s to connect (and write, pool), 300 s to read",
                  client.TIMEOUT == httpx.Timeout(15.0, read=300.0) and client.TIMEOUT.read == 300.0
                  and client.TIMEOUT.connect == 15.0, str(client.TIMEOUT))

    print("\nHTTP client: what is retried, and how long it waits")
    script = fresh([(200, OK)])
    reply, error = outcome_of(call)
    checker.check("an answer at once: 1 request, no wait, the timeout object passed to httpx",
                  reply == OK["choices"][0]["message"] and len(script.requests) == 1 and CLOCK.sleeps == []
                  and script.requests[0]["timeout"] is client.TIMEOUT and script.requests[0]["url"] == f"{URL}/chat/completions")
    cases = {"HTTP 429": (429, {"error": "rate"}), "HTTP 500": (500, {"error": "x"}), "HTTP 503": (503, {"error": "x"}),
             "HTTP 599": (599, {"error": "x"}), "HTTP 200 without choices": (200, {"id": "x"})}
    for label, outcome in cases.items():
        script = fresh([outcome] * 3)
        reply, error = outcome_of(call)
        checker.check(f"{label} three times: 3 requests, 15 s and 15 s between them, then the error",
                      len(script.requests) == 3 and CLOCK.sleeps == [15, 15] and isinstance(error, RuntimeError)
                      and "failed 3 times" in str(error) and [r["at"] for r in script.requests] == [1000.0, 1015.0, 1030.0],
                      f"{CLOCK.sleeps} {error}")
    for label, exc in {"connection error": httpx.ConnectError("refused"),
                       "read timeout": httpx.ReadTimeout("timed out"),
                       "connect timeout": httpx.ConnectTimeout("timed out")}.items():
        script = fresh([exc] * 3)
        reply, error = outcome_of(call)
        checker.check(f"{label} three times: 3 requests, 2 waits of 15 s, 'network problem' in the error",
                      len(script.requests) == 3 and CLOCK.sleeps == [15, 15] and "network problem" in str(error), str(error))
    for status in (400, 401, 403, 404, 422):
        script = fresh([(status, {"error": "no"})] * 3)
        reply, error = outcome_of(call)
        checker.check(f"HTTP {status}: 1 request, no wait, the error at once",
                      len(script.requests) == 1 and CLOCK.sleeps == [] and f"HTTP {status}" in str(error), str(error))
    script = fresh([httpx.ReadTimeout("t"), (429, {"error": "rate"}), (200, OK)])
    reply, error = outcome_of(call)
    checker.check("a timeout, a 429, then an answer: 3 requests, 2 waits, the answer", reply == OK["choices"][0]["message"]
                  and len(script.requests) == 3 and CLOCK.sleeps == [15, 15] and error is None)
    script = fresh([(503, {"error": "x"}), (200, OK)])
    reply, error = outcome_of(call)
    checker.check("a 503, then an answer: 2 requests, 1 wait", reply is not None and len(script.requests) == 2 and CLOCK.sleeps == [15])

    print("\nrag/limite_llm.py: the calls-per-minute window")
    checker.check("the 429 waits are 30, 60, 120, 120, 120 s", limite_llm.ESPERAS_429 == (30, 60, 120, 120, 120))
    fresh([], rpm=3)
    waits = []
    for _ in range(3):  # calls at t = 1000, 1010 and 1020
        waits.append(limite_llm.esperar_vez())
        CLOCK.now += 10
    CLOCK.now -= 10
    checker.check("LLM_RPM = 3: the first 3 calls do not wait", waits == [0.0, 0.0, 0.0] and CLOCK.sleeps == [])
    fourth = limite_llm.esperar_vez()
    checker.check("the 4th (t = 1020) waits until the 1st leaves the 60 s window: 60 - 20 + 0.05 s",
                  CLOCK.sleeps == [40.05] and round(fourth, 3) == 40.05, str(CLOCK.sleeps))
    fifth = limite_llm.esperar_vez()
    checker.check("the 5th, right after, waits for the 2nd to leave (t = 1070.05): 10 s",
                  round(fifth, 3) == 10.0 and len(limite_llm._chamadas) == 3, f"{fifth} {CLOCK.sleeps}")
    CLOCK.now += 61
    checker.check("after a quiet minute, no wait", limite_llm.esperar_vez() == 0.0)
    fresh([], rpm=2)
    burst = [limite_llm.esperar_vez() for _ in range(3)]
    checker.check("calls at the same instant (LLM_RPM = 2): the 3rd waits 60.05 s, and both earlier ones leave together",
                  [round(w, 3) for w in burst] == [0.0, 0.0, 60.05] and len(limite_llm._chamadas) == 1)

    print("\nrag/limite_llm.py: 429")
    fresh([])
    tries = []

    def always_429():
        tries.append(CLOCK.now)
        raise RuntimeError("The model call failed 3 times. Last problem: HTTP 429: rate")

    _, error = outcome_of(lambda: limite_llm.chamar(always_429, aviso="test"))
    checker.check("a lasting 429: 6 tries, waits 30, 60, 120, 120, 120 s, then the same error",
                  len(tries) == 6 and CLOCK.sleeps == [30, 60, 120, 120, 120] and "HTTP 429" in str(error))
    checker.check("each wait x random.uniform(0.9, 1.2)", FACTORS == [(0.9, 1.2)] * 5)
    for text in ("[429] Too Many Requests", "Too Many Requests", "HTTP 429: x"):
        checker.check(f"recognized as a 429: {text!r}", limite_llm.eh_429(Exception(text)))
    fresh([])
    tries.clear()

    def other_error():
        tries.append(1)
        raise RuntimeError("HTTP 401: invalid key")

    _, error = outcome_of(lambda: limite_llm.chamar(other_error))
    checker.check("any other error: 1 try, no wait", tries == [1] and CLOCK.sleeps == [] and "401" in str(error))

    print("\nThe paths of the agents")
    script = fresh([(429, {"error": "rate"})] * 30)
    _, error = outcome_of(lambda: diagnosis_agent._chat([{"role": "user", "content": "x"}]))
    expected = [15, 15, 30, 15, 15, 60, 15, 15, 120, 15, 15, 120, 15, 15, 120, 15, 15]
    checker.check("Diagnosis, a lasting 429: limite_llm around the HTTP client, 6 x 3 = 18 requests, these waits",
                  len(script.requests) == 18 and CLOCK.sleeps == expected and "HTTP 429" in str(error), f"{CLOCK.sleeps}")
    script = fresh([(500, {"error": "x"})] * 3 + [(200, OK)])
    reply, _ = outcome_of(lambda: diagnosis_agent._chat([{"role": "user", "content": "x"}]))
    checker.check("Diagnosis, 3 HTTP 500 then an answer: not a 429, so limite_llm does not try again (3 requests)",
                  reply is None and len(script.requests) == 3 and CLOCK.sleeps == [15, 15])
    script = fresh([(429, {"error": "rate"})] * 3 + [(200, OK)], rpm=1)
    reply, _ = outcome_of(lambda: diagnosis_agent._chat([{"role": "user", "content": "x"}]))
    checker.check("Diagnosis with LLM_RPM = 1: the window counts each try of limite_llm, not each HTTP request; the 2nd "
                  "try starts 15 + 15 + 30 = 60 s after the 1st, so it needs no extra wait",
                  reply == OK["choices"][0]["message"] and len(script.requests) == 4 and CLOCK.sleeps == [15, 15, 30],
                  str(CLOCK.sleeps))
    script = fresh([(401, {"error": "no"}), (200, OK)], rpm=1)
    outcome_of(lambda: diagnosis_agent._chat([{"role": "user", "content": "x"}]))
    reply, _ = outcome_of(lambda: diagnosis_agent._chat([{"role": "user", "content": "x"}]))
    checker.check("Diagnosis with LLM_RPM = 1: a second call right after the first waits its turn (60.05 s)",
                  reply == OK["choices"][0]["message"] and CLOCK.sleeps == [60.05], str(CLOCK.sleeps))
    checker.check("Triage and Reporting call the HTTP client itself (no limite_llm around it)",
                  triage_agent.call_llm_model is client.call_llm_model and reporting_agent.call_llm_model is client.call_llm_model
                  and "limite_llm" not in vars(triage_agent) and "limite_llm" not in vars(reporting_agent))

    fresh([])
    invoked = []

    class Always429:
        def invoke(self, history):
            invoked.append(CLOCK.now)
            raise Exception("[429] Too Many Requests")

    saved_llm = research_agent.llm_with_tools
    research_agent.llm_with_tools = lambda: Always429()
    try:
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            _, error = outcome_of(lambda: research_agent._call_llm([]))
    finally:
        research_agent.llm_with_tools = saved_llm
    checker.check("Research, a lasting 429: limite_llm around ChatNVIDIA, 6 calls, waits 30, 60, 120, 120, 120 s",
                  len(invoked) == 6 and CLOCK.sleeps == [30, 60, 120, 120, 120] and "[429]" in str(error))
    policy = research_agent.build_graph().builder.nodes["agent"].retry_policy
    checker.check("Research: the RetryPolicy of the agent node (3 attempts, 15 s, x2, max 128 s, jitter, no retry of "
                  "programming errors)", (policy.max_attempts, policy.initial_interval, policy.backoff_factor,
                                          policy.max_interval, policy.jitter) == (3, 15.0, 2.0, 128.0, True)
                  and policy.retry_on is research_agent._should_retry and not research_agent._should_retry(KeyError("x"))
                  and research_agent._should_retry(Exception("[429]")), str(policy))
    checker.check("Research: ChatNVIDIA timeout 300 s", research_agent.TIMEOUT == 300)
finally:
    (time.sleep, time.monotonic, httpx.post, limite_llm.random.uniform, limite_llm.LLM_RPM,
     client.API_KEY, client.BASE_URL, client.CONFIG_ERROR) = saved
    limite_llm._chamadas.clear()

checker.finish()
