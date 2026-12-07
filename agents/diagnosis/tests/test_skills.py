"""Test: the Diagnosis agent's skill (agents/diagnosis/skills/causal-diagnosis) and the system prompt built from it.

The prompt (BASE_HEAD + the skill + BASE_TAIL) must be identical, byte for byte, to the baseline of 2026-12-02 (the hash below).
With a fake model, the agent sends that prompt, reads the skill once per run and a missing skill is an error before any model call.
No LLM, no network, no database.

Run from the repository root:
    python -m agents.diagnosis.tests.test_skills
"""
import hashlib
import inspect
import json
import tempfile
from pathlib import Path

import agents.diagnosis.agent as agent
from agents.diagnosis import prompts, rules, schema
from agents.diagnosis.rules import confidence_limit
from agents.diagnosis.schema import MAX_HYPOTHESES, Hypothesis
from agents.shared import skill_loader
from agents.shared.skill_loader import SkillError, load_skill, load_skills
from agents.triage.tests.checks import Checker

checker = Checker()

# The prompt of 2026-12-02, before the skill existed (the baseline). If the instructions are changed on purpose, update this
# hash and the skill together; this check exists so that it never changes by accident.
PROMPT_SHA256 = "430f7e35d681af9a38e3d95c19f0bc9175ffda098bb384e6a2cd493a14a438e2"
PROMPT_CHARS = 5005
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

print("\nThe system prompt is unchanged")
text = prompts.system_prompt()
checker.check(f"system_prompt(): {PROMPT_CHARS} characters and the hash of the baseline (no other copy of the text exists)",
              len(text) == PROMPT_CHARS and hashlib.sha256(text.encode("utf-8")).hexdigest() == PROMPT_SHA256)
checker.check("the blocks cover the whole prompt, in order: head | skill | tail",
              text == prompts.BASE_HEAD + skill.body + prompts.BASE_TAIL and prompts.BASE_HEAD.endswith("How to work:\n"))
checker.check("one way to build the prompt: no legacy prompt, no prompt modes, no procedural variant, no second builder",
              not any(hasattr(prompts, name) for name in ("SYSTEM_PROMPT", "PROMPT_MODES", "DEFAULT_PROMPT_MODE", "modular_system_prompt",
                                                          "PROCEDURAL_SKILLS_DIR"))
              and inspect.signature(prompts.system_prompt).parameters == {})

print("\nMAX_HYPOTHESES stays the source of truth")
# The skill is a text file, so it says the number by itself: this is the check that it agrees with the constant of schema.py.
checker.check(f"the skill says 'up to {MAX_HYPOTHESES} hypotheses' (the constant of schema.py); the base blocks do not repeat it",
              f"Write up to {MAX_HYPOTHESES} hypotheses" in skill.body and "Write up to" not in prompts.BASE_HEAD + prompts.BASE_TAIL)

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


SKILL_READS = []
ORIGINAL_LOAD_SKILL = skill_loader.load_skill


def counting_load_skill(root, name):
    SKILL_READS.append(name)
    return ORIGINAL_LOAD_SKILL(root, name)


def run_with(answers):
    """Run the agent with a fake model that returns `answers` in order. Returns (result, messages, the messages of each call, the
    skills read during the run)."""
    replies = iter(answers)
    calls = []

    def fake_chat(messages):
        calls.append(json.dumps(messages))
        return {"content": next(replies)}

    agent._chat, skill_loader.load_skill = fake_chat, counting_load_skill
    SKILL_READS.clear()
    try:
        result, messages = agent.run_agent("Our object store is down.", TRIAGE, FINDINGS, 1, 3, [])
    finally:
        agent._chat, skill_loader.load_skill = ORIGINAL_CHAT, ORIGINAL_LOAD_SKILL
    return result, messages, calls, list(SKILL_READS)


SCRIPTS = {"good": [json.dumps(GOOD)], "retry then good": ["not JSON", json.dumps(GOOD)], "weak": [json.dumps(WEAK)]}
runs = {name: run_with(answers) for name, answers in SCRIPTS.items()}
for name, (result, messages, calls, reads) in runs.items():
    checker.check(f"{name}: every call sends the system prompt of the baseline first, and the skill is read once per run ({len(calls)} call(s))",
                  messages[0] == {"role": "system", "content": text} and all(json.loads(call)[0]["content"] == text for call in calls)
                  and reads == ["causal-diagnosis"])
checker.check("a valid answer ends the run in one call; an invalid one goes back to the model with the same system prompt",
              len(runs["good"][2]) == 1 and len(runs["retry then good"][2]) == 2
              and runs["retry then good"][0].model_dump() == runs["good"][0].model_dump())
checker.check("the signature keeps the functional parameters, in the same order, and no prompt mode (the capture and telemetry "
              "parameters left in step 4, the prompt mode in step 7 of the E7 refactor)",
              list(inspect.signature(agent.run_agent).parameters) == [
                  "description", "triage", "findings", "research_round", "max_rounds", "previous_requests"])

print("\nA skill that cannot be read is an error before any model call (no fallback to a built-in text)")
calls = []
agent._chat = lambda messages: calls.append(messages) or {"content": "{}"}
saved_dir = prompts.SKILLS_DIR
try:
    with tempfile.TemporaryDirectory() as empty:
        prompts.SKILLS_DIR = Path(empty)
        try:
            agent.run_agent("Our object store is down.", TRIAGE, FINDINGS, 1, 3, [])
            error = None
        except SkillError as exc:
            error = exc
finally:
    prompts.SKILLS_DIR = saved_dir
    agent._chat = ORIGINAL_CHAT
checker.check("run_agent raises SkillError and the model is never called", error is not None and calls == [])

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
