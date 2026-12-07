"""Test: the Reporting agent's skills (agents/reporting/skills/diagnostic-report and inconclusive-report): the "modular_all" prompt
mode (BASE_HEAD + the two skills, in order + BASE_TAIL) must be identical, byte for byte, to the legacy SYSTEM_PROMPT. With a
fake model, both modes send the same messages and give the same reports, in the diagnosis and in the inconclusive flows.
No LLM, no network.

Run from the repository root:
    python -m agents.reporting.tests.test_skills
"""
import hashlib
import inspect
import json

import agents.reporting.agent as agent
from agents.reporting import prompts
from agents.reporting.tests.checks import Checker
from agents.reporting.tests.fixtures import good_report_for, load_fixture
from agents.shared.skill_loader import load_skill, load_skills

checker = Checker()

# The legacy prompt of 2026-12-02, before the skills existed. If SYSTEM_PROMPT is changed on purpose, update this hash and the skills
# together; this check exists so that it never changes by accident.
LEGACY_SHA256 = "4ed84ac7f7c723f6b2b5264c0c740d51fb98a2cae7f44648f2ca35c620de1e99"
LEGACY_CHARS = 6865

print("The skills in agents/reporting/skills")
skills = load_skills(prompts.SKILLS_DIR)
diagnostic = load_skill(prompts.SKILLS_DIR, "diagnostic-report")
inconclusive = load_skill(prompts.SKILLS_DIR, "inconclusive-report")
checker.check("the two skills load and validate, and belong to the reporting agent",
              list(skills) == sorted(prompts.SKILL_ORDER) and all(s.metadata.get("agent") == "reporting" for s in skills.values()))
checker.check("diagnostic-report is step 1 (KIND diagnosis), and only that",
              diagnostic.body.startswith('1. KIND "diagnosis": write one cause for each hypothesis') and diagnostic.body.endswith(
                  "   - sources: the past incidents the hypothesis is based on.\n") and "2. KIND" not in diagnostic.body)
checker.check("inconclusive-report is step 2 (KIND inconclusive), and only that",
              inconclusive.body.startswith('2. KIND "inconclusive": there is no confirmed cause') and inconclusive.body.endswith(
                  'but only with confidence "low".\n') and "3. Be honest" not in inconclusive.body)
checker.check("the steps for both kinds (honesty, language, message), the fields and the example stay in the base prompt",
              prompts.BASE_TAIL.startswith("3. Be honest") and "4. Language" in prompts.BASE_TAIL and "5. message" in prompts.BASE_TAIL
              and prompts.BASE_TAIL.endswith(prompts.EXAMPLE_ANSWER) and prompts.BASE_HEAD.endswith("How to write:\n"))

print("\nThe legacy prompt is unchanged")
legacy = prompts.SYSTEM_PROMPT
checker.check(f"SYSTEM_PROMPT: {LEGACY_CHARS} characters and the hash of the baseline",
              len(legacy) == LEGACY_CHARS and hashlib.sha256(legacy.encode("utf-8")).hexdigest() == LEGACY_SHA256)
checker.check('prompts.system_prompt("legacy") is SYSTEM_PROMPT, with no skill', prompts.system_prompt("legacy") == (legacy, ()))

print("\nThe modular_all mode: modular prompt identical to the legacy one")
built = prompts.modular_system_prompt()
checker.check("the same text", built.text == legacy)
checker.check("the same bytes (UTF-8)", built.text.encode("utf-8") == legacy.encode("utf-8"))
checker.check("the same size and hash", built.chars == LEGACY_CHARS and built.sha256 == LEGACY_SHA256)
checker.check('the mode of production is "modular_all": the default of system_prompt and of the agent, with the legacy text',
              prompts.DEFAULT_PROMPT_MODE == "modular_all" and prompts.system_prompt() == (legacy, prompts.SKILL_ORDER)
              and inspect.signature(agent.run_reporting_agent).parameters["prompt_mode"].default == "modular_all")
checker.check("it reports the two skills, in the order of the prompt, with their sha256",
              built.skills == (("diagnostic-report", diagnostic.sha256), ("inconclusive-report", inconclusive.sha256)))
