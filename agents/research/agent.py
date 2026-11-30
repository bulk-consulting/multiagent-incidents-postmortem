"""The Research RAG agent: finds historical evidence (past post-mortems) for the Diagnosis agent.

    run_agent(description, symptoms, request, previous) → the final state (the output is in state["findings"])

    first round:  START → agent ⇄ tools → build_findings → END
    refinement:   START → refinement_search → agent ⇄ tools → build_findings → END

    refinement_search  code, only in a refinement (a new round asked by the Diagnosis agent): searches with the
                       request and the description, leaving out the incidents already seen, so the LLM reads
                       only NEW candidates
    agent              LLM (Nemotron 3.5 on NVIDIA NIM, via ChatNVIDIA) with tool_choice="auto": decides whether
                       to call find_similar_incidents, search_inside_incidents or none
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
import sys
import time
from pathlib import Path
from typing import Annotated, Literal, TypedDict

from dotenv import dotenv_values
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # lets the scripts in experiments/ find the packages agents/ and rag/
    sys.path.insert(0, str(ROOT))
from agents.research import prompts, tools  # noqa: E402
from rag import limite_llm  # noqa: E402  (calls per minute and long waits on HTTP 429)

N_REFINEMENT_CANDIDATES = 10  # incidents the LLM reads in a refinement (title and summary of each one)
MAX_FINDINGS = 8           # incidents in the output: the deepened ones first, then the most similar
MIN_SUMMARY_CHARS = 100    # a shorter summary goes with the start of the most similar passage
N_SIMILAR_PASSAGES = 2     # passages similar to the description, per incident
MAX_PASSAGES = 7           # passages per incident in the findings (up to 5 from the deep search + 2 similar)
MAX_LLM_CALLS = 4          # per run of the agent
# 2026-11-30 (feedback: weaker models need firmer structure). The LLM sometimes spent all its calls on
# find_similar_incidents and deepened nothing, so the Diagnosis agent got no passages. Two guards:
#   - after MAX_FIND_SIMILAR searches without deepening, the next message tells it to deepen (prompts.DEEPEN_NOW);
#   - if the round still ends with nothing deepened, code deepens the AUTO_DEEPEN most similar incidents.
# Test (6 runs × 36 rounds, results/research_scenarios_2026-11-30_*_var{B,C,D}.json): the reminder was sent in 7 of
# 216 rounds (6 in DAN-197) and the right incident was deepened in 5 of them; a prompt rewritten with decision cases
# (variant B) showed no gain of its own, so the prompt stayed as it was.
MAX_FIND_SIMILAR = 2
AUTO_DEEPEN = 2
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
    candidates: list[dict]                            # refinement: incidents found by refinement_search
    # produced by the agent
    messages: Annotated[list[AnyMessage], add_messages]
    findings: list[dict]                              # the output for the Diagnosis agent
    deepened: dict                                    # post_mortem_id -> passages from search_inside_incidents
    new_post_mortems: list[dict]                      # incidents from find_similar_incidents
    plan: dict                                        # summary of the LLM's decisions (for reports)
    search_log: Annotated[list[dict], operator.add]   # every search made (traceability)
    llm_calls: Annotated[list[dict], operator.add]
    timings: Annotated[dict, operator.or_]


# ---------------------------------------------------------------- refinement search (code)

def _tag_origin(incidents: list[dict], query: str) -> list[dict]:
    for r in incidents:
        for d in r["passages"]:
            d.setdefault("origin", "similar")
            d.setdefault("query", query)
    return incidents


def _merge_by_post_mortem(lists: list[list[dict]]) -> list[dict]:
    """One record per incident, with the highest similarity and the passages of all searches (no repeats)."""
    by_id: dict[str, dict] = {}
    for found in lists:
        for r in found:
            current = by_id.get(r["post_mortem_id"])
            if current is None:
                by_id[r["post_mortem_id"]] = {**r, "passages": list(r["passages"])}
                continue
            texts = {d["content"] for d in current["passages"]}
            current["passages"] += [d for d in r["passages"] if d["content"] not in texts]
            if r["similarity"] > current["similarity"]:
                current.update({k: v for k, v in r.items() if k != "passages"})
    return sorted(by_id.values(), key=lambda r: -r["similarity"])


def refinement_search(state: ResearchState) -> dict:
    """Searches with the Diagnosis agent's request and with the description, without the incidents already seen."""
    start = time.time()
    lists, log = [], []
    exclude = sorted(state.get("seen_ids", []))
    for query in [q for q in (state.get("search_request", ""), state["description"]) if q.strip()]:
        found = _tag_origin(tools.search_post_mortems(query, N_REFINEMENT_CANDIDATES, N_SIMILAR_PASSAGES, exclude), query)
        lists.append(found)
        log.append({"step": "refinement_search", "query": query, "filter": {"exclude": exclude} if exclude else None,
                    "ids": [r["post_mortem_id"] for r in found]})
    return {"candidates": _merge_by_post_mortem(lists)[:N_REFINEMENT_CANDIDATES], "search_log": log,
            "timings": {"refinement_search": round(time.time() - start, 1)}}


