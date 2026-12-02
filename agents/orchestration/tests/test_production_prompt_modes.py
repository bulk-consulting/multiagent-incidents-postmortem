"""Test: the main graph uses the skills of both agents, and the historical baselines still use the legacy prompts.

Production modes (2026-12-02): Research "modular_all", Diagnosis "skill". Their prompts are identical to the legacy ones, byte for
byte, so what the model receives does not change; what changes is how the prompt is built (and the mode recorded in the logs).
The model and the database are fakes: no LLM, no network, no database.

Run from the repository root:
    python -m agents.orchestration.tests.test_production_prompt_modes
"""
import inspect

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
from agents.research import tools
from agents.triage.tests.checks import Checker
from rag import limite_llm

limite_llm.LLM_RPM = 10_000
checker = Checker()

print("The defaults")
checker.check("Research: the production mode is modular_all, the default of run_agent; Diagnosis: skill",
              research_prompts.DEFAULT_PROMPT_MODE == "modular_all" and diagnosis_prompts.DEFAULT_PROMPT_MODE == "skill"
              and inspect.signature(research_agent.run_agent).parameters["prompt_mode"].default == "modular_all"
              and inspect.signature(diagnosis_agent.run_agent).parameters["prompt_mode"].default == "skill")
checker.check("the legacy and the other modes still exist, for the experiments",
              {"legacy", "modular_all", "conditional", "conditional_procedural"} == set(research_prompts.PROMPT_MODES)
              and {"legacy", "skill", "procedural"} == set(diagnosis_prompts.PROMPT_MODES))
checker.check("the production prompts are the legacy ones, byte for byte (both agents)",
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

print("\nThe historical baselines do not follow the defaults")
checker.check("run_diagnosis_cases, run_diagnosis_config and the 4B.2 runner pass prompt_mode=\"legacy\" to the Diagnosis agent",
              all('prompt_mode="legacy"' in inspect.getsource(m) for m in (rdc, rdg, rx)))
checker.check("run_diagnosis_config also passes it to the Research agent; run_diagnosis_cases and run_research_scenarios use their own "
              "--prompt-mode option, whose default is legacy",
              inspect.getsource(rdg).count('prompt_mode="legacy"') == 2
              and 'default="legacy"' in inspect.getsource(rdc) and 'default="legacy"' in inspect.getsource(rrs)
              and inspect.signature(rrs.run_one).parameters["prompt_mode"].default == "legacy")

checker.finish()
