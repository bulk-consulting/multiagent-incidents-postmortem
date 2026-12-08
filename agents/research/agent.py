"""The Research RAG agent: finds historical evidence (past post-mortems) for the Diagnosis agent.

    run_agent(description, symptoms, request, previous) → the final state (the output is in state["findings"])

    first round:  START → agent ⇄ tools → build_findings → END
    refinement:   START → refinement_search → agent ⇄ tools → build_findings → END

    refinement_search  code, only in a refinement (a new round asked by the Diagnosis agent): searches with the
                       request and the description, leaving out the incidents already seen, so the LLM reads
                       NEW candidates; plus up to N_REFINEMENT_REVISIT incidents that an earlier round only
                       listed (title and summary, never deepened) when they match the request best
    agent              LLM (NVIDIA NIM, LLM_MODEL in .env, see agents/shared/llm_config.py; via ChatNVIDIA)
                       with tool_choice="auto": decides
                       whether to call find_similar_incidents, search_inside_incidents or none
    tools              LangGraph ToolNode: runs the tools the LLM asked for (tools.py)
    build_findings     code: incidents + passages (similar / deep search) + log of every search

In the first round the LLM writes its own queries with find_similar_incidents; the first call also searches with
the analyst's description, in code (tools.find_similar_incidents), so a vague query cannot lose the obvious
matches. After the tools, the flow goes back to the agent only if it called find_similar_incidents (there are new
incidents to look at) and there are LLM calls left (MAX_LLM_CALLS). After search_inside_incidents, the work of
the round is done and the flow goes to build_findings without spending another call.

Two guards in code make sure the Diagnosis agent gets passages (see MAX_FIND_SIMILAR below).

The agent does not judge whether the evidence is enough: that is the Diagnosis agent's job. The counter of the
refinement loop belongs to the routing of the main graph (agents/orchestration/graph.py).
"""
from __future__ import annotations

import json
import operator
import time
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy

from agents.research import prompts, tools
from agents.shared import llm_config, redaction
from rag import limite_llm  # calls per minute and long waits on HTTP 429

N_REFINEMENT_CANDIDATES = 10  # NEW incidents the LLM reads in a refinement (title and summary of each one)
N_REFINEMENT_REVISIT = 3      # incidents only listed (never deepened) in an earlier round that can come back, the best for the request
MAX_FINDINGS = 8              # incidents in the output: the deepened ones first, then the most similar
MAX_LLM_CALLS = 4             # per run of the agent
# 2026-11-30 (feedback: weaker models need firmer structure). The LLM sometimes spent all its calls on
# find_similar_incidents and deepened nothing, so the Diagnosis agent got no passages. Two guards:
#   - after MAX_FIND_SIMILAR searches without deepening, the next message tells it to deepen (prompts.DEEPEN_NOW);
#   - if the round still ends with nothing deepened, code deepens the AUTO_DEEPEN most similar incidents.
# Test (6 runs × 36 rounds, results/research_scenarios_2026-11-30_*_var{B,C,D}.json): the reminder was sent in 7 of
# 216 rounds (6 in DAN-197) and the right incident was deepened in 5 of them; a prompt rewritten with decision cases
# (variant B) showed no gain of its own, so the prompt stayed as it was.
MAX_FIND_SIMILAR = 2
AUTO_DEEPEN = 2
AUTO_DEEPEN_REASON = "deepened by code: the model did not look inside any incident (one of the most similar)"
# Model settings (the model itself is LLM_MODEL in .env). The reasoning stays on (NIM's default) and the temperature
# is 1.0, as in the E4 tests; unlike the Diagnosis agent (temperature 0, reasoning off), these were never compared in a
# test of settings. The reasoning spends tokens before the answer, hence the 4096.
TEMPERATURE = 1.0
MAX_TOKENS = 4096
TIMEOUT = 300  # seconds; ChatNVIDIA's polling gives up after 60 s by default, and NIM can take minutes


