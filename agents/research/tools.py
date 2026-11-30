"""The tools of the Research RAG agent: the LLM decides when and how to call them.

    find_similar_incidents   looks for OTHER incidents similar to the current one
    search_inside_incidents  searches for the cause and the fix INSIDE incidents already found

The names start differently (find_ / search_) so the model does not confuse them.

Each tool returns two things (response_format="content_and_artifact"):
    content   short text that goes back to the LLM as a ToolMessage (written by prompts.py)
    artifact  the full data (passages, similarity, queries made), which the build_findings node uses
              to build the agent's output; the LLM does not need to read all of it

The search itself is in rag/busca.py (the E3 RAG, written in Portuguese). The two functions at the top
of this file are the only bridge to it: they translate its results to the English keys used here.
"""
from __future__ import annotations

import re
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from pydantic import BaseModel, Field

from agents.research import prompts
from rag import busca

# Limits of each tool call
MAX_POST_MORTEMS_PER_CALL = 3   # search_inside_incidents: incidents per call
MAX_QUERIES_PER_CALL = 2        # find_similar_incidents: LLM queries per call
N_DOCS_PER_QUERY = 10           # find_similar_incidents: incidents per query (and in the description's search)
EXTRA_FROM_LLM = 5              # first find_similar_incidents call: new incidents from the LLM queries added to
                                # the description's N_DOCS_PER_QUERY
# Passages per incident in the findings
N_SIMILAR_PASSAGES = 2          # similar to the query, in every search for incidents
N_LLM_QUERY_PASSAGES = 2        # deep search: from the LLM's query
N_CAUSE = 1                     # deep search: from the fixed cause query (the LLM's query usually covers the cause)
N_FIX = 2                       # deep search: about the fix
MAX_PASSAGES = N_LLM_QUERY_PASSAGES + N_CAUSE + N_FIX + N_SIMILAR_PASSAGES  # 7: deep search first, then similar
MIN_PASSAGE_CHARS = 200         # shorter passages are almost always just a title ("Further details here.")
# Fixed queries added to the LLM's query in every search inside an incident (the LLM sometimes writes a
# generic query). They used to be one ("what was the root cause and how was the problem fixed"); the
# check of 2026-11-17 showed it found the story and the cause, and the fix section ended up 4th to 12th.
CAUSE_QUERY = "what was the root cause of the failure"
FIX_QUERY = "how the problem was corrected, remediation, action items, prevention, next steps"
# Section titles (or labels in capitals) that mean fix or prevention: these passages come first.
FIX_TITLE = re.compile(r"fix|correct|remediat|prevent|action item|next step|lesson|moving forward|going forward"
                       r"|improv|follow[- ]?up|what we.{0,10}(doing|changing)|resolution|resolved|mitigat"
                       r"|changes|recover", re.I)
FIX_LABEL = re.compile(r"\b(REMEDIATION|PREVENTION|RESOLUTION|ACTION ITEMS|NEXT STEPS|CORRECTIVE)\b")
# EXPERIMENTS ONLY (always empty in the real system): incidents treated as if they were not in the corpus, so no
# search returns them. Used to test a new problem whose right post-mortem does not exist
# (agents/orchestration/experiments/run_diagnosis_cases.py --hide-right and run_diagnosis_config.py).
HIDDEN_IDS: set[str] = set()


def short_id(post_mortem_id: str) -> str:
    """"danluu:DAN-137" -> "DAN-137": cuts what comes before ":" (IDs from the database stay as they are)."""
    return post_mortem_id.split(":", 1)[-1]


def normalize_id(raw: str) -> str:
    """The incident ID written by the model, as used everywhere: "dan-012 " and "danluu:DAN-012" become "DAN-012"."""
    return short_id(str(raw).strip().upper())


# ---------------------------------------------------------------- bridge to rag/busca.py

def _passage(found: dict) -> dict:
    return {"section": found.get("secao", ""), "content": found["content"], "similarity": found["similaridade"]}


def search_post_mortems(query: str, n_docs: int, n_passages: int, exclude: list[str] | None = None) -> list[dict]:
    """Incidents similar to the query (two-step search in pgvector), with English keys."""
    post_mortems = []
    exclude = sorted(set(exclude or []) | HIDDEN_IDS)
    for found in busca.buscar(query, n_docs, n_passages, excluir=exclude):
        best = found.get("melhor_chunk") or {}
        post_mortems.append({
            "post_mortem_id": short_id(found["post_mortem_id"]), "company": found["company"], "title": found["title"],
            "url": found.get("url"), "summary": found.get("resumo") or "", "similarity": found["similaridade"],
            "best_chunk": {"type": "summary" if best.get("tipo") == "resumo" else "text",
                           "section": best.get("secao", ""), "content": best.get("content", "")},
            "passages": [_passage(chunk) for chunk in found.get("detalhes", [])],
        })
    return post_mortems


