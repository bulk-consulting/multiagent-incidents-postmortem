"""Security test of the error path (step 1 of the E7 refactor): a secret echoed in an error message never reaches the state,
the trace or the API log, and the exceptions the retries depend on are not changed.

Only made-up credentials are used (set in this process and restored at the end): no real key, no model, no database.

    1. agents/shared/redaction.py: the NVIDIA and DeepInfra keys (exported values) and a secret by its shape are removed
    2. trace_error removes the secrets from the whole message BEFORE cutting it (300 characters; 120 in the summary): a secret
       across the cut is not left half cut; a message without secrets is written exactly as before
    3. main graph through the API service (api/services/incident_service.run_graph, read only): a Research failure and a
       Reporting failure that echo the secrets reach errors, trace, report_problems, report and the log masked
    4. the Research LLM call: the original exception object is raised unchanged (RetryPolicy and the HTTP 429
       recognition read it), the printed line is masked; also for a 429 retried by rag/limite_llm
    5. texts shown only in the logs and the trace (masked before the cut), while what the model, the agents and the RAG
       receive keeps the original: the printed malformed tool call of the Research agent (the notice to the model is
       unchanged), the search request in the Research trace line (the search gets the original), the analyst's answer
       in the ask_analyst trace line (the description and analyst_answers keep it)
    6. a Reporting answer that does not fit the format, with a key in "kind" (the Codex case): Pydantic shortens the
       rejected value in the middle, so masking its message afterwards leaves fragments; report_problems, errors and the
       API log say where and which rule, never the value, and the correction message to the model is exactly as before
    7. a report that breaks the rules of agents/reporting/validation.py, with parts of a key in what the model wrote (a link
       of the message cut by the link pattern: the Codex case; an invented source id): report_problems, errors and the API
       log name the rule, never the rejected value; every rule is covered; the problems sent to the model are unchanged
    8. the HTTP layer of the API (the real routes and error handlers, no database): an exception that stops the graph answers
       500 with one generic message (no reason, no secret) and only the same {"detail": ...} shape; the API log keeps the
       traceback with the secrets masked (a key, a Bearer token, a password in a URL, a key in the chained cause)

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_error_redaction
"""
import contextlib
import io
import json
import logging
import os
import time

os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

import agents.orchestration.graph as graph  # noqa: E402
import agents.reporting.agent as reporting_agent_module  # noqa: E402
import agents.reporting.node as reporting_node_module  # noqa: E402
import agents.triage.node as triage_node  # noqa: E402
from agents.diagnosis.schema import DiagnosisResult, Hypothesis  # noqa: E402
from agents.orchestration.trace import trace_error  # noqa: E402
from agents.reporting.schema import Report, parse_report_answer  # noqa: E402
from agents.reporting.validation import check_report, validate_report  # noqa: E402
from agents.research import agent as research_agent  # noqa: E402
from agents.shared import redaction  # noqa: E402
from agents.triage.schema import TriageResult  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402
from api import errors as api_errors  # noqa: E402
from api.endpoints import incidents as incident_routes  # noqa: E402
from api.services import incident_service  # noqa: E402
from rag import limite_llm  # noqa: E402

checker = Checker()

# Made-up values. The two keys have no known shape: only the list of secret keys can find them.
NIM_KEY = "fake-nim-credential-0123456789"
DI_KEY = "fake-deepinfra-credential-9876543210"
SHAPED = "nvapi-FAKEonlyFORtests0123456789"  # found by its shape, without being in any variable
SECRETS = (NIM_KEY, DI_KEY, SHAPED)


def leaks(text: str) -> list[str]:
    """Each secret whose first 8 characters are in the text (a whole secret, or what is left of one cut in half)."""
    return [s[:8] + "..." for s in SECRETS if s[:8] in text]


saved_env = {k: os.environ.get(k) for k in ("NVIDIA_API_KEY", "DEEPINFRA_API_KEY")}
saved = (redaction._secret_values, triage_node.run_agent, graph.run_research, graph.run_diagnosis, graph.run_reporting,
         reporting_node_module.run_reporting_agent, research_agent.llm_with_tools, time.sleep, limite_llm.LLM_RPM,
         research_agent._call_llm, graph.interrupt, reporting_agent_module.call_llm_model)