class ResearchState(TypedDict, total=False):
    # input
    description: str
    symptoms: list[str]
    search_request: str                               # from the Diagnosis agent; empty in the first round
    previous_findings: list[dict]                     # refinement: the findings of the earlier rounds
    seen_ids: list[str]                               # incidents already seen: left out of every search
    refinement_candidates: list[dict]                 # refinement: incidents found by refinement_search
    # produced by the agent
    messages: Annotated[list[AnyMessage], add_messages]
    findings: list[dict]                              # the output for the Diagnosis agent
    deepened: dict                                    # post_mortem_id -> passages from search_inside_incidents
    new_post_mortems: list[dict]                      # incidents from find_similar_incidents
    plan: dict                                        # summary of the LLM's decisions (for reports)
    search_log: Annotated[list[dict], operator.add]   # every search made (traceability)
    # one entry per LLM answer, the second try inside a node included: its length is the counter of MAX_LLM_CALLS
    # (after_tools); seconds and tool_calls are what demo.py shows
    llm_calls: Annotated[list[dict], operator.add]


# ---------------------------------------------------------------- refinement search (code)

def _tag_origin(incidents: list[dict], query: str) -> list[dict]:
    for incident in incidents:
        for passage in incident["passages"]:
            passage.setdefault("origin", "similar")
            passage.setdefault("query", query)
    return incidents


def _merge_by_post_mortem(lists: list[list[dict]]) -> list[dict]:
    """One record per incident, with the highest similarity and the passages of all searches (no repeats)."""
    by_id: dict[str, dict] = {}
    for found in lists:
        for incident in found:
            current = by_id.get(incident["post_mortem_id"])
            if current is None:
                by_id[incident["post_mortem_id"]] = {**incident, "passages": list(incident["passages"])}
                continue
            texts = {passage["content"] for passage in current["passages"]}
            current["passages"] += [passage for passage in incident["passages"] if passage["content"] not in texts]
            if incident["similarity"] > current["similarity"]:
                current.update({k: v for k, v in incident.items() if k != "passages"})
    return sorted(by_id.values(), key=lambda incident: -incident["similarity"])


def refinement_search(state: ResearchState) -> dict:
    """Searches with the Diagnosis agent's request and with the description, without the incidents already seen."""
    lists, log = [], []
    exclude = sorted(state.get("seen_ids", []))
    for query in [q for q in (state.get("search_request", ""), state["description"]) if q.strip()]:
        found = tools.search_post_mortems(query, N_REFINEMENT_CANDIDATES, tools.N_SIMILAR_PASSAGES, exclude)
        lists.append(_tag_origin(found, query))
        log.append({"step": "refinement_search", "query": query, "filter": {"exclude": exclude} if exclude else None,
                    "ids": [incident["post_mortem_id"] for incident in found]})
    candidates = _merge_by_post_mortem(lists)[:N_REFINEMENT_CANDIDATES]
    revisit, entry = _revisit_listed(state)
    candidates = sorted(candidates + revisit, key=lambda incident: -incident["similarity"])
    return {"refinement_candidates": candidates, "search_log": log + entry}


def _revisit_listed(state: ResearchState) -> tuple[list[dict], list[dict]]:
    """The incidents that an earlier round only LISTED (title and summary, never deepened) and that match the request
    best, up to N_REFINEMENT_REVISIT. seen_ids leaves every incident ever listed out of the searches above, so a first-round
    decision not to open an incident could never be reviewed, even when the Diagnosis agent's request describes it. The
    incidents already EXAMINED (deepened) stay out: their passages are carried to the new findings anyway. Returns (incidents, log)."""
    request = state.get("search_request", "")
    previous = state.get("previous_findings", [])
    listed = {finding["post_mortem_id"] for finding in previous if not finding.get("deepened")}
    if not request.strip() or not listed:
        return [], []
    examined = sorted({finding["post_mortem_id"] for finding in previous if finding.get("deepened")})
    found = _tag_origin(tools.search_post_mortems(request, N_REFINEMENT_CANDIDATES, tools.N_SIMILAR_PASSAGES, examined), request)
    back = [incident for incident in found if incident["post_mortem_id"] in listed][:N_REFINEMENT_REVISIT]
    entry = [{"step": "refinement_search (listed, not deepened)", "query": request, "filter": {"exclude": examined} if examined else None,
              "ids": [incident["post_mortem_id"] for incident in back]}]
    return back, entry


