"""Test: the Diagnosis agent's skill (agents/diagnosis/skills/causal-diagnosis), layer 1 of the skills plan.

The "skill" prompt mode (BASE_HEAD + the skill + BASE_TAIL) must be identical, byte for byte, to the legacy
SYSTEM_PROMPT, which is still the default. With a fake model, both modes must send the same messages and give the same
result. No LLM, no network, no database.

Run from the repository root:
    python -m agents.diagnosis.tests.test_skills
"""
import hashlib
import inspect
import json
from pathlib import Path

import agents.diagnosis.agent as agent
from agents.diagnosis import prompts, rules, schema
from agents.diagnosis.rules import confidence_limit
from agents.diagnosis.schema import MAX_HYPOTHESES, Hypothesis
from agents.shared.skill_loader import load_skill, load_skills
from agents.triage.tests.checks import Checker

checker = Checker()

# The legacy prompt of 2026-12-02, before the skill existed (the baseline of layer 1). If SYSTEM_PROMPT is changed on
# purpose, update this hash and the skill together; this check exists so that it never changes by accident.
LEGACY_SHA256 = "430f7e35d681af9a38e3d95c19f0bc9175ffda098bb384e6a2cd493a14a438e2"
LEGACY_CHARS = 5005
# The files that decide in code, as they were before the skill (the commit 4d050bd). Layer 1 must not touch them.
RULES_SHA256 = "0c3a3adbc029956b3d101d2290b550c018648c52c8b0a086b612ab1da27f5d7f"
SCHEMA_SHA256 = "e5895045e75bd9b479426ce7d7f5c43d43c21f89d800ea82bd1901e10f9aca03"

print("The skill in agents/diagnosis/skills")
skills = load_skills(prompts.SKILLS_DIR)
skill = load_skill(prompts.SKILLS_DIR, prompts.SKILL_NAME)
checker.check("it is the only skill, it loads and validates", list(skills) == ["causal-diagnosis"] and skill.name == "causal-diagnosis")
checker.check("it says it belongs to the diagnosis agent", skill.metadata.get("agent") == "diagnosis")
checker.check("the body is steps 1 to 4 (compare, hypotheses, the three questions, confidence), nothing else",
              skill.body.startswith("1. Compare the current incident") and "\n4. Confidence:" in skill.body
              and "5. Always" not in skill.body and skill.body.endswith("only a loose resemblance.\n"))
checker.check("the steps of the search request, the questions and the gaps stay in the base prompt",
              "search_request" not in skill.body and "questions_for_analyst" not in skill.body
              and prompts.BASE_TAIL.startswith("5. Always write search_request"))

print("\nThe legacy prompt is unchanged")
legacy = prompts.SYSTEM_PROMPT
checker.check(f"SYSTEM_PROMPT: {LEGACY_CHARS} characters and the hash of the baseline",
              len(legacy) == LEGACY_CHARS and hashlib.sha256(legacy.encode("utf-8")).hexdigest() == LEGACY_SHA256)
checker.check('prompts.system_prompt("legacy") is SYSTEM_PROMPT, with no skill (the historical baseline)',
              prompts.system_prompt("legacy") == (legacy, ()))
checker.check('the mode of production is "skill": the default of the agent and of system_prompt (the text is the legacy one)',
              prompts.DEFAULT_PROMPT_MODE == "skill" and prompts.system_prompt() == (legacy, ("causal-diagnosis",))
              and inspect.signature(agent.run_agent).parameters["prompt_mode"].default == "skill")

print("\nThe skill mode: modular prompt identical to the legacy one")
built = prompts.modular_system_prompt()
checker.check("the same text", built.text == legacy)
checker.check("the same bytes (UTF-8)", built.text.encode("utf-8") == legacy.encode("utf-8"))
checker.check("the same size and hash", built.chars == LEGACY_CHARS and built.sha256 == LEGACY_SHA256)
checker.check('prompts.system_prompt("skill") gives that text and the skill name',
              prompts.system_prompt("skill") == (legacy, ("causal-diagnosis",)))
checker.check("it reports the sha256 of the SKILL.md", built.skills == (("causal-diagnosis", skill.sha256),))
if built.text != legacy:  # show where they differ, to fix it without guessing
    k = next((i for i, (a, b) in enumerate(zip(built.text, legacy)) if a != b), min(len(built.text), len(legacy)))
    print(f"  first difference at character {k}: modular {built.text[k - 20:k + 20]!r} / legacy {legacy[k - 20:k + 20]!r}")
