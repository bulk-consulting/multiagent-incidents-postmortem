"""Test: the main graph uses the skills of the four agents, and the historical baselines still use the legacy prompts.

Production modes: Research "modular_all", Diagnosis "skill" (2026-12-02), Triage "skill", Reporting "modular_all". Their prompts are identical to the legacy ones, byte for
byte, so what the model receives does not change; what changes is how the prompt is built (and the mode recorded in the logs).
The model and the database are fakes: no LLM, no network, no database.

Run from the repository root:
    python -m agents.orchestration.tests.test_production_prompt_modes
"""
import inspect
import json
from pathlib import Path

from langchain_core.messages import AIMessage

from agents.diagnosis import agent as diagnosis_agent
from agents.diagnosis import prompts as diagnosis_prompts
from agents.orchestration import graph
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as rx
from agents.orchestration.experiments import run_diagnosis_cases as rdc
from agents.orchestration.experiments import run_diagnosis_config as rdg
from agents.orchestration.experiments import run_research_scenarios as rrs
from agents.research import agent as research_agent
from agents.research import prompts as research_prompts
from agents.reporting import agent as reporting_agent
from agents.reporting import node as reporting_node_module
from agents.reporting import prompts as reporting_prompts
from agents.reporting.tests.fixtures import good_report_for, load_fixture
from agents.research import tools
from agents.orchestration.experiments import run_triage_scenarios as rts
from agents.triage import agent as triage_agent
from agents.triage import node as triage_node_module
from agents.triage import prompts as triage_prompts
from agents.triage.schema import parse_triage_answer
from agents.triage.tests.checks import Checker
from rag import limite_llm

limite_llm.LLM_RPM = 10_000
checker = Checker()

print("The defaults")
checker.check("Research: the production mode is modular_all, the default of run_agent; Diagnosis: skill",
              research_prompts.DEFAULT_PROMPT_MODE == "modular_all" and diagnosis_prompts.DEFAULT_PROMPT_MODE == "skill"
              and inspect.signature(research_agent.run_agent).parameters["prompt_mode"].default == "modular_all"
              and inspect.signature(diagnosis_agent.run_agent).parameters["prompt_mode"].default == "skill")
checker.check("Triage: skill; Reporting: modular_all (the defaults of run_agent and run_reporting_agent)",
              triage_prompts.DEFAULT_PROMPT_MODE == "skill" and reporting_prompts.DEFAULT_PROMPT_MODE == "modular_all"
              and inspect.signature(triage_agent.run_agent).parameters["prompt_mode"].default == "skill"
              and inspect.signature(reporting_agent.run_reporting_agent).parameters["prompt_mode"].default == "modular_all")
checker.check("the legacy and the other modes still exist, for the experiments",
              {"legacy", "modular_all", "conditional", "conditional_procedural"} == set(research_prompts.PROMPT_MODES)
              and {"legacy", "skill", "procedural"} == set(diagnosis_prompts.PROMPT_MODES)
              and {"legacy", "skill"} == set(triage_prompts.PROMPT_MODES)
              and {"legacy", "modular_all"} == set(reporting_prompts.PROMPT_MODES))
checker.check("the production prompts of Triage and Reporting are the legacy ones, byte for byte",
              triage_prompts.system_prompt("skill")[0] == triage_prompts.SYSTEM_PROMPT
              and reporting_prompts.system_prompt("modular_all")[0] == reporting_prompts.SYSTEM_PROMPT)
checker.check("the production prompts of Research and Diagnosis are the legacy ones, byte for byte",
              research_prompts.system_prompt("modular_all", "first_round", False)[0] == research_prompts.SYSTEM_PROMPT
              and diagnosis_prompts.system_prompt("skill")[0] == diagnosis_prompts.SYSTEM_PROMPT)

print("\nThe main graph, with the real agents and a fake model")
modes = {"research": [], "diagnosis": []}
original_research, original_diagnosis = research_prompts.system_prompt, diagnosis_agent.system_prompt


def spy_research(mode, *args):
    modes["research"].append(mode)
    return original_research(mode, *args)


def spy_diagnosis(mode):
    modes["diagnosis"].append(mode)
    return original_diagnosis(mode)


class FakeResearchLLM:
    def invoke(self, history, **kw):
        self.system = history[0].content
        return AIMessage("Done.")