# ---------------------------------------------------------------- agent (LLM with tools)

_llm = None


def llm_with_tools():
    """ChatNVIDIA with the two tools and tool_choice="auto" (the model decides if and which one to call). The NIM
    endpoint, model and key come from agents/shared/llm_config.py (a configuration that asks for another provider is an
    error here, with no fallback); they are fixed on the first call of the process."""
    global _llm
    if _llm is None:
        config = llm_config.resolve()
        model = llm_config.make_chat_model(config, temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS, timeout=TIMEOUT)
        _llm = model.bind_tools(tools.TOOLS, tool_choice="auto")
    return _llm


def agent(state: ResearchState) -> dict:
    """The LLM node: the message that starts the run (first call only), the reminder (first guard, when needed),
    then one LLM call, asked again once if the answer comes back malformed or empty."""
    new = [] if state.get("messages") else [_first_message(state)]
    searches, deepened = _tool_calls_so_far(state.get("messages", []))
    if searches >= MAX_FIND_SIMILAR and not deepened:  # first guard: tell the LLM to deepen now
        new.append(HumanMessage(prompts.DEEPEN_NOW.format(n=searches)))
    # The system prompt is built once each time this node runs (the three skills are read here). A retry of the node by the graph
    # (RetryPolicy) runs it again and builds it again; the second try inside _call_with_retry reuses this history.
    history = [SystemMessage(prompts.system_prompt())] + list(state.get("messages", [])) + new
    msg, calls, notices = _call_with_retry(history)
    return {"messages": new + notices + [msg], "llm_calls": calls}


def _first_message(state: ResearchState) -> HumanMessage:
    if state.get("refinement_candidates"):  # refinement: the new incidents found by refinement_search
        return HumanMessage(prompts.refinement_message(state["description"], state.get("symptoms", []),
                                                       state.get("search_request", ""), state["refinement_candidates"]))
    # first round: no incidents yet; the LLM searches
    return HumanMessage(prompts.first_message(state["description"], state.get("symptoms", []),
                                              state.get("search_request", "")))


def _tool_calls_so_far(messages: list) -> tuple[int, int]:
    """How many times the LLM has called find_similar_incidents and search_inside_incidents in this run."""
    names = [call["name"] for msg in messages if isinstance(msg, AIMessage) for call in msg.tool_calls]
    return names.count("find_similar_incidents"), names.count("search_inside_incidents")


def _call_with_retry(history: list) -> tuple[AIMessage, list[dict], list[HumanMessage]]:
    """Calls the LLM; if the answer is malformed (only broken tool calls) or empty, asks once more.
    Returns (the answer kept, one llm_calls entry per call, the notices added to the history)."""
    history, calls, notices = list(history), [], []
    for attempt in range(2):
        msg, call = _call_llm(history)
        calls.append(call)
        malformed = bool(msg.invalid_tool_calls) and not msg.tool_calls
        empty = not msg.tool_calls and not msg.invalid_tool_calls and not str(msg.content or "").strip()
        if attempt == 1 or not (malformed or empty):  # a good answer, or the second try: keep it
            break
        if empty:
            # Answer with no text and no tool (seen with Nemotron 3.5: the reasoning uses up the token limit
            # before the answer). Ask once more, without changing the history.
            print("[agent] empty answer; asking again", flush=True)
            continue
        # Malformed call (invalid JSON in the arguments): the bad message does not go into the history
        # (NIM would refuse a tool_call without an answer); the model gets the error and tries again.
        error = "; ".join(str(call.get("error") or "invalid arguments")[:200] for call in msg.invalid_tool_calls)
        # the printed copy without known secrets, masked before the cut (the notice to the model keeps the original text)
        shown = "; ".join(redaction.redact(str(call.get("error") or "invalid arguments"))[0][:200]
                          for call in msg.invalid_tool_calls)
        print(f"[agent] malformed tool call ({shown}); asking again", flush=True)
        notice = HumanMessage(f"Your tool call was malformed ({error}). Call the tool again, with the arguments "
                              "in valid JSON, following the tool's format.")
        notices.append(notice)
        history.append(notice)
    return msg, calls, notices


