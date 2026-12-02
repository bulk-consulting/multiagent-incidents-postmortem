"""Test: the optional --json output of rag/e3/grafo.py keeps its historical format after rag/busca.py started to
return chunk_id and conteudo_original (E5 context instrumentation, 01/12/2026).

The two busca.py versions (the reference copy of abb7221 and the current one) read the same fake database; the JSON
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
from agents.shared.tests.fake_busca_db import load  # noqa: E402
from agents.triage.tests.checks import Checker  # noqa: E402

checker = Checker()
spec = importlib.util.spec_from_file_location("grafo_e3", ROOT / "rag" / "e3" / "grafo.py")
grafo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grafo)
reference, busca = load()

old = reference.buscar("q", 3, 2, excluir=[])
new = busca.buscar("q", 3, 2, excluir=[])
common = {"pergunta": "q", "resposta": {"resposta": "r", "evidencia": "forte", "incidentes_citados": ["DAN-001"]},
          "citados": ["DAN-001"], "invalidos": [], "tentativas": 1, "uso": {"total_tokens": 10}, "tempos": {"gerar": 1.0},
          "prompt_versao": "v"}
estado_novo = {**common, "recuperados": new}
estado_antigo = {**common, "recuperados": old}
before = copy.deepcopy(estado_novo)


def historical(estado):
    """What the --json code wrote before this change (rag/e3/grafo.py at abb7221)."""
    saida = {k: estado[k] for k in ("pergunta", "recuperados", "resposta", "citados", "invalidos", "tentativas", "uso", "tempos")}
    saida["prompt_versao"] = estado.get("prompt_versao", grafo.prompts.VERSAO)
    saida["modelo"] = grafo.llm.MODELO
    return saida


written = json.dumps(grafo.saida_json(estado_novo), ensure_ascii=False, indent=1)
print("The --json of rag/e3/grafo.py")
checker.check("the current results really have the new keys (the test is not empty)",
              "chunk_id" in new[0]["melhor_chunk"] and "conteudo_original" in new[0]["detalhes"][0])
checker.check("the JSON written now is byte for byte the historical JSON",
              written == json.dumps(historical(estado_antigo), ensure_ascii=False, indent=1))
checker.check("no chunk_id or conteudo_original in the JSON", "chunk_id" not in written and "conteudo_original" not in written)
checker.check("the state of the graph is not changed (same object, still with the new keys)",
              estado_novo == before and estado_novo["recuperados"] is new and "chunk_id" in new[0]["detalhes"][0])
checker.check("only the two new keys are removed (every other key of every chunk is kept)",
              all(set(o) == set(n) - set(grafo.CHAVES_NOVAS_BUSCA)
                  for ro, rn in zip(old, grafo.saida_json(estado_novo)["recuperados"])
                  for o, n in zip([ro["melhor_chunk"], *ro["detalhes"]],
                                  [{**rn["melhor_chunk"], **dict.fromkeys(grafo.CHAVES_NOVAS_BUSCA)}]
                                  + [{**d, **dict.fromkeys(grafo.CHAVES_NOVAS_BUSCA)} for d in rn["detalhes"]])))
checker.check("main() writes the --json through saida_json", "json.dumps(saida_json(estado)" in (ROOT / "rag/e3/grafo.py").read_text())
checker.finish()
