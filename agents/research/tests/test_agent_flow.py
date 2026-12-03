"""Test: does the Research agent's graph follow its rules? The model AND the database are replaced by fakes
(a scripted LLM and a small made-up corpus), so it runs in a few seconds, without NIM or Postgres.

What it checks: the first round (the LLM searches, the description's search is added in code, then it deepens),
the reminder after 2 searches without deepening, the safety net when nothing is deepened, the limit of LLM calls,
the refinement (a new round asked by the Diagnosis agent), the tool's validation of IDs, the fixes of the
arguments' format, the second try after a malformed or empty answer, the metrics logged for each LLM call (and
saved by run_research_scenarios.py), and that the token counts are not sent back to the provider.

Run from the repository root:
    python -m agents.research.tests.test_agent_flow
"""
import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agents.research import agent, prompts, tools
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000  # the fake model answers at once: no waiting for the calls-per-minute limit


# ---------------------------------------------------------------- fake corpus (instead of rag/busca.py)

def incident(n):
    i = f"DAN-{n:03d}"
    return {"post_mortem_id": i, "company": f"Company {n}", "title": f"Outage {n}", "url": None,
            "summary": f"Summary of incident {n}: a storage cluster failed after a change. " * 3,
            "similarity": 0.9 - n / 100, "best_chunk": {"type": "text", "section": "", "content": ""},
            "passages": [{"section": "What happened", "content": f"{i} similar passage. " + "x" * 250,
                          "similarity": 0.8}]}


CORPUS = [incident(n) for n in range(1, 41)]
SEARCHES = []  # every fake search: (query, excluded IDs)


def fake_search_post_mortems(query, n_docs, n_passages, exclude=None):
    """The description finds DAN-001..; any other query finds DAN-011.. (so the LLM's queries bring new ones)."""
    SEARCHES.append((query, sorted(exclude or [])))
    start = 0 if query == DESCRIPTION or query.startswith("REQ") else 10
    found = [r for r in CORPUS[start:] if r["post_mortem_id"] not in set(exclude or [])]
    return [{**r, "passages": [dict(d) for d in r["passages"]]} for r in found[:n_docs]]


def fake_search_in_post_mortem(post_mortem_id, query, n):
    """Inside an incident: a cause passage, a short one (must be left out) and a fix section."""
    passages = [{"section": "Root cause", "content": f"{post_mortem_id} cause: " + "c" * 250, "similarity": 0.7},
                {"section": "Note", "content": "Further details here.", "similarity": 0.6},
                {"section": "Timeline", "content": f"{post_mortem_id} timeline: " + "t" * 250, "similarity": 0.5},
                {"section": "Remediation", "content": f"{post_mortem_id} fix: " + "f" * 250, "similarity": 0.4}]
    return [dict(d) for d in passages[:n]]


tools.search_post_mortems = fake_search_post_mortems
tools.search_in_post_mortem = fake_search_in_post_mortem


# ---------------------------------------------------------------- fake model (instead of NIM)

def find(*queries):
    return {"name": "find_similar_incidents", "args": {"queries": list(queries)}}


def deepen(*ids):
    return {"name": "search_inside_incidents",
            "args": {"searches": [{"post_mortem_id": i, "query": "cause fix", "why": f"{i} looks similar"} for i in ids]}}


class FakeLLM:
    """Returns the scripted answers in order; each one is a tool call (dict), an AIMessage or a text."""

    def __init__(self, answers):
        self.answers, self.histories = list(answers), []

    def invoke(self, history, **kw):
        self.histories.append(list(history))
        answer = self.answers.pop(0) if self.answers else "I searched what was needed."
        if isinstance(answer, AIMessage):
            return answer
        if isinstance(answer, dict):
            return AIMessage("", tool_calls=[{**answer, "id": f"call-{len(self.histories)}", "type": "tool_call"}])
        return AIMessage(answer)


def run(answers, request="", previous=None):
    fake = FakeLLM(answers)
    agent.llm_with_tools = lambda: fake
    SEARCHES.clear()
    state = agent.run_agent(DESCRIPTION, ["reads fail"], request=request, previous=previous)
    return state, fake


