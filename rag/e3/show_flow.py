"""
Shows, step by step, what LangGraph does when it runs the RAG graph (rag/e3/graph.py).

For each node: who triggered it, what was in the state when it started, what it returned and how the state ended up.
It also shows the decision of the conditional edge and the new attempts of the RetryPolicy. It is for study; the
pipeline itself is still in rag/e3/graph.py.

Usage (from the repository root):
    python rag/e3/show_flow.py "text of the question"       # for real (pgvector + NIM, ~2 min)
    python rag/e3/show_flow.py --simulated                  # without database or NIM, in seconds
    python rag/e3/show_flow.py --simulated --wrong-citation # shows the fix loop
    python rag/e3/show_flow.py --simulated --nim-failure    # shows the RetryPolicy
    python rag/e3/show_flow.py "text of the question" --show-prompt   # also prints the prompt
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import graph  # noqa: E402
import llm  # noqa: E402
import prompts  # noqa: E402

LINE = "━" * 70


def show_run(question: str, initial_wait: float, show_prompt: bool = False) -> None:
    g = graph.build_graph(initial_wait)
    inputs = {"question": question, "n_docs": 5, "n_passages": 2}
    print(f"{LINE}\nINPUT of graph.stream(): {inputs}\n{LINE}")
    step, previous, started, state = 0, "START", {}, {}
    for part in g.stream(inputs, stream_mode=["tasks", "updates", "values"], version="v2"):
        kind, data = part["type"], part["data"]

        if kind == "tasks" and "input" in data:            # a node is about to start
            step += 1
            started[data["id"]] = time.time()
            print(f"\n▶ step {step}: node '{data['name']}'   (came from: {previous})")
            print(f"  state the node receives: keys {sorted(data['input'])}")

        elif kind == "tasks" and "result" in data:         # a node finished
            if data["error"]:
                print(f"  ✗ '{data['name']}' failed: {data['error']}")
            else:
                print(f"◀ '{data['name']}' finished in {time.time() - started[data['id']]:.1f}s")

        elif kind == "updates":                            # what the node returned (only what changed)
            for node, delta in data.items():
                print("  the node returned (LangGraph merges this into the state):")
                for k, v in delta.items():
                    note = {"usage": "  ← reducer: adds to the list",
                            "timings": "  ← reducer: merges into the dict"}.get(k, "")
                    print(f"     {k} = {summarize(k, v)}{note}")
                if show_prompt and node == "build_prompt":
                    print(f"\n{'=' * 30} PROMPT SENT TO THE LLM {'=' * 30}")
                    for m in delta["messages"]:
                        print(f"--- {m['role']} ---\n{m['content']}\n")
                    print("=" * 83)
                previous = node

        elif kind == "values":                             # full state after the step
            state = data
            if step:
                print(f"  state now has: {sorted(state)}")
            if previous == "check_citations":
                target = graph.after_check(state)
                print(f"  ◆ conditional edge after_check(): invalid={state['invalid']}, "
                      f"attempts={state['attempts']} → {'generate (new attempt)' if target == 'generate' else 'END'}")

    print(f"\n{LINE}\nEND. Final answer:\n{state['answer']['resposta']}")
    print(f"\nevidence: {state['answer']['evidencia']}   cited: {state['cited']}")
    sources = [(prompts.short_id(r["post_mortem_id"]), r.get("url")) for r in state["retrieved"]]
    sources = [(i, u) for i, u in sources if i in state["cited"]]
    if sources:
        print("sources:\n" + "\n".join(f"   [{i}] {u}" for i, u in sources))
    print(f"usage (added by the reducer): {state['usage']}\n"
          f"timings (merged by the reducer): {state['timings']}\n{LINE}")


def summarize(key: str, value) -> str:
    """Short version of each state field, to fit in the terminal."""
    if key == "retrieved":
        return f"{len(value)} incidents: " + ", ".join(
            f"{prompts.short_id(r['post_mortem_id'])} ({r['similarity']:.3f})" for r in value)
    if key == "context":
        return f"{len(value)} characters, starts with {value.splitlines()[0][:50]!r}"
    if key == "messages":
        return f"{len(value)} messages: " + ", ".join(f"{m['role']} ({len(m['content'])} chars)" for m in value)
    if key == "answer":
        return (f"evidence={value.get('evidencia')}, cited={value.get('incidentes_citados')}, "
                f"text={value.get('resposta', '')[:60]!r}…")
    text = repr(value)
    return text if len(text) <= 90 else text[:90] + "…"


def simulate(wrong_citation: bool, nim_failure: bool) -> None:
    """Replaces the search and the LLM with fast fake versions. The graph and LangGraph are the real ones."""
    fakes = [("DAN-137", "Cloudflare", "WAF regex outage", 0.673),
             ("DAN-224", "Stack Exchange", "Outage Postmortem", 0.629)]

    def fake_retrieve(state):
        time.sleep(0.5)
        return {"retrieved": [{"post_mortem_id": f"danluu:{i}", "company": c, "title": t, "url": "https://example",
                               "summary": "test summary", "similarity": s,
                               "passages": [{"section": "Root cause", "content": "test passage", "similarity": s}]}
                              for i, c, t, s in fakes],
                "timings": {"retrieve": 0.5}}

    calls = {"n": 0}

    def fake_structured(messages, *a, **k):
        calls["n"] += 1
        time.sleep(1)
        if nim_failure and calls["n"] == 1:
            raise llm.TemporaryLLMError("HTTP 502: Upstream request failed (simulated)")
        fixing = messages[-1]["role"] == "user" and "não estão no CONTEXTO" in messages[-1]["content"]
        if wrong_citation and not fixing:
            data = {"resposta": "Sim, aconteceu em [DAN-137] e em [DAN-999].",
                    "incidentes_citados": ["DAN-137", "DAN-999"], "evidencia": "forte"}
        else:
            data = {"resposta": "Sim, aconteceu em [DAN-137] (regex no WAF esgotou a CPU).",
                    "incidentes_citados": ["DAN-137"], "evidencia": "forte"}
        return {"data": data, "reasoning": "", "seconds": 1.0,
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}}

    graph.retrieve = fake_retrieve      # must be replaced before build_graph()
    llm.structured = fake_structured


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question", nargs="*")
    ap.add_argument("--simulated", action="store_true", help="without database or NIM")
    ap.add_argument("--wrong-citation", action="store_true", help="(simulated) 1st answer cites an ID that does not exist")
    ap.add_argument("--nim-failure", action="store_true", help="(simulated) 1st LLM call returns 502")
    ap.add_argument("--show-prompt", action="store_true",
                    help="prints the built prompt (system + context) when build_prompt finishes")
    a = ap.parse_args()
    question = " ".join(a.question) or "Uma regex derrubou a CPU dos servidores. Já aconteceu?"
    if a.simulated:
        simulate(a.wrong_citation, a.nim_failure)
        print("SIMULATED MODE: fake search and LLM; the graph and LangGraph are the real ones.")
    elif not a.question:
        ap.error("give the question or use --simulated")
    show_run(question, initial_wait=2.0 if a.simulated else 15.0, show_prompt=a.show_prompt)


if __name__ == "__main__":
    main()
