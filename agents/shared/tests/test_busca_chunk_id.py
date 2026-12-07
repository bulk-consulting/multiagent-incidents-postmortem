"""Test: the chunk_id that rag/busca.py adds to its results changes nothing else (results, order, columns). No LLM, no
database (a fake connection, agents/shared/tests/fake_busca_db.py, against the code of rag/busca.py before the change).

The chunk_id was added for the experimental context capture, removed in step 6 of the E7 refactor; rag/busca.py is out of
the refactor's scope and keeps it. Until step 6 these checks were in agents/shared/tests/test_context_trace.py.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_busca_chunk_id
"""
import json
import shutil

from agents.triage.tests.checks import Checker

checker = Checker()

print("rag/busca.py: chunk_id added without changing results, order or columns")
from agents.shared.tests import fake_busca_db  # noqa: E402
from agents.shared.tests.fake_busca_db import CHUNKS, FakeCursor, load  # noqa: E402

reference, busca = load()
old = reference.buscar("q", 3, 2, excluir=[])
new = busca.buscar("q", 3, 2, excluir=[])


def without_new_keys(results):
    out = json.loads(json.dumps(results))
    for r in out:
        for c in [r["melhor_chunk"], *r["detalhes"]]:
            c.pop("chunk_id", None)
            c.pop("conteudo_original", None)
    return out


checker.check("buscar: same results, order and values as before (ignoring the two new keys)", without_new_keys(new) == json.loads(json.dumps(old)))
checker.check("buscar: chunk_id and the original database content are there",
              new[0]["detalhes"][0]["chunk_id"] == "DAN-001-001" and new[0]["detalhes"][0]["conteudo_original"].startswith("Company: A"))
old_in = reference.buscar_no_post_mortem("DAN-001", "q", 2)
new_in = busca.buscar_no_post_mortem("DAN-001", "q", 2)
checker.check("buscar_no_post_mortem: same passages, with chunk_id",
              [{k: v for k, v in d.items() if k not in ("chunk_id", "conteudo_original")} for d in new_in] == old_in
              and [d["chunk_id"] for d in new_in] == ["DAN-001-001", "DAN-001-002"])


def select_list(sql):
    return sql.split("FROM", 1)[0]


checker.check("ETAPA1: the first 8 columns, DISTINCT ON, WHERE and ORDER BY are unchanged (chunk_id is the 9th)",
              select_list(busca.ETAPA1).replace(", c.chunk_id", "") == select_list(reference.ETAPA1)
              and busca.ETAPA1.split("FROM", 1)[1] == reference.ETAPA1.split("FROM", 1)[1])
checker.check("ETAPA2 and NO_POST_MORTEM: only the chunk_id column was added",
              busca.ETAPA2.replace(", chunk_id FROM", " FROM").replace(" AS pos, c.chunk_id", " AS pos") == reference.ETAPA2
              and busca.NO_POST_MORTEM.replace(" AS similaridade, chunk_id", " AS similaridade") == reference.NO_POST_MORTEM)
row = FakeCursor()
row.execute(busca.ETAPA1, {"q": None, "excluir": []})
checker.check("the benchmark still reads the similarity at r[7] (chunk_id at r[8])",
              row.rows[0][7] == 0.90 and row.rows[0][8] == "DAN-001-001")
shutil.rmtree(fake_busca_db.spec_dir, ignore_errors=True)

checker.finish()