def ids(rows):
    return [r["post_mortem_id"] for r in rows]


def texts(history):
    return [m.content for m in history if isinstance(m, HumanMessage)]


DESCRIPTION = "Our object store returns errors for reads and writes."

print("First round: the LLM searches, then deepens")
state, fake = run([find("storage outage", "cluster failure"), deepen("DAN-012", "DAN-003")])
first = fake.histories[0]
checker.check("2 LLM calls", len(fake.histories) == 2)
checker.check("the system prompt goes first", first[0].content == prompts.SYSTEM_PROMPT)
checker.check("the first message starts the search", "Start searching with find_similar_incidents" in first[1].content
              and "reads fail" in first[1].content)
checker.check("the first search also uses the description (in code)", SEARCHES[0][0] == DESCRIPTION)
# The baseline since 2026-12-02 is 10 + 10 (tools.EXTRA_FROM_LLM = 10, configuration D of the integrated evaluation). In this fixture
# the description finds DAN-001..010 and each LLM query finds DAN-011..020, so the 10 extras are exactly DAN-011..020.
checker.check("10 from the description + up to 10 new from the LLM queries (the baseline: EXTRA_FROM_LLM = 10)",
              tools.EXTRA_FROM_LLM == 10 and len(state["new_post_mortems"]) == 20
              and ids(state["new_post_mortems"])[:10] == [f"DAN-{n:03d}" for n in range(1, 11)]
              and ids(state["new_post_mortems"])[10:] == [f"DAN-{n:03d}" for n in range(11, 21)])
checker.check("the deepened ones come first, in the LLM's order", ids(state["findings"])[:2] == ["DAN-012", "DAN-003"])
checker.check("at most 8 findings", len(state["findings"]) == agent.MAX_FINDINGS)
top = state["findings"][0]
checker.check("deep search passages come before the similar ones",
              top["passages"][0]["origin"] == "deep_search" and top["passages"][-1]["origin"] == "similar")
checker.check("the fix section is among the passages", any(d["section"] == "Remediation" for d in top["passages"]))
checker.check("passages shorter than 200 characters are left out",
              all(len(d["content"]) >= tools.MIN_PASSAGE_CHARS for d in top["passages"]))
checker.check("the LLM's why is kept", top["why"] == "DAN-012 looks similar")
checker.check("every incident seen goes to seen_ids", set(ids(state["new_post_mortems"])) <= set(state["seen_ids"]))
checker.check("no warnings", state["plan"]["warnings"] == [])

print("\nFirst guard: the reminder after 2 searches without deepening")
state, fake = run([find("a"), find("b"), deepen("DAN-016")])
checker.check("3 LLM calls", len(fake.histories) == 3)
checker.check("the 3rd call gets the reminder", any("Do not search again" in t for t in texts(fake.histories[2])))
checker.check("the 2nd call does not", not any("Do not search again" in t for t in texts(fake.histories[1])))
checker.check("only the first find_similar_incidents searches with the description",
              [q for q, _ in SEARCHES].count(DESCRIPTION) == 1)
checker.check("the 2nd search leaves out the incidents already seen", "DAN-001" in SEARCHES[-1][1])

print("\nSecond guard: code deepens when the LLM deepens nothing")
state, fake = run([find("a"), "Nothing fits."])
auto = [d for d in state["plan"]["deepen"] if d.get("auto")]
checker.check("code deepened the 2 most similar", [d["id"] for d in auto] == ["DAN-001", "DAN-002"])
checker.check("they are marked deepened and come first", ids(state["findings"])[:2] == ["DAN-001", "DAN-002"]
              and state["findings"][0]["deepened"])
checker.check("a warning says so", any("deepened nothing" in w for w in state["plan"]["warnings"]))
checker.check("the LLM's final note is kept", state["plan"]["final_note"] == "Nothing fits.")

