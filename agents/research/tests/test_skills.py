"""Test: the Research agent's skills (agents/research/skills) and configuration B of the skills plan.

Configuration B: BASE_HEAD + the three skills + BASE_TAIL must be identical, byte for byte, to the legacy
SYSTEM_PROMPT, which is still the prompt the agent uses. No LLM, no network (~1 s).

Run from the repository root:
    python -m agents.research.tests.test_skills
"""
import hashlib
import inspect

from agents.research import agent, prompts
from agents.shared.skill_loader import load_skills
from agents.triage.tests.checks import Checker

checker = Checker()

# The legacy prompt of 2026-12-01 (baseline of phase 0A). If SYSTEM_PROMPT is changed on purpose, update this hash
# and the skills/base blocks together; this check exists so that it never changes by accident.
LEGACY_SHA256 = "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87"
LEGACY_CHARS = 1968

print("The skills in agents/research/skills")
skills = load_skills(prompts.SKILLS_DIR)
checker.check("the three skills load and validate", list(skills) == sorted(prompts.SKILL_ORDER))
checker.check("each one says it belongs to the research agent", all(s.metadata.get("agent") == "research" for s in skills.values()))
checker.check("incident-search: step 1 (the queries)", skills["incident-search"].body.startswith("1. Write queries")
              and "2." not in skills["incident-search"].body)
checker.check("incident-selection: steps 2 to 4 (compare, deepen, or search again)",
              skills["incident-selection"].body.startswith("2. Read the summaries")
              and "4. If none looks similar" in skills["incident-selection"].body)
checker.check("research-refinement: step 5 (the REQUEST)", skills["research-refinement"].body == "5. If there is a REQUEST, follow it.\n")

print("\nThe legacy prompt is unchanged")
legacy = prompts.SYSTEM_PROMPT
checker.check(f"SYSTEM_PROMPT: {LEGACY_CHARS} characters and the hash of the baseline",
              len(legacy) == LEGACY_CHARS and hashlib.sha256(legacy.encode("utf-8")).hexdigest() == LEGACY_SHA256)
checker.check("legacy is still SYSTEM_PROMPT; the mode of production (the default of the agent) is modular_all, the same text",
              prompts.system_prompt("legacy", "first_round", False) == (legacy, ())
              and prompts.DEFAULT_PROMPT_MODE == "modular_all"
              and inspect.signature(agent.run_agent).parameters["prompt_mode"].default == "modular_all"
              and prompts.system_prompt(prompts.DEFAULT_PROMPT_MODE, "first_round", False)[0] == legacy)

print("\nConfiguration B: modular prompt identical to the legacy one")
built = prompts.modular_system_prompt()
checker.check("the same text", built.text == legacy)
checker.check("the same bytes (UTF-8)", built.text.encode("utf-8") == legacy.encode("utf-8"))
checker.check("the same size and hash", built.chars == LEGACY_CHARS and built.sha256 == LEGACY_SHA256)
checker.check("it reports the three skills, in the order of the prompt", [n for n, _ in built.skills] == list(prompts.SKILL_ORDER))
if built.text != legacy:  # show where they differ, to fix it without guessing
    k = next((i for i, (a, b) in enumerate(zip(built.text, legacy)) if a != b), min(len(built.text), len(legacy)))
    print(f"  first difference at character {k}: modular {built.text[k - 20:k + 20]!r} / legacy {legacy[k - 20:k + 20]!r}")
checker.check("the blocks cover the whole prompt, in order: head | step 1 | steps 2-4 | step 5 | tail",
              legacy == prompts.BASE_HEAD + "".join(skills[n].body for n in prompts.SKILL_ORDER) + prompts.BASE_TAIL
              and prompts.BASE_HEAD.endswith("How to work:\n") and prompts.BASE_TAIL.startswith("\nRules:\n"))
checker.check("another order gives another prompt (the order matters)",
              prompts.modular_system_prompt(tuple(reversed(prompts.SKILL_ORDER))).text != legacy)

checker.finish()