def build_summary_list(candidates: list[dict]) -> str:
    """What the LLM reads in a refinement: ID, company, title and summary of each candidate (the danluu catalog
    summaries have a median of ~250 characters and usually say what happened and why). The passages do not
    go: the cause and fix details come through search_inside_incidents."""
    blocks = []
    for k, r in enumerate(candidates, 1):
        summary = (r.get("summary") or "").strip()
        lines = [f"### {k}. [{r['post_mortem_id']}] {r['company']} — {r['title']}", f"Summary: {summary or '(no summary)'}"]
        if len(summary) < MIN_SUMMARY_CHARS:
            best = r.get("best_chunk") or {}
            if best.get("type") == "summary" or not best.get("content"):  # the best chunk was the summary itself
                best = (r.get("passages") or [{}])[0]
            if best.get("content"):
                lines.append(f"Most similar passage: {best['content'][:300]}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) if blocks else "(no incident found)"


# ---------------------------------------------------------------- agent (LLM with tools)

_llm = None


def llm_with_tools():
    """ChatNVIDIA with the two tools and tool_choice="auto" (the model decides if and which one to call)."""
    global _llm
    if _llm is None:
        from langchain_nvidia_ai_endpoints import ChatNVIDIA
        env = dotenv_values(ROOT / ".env")
        model = ChatNVIDIA(model=env.get("LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
                           api_key=env["NVIDIA_API_KEY"],
                           base_url=env.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
                           temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS, timeout=TIMEOUT)
        _llm = model.bind_tools(tools.TOOLS, tool_choice="auto")
    return _llm


def fill_missing_arguments(msg: AIMessage) -> int:
    """Fixes arguments in the wrong format before the tool validates them: a list sent as text (JSON inside
    a string) becomes a list, and a missing why in search_inside_incidents gets a neutral value so the tool
    still runs instead of failing validation. Returns how many fields were filled (it is logged: a sign
    that the model did not follow the format)."""
    n = 0
    for c in msg.tool_calls:
        # List sent as text with JSON inside (seen with Nemotron 3.5 on 2026-11-18:
        # {"searches": "[{\"post_mortem_id\": ...}]"}): convert it to a list before the tool validates it.
        for field in ("searches", "queries"):
            value = c["args"].get(field)
            if isinstance(value, str) and value.strip().startswith("["):
                try:
                    converted = json.loads(value)
                except json.JSONDecodeError:
                    continue
                if isinstance(converted, list):
                    c["args"][field], n = converted, n + 1
        if c["name"] != "search_inside_incidents":
            continue
        for item in c["args"].get("searches") or []:
            if isinstance(item, dict) and not isinstance(item.get("why"), str):
                item["why"], n = "", n + 1
    if n:  # also fix the raw tool_calls, which ChatNVIDIA sends back to NIM in the next call
        raw = {b.get("id"): b for b in msg.additional_kwargs.get("tool_calls", [])}
        for c in msg.tool_calls:
            if c["id"] in raw:
                raw[c["id"]].setdefault("function", {})["arguments"] = json.dumps(c["args"])
    return n


def agent(state: ResearchState) -> dict:
    new = []
    if not state.get("messages"):  # first call of the run: the message that starts the work
        if state.get("candidates"):  # refinement: the new incidents found by refinement_search
            text = prompts.refinement_message(state["description"], state.get("symptoms", []),
                                              state.get("search_request", ""), build_summary_list(state["candidates"]))
        else:  # first round: no incidents yet; the LLM searches
            text = prompts.first_message(state["description"], state.get("symptoms", []),
                                         state.get("search_request", ""))
        new.append(HumanMessage(text))
    searches, deepened = _tool_calls_so_far(state.get("messages", []))
    if searches >= MAX_FIND_SIMILAR and not deepened:  # first guard: tell the LLM to deepen now
        new.append(HumanMessage(prompts.DEEPEN_NOW.format(n=searches)))
    history = [SystemMessage(prompts.SYSTEM_PROMPT)] + list(state.get("messages", [])) + new
    infos = []
    for attempt in range(2):  # the 2nd only if the call comes back malformed or empty
        msg, info = _call_llm(history)
        infos.append(info)
        malformed = bool(msg.invalid_tool_calls) and not msg.tool_calls  # only broken tool calls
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
        error = "; ".join(str(c.get("error") or "invalid arguments")[:200] for c in msg.invalid_tool_calls)
        print(f"[agent] malformed tool call ({error}); asking again", flush=True)
        notice = HumanMessage(f"Your tool call was malformed ({error}). Call the tool again, with the arguments "
                              "in valid JSON, following the tool's format.")
        new.append(notice)
        history.append(notice)
    return {"messages": new + [msg], "llm_calls": infos,
            "timings": {f"agent_{len(state.get('llm_calls', [])) + 1}": round(sum(i["seconds"] for i in infos), 1)}}


def _tool_calls_so_far(messages: list) -> tuple[int, int]:
    """How many times the LLM has called find_similar_incidents and search_inside_incidents in this run."""
    calls = [c["name"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls]
    return calls.count("find_similar_incidents"), calls.count("search_inside_incidents")


def _call_llm(history: list) -> tuple[AIMessage, dict]:
    start = time.time()
    try:
        msg = limite_llm.chamar(lambda: llm_with_tools().invoke(history), aviso="research agent")
    except Exception as e:
        print(f"[agent] failed ({type(e).__name__}: {str(e)[:120]}); the graph will try again", flush=True)
        raise
    info = {"seconds": round(time.time() - start, 1),
            "tool_calls": [{"name": c["name"], "args": c["args"]} for c in msg.tool_calls],
            "invalid": [{"name": c.get("name"), "args": str(c.get("args"))[:500], "error": str(c.get("error"))[:300]}
                        for c in msg.invalid_tool_calls],
            "text": msg.content if isinstance(msg.content, str) else str(msg.content),
            "usage": dict(msg.usage_metadata or {})}
    info["fields_filled"] = fill_missing_arguments(msg)
    return msg, info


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
    for m in reversed(state["messages"]):
        if not isinstance(m, ToolMessage):
            break
        this_round.append(m.name)
    if "find_similar_incidents" in this_round and len(state.get("llm_calls", [])) < MAX_LLM_CALLS:
        return "agent"
    return "build_findings"


# ---------------------------------------------------------------- output (code)

def _auto_deepen(incidents: list[dict], deepened: dict, reasons: dict, log: list, plan: dict) -> None:
    """Second guard: the run ended with nothing deepened, so code looks inside the AUTO_DEEPEN incidents most
    similar to the search (only the fixed cause and fix queries, see tools.passages_for_post_mortem). Fills
    deepened, reasons, log and plan in place; they go first in the findings, like the ones the LLM chooses."""
    best = {}
    for r in incidents:
        if r["post_mortem_id"] not in best or r.get("similarity", 0) > best[r["post_mortem_id"]].get("similarity", 0):
            best[r["post_mortem_id"]] = r
    chosen = sorted(best.values(), key=lambda r: -r.get("similarity", 0))[:AUTO_DEEPEN]
    for r in chosen:
        i = r["post_mortem_id"]
        passages, entries = tools.passages_for_post_mortem(i, None, set())
        if not passages:
            continue
        deepened[i] = passages
        reasons[i] = "deepened by code: the model did not look inside any incident (one of the most similar)"
        log += entries
        plan["deepen"].append({"id": i, "query": "", "why": reasons[i], "auto": True})
    if chosen:
        plan["warnings"].append(f"the model deepened nothing; code deepened {[r['post_mortem_id'] for r in chosen]}")


def _read_tool_results(messages: list) -> tuple[dict, list, dict, list, dict]:
    """Goes through the messages of the run and collects what the tools found and what the LLM decided.
    Returns (deepened, new_post_mortems, reasons, search_log, plan)."""
    deepened, new_post_mortems, reasons, log, warnings = {}, [], {}, [], []
    plan = {"deepen": [], "new_queries": [], "final_note": "", "warnings": warnings}
    for m in messages:
        if isinstance(m, AIMessage):  # what the LLM asked for
            for c in m.tool_calls:
                if c["name"] == "search_inside_incidents":
                    plan["deepen"] += [{"id": tools.short_id(str(s.get("post_mortem_id", ""))), "query": s.get("query", ""),
                                        "why": s.get("why")}
                                       for s in c["args"].get("searches", []) if isinstance(s, dict)]
                elif c["name"] == "find_similar_incidents":
                    plan["new_queries"] += list(c["args"].get("queries", []))
                else:
                    warnings.append(f"unknown tool: {c['name']}")
            if not m.tool_calls and isinstance(m.content, str) and m.content.strip():
                plan["final_note"] = m.content.strip()
        elif isinstance(m, ToolMessage):  # what the tools found (the artifact has the full data)
            if m.status == "error":
                warnings.append(f"{m.name}: {str(m.content)[:200]}")
            art = m.artifact or {}
            for i, passages in art.get("passages_by_post_mortem", {}).items():
                deepened.setdefault(i, []).extend(passages)
            new_post_mortems += art.get("post_mortems", [])
            reasons.update(art.get("reasons", {}))
            log += art.get("search_log", [])
            warnings += art.get("warnings", [])
    return deepened, new_post_mortems, reasons, log, plan


def _merge_passages(incidents: list[dict], deepened: dict, reasons: dict) -> list[dict]:
    """One finding per incident: the passages of the deep search first, then the similar ones (no repeats)."""
    findings, done = [], set()
    for r in incidents:
        if r["post_mortem_id"] in done:
            continue
        done.add(r["post_mortem_id"])
        passages = list(r.get("passages", []))
        texts = {d["content"] for d in passages}
        extra = [d for d in deepened.get(r["post_mortem_id"], []) if d["content"] not in texts]
        is_deepened = r["post_mortem_id"] in deepened or bool(r.get("deepened"))  # refinement: keeps the earlier one
        findings.append({**r, "deepened": is_deepened, "why": reasons.get(r["post_mortem_id"], r.get("why")),
                         "passages": (extra + passages)[:MAX_PASSAGES]})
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

    def chosen_now(r):
        return r["post_mortem_id"] in llm_order and r["post_mortem_id"] in deepened

    ids = {r["post_mortem_id"] for r in findings}
    deepened_now = sorted([r for r in findings if chosen_now(r)], key=lambda r: llm_order[r["post_mortem_id"]])
    earlier_rounds = [r for r in previous_findings if r.get("deepened") and r["post_mortem_id"] not in ids]
    deepened_before = [r for r in findings if not chosen_now(r) and r["deepened"]]
    others = [r for r in findings if not chosen_now(r) and not r["deepened"]]
    return deepened_now + earlier_rounds + deepened_before + others


def build_findings(state: ResearchState) -> dict:
    deepened, new_post_mortems, reasons, log, plan = _read_tool_results(state.get("messages", []))
    if not deepened:
        _auto_deepen([*state.get("candidates", []), *new_post_mortems], deepened, reasons, log, plan)
    findings = _merge_passages([*state.get("candidates", []), *new_post_mortems], deepened, reasons)
    previous = state.get("previous_findings", [])
    seen = set(state.get("seen_ids", [])) | {r["post_mortem_id"] for r in findings + previous}
    findings = _order_findings(findings, plan, deepened, previous)[:MAX_FINDINGS]  # the rest stay in seen_ids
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
        seen = set(previous.get("seen_ids", [])) | {r["post_mortem_id"] for r in previous["findings"]}
        entry.update({"previous_findings": previous["findings"], "seen_ids": sorted(seen)})
    return build_graph().invoke(entry, {"recursion_limit": 20})