print("\nLimit of LLM calls")
state, fake = run([find("a"), find("b"), find("c"), find("d"), find("e")])
checker.check(f"stops after {agent.MAX_LLM_CALLS} calls", len(fake.histories) == agent.MAX_LLM_CALLS)
checker.check("and the safety net still deepens", any(d.get("auto") for d in state["plan"]["deepen"]))

print("\nRefinement: a new round asked by the Diagnosis agent")
first_state, _ = run([find("a"), deepen("DAN-012", "DAN-003")])
state, fake = run([deepen("DAN-021")], request="REQ metadata overload", previous=first_state)
message = fake.histories[0][1].content
checker.check("code searches with the request and the description", [q for q, _ in SEARCHES[:2]] ==
              ["REQ metadata overload", DESCRIPTION])
checker.check("the incidents already seen are left out of the search", set(first_state["seen_ids"]) <= set(SEARCHES[0][1]))
checker.check("the LLM reads the request and the NEW incidents", "REQUEST FROM THE DIAGNOSIS AGENT" in message
              and "NEW INCIDENTS FOUND" in message and "[DAN-021]" in message)
checker.check("the new deepened one comes first, then the ones deepened before",
              ids(state["findings"])[:3] == ["DAN-021", "DAN-012", "DAN-003"])
checker.check("seen_ids keeps the earlier rounds", set(first_state["seen_ids"]) <= set(state["seen_ids"]))

print("\nThe tool checks the IDs")
state, _ = run([find("a"), deepen("DAN-999", "DAN-002")])
checker.check("an incident never found is ignored, with a warning",
              "DAN-999" not in state["deepened"] and "DAN-002" in state["deepened"]
              and any("DAN-999" in w for w in state["plan"]["warnings"]))
state, _ = run([find("a"), deepen("dan-012 ", "DAN-003")])
checker.check("an ID written in lowercase is the same incident, in the LLM's order",
              ids(state["findings"])[:2] == ["DAN-012", "DAN-003"] and state["plan"]["deepen"][0]["id"] == "DAN-012")

print("\nFixes of the arguments' format")
msg = AIMessage("", tool_calls=[{"name": "search_inside_incidents", "id": "c1", "type": "tool_call",
                                 "args": {"searches": '[{"post_mortem_id": "DAN-001", "query": "q"}]'}}])
n = agent.fill_missing_arguments(msg)
checker.check("a list sent as text becomes a list, and a missing why is filled",
              n == 2 and msg.tool_calls[0]["args"]["searches"] == [{"post_mortem_id": "DAN-001", "query": "q", "why": ""}])

print("\nSecond try after a bad answer")
malformed = AIMessage("", invalid_tool_calls=[{"name": "find_similar_incidents", "args": "{", "id": "x",
                                               "error": "bad JSON", "type": "invalid_tool_call"}])
state, fake = run([AIMessage(""), find("a"), deepen("DAN-001")])
checker.check("an empty answer: asked again with the same history", len(fake.histories) == 3
              and len(fake.histories[0]) == len(fake.histories[1]))
state, fake = run([malformed, find("a"), deepen("DAN-001")])
checker.check("a malformed call: the model gets the error and tries again",
              any("malformed" in t for t in texts(fake.histories[1])) and "DAN-001" in state["deepened"])
checker.check("the malformed message does not stay in the history",
              not any(isinstance(m, AIMessage) and m.invalid_tool_calls for m in state["messages"]))
checker.check("the tools ran normally after the second try",
              sum(isinstance(m, ToolMessage) for m in state["messages"]) == 2)

print("\nMetrics of each LLM call (state['llm_calls'])")


def answer_with_usage(call, usage, finish_reason):
    """An answer shaped as ChatNVIDIA returns it: tool call (also raw), token counts and response metadata."""
    tool_call = {**call, "id": "call-1", "type": "tool_call"}
    raw = {"id": "call-1", "type": "function",
           "function": {"name": call["name"], "arguments": json.dumps(call["args"])}}
    return AIMessage("", tool_calls=[tool_call], additional_kwargs={"tool_calls": [raw]},
                     usage_metadata=usage, response_metadata={"finish_reason": finish_reason, "model_name": "fake"})