def _call_llm(history: list) -> tuple[AIMessage, dict]:
    """One LLM call (through rag/limite_llm.py) and its entry in state["llm_calls"] (never in the messages sent to
    the model): the seconds, with limite_llm's waits, and the tool calls asked for."""
    start = time.time()
    try:
        msg = limite_llm.chamar(lambda: llm_with_tools().invoke(history), aviso="research agent")
    except Exception as e:
        # the message is printed with the known secrets removed (a provider error can echo what it received); the exception itself
        # is raised unchanged, so the retries and the 429 recognition do not change
        print(f"[agent] failed ({type(e).__name__}: {redaction.redact(str(e))[0][:120]}); the graph will try again", flush=True)
        raise
    call = {"seconds": round(time.time() - start, 1),  # with the waits for the calls-per-minute limit and HTTP 429
            "tool_calls": [{"name": tool_call["name"], "args": tool_call["args"]} for tool_call in msg.tool_calls]}
    fill_missing_arguments(msg)
    return msg, call


def fill_missing_arguments(msg: AIMessage) -> int:
    """Fixes arguments in the wrong format before the tool validates them: a list sent as text (JSON inside
    a string) becomes a list, and a missing why in search_inside_incidents gets a neutral value so the tool
    still runs instead of failing validation. Returns how many fields were filled (a sign that the model did
    not follow the format)."""
    n = 0
    for call in msg.tool_calls:
        # List sent as text with JSON inside (seen with Nemotron 3.5 on 2026-11-18:
        # {"searches": "[{\"post_mortem_id\": ...}]"}): convert it to a list before the tool validates it.
        for field in ("searches", "queries"):
            value = call["args"].get(field)
            if isinstance(value, str) and value.strip().startswith("["):
                try:
                    converted = json.loads(value)
                except json.JSONDecodeError:
                    continue
                if isinstance(converted, list):
                    call["args"][field], n = converted, n + 1
        if call["name"] != "search_inside_incidents":
            continue
        for item in call["args"].get("searches") or []:
            if isinstance(item, dict) and not isinstance(item.get("why"), str):
                item["why"], n = "", n + 1
    if n:  # also fix the raw tool_calls, which ChatNVIDIA sends back to NIM in the next call
        raw = {raw_call.get("id"): raw_call for raw_call in msg.additional_kwargs.get("tool_calls", [])}
        for call in msg.tool_calls:
            if call["id"] in raw:
                raw[call["id"]].setdefault("function", {})["arguments"] = json.dumps(call["args"])
    return n


def _should_retry(e: Exception) -> bool:
    # programming errors are not worth another attempt; the rest (timeout, 429, NIM 5xx) is
    return not isinstance(e, (ValueError, TypeError, KeyError, AttributeError, NameError))


# ---------------------------------------------------------------- routing

def route_start(state: ResearchState) -> Literal["refinement_search", "agent"]:
    return "refinement_search" if state.get("previous_findings") else "agent"


def after_agent(state: ResearchState) -> Literal["tools", "build_findings"]:
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "build_findings"


def after_tools(state: ResearchState) -> Literal["agent", "build_findings"]:
    this_round = []
    for msg in reversed(state["messages"]):
        if not isinstance(msg, ToolMessage):
            break
        this_round.append(msg.name)
    if "find_similar_incidents" in this_round and len(state.get("llm_calls", [])) < MAX_LLM_CALLS:
        return "agent"
    return "build_findings"