fake_llm = FakeResearchLLM()
saved = (tools.search_post_mortems, research_agent.llm_with_tools, diagnosis_agent._chat)
tools.search_post_mortems = lambda query, n_docs, n_passages, exclude=None: []
research_agent.llm_with_tools = lambda: fake_llm
diagnosis_agent._chat = lambda messages: {"content": '{"hypotheses": [], "gaps": ["nothing fits"], "search_request": "x"}'}
research_prompts.system_prompt, diagnosis_agent.system_prompt = spy_research, spy_diagnosis
try:
    graph._run_research("Storage incident: reads fail.", ["reads fail"], "", None)
    result = graph._run_diagnosis("Storage incident.", {"affected_service": "db"}, [], 1, 3, [])
finally:
    tools.search_post_mortems, research_agent.llm_with_tools, diagnosis_agent._chat = saved
    research_prompts.system_prompt, diagnosis_agent.system_prompt = original_research, original_diagnosis
checker.check("the graph's Research run built its prompt in modular_all (the skills), and the model got the legacy text",
              modes["research"] and set(modes["research"]) == {"modular_all"} and fake_llm.system == research_prompts.SYSTEM_PROMPT)
checker.check("the graph's Diagnosis run built its prompt in skill mode, and the result is the usual one",
              modes["diagnosis"] == ["skill"] and result.next_step == "refine_search" and not result.evidence_sufficient)

print("\nThe Triage and Reporting nodes of the graph, with fake models")
# Importing the experiment runners above replaced triage_agent.SYSTEM_PROMPT (run_triage_scenarios does it): the production mode must
# ignore that replacement, and the legacy mode must respect it.
REPLACED = triage_agent.SYSTEM_PROMPT
checker.check("the runner module replaced the prompt of the Triage agent (so the next checks are meaningful)",
              REPLACED != triage_prompts.SYSTEM_PROMPT)
node_modes = {"triage": [], "reporting": []}
original_triage, original_reporting = triage_agent.system_prompt, reporting_agent.system_prompt


def spy_triage(mode):
    node_modes["triage"].append(mode)
    return original_triage(mode)


def spy_reporting(mode):
    node_modes["reporting"].append(mode)
    return original_reporting(mode)


triage_sent, reporting_sent = [], []
INCIDENT = {"symptoms": ["login returns 500"], "affected_service": "login", "triggers": [], "category": None,
            "enough_information": True, "missing_information": [], "related_incident": None}
QUESTIONS = {**INCIDENT, "enough_information": False, "symptoms": [], "affected_service": None,
             "missing_information": ["Which service is failing?"]}
TOOL_CALL = {"content": None, "tool_calls": [{"id": "c1", "function": {"name": "list_investigations", "arguments": "{}"}}]}


def run_triage_node(replies):
    replies = list(replies)

    def fake(messages, tools=None, **kw):
        triage_sent.append(messages[0]["content"])
        return json.loads(json.dumps(replies.pop(0)))

    triage_agent.call_llm_model = fake
    triage_agent.parse_triage_answer = parse_triage_answer  # the runner module above also replaced the parser: use the production one
    try:
        return triage_node_module.triage_node({"description": "The login page returns 500."})
    finally:
        triage_agent.call_llm_model, triage_agent.parse_triage_answer = saved_triage_call, saved_triage_parse


def run_reporting_node(state, answer):
    def fake(messages, **kw):
        reporting_sent.append(messages[0]["content"])
        return {"role": "assistant", "content": answer}

    reporting_agent.chat = fake
    try:
        return reporting_node_module.reporting_node(state)
    finally:
        reporting_agent.chat = saved_reporting_chat


saved_triage_call, saved_triage_parse = triage_agent.call_llm_model, triage_agent.parse_triage_answer
saved_reporting_chat = reporting_agent.chat
diagnosis_state, inconclusive_state = load_fixture("gitlab_diagnosis_en"), load_fixture("inconclusive_weak_evidence")
inconclusive_answer = json.dumps({"kind": "inconclusive", "summary": "Not enough evidence.", "message": "No cause found.",
                                  "causes": [], "gaps": ["No logs."], "suggested_checks": ["Check the logs."]})