checker.check("the blocks cover the whole prompt, in order: head | skill | tail",
              legacy == prompts.BASE_HEAD + skill.body + prompts.BASE_TAIL
              and prompts.BASE_HEAD.endswith("How to work:\n"))
try:
    prompts.system_prompt("conditional")
    unknown_mode = False
except ValueError:
    unknown_mode = True
checker.check("an unknown prompt mode is an error", unknown_mode)

print("\nMAX_HYPOTHESES stays the source of truth")
checker.check(f"the skill says 'up to {MAX_HYPOTHESES} hypotheses' (the constant of schema.py, the one of the legacy prompt)",
              f"Write up to {MAX_HYPOTHESES} hypotheses" in skill.body and f"Write up to {MAX_HYPOTHESES} hypotheses" in legacy)
checker.check("the skill body is the text the legacy prompt gets from that constant: another value would fail the equality above",
              skill.body == legacy[len(prompts.BASE_HEAD):len(legacy) - len(prompts.BASE_TAIL)])

print("\nThe procedural variant (layer 2)")
procedural = load_skill(prompts.PROCEDURAL_SKILLS_DIR, prompts.SKILL_NAME)
text, names = prompts.system_prompt("procedural")
checker.check("it loads and validates: same name, belongs to the diagnosis agent, marked procedural",
              procedural.name == "causal-diagnosis" and procedural.metadata.get("agent") == "diagnosis"
              and procedural.metadata.get("variant") == "procedural" and names == ("causal-diagnosis",))
checker.check("the prompt is the legacy head + the procedural body + the legacy tail, and it is not the legacy text",
              text == prompts.BASE_HEAD + procedural.body + prompts.BASE_TAIL and text != legacy and procedural.body != skill.body)
checker.check("the 'skill' mode and the default are still the legacy text (the procedural folder changes neither)",
              prompts.system_prompt("skill")[0] == legacy and prompts.system_prompt()[0] == legacy)
checker.check("the steps stay numbered 1 to 4, so that the tail continues with 5",
              all(f"\n{n}. " in "\n" + procedural.body for n in (1, 2, 3, 4)) and "\n5. " not in "\n" + procedural.body)
checker.check(f"up to {MAX_HYPOTHESES} hypotheses (MAX_HYPOTHESES), as in the legacy prompt",
              f"Write up to {MAX_HYPOTHESES} hypotheses" in procedural.body)
checker.check("the output contract is kept: every field and value of the three questions and of the confidence is named",
              all(w in procedural.body for w in ("same_trigger", "same_component", "same_mechanism", '"yes"', '"no"', '"unknown"',
                                                 "high", "medium", "low", '"matches"', '"differs"', "only IDs from PAST INCIDENTS")))
checker.check("the requirements of the legacy steps are kept: several changes, one hypothesis per change, KIND not names, same kind of "
              "technology only with the same mechanism, mechanism needs a passage",
              all(w in procedural.body for w in ("more than one change", "one hypothesis per change", "KIND of failure, not the names",
                                                 "only if the failure mechanism is the same", "only if a passage describes a mechanism")))
checker.check("the new guidance is there: competing mechanisms, contradictions, uncertainty",
              all(w in procedural.body for w in ("Competing mechanisms", "Contradictions", "Uncertainty")))
checker.check("it leaves to the base prompt and to the code what is not procedure: no search request, no questions, no sufficiency, no JSON example",
              not any(w in procedural.body for w in ("search_request", "questions_for_analyst", "evidence_sufficient", "next_step", "{")))
checker.check("no case of the evaluations in the text (no DAN- id, none of the corpus companies in the legacy examples)",
              "DAN-" not in procedural.body and not any(w in procedural.body.lower() for w in ("postgres", "mysql", "cdn", "s3", "token")))
checker.check("the procedural text is in English, like the rest of the prompt (no accented letters)", procedural.body.isascii())