# ---------------------------------------------------------------- output (code)

def _read_tool_results(messages: list) -> tuple[dict, list, dict, list, dict]:
    """Goes through the messages of the run and collects what the tools found and what the LLM decided.
    Returns (deepened, new_post_mortems, reasons, search_log, plan)."""
    deepened, new_post_mortems, reasons, log = {}, [], {}, []
    plan = {"deepen": [], "new_queries": [], "final_note": "", "warnings": []}
    for msg in messages:
        if isinstance(msg, AIMessage):  # what the LLM asked for
            for call in msg.tool_calls:
                if call["name"] == "search_inside_incidents":
                    plan["deepen"] += [{"id": tools.normalize_id(search.get("post_mortem_id", "")),
                                        "query": search.get("query", ""), "why": search.get("why")}
                                       for search in call["args"].get("searches", []) if isinstance(search, dict)]
                elif call["name"] == "find_similar_incidents":
                    plan["new_queries"] += list(call["args"].get("queries", []))
                else:
                    plan["warnings"].append(f"unknown tool: {call['name']}")
            if not msg.tool_calls and isinstance(msg.content, str) and msg.content.strip():
                plan["final_note"] = msg.content.strip()
        elif isinstance(msg, ToolMessage):  # what the tools found (the artifact has the full data)
            if msg.status == "error":
                plan["warnings"].append(f"{msg.name}: {str(msg.content)[:200]}")
            artifact = msg.artifact or {}
            for pm_id, passages in artifact.get("passages_by_post_mortem", {}).items():
                deepened.setdefault(pm_id, []).extend(passages)
            new_post_mortems += artifact.get("post_mortems", [])
            reasons.update(artifact.get("reasons", {}))
            log += artifact.get("search_log", [])
            plan["warnings"] += artifact.get("warnings", [])
    return deepened, new_post_mortems, reasons, log, plan


def _auto_deepen(incidents: list[dict]) -> tuple[list[str], dict[str, tuple[list[dict], list[dict]]]]:
    """Second guard, used when the run ended with nothing deepened: code looks inside the AUTO_DEEPEN incidents most
    similar to the search, with only the fixed cause and fix queries (tools.passages_for_post_mortem).
    Returns the IDs chosen and, for each one that has passages, (passages, search log)."""
    best = {}  # one record per incident, the one with the highest similarity
    for incident in incidents:
        pm_id = incident["post_mortem_id"]
        if pm_id not in best or incident.get("similarity", 0) > best[pm_id].get("similarity", 0):
            best[pm_id] = incident
    chosen = [incident["post_mortem_id"]
              for incident in sorted(best.values(), key=lambda incident: -incident.get("similarity", 0))[:AUTO_DEEPEN]]
    found = {}
    for pm_id in chosen:
        passages, log = tools.passages_for_post_mortem(pm_id, None, set())
        if passages:
            found[pm_id] = (passages, log)
    return chosen, found


def _merge_passages(incidents: list[dict], deepened: dict, reasons: dict) -> list[dict]:
    """One finding per incident: the passages of the deep search first, then the similar ones (no repeats)."""
    findings, done = [], set()
    for incident in incidents:
        pm_id = incident["post_mortem_id"]
        if pm_id in done:
            continue
        done.add(pm_id)
        passages = list(incident.get("passages", []))
        texts = {passage["content"] for passage in passages}
        extra = [passage for passage in deepened.get(pm_id, []) if passage["content"] not in texts]
        is_deepened = pm_id in deepened or bool(incident.get("deepened"))  # refinement: keeps the earlier one
        findings.append({**incident, "deepened": is_deepened, "why": reasons.get(pm_id, incident.get("why")),
                         "passages": (extra + passages)[:tools.MAX_PASSAGES]})
    return findings


