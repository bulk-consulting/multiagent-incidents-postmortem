"""The Research RAG agent: finds historical evidence (past post-mortems) for the Diagnosis agent.

    run_agent(description, symptoms, request, previous) → the final state (the output is in state["findings"])

    first round:  START → agent ⇄ tools → build_findings → END
    refinement:   START → refinement_search → agent ⇄ tools → build_findings → END

    refinement_search  code, only in a refinement (a new round asked by the Diagnosis agent): searches with the
                       request and the description, leaving out the incidents already seen, so the LLM reads
                       only NEW candidates
    agent              LLM (NVIDIA NIM by default, LLM_MODEL in .env; DeepInfra only with LLM_PROVIDER=deepinfra, see
                       agents/shared/llm_config.py; via ChatNVIDIA) with tool_choice="auto": decides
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

import hashlib
import json
import operator
import time
from pathlib import Path
from typing import Annotated, Literal, Optional, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy

from agents.research import prompts, tools
from agents.shared import context_trace, llm_config, redaction
from rag import limite_llm  # calls per minute and long waits on HTTP 429

ROOT = Path(__file__).resolve().parents[2]  # the repository root, where the .env is

N_REFINEMENT_CANDIDATES = 10  # incidents the LLM reads in a refinement (title and summary of each one)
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


def _add_events(left: list | None, right: list | None) -> list:
    """Reducer of context_events. Optional, so the key does not exist at all when the capture is off."""
    return (left or []) + (right or [])


class ResearchState(TypedDict, total=False):
    # input
    description: str
    symptoms: list[str]
    search_request: str                               # from the Diagnosis agent; empty in the first round
    previous_findings: list[dict]                     # refinement: the findings of the earlier rounds
    seen_ids: list[str]                               # incidents already seen: left out of every search
    refinement_candidates: list[dict]                 # refinement: incidents found by refinement_search
    prompt_mode: str                                  # how the system prompt is built (prompts.PROMPT_MODES)
    stage: str                                        # "first_round" or "refinement", set by run_agent
    context_trace_cfg: dict                           # experimental context capture: mode and ids (absent = off)
    # produced by the agent
    messages: Annotated[list[AnyMessage], add_messages]
    findings: list[dict]                              # the output for the Diagnosis agent
    deepened: dict                                    # post_mortem_id -> passages from search_inside_incidents
    new_post_mortems: list[dict]                      # incidents from find_similar_incidents
    plan: dict                                        # summary of the LLM's decisions (for reports)
    search_log: Annotated[list[dict], operator.add]   # every search made (traceability)
    llm_calls: Annotated[list[dict], operator.add]
    timings: Annotated[dict, operator.or_]
    context_events: Annotated[Optional[list[dict]], _add_events]  # experimental capture: node events (absent = off)
    context_trace: dict                               # experimental capture: the assembled record (absent = off)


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
    start = time.time()
    cfg = context_trace.config_from_state(state.get("context_trace_cfg"))
    lists, log, metas = [], [], []
    exclude = sorted(state.get("seen_ids", []))
    for query in [q for q in (state.get("search_request", ""), state["description"]) if q.strip()]:
        meta = [] if cfg.on else None
        found = tools.search_post_mortems(query, N_REFINEMENT_CANDIDATES, tools.N_SIMILAR_PASSAGES, exclude,
                                          **tools._meta_kw(meta))
        lists.append(_tag_origin(found, query))
        metas.append((query, meta))
        log.append({"step": "refinement_search", "query": query, "filter": {"exclude": exclude} if exclude else None,
                    "ids": [incident["post_mortem_id"] for incident in found]})
    merged = _merge_by_post_mortem(lists)
    out = {"refinement_candidates": merged[:N_REFINEMENT_CANDIDATES], "search_log": log,
           "timings": {"refinement_search": round(time.time() - start, 1)}}
    if cfg.on:
        out["context_events"] = [_refinement_trace(cfg, state, exclude, metas, merged)]
    return out


def _refinement_trace(cfg, state, exclude, metas, merged) -> dict:
    """Context trace of refinement_search: the searches, the merge, the candidates shown and those cut."""
    try:
        provenance, sources = {}, []
        for k, (query, meta) in enumerate(metas):
            source = "request" if (k == 0 and state.get("search_request", "").strip()) else "description"
            sources.append(tools.source_record(source, k, query, meta, cfg.mode, provenance))
        shown = merged[:N_REFINEMENT_CANDIDATES]
        return {"type": "refinement_search", "excluded": {"seen": exclude, "hidden_experiment": sorted(tools.HIDDEN_IDS)},
                "sources": sources,
                "consolidated": [{"post_mortem_id": i["post_mortem_id"], "similarity": i["similarity"]} for i in merged],
                "presented": [{"post_mortem_id": i["post_mortem_id"], "position": n + 1} for n, i in enumerate(shown)],
                "cut": [{"post_mortem_id": i["post_mortem_id"], "reason": "n_refinement_candidates",
                         "position": N_REFINEMENT_CANDIDATES + n + 1} for n, i in enumerate(merged[N_REFINEMENT_CANDIDATES:])],
                "message_produced": {"note": "the candidates go into the first message of the round (see llm_calls)"},
                "provenance": provenance}
    except Exception as error:  # noqa: BLE001
        return {"type": "refinement_search", "capture_failure": context_trace.failure("refinement_search", error)}


# ---------------------------------------------------------------- agent (LLM with tools)

_llm = None


def llm_with_tools():
    """ChatNVIDIA with the two tools and tool_choice="auto" (the model decides if and which one to call). The provider,
    endpoint, model and key come from agents/shared/llm_config.py: NIM unless LLM_PROVIDER=deepinfra is set (no fallback);
    the provider is fixed on the first call of the process."""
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
    # The system prompt is chosen again before every call: in the conditional mode the skills follow the state
    # (prompts.system_prompt). The default mode, legacy, always gives prompts.SYSTEM_PROMPT.
    mode = state.get("prompt_mode", "legacy")
    system_text, skills = prompts.system_prompt(mode, state.get("stage", "first_round"), _has_candidates(state))
    history = [SystemMessage(system_text)] + list(state.get("messages", [])) + new
    cfg = context_trace.config_from_state(state.get("context_trace_cfg"))
    attempts = [] if cfg.on else None
    msg, infos, notices = _call_with_retry(history, **({} if attempts is None else {"capture": attempts}))
    for info in infos:  # added to the log of each call (the second try uses the same system prompt)
        info.update({"prompt_mode": mode, "skills": list(skills),
                     "system_prompt_sha256": hashlib.sha256(system_text.encode("utf-8")).hexdigest()})
    out = {"messages": new + notices + [msg], "llm_calls": infos,
           "timings": {f"agent_{len(state.get('llm_calls', [])) + 1}": round(sum(i["seconds"] for i in infos), 1)}}
    if cfg.on:
        out["context_events"] = _llm_call_events(cfg, attempts, infos, len(state.get("llm_calls", [])), mode, skills)
    return out


def _llm_call_events(cfg, attempts, infos, calls_before, prompt_mode, skills) -> list[dict]:
    """Context trace of the LLM calls of one agent node: the messages exactly as passed to the LangChain client
    (before ChatNVIDIA serializes them for the provider), the answer and the call metrics."""
    events = []
    for n, (history, answer, retry_reason) in enumerate(attempts):
        try:
            info = infos[n] if n < len(infos) else {}
            events.append({"type": "llm_call", "llm_call": calls_before + n + 1, "attempt_in_node": n + 1,
                           "retry_reason": retry_reason, "prompt_mode": prompt_mode, "skills": list(skills),
                           "captured_at": "messages passed to the LangChain client, before its serialization",
                           "messages": [context_trace.message_record(m, cfg.mode) for m in history],
                           "response": context_trace.message_record(answer, cfg.mode),
                           "usage": info.get("usage"), "finish_reason": info.get("finish_reason"),
                           "estimated_cost": info.get("estimated_cost"), "provider": info.get("provider"),
                           "model": info.get("model"), "endpoint_host": info.get("endpoint_host"),
                           "fields_filled": info.get("fields_filled")})
        except Exception as error:  # noqa: BLE001
            events.append({"type": "llm_call", "llm_call": calls_before + n + 1,
                           "capture_failure": context_trace.failure("llm_call", error)})
    return events


def _first_message(state: ResearchState) -> HumanMessage:
    if state.get("refinement_candidates"):  # refinement: the new incidents found by refinement_search
        return HumanMessage(prompts.refinement_message(state["description"], state.get("symptoms", []),
                                                       state.get("search_request", ""), state["refinement_candidates"]))
    # first round: no incidents yet; the LLM searches
    return HumanMessage(prompts.first_message(state["description"], state.get("symptoms", []),
                                              state.get("search_request", "")))


def _has_candidates(state: ResearchState) -> bool:
    """True if this run already has incidents for the LLM to evaluate: the candidates of refinement_search, or at
    least one incident returned by find_similar_incidents. An empty or failed search does not count."""
    if state.get("refinement_candidates"):
        return True
    return any(isinstance(msg, ToolMessage) and msg.name == "find_similar_incidents" and msg.status != "error"
               and (msg.artifact or {}).get("post_mortems") for msg in state.get("messages", []))


def _tool_calls_so_far(messages: list) -> tuple[int, int]:
    """How many times the LLM has called find_similar_incidents and search_inside_incidents in this run."""
    names = [call["name"] for msg in messages if isinstance(msg, AIMessage) for call in msg.tool_calls]
    return names.count("find_similar_incidents"), names.count("search_inside_incidents")


def _call_with_retry(history: list, capture: list | None = None) -> tuple[AIMessage, list[dict], list[HumanMessage]]:
    """Calls the LLM; if the answer is malformed (only broken tool calls) or empty, asks once more.
    Returns (the answer kept, the info of each call, the notices added to the history).
    capture (context trace only): (messages passed, answer, why it was asked again) for each attempt."""
    history, infos, notices = list(history), [], []
    for attempt in range(2):
        passed = list(history) if capture is not None else None
        msg, info = _call_llm(history)
        infos.append(info)
        malformed = bool(msg.invalid_tool_calls) and not msg.tool_calls
        empty = not msg.tool_calls and not msg.invalid_tool_calls and not str(msg.content or "").strip()
        if capture is not None:
            capture.append((passed, msg, None))
        if attempt == 1 or not (malformed or empty):  # a good answer, or the second try: keep it
            break
        if capture is not None:  # this attempt is asked again: say why
            capture[-1] = (capture[-1][0], capture[-1][1], "empty" if empty else "malformed")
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
    return msg, infos, notices


def _call_llm(history: list) -> tuple[AIMessage, dict]:
    """One LLM call (through rag/limite_llm.py) and what is logged about it.

    The log goes to state["llm_calls"], never into the messages sent to the model. A metric the provider did not
    send is None (unknown), never 0."""
    start, model_seconds = time.time(), {}

    def invoke():
        t = time.time()
        answer = llm_with_tools().invoke(history)
        model_seconds["value"] = round(time.time() - t, 1)  # the successful call only, without limite_llm's waits
        return answer

    try:
        msg = limite_llm.chamar(invoke, aviso="research agent")
    except Exception as e:
        # the message is printed with the known secrets removed (a provider error can echo what it received); the exception itself
        # is raised unchanged, so the retries and the 429 recognition do not change
        print(f"[agent] failed ({type(e).__name__}: {redaction.redact(str(e))[0][:120]}); the graph will try again", flush=True)
        raise
    info = {"seconds": round(time.time() - start, 1),  # with the waits for the calls-per-minute limit and HTTP 429
            "model_seconds": model_seconds.get("value"),
            "tool_calls": [{"name": call["name"], "args": call["args"]} for call in msg.tool_calls],
            "invalid": [{"name": call.get("name"), "args": str(call.get("args"))[:500],
                         "error": str(call.get("error"))[:300]} for call in msg.invalid_tool_calls],
            "text": msg.content if isinstance(msg.content, str) else str(msg.content),
            # input_tokens, output_tokens, total_tokens as the provider counted them; None if it sent no usage
            "usage": dict(msg.usage_metadata) if msg.usage_metadata else None,
            # 2026-12-02 (DeepInfra integration): the cost the provider reported (response_metadata.token_usage); None when
            # the provider sends none (NIM does not). Provider, model and endpoint host: see _provider_fields
            "estimated_cost": _estimated_cost(msg), **_provider_fields(),
            "finish_reason": (msg.response_metadata or {}).get("finish_reason"),  # e.g. "stop", "tool_calls", "length"
            # size of what was sent: the system prompt, and the text of the other messages (tool-call arguments and
            # the tools' schemas are sent too, but are not counted here)
            "system_prompt_chars": sum(_chars(m) for m in history if isinstance(m, SystemMessage)),
            "messages_chars": sum(_chars(m) for m in history if not isinstance(m, SystemMessage))}
    info["fields_filled"] = fill_missing_arguments(msg)
    return msg, info


def _estimated_cost(msg: AIMessage):
    """estimated_cost from response_metadata["token_usage"] as the provider sent it; None (unknown, never 0) when absent
    or not a number."""
    usage = (msg.response_metadata or {}).get("token_usage")
    cost = usage.get("estimated_cost") if isinstance(usage, dict) else None
    return cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None


def _provider_fields() -> dict:
    """provider, model and endpoint_host of the LLM configuration, for the call log. Never the key. An unreadable
    configuration is recorded as unknown (None): the log must not break a call that already succeeded. Each value goes
    through llm_config.safe_label: as it is when it has the expected shape and holds no secret, otherwise its hash and size
    (public_settings already does this; applying it again covers a configuration object that does not)."""
    try:
        config = llm_config.public_settings()
    except Exception:  # noqa: BLE001
        config = {}
    return {kind: llm_config.safe_label(kind, config.get(kind)) for kind in llm_config.LABEL_KINDS}


def _chars(message) -> int:
    content = message.content
    return len(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))


def fill_missing_arguments(msg: AIMessage) -> int:
    """Fixes arguments in the wrong format before the tool validates them: a list sent as text (JSON inside
    a string) becomes a list, and a missing why in search_inside_incidents gets a neutral value so the tool
    still runs instead of failing validation. Returns how many fields were filled (it is logged: a sign
    that the model did not follow the format)."""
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


def _auto_deepen(incidents: list[dict], trace: list | None = None,
                 mode: str = "off") -> tuple[list[str], dict[str, tuple[list[dict], list[dict]]]]:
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
        passages, log = tools.passages_for_post_mortem(pm_id, None, set(),
                                                       **({} if trace is None else {"trace": trace, "mode": mode}))
        if passages:
            found[pm_id] = (passages, log)
    return chosen, found


def _merge_passages(incidents: list[dict], deepened: dict, reasons: dict, trace: list | None = None) -> list[dict]:
    """One finding per incident: the passages of the deep search first, then the similar ones (no repeats).
    trace (context trace only): per incident, the passage keys kept and those left out (and why)."""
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
        if trace is not None:
            try:  # the capture never changes the findings
                key = context_trace.passage_key
                candidates = extra + passages
                trace.append({"post_mortem_id": pm_id,
                              "kept": [key(pm_id, x) for x in candidates[:tools.MAX_PASSAGES]],
                              "dropped_max_passages": [key(pm_id, x) for x in candidates[tools.MAX_PASSAGES:]],
                              "dropped_same_text_as_similar": [key(pm_id, x) for x in deepened.get(pm_id, [])
                                                               if x["content"] in texts]})
            except Exception as error:  # noqa: BLE001
                trace.append({"post_mortem_id": pm_id, "capture_failure": context_trace.failure("merge_passages", error)})
    return findings


def _order_findings(findings: list[dict], plan: dict, deepened: dict, previous_findings: list[dict],
                    groups: dict | None = None) -> list[dict]:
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
    if groups is not None:  # context trace only
        for name, group in (("deepened_now", deepened_now), ("earlier_rounds", earlier_rounds),
                            ("deepened_before", deepened_before), ("others", others)):
            groups.update({f["post_mortem_id"]: name for f in group})
    return deepened_now + earlier_rounds + deepened_before + others


def build_findings(state: ResearchState) -> dict:
    cfg = context_trace.config_from_state(state.get("context_trace_cfg"))
    auto_trace = merge_trace = groups = None
    if cfg.on:
        auto_trace, merge_trace, groups = [], [], {}
    deepened, new_post_mortems, reasons, log, plan = _read_tool_results(state.get("messages", []))
    incidents = [*state.get("refinement_candidates", []), *new_post_mortems]
    if not deepened:  # second guard: code deepens the most similar ones
        chosen, found = _auto_deepen(incidents, **({} if auto_trace is None else {"trace": auto_trace, "mode": cfg.mode}))
        for pm_id, (passages, entries) in found.items():
            deepened[pm_id] = passages
            reasons[pm_id] = AUTO_DEEPEN_REASON
            log += entries
            plan["deepen"].append({"id": pm_id, "query": "", "why": AUTO_DEEPEN_REASON, "auto": True})
        if chosen:
            plan["warnings"].append(f"the model deepened nothing; code deepened {chosen}")
    findings = _merge_passages(incidents, deepened, reasons, **({} if merge_trace is None else {"trace": merge_trace}))
    previous = state.get("previous_findings", [])
    seen = set(state.get("seen_ids", [])) | {finding["post_mortem_id"] for finding in findings + previous}
    ordered = _order_findings(findings, plan, deepened, previous, **({} if groups is None else {"groups": groups}))
    findings = ordered[:MAX_FINDINGS]  # the rest stay in seen_ids
    out = {"findings": findings, "deepened": deepened, "new_post_mortems": new_post_mortems, "plan": plan,
           "seen_ids": sorted(seen), "search_log": log}
    if cfg.on:
        out["context_trace"] = _assemble_trace(cfg, state, ordered, groups, merge_trace, auto_trace)
    return out


def _assemble_trace(cfg, state, ordered, groups, merge_trace, auto_trace) -> dict:
    """The context record of the run: LLM calls, tool results (and whether a later LLM call read them), the
    refinement search, the automatic deepening, the findings in and out, and the provenance of every passage
    (passage key -> chunk_id), carried over from the earlier rounds. A key shared by different chunks is marked
    ambiguous, never resolved silently (context_trace.add_provenance / resolve_chunk)."""
    failures = []
    try:
        cfg_state = state.get("context_trace_cfg") or {}
        provenance = {}
        context_trace.merge_provenance(provenance, cfg_state.get("previous_provenance"))
        events = list(state.get("context_events", []))
        messages = state.get("messages", [])
        tool_events = []
        for index, message in enumerate(messages):
            if isinstance(message, ToolMessage) and isinstance(message.artifact, dict) and "context_trace" in message.artifact:
                event = dict(message.artifact["context_trace"])
                event.update({"tool_call_id": message.tool_call_id, "message_index": index,
                              # a tool result is consumed only if an LLM call came after it in this run
                              "consumed_by_llm": any(isinstance(m, AIMessage) for m in messages[index + 1:])})
                tool_events.append(event)
        for event in events + tool_events:
            if "capture_failure" in event:
                failures.append(event["capture_failure"])
            context_trace.merge_provenance(provenance, event.get("provenance"))
            for request in event.get("requests") or []:  # failures inside a deep search of a tool result
                failures += [d["capture_failure"] for d in [request, *(request.get("deep_searches") or [])]
                             if isinstance(d, dict) and "capture_failure" in d]
        failures += [d["capture_failure"] for d in (auto_trace or []) + (merge_trace or []) if "capture_failure" in d]
        auto = None
        if auto_trace:
            context_trace.merge_provenance(provenance, tools.deep_provenance(auto_trace))
            auto = {"type": "auto_deepen", "deep_searches": auto_trace}
        findings = []
        for position, finding in enumerate(ordered, 1):
            pm_id = finding["post_mortem_id"]
            passages = []
            for k, passage in enumerate(finding.get("passages", []), 1):
                key = context_trace.passage_key(pm_id, passage)
                passages.append({"position": k, "key": key, "origin": passage.get("origin"),
                                 "query_source": passage.get("query_source"),
                                 **context_trace.resolve_chunk(provenance.get(key), passage.get("content"))})
            findings.append({"post_mortem_id": pm_id, "position": position, "group": (groups or {}).get(pm_id),
                             "included": position <= MAX_FINDINGS,
                             "excluded_reason": None if position <= MAX_FINDINGS else "max_findings",
                             "deepened": finding.get("deepened"), "passages": passages})
        record = {"schema_version": context_trace.SCHEMA_VERSION, "mode": cfg.mode, "ids": dict(cfg.ids),
                  "agent": "research", "llm_calls": [e for e in events if e.get("type") == "llm_call"],
                  "refinement_search": next((e for e in events if e.get("type") == "refinement_search"), None),
                  "tool_results": tool_events, "auto_deepen": auto, "merge_passages": merge_trace,
                  "findings": findings, "provenance": provenance}
    except Exception as error:  # noqa: BLE001
        failures.append(context_trace.failure("assemble", error))
        record = {"schema_version": context_trace.SCHEMA_VERSION, "mode": cfg.mode, "ids": dict(cfg.ids), "agent": "research"}
    record.update({"status": "incomplete" if failures else "complete", "failures": failures})
    return record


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
              previous: dict | None = None, prompt_mode: str = prompts.DEFAULT_PROMPT_MODE,
              trace_config: context_trace.TraceConfig | None = None) -> dict:
    """Runs the agent once and returns its final state (the output is in state["findings"]).
    previous: the final state of the earlier round (refinement), with its findings and seen_ids.
    prompt_mode: how the system prompt is built (prompts.PROMPT_MODES). It goes in the state of this run only, so
    runs with different modes can go in parallel.
    trace_config: experimental context capture (agents/shared/context_trace.py), off when None; built only by the
    experiment runners. It never changes what the agent does; the record comes back in state["context_trace"]."""
    if prompt_mode not in prompts.PROMPT_MODES:
        raise ValueError(f"unknown prompt mode {prompt_mode!r}; expected one of {prompts.PROMPT_MODES}")
    entry: dict = {"description": description, "symptoms": symptoms or [], "search_request": request,
                   "prompt_mode": prompt_mode,
                   # the real stage of the investigation: a run with the earlier round's state is a refinement
                   # (even when that round found nothing, or refinement_search finds no new incident)
                   "stage": "refinement" if previous is not None else "first_round"}
    if previous:
        seen = set(previous.get("seen_ids", [])) | {finding["post_mortem_id"] for finding in previous["findings"]}
        entry.update({"previous_findings": previous["findings"], "seen_ids": sorted(seen)})
    if trace_config is not None and trace_config.on:
        cfg_state = trace_config.to_state()
        # provenance of the earlier rounds' passages, so the findings carried over stay traceable to their chunks
        cfg_state["previous_provenance"] = dict(((previous or {}).get("context_trace") or {}).get("provenance") or {})
        entry["context_trace_cfg"] = cfg_state
    return build_graph().invoke(entry, {"recursion_limit": 20})