print("\nThe same agent with a fake model")
FINDINGS = [
    {"post_mortem_id": "DAN-104", "company": "Amazon", "title": "S3 disruption", "summary": "A command removed too many servers.",
     "deepened": True, "why": "same trigger",
     "passages": [{"section": "Summary", "content": "One of the commands was entered incorrectly.", "query_source": "cause"}]},
    {"post_mortem_id": "DAN-189", "company": "Joyent", "title": "us-east-1 outage", "summary": "An operator rebooted all servers.",
     "deepened": False, "passages": []},
]
TRIAGE = {"affected_service": "object store", "triggers": ["an engineer took machines out"], "symptoms": ["reads fail"], "category": None}
HYP = {"cause": "Too much capacity removed.", "based_on": ["DAN-104"], "matches": "trigger", "differs": "subsystem",
       "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}
GOOD = {"hypotheses": [HYP], "gaps": [], "search_request": "capacity removal storage outage"}
WEAK = {"hypotheses": [{**HYP, "based_on": ["DAN-189"], "same_component": "no"}], "gaps": ["nothing fits"],
        "search_request": "capacity removal storage outage", "questions_for_analyst": ["Which command was run?"]}
ORIGINAL_CHAT = agent._chat


def run_with(answers, **kwargs):
    """Run the agent with a fake model that returns `answers` in order. Returns (result, messages, calls, prompt modes used)."""
    replies = iter(answers)
    calls, modes = [], []
    original_system_prompt = agent.system_prompt

    def spy_system_prompt(mode):
        modes.append(mode)
        return original_system_prompt(mode)

    def fake_chat(messages):
        calls.append(json.dumps(messages))
        return {"content": next(replies)}

    agent._chat, agent.system_prompt = fake_chat, spy_system_prompt
    try:
        result, messages = agent.run_agent("Our object store is down.", TRIAGE, FINDINGS, 1, 3, [], **kwargs)
    finally:
        agent._chat, agent.system_prompt = ORIGINAL_CHAT, original_system_prompt
    return result, messages, calls, modes


SCRIPTS = {"good": [json.dumps(GOOD)], "retry then good": ["not JSON", json.dumps(GOOD)], "weak": [json.dumps(WEAK)]}
for name, answers in SCRIPTS.items():
    old = run_with(answers)
    new = run_with(answers, prompt_mode="skill")
    checker.check(f"{name}: the same messages sent to the model, the same history and the same result",
                  old[2] == new[2] and old[1] == new[1] and old[0].model_dump() == new[0].model_dump())
default = run_with(SCRIPTS["good"])
explicit = run_with(SCRIPTS["good"], prompt_mode="legacy")
checker.check("existing calls (no prompt_mode) use the skill mode, and send exactly what the legacy mode sends",
              default[2] == explicit[2] and default[1][0]["content"] == legacy)
checker.check("the system message of the skill mode is the legacy prompt", run_with(SCRIPTS["good"], prompt_mode="skill")[1][0]["content"] == legacy)
checker.check("the prompt is built in the mode asked for: skill by default, legacy when passed",
              default[3] == ["skill"] and explicit[3] == ["legacy"])
checker.check("the signature keeps the functional parameters, in the same order, and prompt_mode at the end (the "
              "capture and telemetry parameters left in step 4 of the E7 refactor)",
              list(inspect.signature(agent.run_agent).parameters) == [
                  "description", "triage", "findings", "research_round", "max_rounds", "previous_requests", "prompt_mode"])
try:
    run_with(SCRIPTS["good"], prompt_mode="conditional")
    refused = False
except ValueError:
    refused = True
checker.check("an unknown mode fails before any model call", refused)
proc = run_with(SCRIPTS["good"], prompt_mode="procedural")
checker.check("the procedural mode changes only the system message (the user message, the history after it and the result are the same)",
              proc[1][0]["content"] == prompts.system_prompt("procedural")[0] != legacy and proc[1][1:] == default[1][1:]
              and proc[0].model_dump() == default[0].model_dump() and proc[3] == ["procedural"])

print("\nThe rules in code are unchanged")
checker.check("rules.py and schema.py are the files of the baseline (same sha256)",
              hashlib.sha256(Path(rules.__file__).read_bytes()).hexdigest() == RULES_SHA256
              and hashlib.sha256(Path(schema.__file__).read_bytes()).hexdigest() == SCHEMA_SHA256)


def hypothesis(trigger, component, mechanism):
    return Hypothesis(**{**HYP, "same_trigger": trigger, "same_component": component, "same_mechanism": mechanism})


checker.check("confidence limit: high only with the three yes; low if trigger and component differ; medium otherwise",
              confidence_limit(hypothesis("yes", "yes", "yes")) == "high"
              and confidence_limit(hypothesis("no", "no", "yes")) == "low"
              and confidence_limit(hypothesis("yes", "yes", "no")) == "medium"
              and confidence_limit(hypothesis("unknown", "yes", "yes")) == "medium")

checker.finish()
