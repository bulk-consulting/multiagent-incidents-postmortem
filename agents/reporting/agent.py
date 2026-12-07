"""The Reporting agent: writes the final answer for the analyst.

It has no tools. It is an LLM with a prompt, and a loop that checks the answer:

    shared state ──► messages history (system + user) ──► LLM ──► validate ──┬─► Report
                                                          ▲                  │
                                                          └── problems ──────┘ (up to MAX_ATTEMPTS)

If the model cannot write a valid report, the code builds a simple inconclusive one from what the
investigation found, so the flow never ends without an answer.

Run (from the repository root):
    .venv/Scripts/python.exe -m agents.reporting.tests.test_agent_loop
"""
from pydantic import ValidationError

from agents.shared.llm_client import call_llm_model
from agents.reporting.prompts import DEFAULT_PROMPT_MODE, SYSTEM_PROMPT, build_user_message, system_prompt
from agents.reporting.schema import Report, parse_report_answer
from agents.reporting.validation import _as_dict, check_report

MAX_ATTEMPTS = 3      # the first answer plus up to 2 fixes
MAX_TOKENS = 8192     # the message and the fields together can be long (3 causes with fix, changes and prevention)
# Model settings: reasoning off and temperature 0, as the Diagnosis agent. With the reasoning on, the model spent the
# tokens "thinking" and the answer came back empty or cut in the middle of the JSON: in 12 real cases (graph + Postgres,
# 2026-11-25) 3 reports fell back to the inconclusive one although the diagnosis was enough, and 2 needed 3 attempts.
# With these settings, the same cases gave 6 of 6 valid reports at the first attempt, with the same quality
# (agents/orchestration/experiments/results/E5_testes_diagnostico_2026-11-24.md, sections 16 and 17).
TEMPERATURE = 0
LLM_OPTIONS = {"chat_template_kwargs": {"enable_thinking": False}}


def fallback_report(state, problems):
    """A simple inconclusive report built by code, used when the model could not write a valid one.
    It uses only data the other agents already delivered."""
    findings = state.get("findings") or []
    diagnosis = _as_dict(state.get("diagnosis"))
    gaps = list(diagnosis.get("gaps") or []) or ["The report could not be written automatically."]

    lines = ["I could not write the full report this time. This is what the investigation found so far.", ""]
    lines += ["**What is missing**"] + [f"- {gap}" for gap in gaps]
    if findings:
        lines += ["", "**Past incidents that may help (not confirmed as the cause)**"]
        lines += [f"- [{f.get('title', f.get('post_mortem_id', ''))}]({f.get('url', '')})" for f in findings[:3]]

    return Report(
        incident_id=state.get("incident_id", ""),
        kind="inconclusive",
        summary="The report could not be written automatically. These are the gaps and the past incidents found.",
        message="\n".join(lines),
        gaps=gaps,
        suggested_checks=["Read the past incidents listed above."],
    )


def run_reporting_agent(state, prompt_mode=DEFAULT_PROMPT_MODE):
    """Write the report for one investigation.

    `state` is the shared state: incident_id, description, triage_result, findings, diagnosis.
    Returns (report, messages_history, attempts, problems). `problems` is empty when the model's report was valid,
    and lists what was still wrong when the code had to build the fallback report. For an answer that does not fit the
    format, `problems` says where and which rule (Pydantic's location and error type); for a report that breaks a rule of
    validation.py, the rule (check_report). Never the rejected value: the correction message to the model keeps the full
    text (Pydantic's, validate_report's), as before.
    prompt_mode: "modular_all" (default, production: the prompt built with the two report skills, identical to the legacy one) or
    "legacy" (the SYSTEM_PROMPT, the historical baseline; the experiment runners that need it pass it explicitly).
    """
    system_text = SYSTEM_PROMPT if prompt_mode == "legacy" else system_prompt(prompt_mode)[0]
    findings = state.get("findings") or []
    diagnosis = state.get("diagnosis")
    if diagnosis is None:  # an agent before failed: nothing to present, no model call
        return fallback_report(state, ["there is no diagnosis"]), [], 0, ["there is no diagnosis"]
    diagnosis = _as_dict(diagnosis)

    # The messages history: this is the agent's memory during one run.
    messages = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": build_user_message(state)},
    ]

    problems, reasons = [], []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply = call_llm_model(messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE, **LLM_OPTIONS)
        text = reply.get("content") or ""
        messages.append({"role": "assistant", "content": text})

        try:
            report = parse_report_answer(text)
            report.incident_id = state.get("incident_id", "")  # the code fills it in, the model does not
            checked = check_report(report, findings, diagnosis)  # validate_report's problems, each with its rule
            problems = [problem for _rule, problem in checked]  # for the correction message to the model (unchanged)
            reasons = [rule for rule, _problem in checked]  # what leaves the agent: the rule, never the rejected value
        except ValueError as error:  # the answer does not fit the shape
            problems = [str(error)]  # for the correction message to the model (unchanged)
            # what leaves the agent (report_problems, errors, logs): where and which rule, never the rejected value. str(error)
            # quotes it, shortened in the middle by Pydantic, so a secret in it could not be recognized and masked afterwards
            reasons = (["the answer does not fit the report format: " + "; ".join(
                f"{'.'.join(str(part) for part in e['loc']) or 'report'} ({e['type']})"
                for e in error.errors(include_input=False, include_url=False))]
                if isinstance(error, ValidationError) else problems)  # else: the fixed text of parse_report_answer

        if not problems:
            return report, messages, attempt, []

        # Not valid: tell the model what is wrong and let it try again.
        messages.append(
            {
                "role": "user",
                "content": "Your report has problems:\n" + "\n".join(f"- {p}" for p in problems)
                + "\nFix them. Your answer must be only the JSON object.",
            }
        )

    return fallback_report(state, reasons), messages, MAX_ATTEMPTS, reasons