triage_agent.system_prompt, reporting_agent.system_prompt = spy_triage, spy_reporting
try:
    asked = run_triage_node([{"content": json.dumps(QUESTIONS)}])
    investigated = run_triage_node([TOOL_CALL, {"content": json.dumps(INCIDENT)}])
    diagnosed = run_reporting_node(diagnosis_state, good_report_for(diagnosis_state).model_dump_json())
    inconclusive = run_reporting_node(inconclusive_state, inconclusive_answer)
finally:
    triage_agent.system_prompt, reporting_agent.system_prompt = original_triage, original_reporting
checker.check("Triage node, questions flow: built in skill mode, the model got the original text (not the replaced one), the graph gets the questions",
              node_modes["triage"][0] == "skill" and triage_sent[0] == triage_prompts.SYSTEM_PROMPT != REPLACED
              and asked["pending_questions"] == ["Which service is failing?"] and asked["triage_result"].enough_information is False)
checker.check("Triage node, tool flow: the same prompt in both calls and the symptoms go to the state",
              set(node_modes["triage"]) == {"skill"} and triage_sent[1:] == [triage_prompts.SYSTEM_PROMPT] * 2
              and investigated["symptoms"] == ["login returns 500"])
checker.check("Reporting node, diagnosis flow: built in modular_all, the model got the original text, a valid report on the first attempt",
              node_modes["reporting"][0] == "modular_all" and reporting_sent[0] == reporting_prompts.SYSTEM_PROMPT
              and diagnosed["report"].kind == "diagnosis" and diagnosed["report_attempts"] == 1 and diagnosed["errors"] == [])
checker.check("Reporting node, inconclusive flow: the same mode and the same system prompt, an inconclusive report",
              set(node_modes["reporting"]) == {"modular_all"} and reporting_sent[1] == reporting_sent[0]
              and inconclusive["report"].kind == "inconclusive" and inconclusive["report_attempts"] == 1)

print("\nThe historical baselines do not follow the defaults")
checker.check("run_diagnosis_cases, run_diagnosis_config and the 4B.2 runner pass prompt_mode=\"legacy\" to the Diagnosis agent",
              all('prompt_mode="legacy"' in inspect.getsource(m) for m in (rdc, rdg, rx)))
checker.check("run_diagnosis_config also passes it to the Research agent; run_diagnosis_cases and run_research_scenarios use their own "
              "--prompt-mode option, whose default is legacy",
              inspect.getsource(rdg).count('prompt_mode="legacy"') == 2
              and 'default="legacy"' in inspect.getsource(rdc) and 'default="legacy"' in inspect.getsource(rrs)
              and inspect.signature(rrs.run_one).parameters["prompt_mode"].default == "legacy")
EXPERIMENTS = Path(rts.__file__).resolve().parent
checker.check("every runner that calls the Triage agent for a baseline passes prompt_mode=\"legacy\" (the ones that replace its prompt, the "
              "baseline runs and the live Triage of run_diagnosis_cases)",
              all('prompt_mode="legacy"' in (EXPERIMENTS / name).read_text(encoding="utf-8") for name in (
                  "run_triage_scenarios.py", "run_triage_v2.py", "run_triage.py", "run_triage_trigger_check.py", "run_diagnosis_cases.py")))
checker.check("capture_walkthrough.py and run_trigger_policy.py run the production flow: they keep the defaults (no legacy)",
              all('prompt_mode="legacy"' not in (EXPERIMENTS / name).read_text(encoding="utf-8")
                  for name in ("capture_walkthrough.py", "run_trigger_policy.py")))

print("\nThe historical Triage runner still respects the replaced prompt")
triage_sent.clear()


def refusing(messages, tools=None, **kw):
    triage_sent.append(messages[0]["content"])
    return {"content": "not json"}


triage_agent.call_llm_model = refusing
try:
    try:
        rts.run_triage("The login page returns 500.")
    except RuntimeError:  # the fake never answers with a valid JSON: the agent gives up after its turns; what matters is the prompt it sent
        pass
finally:
    triage_agent.call_llm_model = saved_triage_call
checker.check("run_triage_scenarios.run_triage sends the prompt that the runner replaced, not the production one",
              triage_sent and set(triage_sent) == {REPLACED} and REPLACED != triage_prompts.SYSTEM_PROMPT)

checker.finish()
