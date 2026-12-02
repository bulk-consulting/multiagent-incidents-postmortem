"""Test: the Triage agent's skill (agents/triage/skills/incident-triage): the "skill" prompt mode must be identical, byte for byte,
to the legacy SYSTEM_PROMPT. With a fake model, both modes send the same messages and give the same results, in the three flows
of the agent (questions to the analyst, tool call, fix of a wrong answer). No LLM, no network.

Run from the repository root:
    python -m agents.triage.tests.test_skills
"""
import hashlib
import inspect
import json

import agents.triage.agent as agent
from agents.triage import prompts
from agents.shared.skill_loader import load_skill, load_skills
from agents.triage.tests.checks import Checker
from agents.triage.tools import TOOLS

checker = Checker()

# The legacy prompt of 2026-12-02, before the skill existed. If SYSTEM_PROMPT is changed on purpose, update this hash and the skill
# together; this check exists so that it never changes by accident.
LEGACY_SHA256 = "ff1994b06006fd029d7fa4bef4750e44dbe1531b68a5d32de9c7a2433bb3163b"
LEGACY_CHARS = 3448

print("The skill in agents/triage/skills")
skills = load_skills(prompts.SKILLS_DIR)
skill = load_skill(prompts.SKILLS_DIR, prompts.SKILL_NAME)
checker.check("it is the only skill, it loads and validates", list(skills) == ["incident-triage"] and skill.name == "incident-triage")
checker.check("it says it belongs to the triage agent", skill.metadata.get("agent") == "triage")
checker.check("the body is steps 1 to 3 (enough information, the tool, the comparison), nothing else",
              skill.body.startswith("1. Decide if there is enough information") and "\n2. If there is enough information" in skill.body
              and "\n3. Compare the analyst's problem" in skill.body and skill.body.endswith("Closed investigations never count.\n")
              and "4. Answer" not in skill.body and "Rules for the fields" not in skill.body)
checker.check("the answer format and the rules of the fields (with the categories) stay in the base prompt",
              prompts.BASE_TAIL.startswith("\n4. Answer with ONLY a JSON object") and "Rules for the fields:" in prompts.BASE_TAIL
              and str(prompts.CATEGORIES) in prompts.BASE_TAIL and prompts.EXAMPLE_ANSWER in prompts.BASE_TAIL
              and prompts.BASE_HEAD.endswith("Follow these steps:\n\n"))

print("\nThe legacy prompt is unchanged")
legacy = prompts.SYSTEM_PROMPT
checker.check(f"SYSTEM_PROMPT: {LEGACY_CHARS} characters and the hash of the baseline",
              len(legacy) == LEGACY_CHARS and hashlib.sha256(legacy.encode("utf-8")).hexdigest() == LEGACY_SHA256)
checker.check('prompts.system_prompt("legacy") is SYSTEM_PROMPT, with no skill', prompts.system_prompt("legacy") == (legacy, ()))

print("\nThe skill mode: modular prompt identical to the legacy one")
built = prompts.modular_system_prompt()
checker.check("the same text", built.text == legacy)
checker.check("the same bytes (UTF-8)", built.text.encode("utf-8") == legacy.encode("utf-8"))
checker.check("the same size and hash", built.chars == LEGACY_CHARS and built.sha256 == LEGACY_SHA256)
checker.check('the mode of production is "skill": the default of system_prompt and of the agent, with the legacy text',
              prompts.DEFAULT_PROMPT_MODE == "skill" and prompts.system_prompt() == (legacy, ("incident-triage",))
              and inspect.signature(agent.run_agent).parameters["prompt_mode"].default == "skill")
checker.check("it reports the sha256 of the SKILL.md", built.skills == (("incident-triage", skill.sha256),))
if built.text != legacy:  # show where they differ, to fix it without guessing
    k = next((i for i, (a, b) in enumerate(zip(built.text, legacy)) if a != b), min(len(built.text), len(legacy)))
    print(f"  first difference at character {k}: modular {built.text[k - 20:k + 20]!r} / legacy {legacy[k - 20:k + 20]!r}")
checker.check("the blocks cover the whole prompt, in order: head | skill | tail", legacy == prompts.BASE_HEAD + skill.body + prompts.BASE_TAIL)
try:
    prompts.system_prompt("conditional")
    unknown = False
except ValueError:
    unknown = True
checker.check("an unknown prompt mode is an error", unknown)

