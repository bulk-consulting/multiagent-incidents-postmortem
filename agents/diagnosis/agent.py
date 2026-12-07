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
from agents.shared.llm_client import call_llm_model
from rag import limite_llm

MAX_TURNS = 3
# Model settings, chosen in the test of 7 settings × 6 cases × 3 repetitions on the same findings
# (run_diagnosis_config.py, at the tag e7-pre-refactor; results/diagnosis_config_2026-11-24_1824.json): reasoning off and temperature 0
# was the fastest stable setting (29 s per call against 52-74 s), had no invalid answer, and was the only one that
# did not accept a wrong cause in DAN-018. With the reasoning on, the 4096 tokens were sometimes used up before the
# answer (empty answers).
MAX_TOKENS = 4096
TEMPERATURE = 0
LLM_OPTIONS: dict = {"chat_template_kwargs": {"enable_thinking": False}}  # other NIM fields (e.g. {"top_p": 0.95})


def _chat(messages):
    return limite_llm.chamar(lambda: call_llm_model(messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE, **LLM_OPTIONS),
                             aviso="diagnosis")


def run_agent(description, triage, findings, research_round=1, max_rounds=3, previous_requests=None,
              prompt_mode=DEFAULT_PROMPT_MODE):
    """previous_requests: the search requests already made in this investigation (a new one must not repeat them).
    prompt_mode: "skill" (default, production: the prompt built with the causal-diagnosis skill, identical to the legacy one),
    "legacy" (the SYSTEM_PROMPT, the historical baseline) or "procedural" (the procedural variant of the skill, another
    text, not adopted; prompts.system_prompt)."""
    system_text, _skills = system_prompt(prompt_mode)
    messages = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_message(description, triage, findings, research_round, max_rounds,
                                                 previous_requests)},
    ]
    finding_ids = [r["post_mortem_id"] for r in findings]
    deepened_ids = [r["post_mortem_id"] for r in findings if r.get("deepened")]
    for turn in range(MAX_TURNS):
        reply = _chat(messages)
        text = reply.get("content") or ""
        messages.append({"role": "assistant", "content": text})
        try:
            draft = parse_diagnosis_answer(text)
            check_based_on(draft, finding_ids)
            result = decide(draft, deepened_ids, research_round, max_rounds)
            # a repeated request gets one chance to be rewritten; after that it is accepted (the Research agent
            # leaves out the incidents already seen, so a repeated request still brings new ones, only fewer)
            if result.next_step == "refine_search" and turn == 0 and repeats(result.search_request, previous_requests):
                raise ValueError(f"search_request repeats a search already requested ({previous_requests}). "
                                 "Ask for another angle: another kind of trigger, component or symptom")
            return result, messages
        except ValueError as error:
            messages.append({"role": "user", "content": f"Your answer is not valid: {error}\n"
                                                        "Fix it. Your final answer must be only the JSON object."})
    raise RuntimeError(f"The diagnosis agent did not produce a valid answer in {MAX_TURNS} turns")
