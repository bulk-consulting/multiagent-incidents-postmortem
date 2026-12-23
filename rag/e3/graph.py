"""
End-to-end RAG pipeline in LangGraph (deliverable 3.3). Historical E3 prototype; the prompt and the answer fields
stay in Portuguese, as they were evaluated.

    START → retrieve → build_prompt → generate → check_citations → END
                                         ▲              │
                                         └── IDs outside the context (at most 1 new attempt)

    retrieve         two-step search in pgvector (rag/search.py, deliverable 3.1)
    build_prompt     system prompt + formatted context + question (rag/e3/prompts.py, deliverable 3.4)
    generate         LLM on NVIDIA NIM (LLM_MODEL from .env), with structured answer (rag/e3/llm.py, deliverable 3.2)
    check_citations  checks, without LLM, that every cited ID is among the retrieved ones

It does not use the langchain package: the nodes call the search and NIM directly. It has no checkpointer and no
human approval; that came with the agents.

Usage (from the repository root, with the pgvector container running):
    python rag/e3/graph.py "text of the question" [--docs 5] [--passages 2] [--show-prompt] [--json output.json]
    python rag/e3/graph.py --mermaid      # drawing of the graph (Mermaid text)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import operator
import re
import sys
import time
from pathlib import Path
from typing import Annotated, Literal, TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm  # noqa: E402
import prompts  # noqa: E402

MAX_CITATION_ATTEMPTS = 2  # original generation + 1 fix
# Keys that rag/search.py started to return on 2026-12-01 (E5 instrumentation). They stay out of --json; the state of
# the graph and the search results keep them.
NEW_SEARCH_KEYS = ("chunk_id", "original_content")
ID_RE = re.compile(r"\bDAN-\d{3}\b")
HYPHENS = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-"})

_search = None


class State(TypedDict, total=False):
    question: str
    n_docs: int
    n_passages: int
    prompt_version: str                            # "v1" or "v2" (default: prompts.VERSION)
    retrieved: list[dict]
    context: str
    messages: list[dict]
    answer: dict                                   # fields of prompts.ANSWER_SCHEMA (in Portuguese)
    cited: list[str]
    invalid: list[str]
    attempts: int
    usage: Annotated[list[dict], operator.add]     # tokens of each LLM call
    timings: Annotated[dict, operator.or_]         # seconds per step


def build_graph(initial_wait: float = 15.0):
    """`initial_wait`: seconds before the 2nd attempt to call the LLM (then it doubles: 15, 30, 60)."""
    g = StateGraph(State)

    # Nodes of the graph
    g.add_node("retrieve", retrieve, retry_policy=RetryPolicy(max_attempts=2, retry_on=psycopg.OperationalError))
    g.add_node("build_prompt", build_prompt)
    # The free NIM sometimes returns 502 ("Upstream request failed") or takes too long; up to 4 attempts.
    g.add_node("generate", generate, retry_policy=RetryPolicy(max_attempts=4, initial_interval=initial_wait,
                                                              backoff_factor=2.0, jitter=True, retry_on=llm.RETRYABLE))
    g.add_node("check_citations", check_citations)

    # Edges of the graph
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "build_prompt")
    g.add_edge("build_prompt", "generate")
    g.add_edge("generate", "check_citations")
    g.add_conditional_edges("check_citations", after_check, {"generate": "generate", END: END})
    return g.compile()


def ask(question: str, n_docs: int = 5, n_passages: int = 2, show=None, initial_wait: float = 15.0,
        prompt_version: str = prompts.VERSION) -> dict:
    """Runs the graph and returns the final state. `show(node, delta)` receives the progress of each step."""
    graph = build_graph(initial_wait)
    state: dict = {}
    inputs = {"question": question, "n_docs": n_docs, "n_passages": n_passages, "prompt_version": prompt_version}
    for part in graph.stream(inputs, stream_mode=["updates", "values"], version="v2"):
        if part["type"] == "updates" and show:
            for node, delta in part["data"].items():
                show(node, delta)
        elif part["type"] == "values":
            state = part["data"]
    return state


def load_search():
    """Loads rag/search.py on demand (the embedding model takes a while to load)."""
    global _search
    if _search is None:
        spec = importlib.util.spec_from_file_location("search", ROOT / "rag" / "search.py")
        _search = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_search)
    return _search


def retrieve(state: State) -> dict:
    t = time.time()
    found = load_search().search(state["question"], state.get("n_docs", 5), state.get("n_passages", 2))
    return {"retrieved": found, "timings": {"retrieve": round(time.time() - t, 1)}}


def build_prompt(state: State) -> dict:
    context = prompts.build_context(state["retrieved"])
    version = state.get("prompt_version", prompts.VERSION)
    return {"context": context, "messages": prompts.messages(state["question"], context, version), "attempts": 0}


def generate(state: State) -> dict:
    messages = list(state["messages"])
    if state.get("invalid"):  # new attempt: shows the previous answer and asks for the fix
        valid = [prompts.short_id(r["post_mortem_id"]) for r in state["retrieved"]]
        messages += [{"role": "assistant", "content": state["answer"]["resposta"]},
                     {"role": "user", "content": prompts.citation_fix(state["invalid"], valid)}]
    try:
        r = llm.structured(messages, prompts.TOOL_NAME, prompts.TOOL_DESCRIPTION, prompts.ANSWER_SCHEMA)
    except llm.RETRYABLE as e:
        # reports and raises again so the RetryPolicy of the node tries once more
        print(f"[generate] temporary failure ({type(e).__name__}: {str(e)[:120]}); the graph will try again", flush=True)
        raise
    n = state.get("attempts", 0) + 1
    return {"answer": r["data"], "attempts": n,
            "usage": [{"attempt": n, "seconds": r["seconds"], **r["usage"]}],
            "timings": {f"generate_{n}": r["seconds"]}}


def check_citations(state: State) -> dict:
    valid = {prompts.short_id(r["post_mortem_id"]) for r in state["retrieved"]}
    answer = normalize(state["answer"])
    cited = sorted(set(answer["incidentes_citados"]) | set(ID_RE.findall(answer["resposta"])))
    return {"answer": answer, "cited": cited, "invalid": [c for c in cited if c not in valid]}


def normalize(answer: dict) -> dict:
    """Fixes format variations seen in the tests with GPT-OSS-20B: `incidentes_citados` as text instead of a list,
    IDs with a typographic hyphen (DAN‑145) and escaped line breaks (literal "\\n") in the answer text."""
    text = answer.get("resposta", "")
    if "\\n" in text and "\n" not in text:
        text = text.replace("\\n", "\n")
    text = text.translate(HYPHENS)
    cited = answer.get("incidentes_citados", [])
    if isinstance(cited, str):
        cited = [cited]
    cited = sorted({i for c in cited for i in ID_RE.findall(str(c).translate(HYPHENS))})
    return {**answer, "resposta": text, "incidentes_citados": cited}


def after_check(state: State) -> Literal["generate", "__end__"]:
    if state["invalid"] and state["attempts"] < MAX_CITATION_ATTEMPTS:
        return "generate"
    return END


def json_output(state: dict) -> dict:
    """What --json writes: a COPY of the retrieved incidents without the new search keys (NEW_SEARCH_KEYS) in
    best_chunk and passages. The state is not changed."""
    keys = ("question", "retrieved", "answer", "cited", "invalid", "attempts", "usage", "timings")
    output = {k: state[k] for k in keys}
    output["retrieved"] = [{**r, "best_chunk": _without_new_keys(r.get("best_chunk")),
                            "passages": [_without_new_keys(p) for p in r.get("passages", [])]}
                           for r in state["retrieved"]]
    output["prompt_version"] = state.get("prompt_version", prompts.VERSION)
    output["model"] = llm.MODEL
    return output


def _without_new_keys(passage):
    return {k: v for k, v in passage.items() if k not in NEW_SEARCH_KEYS} if isinstance(passage, dict) else passage


def _progress(node: str, delta: dict) -> None:
    if node == "retrieve":
        print(f"[retrieve] {len(delta['retrieved'])} incidents in {delta['timings']['retrieve']}s")
        for k, r in enumerate(delta["retrieved"], 1):
            print(f"   {k}. {prompts.short_id(r['post_mortem_id'])}  {r['similarity']:.3f}  "
                  f"{r['company']} — {r['title'][:70]}")
    elif node == "build_prompt":
        print(f"[build_prompt] context with {len(delta['context'])} characters")
        print(f"[generate] calling {llm.MODEL} on NIM...", flush=True)
    elif node == "generate":
        usage = delta["usage"][0]
        label = "answer received" if delta["attempts"] == 1 else f"fixed answer (generation {delta['attempts']})"
        print(f"[generate] {label}: {usage['seconds']}s, {usage.get('completion_tokens')} tokens generated")
    elif node == "check_citations":
        if delta["invalid"]:
            print(f"[check_citations] IDs outside the context: {delta['invalid']}")
        else:
            print(f"[check_citations] ok: {delta['cited']}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question", nargs="*")
    ap.add_argument("--docs", type=int, default=5)
    ap.add_argument("--passages", type=int, default=2)
    ap.add_argument("--show-prompt", action="store_true")
    ap.add_argument("--json", type=Path, help="saves the final state (question, retrieved, answer) as JSON")
    ap.add_argument("--mermaid", action="store_true", help="prints the drawing of the graph and exits")
    a = ap.parse_args()
    if a.mermaid:
        print(build_graph().get_graph().draw_mermaid())
        return
    if not a.question:
        ap.error("give the question")

    try:
        state = ask(" ".join(a.question), a.docs, a.passages, show=_progress)
    except (llm.LLMError, *llm.RETRYABLE) as e:
        sys.exit(f"\nERROR: the LLM did not answer after 4 attempts ({type(e).__name__}: {str(e)[:200]}).\n"
                 "The free NIM is sometimes unstable; try again in a few minutes.")
    except psycopg.OperationalError as e:
        sys.exit(f"\nERROR: could not connect to PostgreSQL ({str(e).strip()[:150]}).\n"
                 "Check that Docker Desktop is open and the incident-copilot-db container is running "
                 "(docker compose up -d).")
    if a.show_prompt:
        print("\n" + "=" * 30 + " PROMPT " + "=" * 30)
        for m in state["messages"]:
            print(f"--- {m['role']} ---\n{m['content']}\n")
    answer = state["answer"]
    print("\n" + "=" * 30 + " ANSWER " + "=" * 30)
    print(answer["resposta"])
    print(f"\nevidence: {answer['evidencia']}   cited: {', '.join(state['cited']) or '—'}")
    if state["invalid"]:
        print(f"WARNING: the answer still cites IDs outside the context: {state['invalid']}")
    print("sources:")
    for r in state["retrieved"]:
        if prompts.short_id(r["post_mortem_id"]) in state["cited"]:
            print(f"   [{prompts.short_id(r['post_mortem_id'])}] {r['url']}")
    if a.json:
        a.json.write_text(json.dumps(json_output(state), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nstate saved to {a.json}")


if __name__ == "__main__":
    main()