def search_in_post_mortem(post_mortem_id: str, query: str, n: int) -> list[dict]:
    """The n passages of one incident most similar to the query, with English keys."""
    return [_passage(chunk) for chunk in busca.buscar_no_post_mortem(post_mortem_id, query, n)]


def known_ids(state: dict) -> set[str]:
    """Incidents the agent has already seen: refinement candidates, seen in earlier rounds and found by
    find_similar_incidents. Searches leave them out, and search_inside_incidents accepts only these."""
    ids = {incident["post_mortem_id"] for incident in state.get("refinement_candidates", [])}
    ids |= set(state.get("seen_ids", []))
    for msg in state.get("messages", []):
        if isinstance(msg, ToolMessage) and msg.name == "find_similar_incidents" and msg.artifact:
            ids |= {incident["post_mortem_id"] for incident in msg.artifact.get("post_mortems", [])}
    return ids


# ---------------------------------------------------------------- find_similar_incidents

def _search_with_description(description: str, exclude: list[str]) -> tuple[list[dict], dict]:
    """The search with the analyst's description, done in code in the LLM's first find_similar_incidents call, so
    a vague LLM query cannot lose the obvious matches. Returns (incidents, search log entry)."""
    found = search_post_mortems(description, N_DOCS_PER_QUERY, N_SIMILAR_PASSAGES, exclude)
    for incident in found:
        incident["found_by"] = "description"
        for passage in incident["passages"]:
            passage.update({"origin": "similar", "query": description})
    return found, {"step": "find_similar_incidents (description)", "query": description,
                   "filter": {"exclude": exclude}, "ids": [incident["post_mortem_id"] for incident in found]}


def _search_with_queries(queries: list[str], exclude: list[str]) -> tuple[list[dict], list[dict]]:
    """The searches with the LLM's queries (up to MAX_QUERIES_PER_CALL), merged by incident with the highest
    similarity. Returns (incidents from the most to the least similar, search log)."""
    by_id, log = {}, []
    for query in [q.strip() for q in queries if q.strip()][:MAX_QUERIES_PER_CALL]:
        found = search_post_mortems(query, N_DOCS_PER_QUERY, N_SIMILAR_PASSAGES, exclude)
        for incident in found:
            incident.setdefault("found_by", "llm_query")
            for passage in incident["passages"]:
                passage.update({"origin": "similar", "query": query})
            pm_id = incident["post_mortem_id"]
            if pm_id not in by_id or incident["similarity"] > by_id[pm_id]["similarity"]:
                by_id[pm_id] = incident
        log.append({"step": "find_similar_incidents", "query": query, "filter": {"exclude": exclude},
                    "ids": [incident["post_mortem_id"] for incident in found]})
    return sorted(by_id.values(), key=lambda incident: -incident["similarity"]), log


@tool(response_format="content_and_artifact")
def find_similar_incidents(queries: list[str], state: Annotated[dict, InjectedState]) -> tuple[str, dict]:
    """Looks for OTHER incidents similar to the current one, with new queries (up to 2, short, in English).
    Incidents already seen are left out. Use it when none of the incidents found looks like the current
    one, or when the diagnosis request asks for another kind of incident."""
    exclude = sorted(known_ids(state))
    first = not any(isinstance(msg, ToolMessage) and msg.name == "find_similar_incidents"
                    for msg in state.get("messages", []))
    if first and state.get("description"):
        # first call: the description's incidents always come in; the LLM queries add up to EXTRA_FROM_LLM new ones
        guaranteed, entry = _search_with_description(state["description"], exclude)
        from_llm, log = _search_with_queries(queries, exclude)
        guaranteed_ids = {incident["post_mortem_id"] for incident in guaranteed}
        extra = [incident for incident in from_llm if incident["post_mortem_id"] not in guaranteed_ids]
        post_mortems = guaranteed + extra[:EXTRA_FROM_LLM]
        log = [entry] + log
    else:
        from_llm, log = _search_with_queries(queries, exclude)
        post_mortems = from_llm[:N_DOCS_PER_QUERY]
    return prompts.found_incidents_text(post_mortems), {"post_mortems": post_mortems, "search_log": log}


# ---------------------------------------------------------------- search_inside_incidents