try:
    os.environ["NVIDIA_API_KEY"], os.environ["DEEPINFRA_API_KEY"] = NIM_KEY, DI_KEY
    redaction._secret_values = None  # the secrets are read once per process: read them again

    print("1. The redaction module")
    original = f"key {NIM_KEY}, other {DI_KEY}, shaped {SHAPED}"
    masked, changed = redaction.redact(original)
    checker.check("NVIDIA_API_KEY and DEEPINFRA_API_KEY are in the list of secret keys",
                  {"NVIDIA_API_KEY", "DEEPINFRA_API_KEY"} <= set(redaction._SECRET_ENV_KEYS))
    checker.check("the exported NVIDIA and DeepInfra keys and the shaped secret are removed", changed and not leaks(masked)
                  and masked.count("[REDACTED]") == 3, masked)
    checker.check("a text without secrets is not changed", redaction.redact("HTTP 500: upstream busy") == ("HTTP 500: upstream busy", False))

    print("\n2. trace_error: masked before the cut")
    for name, secret in (("an exported key", NIM_KEY), ("a secret found by its shape", SHAPED)):
        message = "x" * 292 + secret + " tail"  # the cut at 300 falls inside the secret
        before = f"RuntimeError: {message[:300]}"
        checker.check(f"{name} across the 300-character cut: the old order (cut, then mask) would leave part of it",
                      leaks(redaction.redact(before)[0]) != [])
        out = trace_error("research", time.time(), RuntimeError(message))
        error, summary = out["errors"][0]["error"], out["trace"][0]["summary"]
        checker.check(f"{name} across the 300-character cut: nothing of it in errors", not leaks(error), error[-40:])
        message = "y" * 98 + secret + " tail"  # the summary keeps "error: " + the first 120 characters of the error text
        summary = trace_error("research", time.time(), RuntimeError(message))["trace"][0]["summary"]
        checker.check(f"{name} across the 120-character cut of the summary: nothing of it in the trace", not leaks(summary),
                      summary[-40:])
    plain = "HTTP 503: " + "z" * 400
    out = trace_error("diagnosis", time.time(), ValueError(plain))
    checker.check("a message without secrets is written exactly as before (type, first 300 characters, summary of 120)",
                  out["errors"] == [{"node": "diagnosis", "error": f"ValueError: {plain[:300]}"}]
                  and out["trace"][0]["summary"] == f"error: ValueError: {plain[:300]}"[:127]
                  and out["trace"][0]["node"] == "diagnosis")

    print("\n3. Main graph through the API service: Research and Reporting fail echoing the secrets")
    echo = f"[500] provider error; received Authorization: Bearer {NIM_KEY} (deepinfra {DI_KEY}, token {SHAPED})"
    findings = [{"post_mortem_id": "DAN-001", "company": "Acme", "title": "t", "url": "https://example.com/1", "summary": "s",
                 "deepened": True, "passages": [{"section": "Root cause", "content": "c", "query_source": "cause"}]}]
    research_answers = iter([{"findings": findings, "seen_ids": ["DAN-001"]}, RuntimeError(echo)])
    hypothesis = Hypothesis(cause="c", based_on=["DAN-001"], matches="m", differs="d", same_trigger="yes",
                            same_component="yes", same_mechanism="yes", confidence="low")
    diagnosis_answers = iter([
        DiagnosisResult(hypotheses=[hypothesis], evidence_sufficient=False, gaps=["g"], next_step="refine_search",
                        search_request="other kind of incident"),
        DiagnosisResult(hypotheses=[hypothesis], evidence_sufficient=False, gaps=["g"], next_step="report")])

    def research(*_args):
        answer = next(research_answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def reporting_agent(_state):
        raise RuntimeError(f"HTTP 401: {echo}")

    triage_node.run_agent = lambda _description, _incidents=None: TriageResult(enough_information=True, symptoms=["reads fail"],
                                                              affected_service="object store")
    graph.run_research, graph.run_diagnosis = research, lambda *_args: next(diagnosis_answers)
    graph.run_reporting = reporting_node_module.reporting_node  # the real Reporting node...
    reporting_node_module.run_reporting_agent = reporting_agent  # ...whose model call fails
    # The service builds the graph on every run_graph call (since 2026-12-03 there is no cached graph to clear), so the
    # agents patched above are the ones the graph uses. The counter keeps that guarantee under test.
    graph_builds, real_build_graph = [], incident_service.build_graph
    incident_service.build_graph = lambda *args, **kwargs: (graph_builds.append(1), real_build_graph(*args, **kwargs))[1]

    log_buffer = io.StringIO()
    handler = logging.StreamHandler(log_buffer)
    service_log = logging.getLogger(incident_service.__name__)
    service_log.addHandler(handler)
    service_log.setLevel(logging.INFO)
    try:
        state = incident_service.run_graph("INC-SEC-1", ["reads fail on the object store after a config push"])
    finally:
        service_log.removeHandler(handler)
        incident_service.build_graph = real_build_graph
    checker.check("run_graph builds the graph itself, once per call (no cached graph that could hold unpatched agents)",
                  len(graph_builds) == 1, str(graph_builds))
    log_text = log_buffer.getvalue()
    nodes = [e["node"] for e in state.get("errors", [])]
    checker.check("the flow did not break: the Research and Reporting errors are recorded, there is a report",
                  nodes == ["research", "reporting"] and state.get("report") is not None, str(nodes))
    checker.check("the errors say what failed, masked", all("[REDACTED]" in e["error"] for e in state["errors"]),
                  str(state["errors"]))
    for key in ("errors", "trace", "report_problems", "report"):
        value = state.get(key)
        text = json.dumps(value.model_dump() if hasattr(value, "model_dump") else value, ensure_ascii=False, default=str)
        checker.check(f"state[{key!r}]: no secret", not leaks(text), str(leaks(text)))
    checker.check("report_problems keeps the reason, masked", "the model call failed" in str(state["report_problems"])
                  and "[REDACTED]" in str(state["report_problems"]))
    checker.check("the API log has the Research error line, masked", "[research]" in log_text and "error: RuntimeError"
                  in log_text and "[REDACTED]" in log_text, log_text[-300:])
    checker.check("the API log: no secret", not leaks(log_text), str(leaks(log_text)))

    print("\n4. The Research LLM call: the original exception goes up unchanged, the printed line is masked")
    time.sleep, limite_llm.LLM_RPM = (lambda _seconds: None), 1_000_000  # no real wait for the 429 retries

    for name, error_text, calls_expected in (("HTTP 500", echo, 1),
                                             ("HTTP 429 (retried by rag/limite_llm)", f"[429] Too Many Requests; {echo}",
                                              len(limite_llm.ESPERAS_429) + 1)):
        raised_by_model = []

        class FailingModel:
            def invoke(self, _history, _text=error_text):
                raised_by_model.append(RuntimeError(_text))
                raise raised_by_model[-1]

        research_agent.llm_with_tools = FailingModel
        printed = io.StringIO()
        caught = None
        with contextlib.redirect_stdout(printed):
            try:
                research_agent._call_llm([])
            except Exception as error:  # noqa: BLE001 - the exception is the subject of the test
                caught = error
        checker.check(f"{name}: the exception raised is the model's own object, text unchanged (secrets included)",
                      caught is not None and caught is raised_by_model[-1] and str(caught) == error_text
                      and len(raised_by_model) == calls_expected, f"{len(raised_by_model)} calls")
        checker.check(f"{name}: the HTTP 429 recognition reads the original text as before",
                      limite_llm.eh_429(caught) == ("[429]" in error_text))
        checker.check(f"{name}: the printed line is masked", "[agent] failed" in printed.getvalue()
                      and not leaks(printed.getvalue()), printed.getvalue()[-200:])
    print("\n5. Texts shown only in the logs and the trace: masked before the cut; the model, the agents and the RAG get the original")
    # the parser error of a broken tool call can quote the arguments; the cut at 200 falls inside the secret
    parser_error = "Expecting value: " + "a" * 171 + NIM_KEY + " rest"  # 12 characters of the key before the cut
    broken = AIMessage(content="", invalid_tool_calls=[{"name": "find_similar_incidents", "args": "{bad", "id": "c1",
                                                         "error": parser_error, "type": "invalid_tool_call"}])
    good = AIMessage(content="done")
    answers = iter([broken, good])
    research_agent._call_llm = lambda _history: (next(answers), {})
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        _msg, _infos, notices = research_agent._call_with_retry([])
    checker.check("malformed tool call: the printed line is masked before the cut (nothing of the key)",
                  "malformed tool call" in printed.getvalue() and not leaks(printed.getvalue()), printed.getvalue()[-120:])
    checker.check("malformed tool call: the notice sent to the model is exactly as before (original text, cut at 200)",
                  [m.content for m in notices] == [f"Your tool call was malformed ({parser_error[:200]}). Call the tool again, "
                                                   "with the arguments in valid JSON, following the tool's format."])

    request = "look for " + "b" * 59 + SHAPED + " incidents"  # the cut at 80 falls inside the secret, 12 characters in
    searched = []
    graph.run_research = lambda description, symptoms, req, previous: searched.append(req) or {"findings": findings,
                                                                                            "seen_ids": ["DAN-001"]}
    out = graph.research_node({"description": "d", "symptoms": [], "research_rounds": 1, "search_request": request,
                               "findings": findings, "seen_ids": ["DAN-001"]})
    summary = out["trace"][0]["summary"]
    checker.check("search request: the trace line is masked before the cut", "request:" in summary and not leaks(summary),
                  summary[-60:])
    checker.check("search request: the Research agent (and so the RAG queries) got the original request", searched == [request])

    answer = "the key is " + "c" * 57 + DI_KEY + " and reads fail"  # the cut at 80: 12 characters of the key before it
    graph.interrupt = lambda _payload: answer
    out = graph.ask_analyst_node({"description": "d", "incident_id": "INC-SEC-1", "pending_questions": ["q?"]})
    summary = out["trace"][0]["summary"]
    checker.check("analyst answer: the trace line is masked before the cut", summary.startswith("answer: ")
                  and not leaks(summary), summary)
    checker.check("analyst answer: the description and analyst_answers keep the original (the agents read it)",
                  out["description"] == "d" + graph.ANSWER_PREFIX + answer and out["analyst_answers"] == [answer])
    plain = "the gateway config push at 10:02, " + "d" * 80
    graph.interrupt = lambda _payload: plain
    checker.check("a trace line without secrets is exactly as before (cut at 80)",
                  graph.ask_analyst_node({"description": "d"})["trace"][0]["summary"] == f"answer: {plain[:80]!r}")
    print("\n6. Reporting answer out of format with a key in \"kind\": no fragment of it leaves the agent")

    def fragments(secret: str, text: str) -> list[str]:
        """Every 8-character piece of the secret found in the text (Pydantic keeps its start and its end)."""
        return sorted({secret[i:i + 8] for i in range(len(secret) - 7) if secret[i:i + 8] in text})

    reporting_node_module.run_reporting_agent = saved[5]  # the real Reporting agent again; only its model is fake
    graph.run_reporting = reporting_node_module.reporting_node
    for name, secret in (("an exported key", NIM_KEY + "-abcdefghijklmnopqrstuvwxyz"),
                         ("a secret found by its shape", SHAPED + "FAKEonlyFORtests" * 4)):
        if name == "an exported key":
            os.environ["NVIDIA_API_KEY"], redaction._secret_values = secret, None
        answer = json.dumps({"kind": secret, "summary": "s", "message": "m", "gaps": ["g"]})
        try:
            parse_report_answer(answer)
        except ValueError as error:
            pydantic_text = str(error)
        checker.check(f"{name}: Pydantic's message really keeps fragments that masking cannot remove (the case to avoid)",
                      fragments(secret, redaction.redact(pydantic_text)[0]) != [])
        sent = []

        def reporting_model(messages, **_options):
            sent.append([dict(m) for m in messages])
            return {"role": "assistant", "content": answer}

        reporting_agent_module.call_llm_model = reporting_model
        research_answers = iter([{"findings": findings, "seen_ids": ["DAN-001"]}])
        diagnosis_answers = iter([DiagnosisResult(hypotheses=[hypothesis], evidence_sufficient=False, gaps=["g"],
                                                  next_step="report")])
        graph.run_research = lambda *_args: next(research_answers)
        graph.run_diagnosis = lambda *_args: next(diagnosis_answers)
        log_buffer = io.StringIO()
        handler = logging.StreamHandler(log_buffer)
        service_log.addHandler(handler)
        try:
            state = incident_service.run_graph("INC-SEC-2", ["reads fail on the object store after a config push"])
        finally:
            service_log.removeHandler(handler)
        outside = json.dumps({k: state.get(k) for k in ("report_problems", "errors")}) + log_buffer.getvalue()
        checker.check(f"{name}: no 8-character fragment of it in report_problems, errors or the API log",
                      fragments(secret, outside) == [], str(fragments(secret, outside)[:4]))
        checker.check(f"{name}: report_problems says where and which rule, and the fallback report was written",
                      state.get("report_problems") == ["the answer does not fit the report format: kind (literal_error)"]
                      and state["report"].kind == "inconclusive" and len(sent) == reporting_agent_module.MAX_ATTEMPTS)
        expected_correction = ("Your report has problems:\n- " + pydantic_text
                               + "\nFix them. Your answer must be only the JSON object.")
        checker.check(f"{name}: the correction message to the model is exactly as before (Pydantic's full text)",
                      [m[-1] for m in sent[1:]] == [{"role": "user", "content": expected_correction}] * (len(sent) - 1))
    print("\n7. Report breaking the validation rules, with parts of a key in what the model wrote: only the rules leave the agent")
    key = NIM_KEY + "-abcdefghij"
    os.environ["NVIDIA_API_KEY"], redaction._secret_values = key, None
    half_link = f"https://evil.example/{key[:22]}"  # the link pattern stops at the space: half of the key, unrecognizable
    message = f"See {half_link} {key[22:]} for details."
    answer = json.dumps({"kind": "inconclusive", "summary": "s", "message": message, "gaps": ["g"]})
    for_model = " ".join(validate_report(Report.model_validate_json(answer), findings, {}))
    checker.check("the Codex case: the problem text for the model quotes half of the key, which masking cannot recognize",
                  fragments(key, redaction.redact(for_model)[0]) != [])
    sent = []

    def link_model(messages, **_options):
        sent.append([dict(m) for m in messages])
        return {"role": "assistant", "content": answer}

    reporting_agent_module.call_llm_model = link_model
    research_answers = iter([{"findings": findings, "seen_ids": ["DAN-001"]}])
    diagnosis_answers = iter([DiagnosisResult(hypotheses=[hypothesis], evidence_sufficient=False, gaps=["g"], next_step="report")])
    graph.run_research = lambda *_args: next(research_answers)
    graph.run_diagnosis = lambda *_args: next(diagnosis_answers)
    log_buffer = io.StringIO()
    handler = logging.StreamHandler(log_buffer)
    service_log.addHandler(handler)
    try:
        state = incident_service.run_graph("INC-SEC-3", ["reads fail on the object store after a config push"])
    finally:
        service_log.removeHandler(handler)
    outside = json.dumps({k: state.get(k) for k in ("report_problems", "errors")}) + log_buffer.getvalue()
    checker.check("the Codex case: no 8-character fragment of the key in report_problems, errors or the API log",
                  fragments(key, outside) == [], str(fragments(key, outside)[:4]))
    checker.check("the Codex case: report_problems names the rule; the fallback report was written after every attempt",
                  state.get("report_problems") == ["message: a link is not one of the findings"]
                  and state["report"].kind == "inconclusive" and len(sent) == reporting_agent_module.MAX_ATTEMPTS)
    correction = ("Your report has problems:\n- message: the link " + half_link + " is not one of the findings. "
                  "Use only the links you were given.\nFix them. Your answer must be only the JSON object.")
    checker.check("the Codex case: the correction message to the model is exactly as before (it quotes the link)",
                  [m[-1] for m in sent[1:]] == [{"role": "user", "content": correction}] * (len(sent) - 1))

    # every rule of validation.py at once, with the key in each value the model writes freely (source id, link)
    more = [{**findings[0], "post_mortem_id": f"DAN-00{i}", "url": f"https://example.com/{i}"} for i in (2, 3)]
    diagnosis = {"evidence_sufficient": True, "gaps": [],
                 "hypotheses": [{"confidence": "high", "based_on": ["DAN-001", "DAN-003"]}, {"confidence": "high", "based_on": ["DAN-002"]}]}
    source = lambda pm_id, url: {"post_mortem_id": pm_id, "title": "t", "url": url}  # noqa: E731
    cause = lambda confidence, *sources: {"root_cause": "c", "remediation_steps": [], "prevention_checklist": [],  # noqa: E731
                                          "confidence": confidence, "sources": list(sources)}
    broken = Report.model_validate({"incident_id": "I", "kind": "inconclusive", "summary": "s", "gaps": ["g"],
                                    "message": f"Links: {half_link} https://example.com/1",
                                    "causes": [cause("low", source(key, "https://example.com/1"), source("DAN-002", "https://example.com/9"),
                                                          source(key, "https://example.com/3"))]})  # a valid link not in the message
    as_diagnosis = broken.model_copy(update={"kind": "diagnosis"})
    pairs = check_report(broken, findings + more, diagnosis) + check_report(as_diagnosis, findings + more, diagnosis)
    two_causes = as_diagnosis.model_copy(update={"causes": as_diagnosis.causes * 2})
    pairs += check_report(two_causes, findings + more, diagnosis)
    rules = [rule for rule, _problem in pairs]
    shapes = {"kind must be", "a source is not in the findings", "is not the one in the findings", "cause(s), one per hypothesis",
              "confidence must be", "it must cite the incident(s)", "a link is not one of the findings", "must show the link of"}
    checker.check("all 8 rules of validation.py are hit", all(any(s in r for r in rules) for s in shapes), str(rules))
    checker.check("no rule quotes a rejected value (no fragment of the key, no rejected link)",
                  fragments(key, " ".join(rules)) == [] and "evil.example" not in " ".join(rules), str(rules))
    checker.check("the problems sent to the model are validate_report's, unchanged, in the same order",
                  [problem for _rule, problem in pairs] == validate_report(broken, findings + more, diagnosis)
                  + validate_report(as_diagnosis, findings + more, diagnosis) + validate_report(two_causes, findings + more, diagnosis)
                  and any(key[:22] in problem for _rule, problem in pairs))

    print("\n8. The HTTP layer of the API: a generic 500, and no secret in the answer or in the log")
    # The real routes and error handlers (api/main.py also loads .env, which a test must not do); a new incident never reaches the
    # database before the graph runs, so nothing here needs PostgreSQL.
    mini_app = FastAPI()
    api_errors.register_error_handlers(mini_app)
    mini_app.include_router(incident_routes.router, prefix="/api/v1")
    api_client = TestClient(mini_app, raise_server_exceptions=False)
    DB_PASSWORD = "Qx7Lm2Zr9Tv4Kn8W"  # no dictionary word: its 8-character pieces cannot match ordinary text
    os.environ["NVIDIA_API_KEY"], os.environ["DEEPINFRA_API_KEY"] = NIM_KEY, DI_KEY  # section 7 changed them
    redaction._secret_values = None

    def chained():
        try:
            raise OSError(f"model client closed: {DI_KEY}")
        except OSError as cause:
            raise RuntimeError("the graph stopped") from cause

    failures = (("an exported key in the message", lambda: (_ for _ in ()).throw(RuntimeError(f"HTTP 401 from the model: {NIM_KEY}"))),
                ("a Bearer token and a key by its shape", lambda: (_ for _ in ()).throw(
                    ValueError(f"Authorization: Bearer {SHAPED} rejected"))),
                ("a password in a database URL", lambda: (_ for _ in ()).throw(
                    RuntimeError(f"could not connect to postgresql://app:{DB_PASSWORD}@db.internal:5432/incidents"))),
                ("a key in the chained cause", chained))
    real_build_graph = incident_service.build_graph
    root_logger = logging.getLogger()
    old_level = root_logger.level
    for name, fail in failures:
        incident_service.build_graph = fail
        log_buffer = io.StringIO()
        handler = logging.StreamHandler(log_buffer)
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.INFO)
        try:
            response = api_client.post("/api/v1/incidents", json={"message": "uploads fail with 401 since 21:40"})
        finally:
            root_logger.removeHandler(handler)
            root_logger.setLevel(old_level)
            incident_service.build_graph = real_build_graph
        body, log_text = response.text, log_buffer.getvalue()
        detail = response.json().get("detail", "")
        checker.check(f"{name}: 500, the same body shape ({{detail}}), one generic message with the incident id",
                      response.status_code == 500 and list(response.json()) == ["detail"]
                      and detail.startswith("The investigation failed (incident INC-") and detail.endswith("The details are in the server log."),
                      f"{response.status_code} {detail[:120]}")
        checker.check(f"{name}: the response has nothing of the exception (no secret, no message, no exception name)",
                      leaks(body) == [] and fragments(DB_PASSWORD, body) == [] and "RuntimeError" not in body
                      and "Error" not in body.replace("investigation failed", "") and "rejected" not in body, body[:200])
        checker.check(f"{name}: the log says it failed, names the exception, keeps the traceback and masks the secrets",
                      "investigation failed" in log_text and "Traceback" in log_text and "[REDACTED]" in log_text
                      and leaks(log_text) == [] and fragments(DB_PASSWORD, log_text) == [] and fragments(SHAPED, log_text) == [],
                      str(leaks(log_text)) + str(fragments(DB_PASSWORD, log_text)))
finally:
    (redaction._secret_values, triage_node.run_agent, graph.run_research, graph.run_diagnosis, graph.run_reporting,
     reporting_node_module.run_reporting_agent, research_agent.llm_with_tools, time.sleep, limite_llm.LLM_RPM,
     research_agent._call_llm, graph.interrupt, reporting_agent_module.call_llm_model) = saved
    for key, value in saved_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
checker.finish()
