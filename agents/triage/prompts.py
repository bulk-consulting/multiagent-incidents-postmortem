"""The instructions (system prompt) of the Triage agent.

They are in their own file so they are easy to read and to improve. system_prompt() joins BASE_HEAD, the skill
(skills/incident-triage) and BASE_TAIL.
"""
import json
from pathlib import Path

from agents.shared import skill_loader
from agents.shared.prompt_builder import build_system_prompt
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

BASE_HEAD = """You are a triage agent for production incidents in an SRE team.
An analyst writes a message about a problem. Your job is to turn it into structured data
and to check whether the problem is already being investigated.

Follow these steps:

"""

# An f-string: {EXAMPLE_ANSWER} and {CATEGORIES} are replaced by their values. The double braces {{ }} near the end are not
# replaced: they become single braces { } in the text the model reads. The text starts with the blank line before step 4.
BASE_TAIL = f"""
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

# ---------------------------------------------------------------- the system prompt
# The prompt the model reads is BASE_HEAD + the body of the skill in skills/incident-triage (steps 1-3: decide, call the tool,
# compare) + BASE_TAIL (step 4, the example and the rules of the fields), joined with nothing in between. One skill, always loaded.
# The tool (tools.py) and the checks of the answer (validation.py) are not part of the skill: they stay in code.

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
SKILL_NAME = "incident-triage"


def system_prompt() -> str:
    """The system prompt of the agent. The skill is read at every call (no cache): a missing or invalid skill is an error here."""
    return build_system_prompt(BASE_HEAD, [skill_loader.load_skill(SKILLS_DIR, SKILL_NAME)], BASE_TAIL).text