class SearchInPostMortem(BaseModel):
    post_mortem_id: str = Field(description="ID of a past incident (post-mortem) already found, e.g. DAN-017")
    query: str = Field(description="short query in English, as keywords, about the cause and the fix of this incident")
    why: str = Field(description="one short sentence saying why you chose this incident: "
                                 "what matches the current incident and what does not")


def is_fix_passage(passage: dict) -> bool:
    """True if the section title or a capital label says the passage is about the fix or prevention."""
    return bool(FIX_TITLE.search(passage.get("section") or "")) or bool(FIX_LABEL.search(passage["content"]))


def _deep_searches(post_mortem_id: str, llm_query: str | None) -> list[tuple[str, str, int, list[dict]]]:
    """The three searches inside one incident, in order: the LLM's query, the fixed cause query and the fixed fix
    query. For the fix, the whole incident comes ordered by the fix query, and the passages whose section title says
    fix ("How was the problem corrected", "Remediation", "Action Items"...) go first.
    Returns (query, source, how many passages to take, passages found) for each search."""
    searches = []
    if llm_query:
        found = search_in_post_mortem(post_mortem_id, llm_query, N_LLM_QUERY_PASSAGES + 3)
        searches.append((llm_query, "llm", N_LLM_QUERY_PASSAGES, found))
    searches.append((CAUSE_QUERY, "cause", N_CAUSE, search_in_post_mortem(post_mortem_id, CAUSE_QUERY, N_CAUSE + 3)))
    whole = search_in_post_mortem(post_mortem_id, FIX_QUERY, 40)
    fix_first = sorted(whole, key=lambda passage: not is_fix_passage(passage))  # stable: keeps the similarity order
    searches.append((FIX_QUERY, "fix", N_FIX, fix_first))
    return searches


def _new_passages(found: list[dict], n: int, seen: set[str]) -> list[dict]:
    """Up to n passages of `found` that are long enough and not seen yet; adds them to `seen`. The ingestion chunks
    overlap, so two passages that start the same way count as the same one."""
    taken = []
    for passage in found:
        if len(taken) == n:
            break
        start = "start:" + passage["content"][:300]
        if passage["content"] in seen or start in seen or len(passage["content"]) < MIN_PASSAGE_CHARS:
            continue
        seen.update({passage["content"], start})
        taken.append(passage)
    return taken


def passages_for_post_mortem(post_mortem_id: str, llm_query: str | None, seen: set[str]) -> tuple[list[dict], list[dict]]:
    """The passages of one incident for the Diagnosis agent: up to N_LLM_QUERY_PASSAGES from the LLM's query,
    N_CAUSE from the cause query and N_FIX about the fix. `seen` avoids repeated passages.
    Returns (passages, search log)."""
    passages, log = [], []
    for query, source, n, found in _deep_searches(post_mortem_id, llm_query):
        for passage in _new_passages(found, n, seen):
            passage.update({"origin": "deep_search", "query": query, "query_source": source})
            passages.append(passage)
        log.append({"step": "search_inside_incidents", "query": query, "filter": {"post_mortem": post_mortem_id},
                    "ids": [post_mortem_id]})
    return passages, log


@tool(response_format="content_and_artifact")
def search_inside_incidents(searches: list[SearchInPostMortem],
                            state: Annotated[dict, InjectedState]) -> tuple[str, dict]:
    """Searches INSIDE incidents already found for the passages that explain the root cause and the fix.
    Use it for the incidents that really look like the current one (up to 3 in one call), saying for
    each one why you chose it (why)."""
    known = known_ids(state)
    passages_by_post_mortem, reasons, log, results, warnings = {}, {}, [], [], []
    seen_by_id: dict[str, set] = {}  # the LLM sometimes asks for 2 searches in the same incident: no repeats
    for search in searches[:MAX_POST_MORTEMS_PER_CALL]:
        pm_id = normalize_id(search.post_mortem_id)
        if pm_id not in known:
            warnings.append(f"{pm_id} is not among the incidents found; ignored.")
            continue
        reasons[pm_id] = search.why.strip()
        new, entries = passages_for_post_mortem(pm_id, search.query.strip(), seen_by_id.setdefault(pm_id, set()))
        passages_by_post_mortem.setdefault(pm_id, []).extend(new)
        log += entries
        results.append((pm_id, search.query.strip(), new))
    if len(searches) > MAX_POST_MORTEMS_PER_CALL:
        warnings.append(f"Only the first {MAX_POST_MORTEMS_PER_CALL} incidents were searched.")
    return prompts.passages_text(results, warnings), {"passages_by_post_mortem": passages_by_post_mortem,
                                                       "reasons": reasons, "search_log": log, "warnings": warnings}


TOOLS = [search_inside_incidents, find_similar_incidents]
