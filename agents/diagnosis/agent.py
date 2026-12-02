"""The Diagnosis agent: reads the Research agent's findings and returns a DiagnosisResult.

    run_agent(description, triage, findings, research_round, max_rounds, previous_requests)
        → (DiagnosisResult, messages history)

The model answers with JSON (a DiagnosisDraft, schema.py): up to 3 hypotheses with three comparisons each, gaps,
a search request and questions for the analyst. Code then:
  1. checks the shape (Pydantic) and that every hypothesis is based on incidents in the findings (rules.check_based_on);
  2. decides the confidence limit, whether the evidence is enough and the next step (rules.decide);
  3. on the first answer, refuses a search request that repeats one already made (rules.repeats).
If the answer is not valid, the error goes back to the model and it tries again (at most MAX_TURNS), as in the
Triage agent (agents/triage/agent.py).

The agent has no tool: when the evidence is not enough, it asks the graph for a new search (refine_search) or for
data from the analyst (ask_analyst). Every model call goes through rag/limite_llm.py (calls per minute + long waits
on HTTP 429).
"""
from agents.diagnosis.prompts import DEFAULT_PROMPT_MODE, system_prompt, user_message
from agents.diagnosis.rules import check_based_on, decide, repeats
from agents.diagnosis.schema import parse_diagnosis_answer
from agents.triage.llm import call_meta, chat, summarize_calls
from rag import limite_llm

MAX_TURNS = 3
# Model settings, chosen in the test of 7 settings × 6 cases × 3 repetitions on the same findings
# (experiments/run_diagnosis_config.py, results/diagnosis_config_2026-11-24_1824.json): reasoning off and temperature 0
# was the fastest stable setting (29 s per call against 52-74 s), had no invalid answer, and was the only one that
# did not accept a wrong cause in DAN-018. With the reasoning on, the 4096 tokens were sometimes used up before the
# answer (empty answers).
MAX_TOKENS = 4096
TEMPERATURE = 0
LLM_OPTIONS: dict = {"chat_template_kwargs": {"enable_thinking": False}}  # other NIM fields (e.g. {"top_p": 0.95})


def _chat(messages):
    return limite_llm.chamar(lambda: chat(messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE, **LLM_OPTIONS),
                             aviso="diagnosis")


def run_agent(description, triage, findings, research_round=1, max_rounds=3, previous_requests=None,
              trace_config=None, trace_out=None, telemetry_out=None, prompt_mode=DEFAULT_PROMPT_MODE):
    """previous_requests: the search requests already made in this investigation (a new one must not repeat them).
    trace_config / trace_out: experimental context capture (agents/shared/context_trace.py). When trace_config is on
    and trace_out is a dict, it is filled with what the model received; nothing else changes.
    telemetry_out: a dict filled (also when the agent fails, and whatever trace_config is) with the metadata of every model
    call of this round, the extra calls for invalid answers included: "llm_calls" (one entry per call: the metadata of
    agents/triage/llm.py Reply.meta, or None for a client that returns a plain dict) and "usage" (llm.summarize_calls: totals
    that are None when any call lacks the value, and the sum of what is known). It never changes the result.
    prompt_mode: "skill" (default, production: the prompt built with the causal-diagnosis skill, identical to the legacy one),
    "legacy" (the SYSTEM_PROMPT; the historical baseline, which the experiment runners pass explicitly) or "procedural" (the
    procedural variant of the skill, another text, not adopted; prompts.system_prompt). The mode and the skills used are recorded in telemetry_out and in the trace."""
    capture = trace_out if (trace_config is not None and trace_config.on and isinstance(trace_out, dict)) else None
    system_text, skills = system_prompt(prompt_mode)
    if isinstance(telemetry_out, dict):
        telemetry_out.update({"prompt_mode": prompt_mode, "skills": list(skills)})
    messages = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_message(description, triage, findings, research_round, max_rounds,
                                                 previous_requests)},
    ]
    finding_ids = [r["post_mortem_id"] for r in findings]
    deepened_ids = [r["post_mortem_id"] for r in findings if r.get("deepened")]
    metas = []
    if capture is not None:
        _start_trace(capture, trace_config, findings, research_round, max_rounds, messages, prompt_mode, skills)
    for turn in range(MAX_TURNS):
        passed = list(messages) if capture is not None else None
        reply = _chat(messages)
        metas.append(call_meta(reply))  # None for a fake client that returns a plain dict
        _record_usage(telemetry_out, capture, metas)
        text = reply.get("content") or ""
        messages.append({"role": "assistant", "content": text})
        if capture is not None:
            _trace_turn(capture, trace_config, turn, passed, reply, metas[-1])
        try:
            draft = parse_diagnosis_answer(text)
            check_based_on(draft, finding_ids)
            result = decide(draft, deepened_ids, research_round, max_rounds)
            # a repeated request gets one chance to be rewritten; after that it is accepted (the Research agent
            # leaves out the incidents already seen, so a repeated request still brings new ones, only fewer)
            if result.next_step == "refine_search" and turn == 0 and repeats(result.search_request, previous_requests):
                raise ValueError(f"search_request repeats a search already requested ({previous_requests}). "
                                 "Ask for another angle: another kind of trigger, component or symptom")
            if capture is not None:
                _end_turn(capture, trace_config, None, result)
            return result, messages
        except ValueError as error:
            if capture is not None:
                _end_turn(capture, trace_config, error, None)
            messages.append({"role": "user", "content": f"Your answer is not valid: {error}\n"
                                                        "Fix it. Your final answer must be only the JSON object."})
    if capture is not None:
        capture["outcome"] = "no_valid_answer"
    error = RuntimeError(f"The diagnosis agent did not produce a valid answer in {MAX_TURNS} turns")
    error.messages = messages  # to see what the model answered (experiments, trace in the graph)
    raise error


