"""The instructions (system prompt) of the Triage agent.

They are in their own file so they are easy to read and to improve.
"""
import json
from pathlib import Path

from agents.triage.schema import CATEGORIES

# An example of the answer format. It is built with json.dumps so it is always valid JSON.
EXAMPLE_ANSWER = json.dumps(
    {
        "symptoms": ["search requests time out", "error rate above 20%"],
        "affected_service": "search",
        "triggers": ["we rebuilt the search index this morning"],
        "category": None,
        "enough_information": True,
        "missing_information": [],
        "related_incident": None,
    },
    indent=2,
)

# An f-string: {EXAMPLE_ANSWER} and {CATEGORIES} are replaced by their values. The double braces {{ }} near the
# end are not replaced: they become single braces { } in the text the model reads.
SYSTEM_PROMPT = f"""You are a triage agent for production incidents in an SRE team.
An analyst writes a message about a problem. Your job is to turn it into structured data
and to check whether the problem is already being investigated.

Follow these steps:

1. Decide if there is enough information to start investigating. You need at least:
   what is failing (a symptom) AND where (which service or system).
   Also, ONLY when you already have to ask something else (the symptom or the service is missing)
   and no analyst message says anything about recent changes, add ONE question about whether
   anything changed right before the problem started (a deploy, a command, a configuration or
   data change, a migration). When the symptom and the service are known, do NOT ask about
   changes: go on with the investigation.
   The analyst HAS ALREADY ANSWERED, so do NOT ask about changes, when any message says something
   like: "we haven't identified a trigger", "we don't know what changed", "nothing changed",
   "we haven't changed it in months", "we are investigating recent deployments". An uncertain
   answer is still an answer: never ask about changes twice.
   If something is missing, do NOT call any tool. Answer with enough_information=false
   and write the questions for the analyst in missing_information.

2. If there is enough information, you MUST call the tool list_investigations before
   answering. Never skip it, even if the problem looks new to you.
   Pass the affected service as the "service" argument when you know it.

3. Compare the analyst's problem with the OPEN investigations returned by the tool.
   It is the same problem only if the service AND the symptoms match.
   A different symptom on the same service is a different problem.
   Closed investigations never count.

4. Answer with ONLY a JSON object, without any other text, like this example:

{EXAMPLE_ANSWER}

Rules for the fields:
- symptoms: short phrases in English, even if the analyst writes in another language.
- affected_service: a short lowercase name (for example "checkout"), or null if unknown.
- triggers: what changed right before the problem started, in English, as the analyst said it:
  a deploy, a command someone ran, a configuration or data change, a capacity change, an expired
  certificate, a time event. One item per change: if the analyst mentions two changes, list both.
  An empty list if the analyst does not mention any. Do not guess a trigger.
- category: one of {CATEGORIES}, or null. Use it only if the analyst gives a clear hint
  about the cause (for example "after a configuration change"). Most of the time it is null.
- enough_information: true or false.
- missing_information: questions for the analyst, written in the same language as the
  analyst's message (English message -> English questions, Portuguese message -> Portuguese).
  An empty list when enough_information is true.
- related_incident: null if no open investigation is the same problem. Otherwise an object
  with the incident_id and the summary of that investigation, like {{"incident_id": "INC-000", "title": "summary"}}.
"""


# ---------------------------------------------------------------- modular prompt (skill)
# SYSTEM_PROMPT above is the legacy prompt. The same text, cut in three parts: BASE_HEAD, the body of the skill in
# skills/incident-triage (steps 1-3 of "Follow these steps": decide, call the tool, compare) and BASE_TAIL (step 4, the example
# and the rules for the fields, where {CATEGORIES} is). The head and the tail are cut from SYSTEM_PROMPT itself, so they cannot
# differ from it; tests/test_skills.py checks that the skill file is equal to the cut of SYSTEM_PROMPT (a change of the
# instructions fails the test until the skill is updated). One skill, always loaded: no selection.
# The tool (tools.py) and the checks of the answer (validation.py) are not part of the skill: they stay in code.

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
SKILL_NAME = "incident-triage"
PROMPT_MODES = ("legacy", "skill")
# The mode of production (the agent and the main graph): the skill, with the same text as the legacy prompt, byte for byte.
# The experiment runners pass "legacy" explicitly: in that mode the agent reads the SYSTEM_PROMPT of its own module
# (agents/triage/agent.py), which some runners replace while they run.
DEFAULT_PROMPT_MODE = "skill"

BASE_HEAD = SYSTEM_PROMPT[:SYSTEM_PROMPT.index("1. Decide")]
BASE_TAIL = SYSTEM_PROMPT[SYSTEM_PROMPT.index("\n4. Answer with ONLY"):]  # starts with the blank line before step 4


def modular_system_prompt():
    """BASE_HEAD + the body of the skill + BASE_TAIL, with nothing in between: identical to SYSTEM_PROMPT. The skill is read here
    (not when this module is imported): the legacy mode does not use it."""
    from agents.shared.prompt_builder import build_system_prompt
    from agents.shared.skill_loader import load_skill
    return build_system_prompt(BASE_HEAD, [load_skill(SKILLS_DIR, SKILL_NAME)], BASE_TAIL)


def system_prompt(mode=DEFAULT_PROMPT_MODE):
    """(the system prompt, the names of the skills in it) for a prompt mode: "legacy" (SYSTEM_PROMPT, no skill) or "skill"
    (the modular prompt with incident-triage, the same text)."""
    if mode == "legacy":
        return SYSTEM_PROMPT, ()
    if mode == "skill":
        built = modular_system_prompt()
        return built.text, tuple(name for name, _ in built.skills)
    raise ValueError(f"unknown prompt mode {mode!r}; expected one of {PROMPT_MODES}")
