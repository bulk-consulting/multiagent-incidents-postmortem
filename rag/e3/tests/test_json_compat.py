"""Test: the optional --json output of rag/e3/graph.py keeps its historical format after rag/search.py started to
return chunk_id and original_content (E5 context instrumentation, 01/12/2026).

The two versions of the search (the reference copy of abb7221 and the current one) read the same fake database; the JSON
written from the current results must be byte for byte the JSON the historical code wrote from the old results, and
the state of the graph must keep the new keys. No database, no LLM.

Run from the repository root:
    multiagent_env/bin/python rag/e3/tests/test_json_compat.py
"""
import copy
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from agents.shared.tests.fake_busca_db import load, to_english  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402

checker = Checker()
spec = importlib.util.spec_from_file_location("graph_e3", ROOT / "rag" / "e3" / "graph.py")
graph = importlib.util.module_from_spec(spec)
spec.loader.exec_module(graph)
reference, search = load()

old = to_english(reference.buscar("q", 3, 2, excluir=[]))
new = search.search("q", 3, 2, exclude=[])
common = {"question": "q", "answer": {"resposta": "r", "evidencia": "forte", "incidentes_citados": ["DAN-001"]},
          "cited": ["DAN-001"], "invalid": [], "attempts": 1, "usage": {"total_tokens": 10},
          "timings": {"generate": 1.0}, "prompt_version": "v"}
new_state = {**common, "retrieved": new}
old_state = {**common, "retrieved": old}
before = copy.deepcopy(new_state)


def historical(state):
    """What the --json code wrote before the new keys (rag/e3 at abb7221), with the names used now."""
    keys = ("question", "retrieved", "answer", "cited", "invalid", "attempts", "usage", "timings")
    output = {k: state[k] for k in keys}
    output["prompt_version"] = state.get("prompt_version", graph.prompts.VERSION)
    output["model"] = graph.llm.MODEL
    return output


written = json.dumps(graph.json_output(new_state), ensure_ascii=False, indent=1)
print("The --json of rag/e3/graph.py")
checker.check("the current results really have the new keys (the test is not empty)",
              "chunk_id" in new[0]["best_chunk"] and "original_content" in new[0]["passages"][0])
checker.check("the JSON written now is byte for byte the historical JSON",
              written == json.dumps(historical(old_state), ensure_ascii=False, indent=1))
checker.check("no chunk_id or original_content in the JSON",
              "chunk_id" not in written and "original_content" not in written)
checker.check("the state of the graph is not changed (same object, still with the new keys)",
              new_state == before and new_state["retrieved"] is new and "chunk_id" in new[0]["passages"][0])
checker.check("only the two new keys are removed (every other key of every chunk is kept)",
              all(set(o) == set(n) - set(graph.NEW_SEARCH_KEYS)
                  for ro, rn in zip(old, graph.json_output(new_state)["retrieved"])
                  for o, n in zip([ro["best_chunk"], *ro["passages"]],
                                  [{**rn["best_chunk"], **dict.fromkeys(graph.NEW_SEARCH_KEYS)}]
                                  + [{**p, **dict.fromkeys(graph.NEW_SEARCH_KEYS)} for p in rn["passages"]])))
checker.check("main() writes the --json through json_output",
              "json.dumps(json_output(state)" in (ROOT / "rag/e3/graph.py").read_text(encoding="utf-8"))
checker.finish()