def _order_findings(findings: list[dict], plan: dict, deepened: dict, previous_findings: list[dict]) -> list[dict]:
    """The order of the output, in four groups:
    1. the incidents deepened in this run, in the order the LLM listed them (the first is the one it finds most
       similar);
    2. refinement: the incidents deepened in earlier rounds that did not come up again, as evidence (the others
       from earlier rounds do not come back: they would take the places of the new ones);
    3. incidents of this run already marked as deepened by an earlier round;
    4. the others, by similarity (the order they already have)."""
    llm_order = {}
    for item in plan["deepen"]:
        llm_order.setdefault(item["id"], len(llm_order))

    def chosen_now(finding):
        return finding["post_mortem_id"] in llm_order and finding["post_mortem_id"] in deepened

    ids = {finding["post_mortem_id"] for finding in findings}
    deepened_now = sorted([f for f in findings if chosen_now(f)], key=lambda f: llm_order[f["post_mortem_id"]])
    earlier_rounds = [f for f in previous_findings if f.get("deepened") and f["post_mortem_id"] not in ids]
    deepened_before = [f for f in findings if not chosen_now(f) and f["deepened"]]
    others = [f for f in findings if not chosen_now(f) and not f["deepened"]]
    return deepened_now + earlier_rounds + deepened_before + others


def build_findings(state: ResearchState) -> dict:
    deepened, new_post_mortems, reasons, log, plan = _read_tool_results(state.get("messages", []))
    incidents = [*state.get("refinement_candidates", []), *new_post_mortems]
    if not deepened:  # second guard: code deepens the most similar ones
        chosen, found = _auto_deepen(incidents)
        for pm_id, (passages, entries) in found.items():
            deepened[pm_id] = passages
            reasons[pm_id] = AUTO_DEEPEN_REASON
            log += entries
            plan["deepen"].append({"id": pm_id, "query": "", "why": AUTO_DEEPEN_REASON, "auto": True})
        if chosen:
            plan["warnings"].append(f"the model deepened nothing; code deepened {chosen}")
    findings = _merge_passages(incidents, deepened, reasons)
    previous = state.get("previous_findings", [])
    seen = set(state.get("seen_ids", [])) | {finding["post_mortem_id"] for finding in findings + previous}
    ordered = _order_findings(findings, plan, deepened, previous)
    findings = ordered[:MAX_FINDINGS]  # the rest stay in seen_ids
    return {"findings": findings, "deepened": deepened, "new_post_mortems": new_post_mortems, "plan": plan,
            "seen_ids": sorted(seen), "search_log": log}


# ---------------------------------------------------------------- graph and entry point

def build_graph(first_retry_wait: float = 15.0):
    g = StateGraph(ResearchState)
    g.add_node("refinement_search", refinement_search)
    g.add_node("agent", agent, retry_policy=RetryPolicy(max_attempts=3, initial_interval=first_retry_wait,
                                                        backoff_factor=2.0, jitter=True, retry_on=_should_retry))
    g.add_node("tools", ToolNode(tools.TOOLS))
    g.add_node("build_findings", build_findings)
    g.add_conditional_edges(START, route_start)
    g.add_edge("refinement_search", "agent")
    g.add_conditional_edges("agent", after_agent)
    g.add_conditional_edges("tools", after_tools)
    g.add_edge("build_findings", END)
    return g.compile()


def run_agent(description: str, symptoms: list[str] | None = None, request: str = "",
              previous: dict | None = None) -> dict:
    """Runs the agent once and returns its final state (the output is in state["findings"]).
    previous: the final state of the earlier round (refinement), with its findings and seen_ids."""
    entry: dict = {"description": description, "symptoms": symptoms or [], "search_request": request}
    if previous:
        seen = set(previous.get("seen_ids", [])) | {finding["post_mortem_id"] for finding in previous["findings"]}
        entry.update({"previous_findings": previous["findings"], "seen_ids": sorted(seen)})
    return build_graph().invoke(entry, {"recursion_limit": 20})
