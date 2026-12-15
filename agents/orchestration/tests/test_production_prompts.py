"""Test: the main graph builds the system prompts of the four agents from their skills, and they are the baseline ones, byte for byte.

One way to build each prompt (BASE_HEAD + the skills + BASE_TAIL, in prompts.py of each agent): there are no prompt modes. The
four hashes below are those of the baseline (53b4c2d); the model and the database are fakes: no LLM, no network, no database.

Run from the repository root:
    python -m agents.orchestration.tests.test_production_prompts
"""
import hashlib
import inspect
import json

from langchain_core.messages import AIMessage

from agents.diagnosis import agent as diagnosis_agent
from agents.diagnosis import prompts as diagnosis_prompts
from agents.orchestration import graph
from agents.research import agent as research_agent
from agents.research import prompts as research_prompts
from agents.reporting import agent as reporting_agent
from agents.reporting import node as reporting_node_module
from agents.reporting import prompts as reporting_prompts
from agents.reporting.tests.fixtures import good_report_for, load_fixture
from agents.research import tools
from agents.triage import agent as triage_agent
from agents.triage import node as triage_node_module
from agents.triage import prompts as triage_prompts
from agents.triage.tests.checks import Checker
from rag import limite_llm

limite_llm.LLM_RPM = 10_000
checker = Checker()

# The system prompts of the baseline (53b4c2d): size and sha256 of each one.
BASELINE = {"triage": (3448, "ff1994b06006fd029d7fa4bef4750e44dbe1531b68a5d32de9c7a2433bb3163b"),
            "research": (1968, "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87"),
            "diagnosis": (5005, "430f7e35d681af9a38e3d95c19f0bc9175ffda098bb384e6a2cd493a14a438e2"),
            "reporting": (6865, "4ed84ac7f7c723f6b2b5264c0c740d51fb98a2cae7f44648f2ca35c620de1e99")}


def is_baseline(agent_name, text):
    size, digest = BASELINE[agent_name]
    return len(text) == size and hashlib.sha256(text.encode("utf-8")).hexdigest() == digest


print("The prompts of the four agents")
checker.check("each agent has one system_prompt() without parameters, and no prompt mode anywhere in the agents' signatures",
              all(inspect.signature(module.system_prompt).parameters == {} for module in
                  (triage_prompts, research_prompts, diagnosis_prompts, reporting_prompts))
              and list(inspect.signature(research_agent.run_agent).parameters) == ["description", "symptoms", "request", "previous"]
              and list(inspect.signature(diagnosis_agent.run_agent).parameters)
              == ["description", "triage", "findings", "research_round", "max_rounds", "previous_requests"]
              and list(inspect.signature(triage_agent.run_agent).parameters) == ["user_message", "incidents"]
              and list(inspect.signature(reporting_agent.run_reporting_agent).parameters) == ["state"])
checker.check("the prompts of Triage and Reporting are the baseline ones, byte for byte (size and sha256)",
              is_baseline("triage", triage_prompts.system_prompt()) and is_baseline("reporting", reporting_prompts.system_prompt()))
checker.check("the prompts of Research and Diagnosis are the baseline ones, byte for byte (size and sha256)",
              is_baseline("research", research_prompts.system_prompt()) and is_baseline("diagnosis", diagnosis_prompts.system_prompt()))

print("\nThe main graph, with the real agents and a fake model")
research_sent, diagnosis_sent = [], []


class FakeResearchLLM:
    def invoke(self, history, **kw):
        research_sent.append(history[0].content)
        return AIMessage("Done.")


def fake_diagnosis_chat(messages):
    diagnosis_sent.append(messages[0]["content"])
    return {"content": '{"hypotheses": [], "gaps": ["nothing fits"], "search_request": "x"}'}


fake_llm = FakeResearchLLM()
saved = (tools.search_post_mortems, research_agent.llm_with_tools, diagnosis_agent._chat)
tools.search_post_mortems = lambda query, n_docs, n_passages, exclude=None: []
research_agent.llm_with_tools = lambda: fake_llm
diagnosis_agent._chat = fake_diagnosis_chat
try:
    graph._run_research("Storage incident: reads fail.", ["reads fail"], "", None)
    result = graph._run_diagnosis("Storage incident.", {"affected_service": "db"}, [], 1, 3, [])
finally:
    tools.search_post_mortems, research_agent.llm_with_tools, diagnosis_agent._chat = saved
checker.check("the graph's Research run sent the baseline prompt (the three skills) in every call",
              research_sent and all(is_baseline("research", text) for text in research_sent))
checker.check("the graph's Diagnosis run sent the baseline prompt (the skill), and the result is the usual one",
              len(diagnosis_sent) == 1 and is_baseline("diagnosis", diagnosis_sent[0])
              and result.next_step == "refine_search" and not result.evidence_sufficient)

print("\nThe Triage and Reporting nodes of the graph, with fake models")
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
    try:
        return triage_node_module.triage_node({"description": "The login page returns 500."})
    finally:
        triage_agent.call_llm_model = saved_triage_call


def run_reporting_node(state, answer):
    def fake(messages, **kw):
        reporting_sent.append(messages[0]["content"])
        return {"role": "assistant", "content": answer}

    reporting_agent.call_llm_model = fake
    try:
        return reporting_node_module.reporting_node(state)
    finally:
        reporting_agent.call_llm_model = saved_reporting_chat


saved_triage_call = triage_agent.call_llm_model
saved_reporting_chat = reporting_agent.call_llm_model
diagnosis_state, inconclusive_state = load_fixture("gitlab_diagnosis_en"), load_fixture("inconclusive_weak_evidence")
inconclusive_answer = json.dumps({"kind": "inconclusive", "summary": "Not enough evidence.", "message": "No cause found.",
                                  "causes": [], "gaps": ["No logs."], "suggested_checks": ["Check the logs."]})
try:
    asked = run_triage_node([{"content": json.dumps(QUESTIONS)}])
    investigated = run_triage_node([TOOL_CALL, {"content": json.dumps(INCIDENT)}])
    diagnosed = run_reporting_node(diagnosis_state, good_report_for(diagnosis_state).model_dump_json())
    inconclusive = run_reporting_node(inconclusive_state, inconclusive_answer)
finally:
    triage_agent.call_llm_model, reporting_agent.call_llm_model = saved_triage_call, saved_reporting_chat
checker.check("Triage node, questions flow: the model got the baseline prompt, the graph gets the questions",
              len(triage_sent) == 3 and is_baseline("triage", triage_sent[0])
              and asked["pending_questions"] == ["Which service is failing?"] and asked["triage_result"].enough_information is False)
checker.check("Triage node, tool flow: the same prompt in both calls and the symptoms go to the state",
              all(is_baseline("triage", text) for text in triage_sent[1:]) and investigated["symptoms"] == ["login returns 500"])
checker.check("Reporting node, diagnosis flow: the model got the baseline prompt, a valid report on the first attempt",
              is_baseline("reporting", reporting_sent[0]) and diagnosed["report"].kind == "diagnosis"
              and diagnosed["report_attempts"] == 1 and diagnosed["errors"] == [])
checker.check("Reporting node, inconclusive flow: the same system prompt, an inconclusive report",
              reporting_sent[1] == reporting_sent[0] and inconclusive["report"].kind == "inconclusive"
              and inconclusive["report_attempts"] == 1)

checker.finish()