# ---------------------------------------------------------------- experimental context capture (off by default)

# the note of a turn whose reply carries no metadata (a fake client, or a client that returns only the message)
TOKENS_NOTE = ("not available: agents/triage/llm.py call_llm_model returns only the model's message (the usage of the "
               "HTTP response is dropped); recorded as null until the metrics callback of phase 0B")


def _capture_step(capture, stage, fn):
    """A capture step never changes the agent: a failure is recorded and the capture is marked incomplete."""
    try:
        fn()
    except Exception as error:  # noqa: BLE001
        from agents.shared import context_trace
        capture.setdefault("failures", []).append(context_trace.failure(stage, error))
        capture["status"] = "incomplete"


def _start_trace(capture, cfg, findings, research_round, max_rounds, messages, prompt_mode=DEFAULT_PROMPT_MODE, skills=()):
    def step():
        from agents.diagnosis.prompts import findings_text_trace
        from agents.shared import context_trace
        key = context_trace.passage_key
        capture.update({
            "schema_version": context_trace.SCHEMA_VERSION, "mode": cfg.mode, "ids": dict(cfg.ids), "agent": "diagnosis",
            "research_round": research_round, "max_rounds": max_rounds,
            "prompt_mode": prompt_mode, "skills": list(skills),
            "model_settings": {"max_tokens": MAX_TOKENS, "temperature": TEMPERATURE, "options": LLM_OPTIONS},
            "findings_received": [{"post_mortem_id": f["post_mortem_id"], "deepened": bool(f.get("deepened")),
                                   "passage_keys": [key(f["post_mortem_id"], d) for d in f.get("passages", [])]}
                                  for f in findings],
            "findings_text": findings_text_trace(findings, cfg.mode),
            "prompt": {"system": context_trace.text_field(messages[0]["content"], cfg.mode),
                       "user": context_trace.text_field(messages[1]["content"], cfg.mode)},
            "turns": [], "status": capture.get("status", "complete"), "failures": capture.get("failures", [])})
    _capture_step(capture, "start", step)


def _record_usage(telemetry_out, capture, metas):
    """The call metadata so far, in telemetry_out and (when the capture is on) in the trace. Never raises."""
    try:
        summary = summarize_calls(metas)
        if isinstance(telemetry_out, dict):
            telemetry_out["llm_calls"], telemetry_out["usage"] = list(metas), summary
        if capture is not None:
            capture["usage_total"] = summary
    except Exception:  # noqa: BLE001 - telemetry is never allowed to change the agent
        pass


def _trace_turn(capture, cfg, turn, passed, reply, meta=None):
    def step():
        from agents.shared import context_trace
        record = {
            "turn": turn + 1, "captured_at": "messages passed to call_llm_model, before the HTTP request",
            "messages": [context_trace.message_record(m, cfg.mode) for m in passed],
            "response": context_trace.message_record({"role": "assistant", "content": reply.get("content")}, cfg.mode),
            "usage": None, "finish_reason": None, "usage_note": TOKENS_NOTE,
            "retries_note": "HTTP retries inside call_llm_model and waits of rag/limite_llm are not visible here"}
        if meta is not None:  # the metadata of the call (llm.Reply.meta); a value the provider did not send stays None
            record.update({"usage": meta.get("usage"), "finish_reason": meta.get("finish_reason"),
                           "reasoning_tokens": meta.get("reasoning_tokens"), "estimated_cost": meta.get("estimated_cost"),
                           "seconds": meta.get("seconds"), "attempts": meta.get("attempts"),
                           "provider": meta.get("provider"), "model": meta.get("model"),
                           "endpoint_host": meta.get("endpoint_host")})
            record["usage_note"] = ("null fields: the provider did not send the value (never a presumed zero)"
                                    if meta.get("usage") is None or None in meta["usage"].values() else None)
        capture.setdefault("turns", []).append(record)
    _capture_step(capture, "turn", step)


def _end_turn(capture, cfg, error, result):
    def step():
        from agents.shared import context_trace
        last = capture["turns"][-1]
        if error is None:
            last["validation"] = "valid"
            capture["outcome"] = {"next_step": result.next_step, "evidence_sufficient": result.evidence_sufficient,
                                  "hypotheses": [{"based_on": [context_trace.id_field(i, cfg.mode) for i in h.based_on],
                                                  "confidence": h.confidence} for h in result.hypotheses]}
        else:
            last["validation"] = {"error_type": type(error).__name__, "message": context_trace.text_field(str(error), cfg.mode)}
    _capture_step(capture, "end_turn", step)