USAGE = {"input_tokens": 1200, "output_tokens": 85, "total_tokens": 1285}
state, fake = run([answer_with_usage(find("storage outage"), USAGE, "tool_calls"), deepen("DAN-012")])
first_call, second_call = state["llm_calls"]
checker.check("the provider's token counts are kept", first_call["usage"] == USAGE)
checker.check("finish_reason is kept", first_call["finish_reason"] == "tool_calls")
checker.check("no usage from the provider: None, not zeros",
              second_call["usage"] is None and second_call["finish_reason"] is None)
checker.check("system prompt size = the prompt sent", first_call["system_prompt_chars"] == len(prompts.SYSTEM_PROMPT))
sent = fake.histories[1]
checker.check("messages size = the text of every non-system message sent",
              second_call["messages_chars"] == sum(len(m.content) for m in sent[1:])
              and second_call["messages_chars"] > first_call["messages_chars"])
checker.check("the time of the model call is logged apart from the total",
              first_call["model_seconds"] is not None and first_call["seconds"] >= first_call["model_seconds"])
checker.check("the log stays out of the messages", all("llm_calls" not in m.additional_kwargs for m in state["messages"]))

print("\nMetrics saved by run_research_scenarios.py")
from agents.orchestration.experiments import run_research_scenarios as scenarios  # noqa: E402

details = scenarios.call_details(state)
checker.check("one detail per call, in order", [d["call"] for d in details] == [1, 2])
checker.check("each detail has usage, times, sizes, tool calls, invalid and fixed fields",
              set(scenarios.CALL_FIELDS) <= set(details[0])
              and details[0]["tool_calls"][0]["name"] == "find_similar_incidents" and details[0]["invalid"] == []
              and details[0]["fields_filled"] == 0)
checker.check("the details can be saved as JSON", json.loads(json.dumps(details)) == details)
total = scenarios.usage_total(state)
checker.check("a run with a call without usage: totals unknown (None), and it says how many calls",
              total["input_tokens"] is None and total["calls_without_usage"] == 1)
state_both, _ = run([answer_with_usage(find("a"), USAGE, "tool_calls"),
                     answer_with_usage(deepen("DAN-012"), USAGE, "tool_calls")])
total = scenarios.usage_total(state_both)
checker.check("every call with usage: the totals are the sums",
              total == {"input_tokens": 2400, "output_tokens": 170, "total_tokens": 2570, "calls_without_usage": 0})
old_log = {"llm_calls": [{"seconds": 3.0, "tool_calls": [], "invalid": [], "text": "", "usage": {}, "fields_filled": 0}]}
checker.check("a log without the new fields (older agent): those fields are None",
              scenarios.call_details(old_log)[0]["finish_reason"] is None
              and scenarios.usage_total(old_log)["total_tokens"] is None)

print("\nThe token counts are not sent back to the provider")
from langchain_nvidia_ai_endpoints import ChatNVIDIA  # noqa: E402

# Only builds the request body (no network): the same conversion ChatNVIDIA does before each call.
client = ChatNVIDIA(model="nvidia/nemotron-3.5-super-vl-120b-a12b", api_key="nvapi-offline-test",
                    temperature=agent.TEMPERATURE, max_completion_tokens=agent.MAX_TOKENS)
_, body, _ = client._prepare_inputs_and_payload(sent)
assistant = [m for m in body["messages"] if m["role"] == "assistant"]
body_text = json.dumps(body)
checker.check("the history of the 2nd call has the earlier answer with its counts",
              any(isinstance(m, AIMessage) and m.usage_metadata == USAGE for m in sent))
checker.check("the request body keeps the earlier tool call", assistant and assistant[0].get("tool_calls"))
checker.check("but not the token counts nor the response metadata",
              not any(word in body_text for word in ("usage", "input_tokens", "total_tokens", "finish_reason")))
checker.check("temperature and max_tokens in the body are the agent's",
              body["temperature"] == agent.TEMPERATURE and body["max_tokens"] == agent.MAX_TOKENS)

checker.finish()