if built.text != legacy:  # show where they differ, to fix it without guessing
    k = next((i for i, (a, b) in enumerate(zip(built.text, legacy)) if a != b), min(len(built.text), len(legacy)))
    print(f"  first difference at character {k}: modular {built.text[k - 20:k + 20]!r} / legacy {legacy[k - 20:k + 20]!r}")
checker.check("the blocks cover the whole prompt, in order: head | step 1 | step 2 | tail",
              legacy == prompts.BASE_HEAD + diagnostic.body + inconclusive.body + prompts.BASE_TAIL)
checker.check("another order of the skills gives another prompt (the order matters)",
              prompts.BASE_HEAD + inconclusive.body + diagnostic.body + prompts.BASE_TAIL != legacy)
try:
    prompts.system_prompt("conditional")
    unknown = False
except ValueError:
    unknown = True
checker.check("an unknown prompt mode is an error", unknown)

print("\nThe agent with a fake model: the same messages and reports in both modes")
ORIGINAL_CHAT = agent.call_llm_model
DIAGNOSIS_STATE = load_fixture("gitlab_diagnosis_en")
INCONCLUSIVE_STATE = load_fixture("inconclusive_weak_evidence")
GOOD = good_report_for(DIAGNOSIS_STATE).model_dump_json()
INCONCLUSIVE = json.dumps({"kind": "inconclusive", "summary": "Not enough evidence.", "message": "We could not find the cause.",
                           "causes": [], "gaps": ["No logs."], "suggested_checks": ["Check the logs."]})


def run_with(state, answers, **kwargs):
    """Run the agent with a fake model that gives `answers` in order. Returns (report, messages, attempts, problems, the messages of each call)."""
    sent = []

    def fake_chat(messages, **kw):
        sent.append(json.dumps(messages))
        return {"role": "assistant", "content": answers[min(len(sent), len(answers)) - 1]}

    agent.call_llm_model = fake_chat
    try:
        return (*agent.run_reporting_agent(state, **kwargs), sent)
    finally:
        agent.call_llm_model = ORIGINAL_CHAT


FLOWS = {"diagnosis": (DIAGNOSIS_STATE, [GOOD]),
         "diagnosis, a bad answer is fixed": (DIAGNOSIS_STATE, ["not json", GOOD]),
         "inconclusive": (INCONCLUSIVE_STATE, [INCONCLUSIVE])}
for name, (state, answers) in FLOWS.items():
    old, new = run_with(state, answers, prompt_mode="legacy"), run_with(state, answers, prompt_mode="modular_all")
    checker.check(f"{name}: the same messages, the same history, attempts and report in both modes",
                  old[4] == new[4] and old[1] == new[1] and old[2] == new[2] and old[3] == new[3] and old[0].model_dump() == new[0].model_dump())
diagnosis_run = run_with(*FLOWS["diagnosis"])
inconclusive_run = run_with(*FLOWS["inconclusive"])
checker.check("a call without prompt_mode uses modular_all and sends the legacy text; the kind of each flow is the one decided by code",
              json.loads(diagnosis_run[4][0])[0]["content"] == legacy and diagnosis_run[0].kind == "diagnosis" and diagnosis_run[2] == 1
              and json.loads(inconclusive_run[4][0])[0]["content"] == legacy and inconclusive_run[0].kind == "inconclusive")
checker.check("both kinds get the same system prompt (it has the rules of both), and only the user message changes",
              json.loads(diagnosis_run[4][0])[0] == json.loads(inconclusive_run[4][0])[0]
              and json.loads(diagnosis_run[4][0])[1] != json.loads(inconclusive_run[4][0])[1])
no_diagnosis = run_with({**DIAGNOSIS_STATE, "diagnosis": None}, [GOOD])
checker.check("without a diagnosis: no model call and the code report, in any mode",
              no_diagnosis[4] == [] and no_diagnosis[0].kind == "inconclusive" and no_diagnosis[2] == 0)
checker.check("the signature keeps the old parameter and adds prompt_mode at the end",
              list(inspect.signature(agent.run_reporting_agent).parameters) == ["state", "prompt_mode"])
try:
    run_with(*FLOWS["diagnosis"], prompt_mode="conditional")
    refused = False
except ValueError:
    refused = True
checker.check("an unknown mode fails before any model call", refused)
checker.check("the module's call_llm_model is restored", agent.call_llm_model is ORIGINAL_CHAT)

checker.finish()