print("\nThe agent with a fake model: the same messages and results in both modes")
ORIGINAL_CALL = agent.call_llm_model
ORIGINAL_PROMPT = agent.SYSTEM_PROMPT
INCIDENT = {"symptoms": ["login returns 500"], "affected_service": "login", "triggers": ["a deploy this afternoon"],
            "category": None, "enough_information": True, "missing_information": [], "related_incident": None}
RELATED = {**INCIDENT, "related_incident": {"incident_id": "INC-042", "title": "same problem"}}
QUESTIONS = {"symptoms": [], "affected_service": None, "triggers": [], "category": None, "enough_information": False,
             "missing_information": ["Which service is failing?"], "related_incident": None}


def tool_call():
    """The model asks for all the investigations (no service filter), as in the tool tests."""
    return {"content": None, "tool_calls": [{"id": "call_1", "function": {"name": "list_investigations", "arguments": "{}"}}]}


def answer(data):
    return {"content": json.dumps(data)}


def run_with(replies, **kwargs):
    """Run the agent with a fake model that gives `replies` in order. Returns (result, the messages of each call, the tools of each call)."""
    replies, sent, tools_sent = list(replies), [], []

    def fake_call(messages, tools=None, **kw):
        sent.append(json.dumps(messages))
        tools_sent.append(tools)
        return json.loads(json.dumps(replies.pop(0)))  # a fresh copy: the agent fixes the tool names in place

    agent.call_llm_model = fake_call
    try:
        result = agent.run_agent("The login page returns 500 since the deploy.", **kwargs)
    finally:
        agent.call_llm_model = ORIGINAL_CALL
    return result, sent, tools_sent


FLOWS = {"questions to the analyst": [answer(QUESTIONS)],
         "tool call, then a new problem": [tool_call(), answer(INCIDENT)],
         "tool call, then a related incident": [tool_call(), answer(RELATED)],
         "an invalid answer is sent back": [{"content": "not json"}, answer(QUESTIONS)]}
for name, replies in FLOWS.items():
    old, new = run_with(replies, prompt_mode="legacy"), run_with(replies, prompt_mode="skill")
    checker.check(f"{name}: the same messages, the same tools and the same result in both modes",
                  old[1] == new[1] and old[2] == new[2] and old[0].model_dump() == new[0].model_dump())
default = run_with(FLOWS["tool call, then a new problem"])
checker.check("a call without prompt_mode uses the skill mode and sends the legacy text, with the tool of the agent",
              json.loads(default[1][0])[0]["content"] == legacy and default[2][0] == TOOLS and len(default[1]) == 2)
questions = run_with(FLOWS["questions to the analyst"])[0]
checker.check("questions flow: no tool call, and the questions come back to the graph",
              not questions.enough_information and questions.missing_information == ["Which service is failing?"])
related = run_with(FLOWS["tool call, then a related incident"])[0]
checker.check("tool flow: the tool ran (the result is in the history) and the related incident is the one the tool returned",
              related.related_incident is not None and related.related_incident.incident_id == "INC-042"
              and "INC-042" in run_with(FLOWS["tool call, then a related incident"])[1][1])
checker.check("the signature keeps the old parameter and adds prompt_mode at the end",
              list(inspect.signature(agent.run_agent).parameters) == ["user_message", "prompt_mode"])
try:
    run_with(FLOWS["questions to the analyst"], prompt_mode="conditional")
    refused = False
except ValueError:
    refused = True
checker.check("an unknown mode fails before any model call", refused)

print("\nThe legacy mode still respects a SYSTEM_PROMPT replaced in agents/triage/agent.py (as the experiment runners do)")
agent.SYSTEM_PROMPT = "REPLACED PROMPT"
try:
    legacy_run = run_with(FLOWS["questions to the analyst"], prompt_mode="legacy")
    skill_run = run_with(FLOWS["questions to the analyst"], prompt_mode="skill")
finally:
    agent.SYSTEM_PROMPT = ORIGINAL_PROMPT
checker.check("legacy: the model gets the replaced prompt", json.loads(legacy_run[1][0])[0]["content"] == "REPLACED PROMPT")
checker.check("skill: the replaced prompt is ignored (the prompt is built from prompts.py and the skill)",
              json.loads(skill_run[1][0])[0]["content"] == legacy)
checker.check("the module's SYSTEM_PROMPT is restored", agent.SYSTEM_PROMPT is ORIGINAL_PROMPT and agent.call_llm_model is ORIGINAL_CALL)

checker.finish()
