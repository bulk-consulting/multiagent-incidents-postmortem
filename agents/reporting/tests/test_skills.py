"""Test: the Reporting agent's skills (agents/reporting/skills/diagnostic-report and inconclusive-report) and the system prompt built
from them. The prompt (BASE_HEAD + the two skills, in order + BASE_TAIL) must be identical, byte for byte, to the baseline of
2026-12-02 (the hash below). With a fake model, the agent sends that prompt in the diagnosis and in the inconclusive flows and reads
the two skills once per run; a missing skill is an error before any model call. No LLM, no network.

Run from the repository root:
    python -m agents.reporting.tests.test_skills
"""
import hashlib
import inspect
import json
import tempfile
from pathlib import Path

import agents.reporting.agent as agent
from agents.reporting import prompts
from agents.reporting.tests.checks import Checker
from agents.reporting.tests.fixtures import good_report_for, load_fixture
from agents.shared import skill_loader
from agents.shared.skill_loader import SkillError, load_skill, load_skills

checker = Checker()

# The prompt of 2026-12-02, before the skills existed (the baseline). If the instructions are changed on purpose, update this hash and
# the skills together; this check exists so that it never changes by accident.
PROMPT_SHA256 = "4ed84ac7f7c723f6b2b5264c0c740d51fb98a2cae7f44648f2ca35c620de1e99"
PROMPT_CHARS = 6865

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

print("\nThe system prompt is unchanged")
text = prompts.system_prompt()
checker.check(f"system_prompt(): {PROMPT_CHARS} characters and the hash of the baseline (no other copy of the text exists)",
              len(text) == PROMPT_CHARS and hashlib.sha256(text.encode("utf-8")).hexdigest() == PROMPT_SHA256)
checker.check("the blocks cover the whole prompt, in order: head | step 1 | step 2 | tail",
              text == prompts.BASE_HEAD + diagnostic.body + inconclusive.body + prompts.BASE_TAIL)
checker.check("another order of the skills gives another prompt (the order matters)",
              prompts.BASE_HEAD + inconclusive.body + diagnostic.body + prompts.BASE_TAIL != text)
checker.check("one way to build the prompt: no legacy prompt, no prompt modes and no second builder, in the module or in the agent",
              not any(hasattr(prompts, name) for name in ("SYSTEM_PROMPT", "PROMPT_MODES", "DEFAULT_PROMPT_MODE", "modular_system_prompt"))
              and not hasattr(agent, "SYSTEM_PROMPT") and inspect.signature(prompts.system_prompt).parameters == {})

print("\nThe agent with a fake model")
ORIGINAL_CHAT = agent.call_llm_model
DIAGNOSIS_STATE = load_fixture("gitlab_diagnosis_en")
INCONCLUSIVE_STATE = load_fixture("inconclusive_weak_evidence")
GOOD = good_report_for(DIAGNOSIS_STATE).model_dump_json()
INCONCLUSIVE = json.dumps({"kind": "inconclusive", "summary": "Not enough evidence.", "message": "We could not find the cause.",
                           "causes": [], "gaps": ["No logs."], "suggested_checks": ["Check the logs."]})


SKILL_READS = []
ORIGINAL_LOAD_SKILL = skill_loader.load_skill


def counting_load_skill(root, name):
    SKILL_READS.append(name)
    return ORIGINAL_LOAD_SKILL(root, name)


def run_with(state, answers):
    """Run the agent with a fake model that gives `answers` in order. Returns (report, messages, attempts, problems, the messages of each
    call, the skills read during the run)."""
    sent = []

    def fake_chat(messages, **kw):
        sent.append(json.dumps(messages))
        return {"role": "assistant", "content": answers[min(len(sent), len(answers)) - 1]}

    agent.call_llm_model, skill_loader.load_skill = fake_chat, counting_load_skill
    SKILL_READS.clear()
    try:
        return (*agent.run_reporting_agent(state), sent, list(SKILL_READS))
    finally:
        agent.call_llm_model, skill_loader.load_skill = ORIGINAL_CHAT, ORIGINAL_LOAD_SKILL


FLOWS = {"diagnosis": (DIAGNOSIS_STATE, [GOOD]),
         "diagnosis, a bad answer is fixed": (DIAGNOSIS_STATE, ["not json", GOOD]),
         "inconclusive": (INCONCLUSIVE_STATE, [INCONCLUSIVE])}
runs = {name: run_with(state, answers) for name, (state, answers) in FLOWS.items()}
for name, run in runs.items():
    checker.check(f"{name}: every call sends the system prompt of the baseline first, and the two skills are read once per run "
                  f"({len(run[4])} call(s))",
                  run[1][0] == {"role": "system", "content": text} and all(json.loads(call)[0]["content"] == text for call in run[4])
                  and run[5] == ["diagnostic-report", "inconclusive-report"])
checker.check("the kind of each flow is the one decided by code, and a bad answer is fixed on the second attempt",
              runs["diagnosis"][0].kind == "diagnosis" and runs["diagnosis"][2] == 1 and runs["inconclusive"][0].kind == "inconclusive"
              and runs["inconclusive"][2] == 1 and runs["diagnosis, a bad answer is fixed"][2] == 2
              and runs["diagnosis, a bad answer is fixed"][0].model_dump() == runs["diagnosis"][0].model_dump())
checker.check("both kinds get the same system prompt (it has the rules of both), and only the user message changes",
              json.loads(runs["diagnosis"][4][0])[0] == json.loads(runs["inconclusive"][4][0])[0]
              and json.loads(runs["diagnosis"][4][0])[1] != json.loads(runs["inconclusive"][4][0])[1])
no_diagnosis = run_with({**DIAGNOSIS_STATE, "diagnosis": None}, [GOOD])
checker.check("without a diagnosis: no model call and the code report; the prompt is still built first (the skills are read)",
              no_diagnosis[4] == [] and no_diagnosis[0].kind == "inconclusive" and no_diagnosis[2] == 0
              and no_diagnosis[5] == ["diagnostic-report", "inconclusive-report"])
checker.check("run_reporting_agent has one parameter: the state (there is no prompt mode)",
              list(inspect.signature(agent.run_reporting_agent).parameters) == ["state"])

print("\nA skill that cannot be read is an error before any model call (no fallback to a built-in text)")
calls = []
agent.call_llm_model = lambda *a, **kw: calls.append(a) or {"content": "{}"}
saved_dir = prompts.SKILLS_DIR
try:
    with tempfile.TemporaryDirectory() as empty:
        prompts.SKILLS_DIR = Path(empty)
        try:
            agent.run_reporting_agent(DIAGNOSIS_STATE)
            error = None
        except SkillError as exc:
            error = exc
finally:
    prompts.SKILLS_DIR = saved_dir
    agent.call_llm_model = ORIGINAL_CHAT
checker.check("run_reporting_agent raises SkillError and the model is never called", error is not None and calls == [])
checker.check("the module's call_llm_model is restored", agent.call_llm_model is ORIGINAL_CHAT)

checker.finish()
