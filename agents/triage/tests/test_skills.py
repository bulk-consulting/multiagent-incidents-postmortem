"""Test: the Triage agent's skill (agents/triage/skills/incident-triage) and the system prompt built from it. The prompt (BASE_HEAD +
the skill + BASE_TAIL) must be identical, byte for byte, to the baseline of 2026-12-02 (the hash below). With a fake model, the agent
sends that prompt in the three flows (questions to the analyst, tool call, fix of a wrong answer) and reads the skill once per run.
A missing skill is an error before any model call. No LLM, no network.

Run from the repository root:
    python -m agents.triage.tests.test_skills
"""
import hashlib
import inspect
import json
import tempfile
from pathlib import Path

import agents.triage.agent as agent
from agents.shared import skill_loader
from agents.shared.skill_loader import SkillError, load_skill, load_skills
from agents.triage import prompts
from agents.triage.tests.checks import Checker
from agents.triage.tools import TOOLS

checker = Checker()

# The prompt of 2026-12-02 (the baseline, the one before the skill existed). If the instructions are changed on purpose, update this
# hash and the skill together; this check exists so that it never changes by accident.
PROMPT_SHA256 = "ff1994b06006fd029d7fa4bef4750e44dbe1531b68a5d32de9c7a2433bb3163b"
PROMPT_CHARS = 3448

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

print("\nThe system prompt is unchanged")
text = prompts.system_prompt()
checker.check(f"system_prompt(): {PROMPT_CHARS} characters and the hash of the baseline (no other copy of the text exists)",
              len(text) == PROMPT_CHARS and hashlib.sha256(text.encode("utf-8")).hexdigest() == PROMPT_SHA256)
checker.check("the blocks cover the whole prompt, in order: head | skill | tail",
              text == prompts.BASE_HEAD + skill.body + prompts.BASE_TAIL)
checker.check("one way to build the prompt: no legacy prompt, no prompt modes and no second builder, in the module or in the agent",
              not any(hasattr(prompts, name) for name in ("SYSTEM_PROMPT", "PROMPT_MODES", "DEFAULT_PROMPT_MODE", "modular_system_prompt"))
              and not hasattr(agent, "SYSTEM_PROMPT") and inspect.signature(prompts.system_prompt).parameters == {})

print("\nThe agent with a fake model")
ORIGINAL_CALL = agent.call_llm_model
INCIDENT = {"symptoms": ["login returns 500"], "affected_service": "login", "triggers": ["a deploy this afternoon"],
            "category": None, "enough_information": True, "missing_information": [], "related_incident": None}
RELATED = {**INCIDENT, "related_incident": {"incident_id": "INC-042", "title": "same problem"}}
QUESTIONS = {"symptoms": [], "affected_service": None, "triggers": [], "category": None, "enough_information": False,
             "missing_information": ["Which service is failing?"], "related_incident": None}
SKILL_READS = []
ORIGINAL_LOAD_SKILL = skill_loader.load_skill


def counting_load_skill(root, name):
    SKILL_READS.append(name)
    return ORIGINAL_LOAD_SKILL(root, name)


def tool_call():
    """The model asks for all the investigations (no service filter), as in the tool tests."""
    return {"content": None, "tool_calls": [{"id": "call_1", "function": {"name": "list_investigations", "arguments": "{}"}}]}


def answer(data):
    return {"content": json.dumps(data)}


def run_with(replies):
    """Run the agent with a fake model that gives `replies` in order. Returns (result, the messages of each call, the tools of each
    call, the skills read during the run)."""
    replies, sent, tools_sent = list(replies), [], []

    def fake_call(messages, tools=None, **kw):
        sent.append(json.dumps(messages))
        tools_sent.append(tools)
        return json.loads(json.dumps(replies.pop(0)))  # a fresh copy: the agent fixes the tool names in place

    agent.call_llm_model, skill_loader.load_skill = fake_call, counting_load_skill
    SKILL_READS.clear()
    try:
        result = agent.run_agent("The login page returns 500 since the deploy.")
    finally:
        agent.call_llm_model, skill_loader.load_skill = ORIGINAL_CALL, ORIGINAL_LOAD_SKILL
    return result, sent, tools_sent, list(SKILL_READS)


FLOWS = {"questions to the analyst": [answer(QUESTIONS)],
         "tool call, then a new problem": [tool_call(), answer(INCIDENT)],
         "tool call, then a related incident": [tool_call(), answer(RELATED)],
         "an invalid answer is sent back": [{"content": "not json"}, answer(QUESTIONS)]}
runs = {name: run_with(replies) for name, replies in FLOWS.items()}
for name, (result, sent, tools_sent, reads) in runs.items():
    checker.check(f"{name}: every call sends the system prompt of the baseline and the tool of the agent",
                  all(json.loads(call)[0] == {"role": "system", "content": text} for call in sent) and all(t == TOOLS for t in tools_sent))
    checker.check(f"{name}: the skill is read once per run, however many calls the run makes ({len(sent)})", reads == ["incident-triage"])
questions = runs["questions to the analyst"][0]
checker.check("questions flow: no tool call, and the questions come back to the graph",
              not questions.enough_information and questions.missing_information == ["Which service is failing?"]
              and len(runs["questions to the analyst"][1]) == 1)
related = runs["tool call, then a related incident"]
checker.check("tool flow: the tool ran (the result is in the history) and the related incident is the one the tool returned",
              related[0].related_incident is not None and related[0].related_incident.incident_id == "INC-042"
              and "INC-042" in related[1][1])
checker.check("a new problem: no related incident", runs["tool call, then a new problem"][0].related_incident is None)
checker.check("an invalid answer goes back to the model with the system prompt unchanged, and the next answer is accepted",
              len(runs["an invalid answer is sent back"][1]) == 2 and runs["an invalid answer is sent back"][0].missing_information
              == ["Which service is failing?"])
checker.check("run_agent has two parameters: the message and the saved incidents (there is no prompt mode)",
              list(inspect.signature(agent.run_agent).parameters) == ["user_message", "incidents"])

print("\nA skill that cannot be read is an error before any model call (no fallback to a built-in text)")
calls = []
agent.call_llm_model = lambda *a, **kw: calls.append(a) or {"content": "{}"}
saved_dir = prompts.SKILLS_DIR
try:
    with tempfile.TemporaryDirectory() as empty:
        prompts.SKILLS_DIR = Path(empty)
        try:
            agent.run_agent("The login page returns 500 since the deploy.")
            error = None
        except SkillError as exc:
            error = exc
finally:
    prompts.SKILLS_DIR = saved_dir
    agent.call_llm_model = ORIGINAL_CALL
checker.check("run_agent raises SkillError and the model is never called", error is not None and calls == [])

checker.finish()
