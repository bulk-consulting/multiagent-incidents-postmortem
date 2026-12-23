"""Test: does the Research agent's graph follow its rules? The model AND the database are replaced by fakes
(a scripted LLM and a small made-up corpus), so it runs in a few seconds, without NIM or Postgres.

What it checks: the first round (the LLM searches, the description's search is added in code, then it deepens),
the reminder after 2 searches without deepening, the safety net when nothing is deepened, the limit of LLM calls,
the refinement (a new round asked by the Diagnosis agent), the tool's validation of IDs, the fixes of the
arguments' format, the second try after a malformed or empty answer, the metrics logged for each LLM call, and
that the token counts are not sent back to the provider.

Run from the repository root:
    python -m agents.research.tests.test_agent_flow
"""
import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agents.research import agent, prompts, tools
from agents.triage.tests.checks import Checker
from rag import rate_limit

checker = Checker()
rate_limit.LLM_RPM = 10_000  # the fake model answers at once: no waiting for the calls-per-minute limit


# ---------------------------------------------------------------- fake corpus (instead of rag/search.py)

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
checker.check("the system prompt goes first", first[0].content == prompts.system_prompt())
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

print("\nRefinement: an incident only LISTED (never deepened) in an earlier round can be looked at again")
listed_only = [r["post_mortem_id"] for r in first_state["findings"] if not r["deepened"]]
checker.check("setup: the first round listed incidents it did not deepen (DAN-001 among them)", "DAN-001" in listed_only)
candidates = ids(state["refinement_candidates"])
back = [i for i in candidates if i in listed_only]
checker.check("the new candidates are still N_REFINEMENT_CANDIDATES, plus at most N_REFINEMENT_REVISIT listed ones",
              len(candidates) == agent.N_REFINEMENT_CANDIDATES + agent.N_REFINEMENT_REVISIT and len(back) == agent.N_REFINEMENT_REVISIT)
checker.check("the ones that come back are the best for the request among those only listed (here the first in the fake ranking)",
              back == listed_only[:agent.N_REFINEMENT_REVISIT] and "[DAN-001]" in message)
checker.check("the incidents already examined (deepened) do not come back as candidates", not {"DAN-012", "DAN-003"} & set(candidates))
checker.check("an incident seen in the first round that was NOT listed in its findings (cut by MAX_FINDINGS) does not come back",
              not (set(first_state["seen_ids"]) - set(ids(first_state["findings"])) - {"DAN-012", "DAN-003"}) & set(candidates))
entry = [e for e in state["search_log"] if e["step"] == "refinement_search (listed, not deepened)"]
checker.check("the extra search is in the log, with the incidents examined left out",
              len(entry) == 1 and entry[0]["filter"] == {"exclude": ["DAN-003", "DAN-012"]} and entry[0]["ids"] == back)
revisited, fake_r = run([deepen(back[0])], request="REQ metadata overload", previous=first_state)
checker.check("the model can deepen a revisited incident: it is deepened, has passages and comes first",
              ids(revisited["findings"])[0] == back[0] and revisited["findings"][0]["deepened"] and revisited["findings"][0]["passages"])
checker.check("the incidents deepened before are still carried, right after it",
              ids(revisited["findings"])[1:3] == ["DAN-012", "DAN-003"])
_, _ = run([], request="", previous=first_state)
checker.check("without a request there is only the description search, and it leaves out everything seen (nothing revisited)",
              len(SEARCHES) == 1 and SEARCHES[0][0] == DESCRIPTION and set(first_state["seen_ids"]) <= set(SEARCHES[0][1]))
only_deepened = {**first_state, "findings": [r for r in first_state["findings"] if r["deepened"]]}
_, _ = run([], request="REQ x", previous=only_deepened)
checker.check("when the earlier round listed nothing without deepening, no revisit search is made", len(SEARCHES) == 2)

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

print("\nThe entry of each LLM call (state['llm_calls'])")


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
checker.check("one entry per call, with only the seconds and the tool calls (the counter of MAX_LLM_CALLS; demo.py "
              "shows both)", all(set(call) == {"seconds", "tool_calls"} and isinstance(call["seconds"], float)
                                 for call in (first_call, second_call)))
checker.check("the tool calls of each answer, name and arguments",
              first_call["tool_calls"] == [{"name": "find_similar_incidents", "args": {"queries": ["storage outage"]}}]
              and [c["name"] for c in second_call["tool_calls"]] == ["search_inside_incidents"])
sent = fake.histories[1]
checker.check("the log stays out of the messages", all("llm_calls" not in m.additional_kwargs for m in state["messages"]))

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
