"""Test: the chunk_id that rag/search.py adds to its results changes nothing else (results, order, columns). No LLM, no
database (a fake connection, agents/shared/tests/fake_busca_db.py, against the code of rag/search.py before the change).

The chunk_id was added for the experimental context capture, removed in step 6 of the E7 refactor; rag/search.py is out of
the refactor's scope and keeps it. Until step 6 these checks were in agents/shared/tests/test_context_trace.py.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_busca_chunk_id
"""
import json
import shutil

from agents.triage.tests.checks import Checker

checker = Checker()

print("rag/search.py: chunk_id added without changing results, order or columns")
from agents.shared.tests import fake_busca_db  # noqa: E402
from agents.shared.tests.fake_busca_db import FakeCursor, load, to_english  # noqa: E402

reference, search = load()
old = reference.buscar("q", 3, 2, excluir=[])
new = search.search("q", 3, 2, exclude=[])


def without_new_keys(results):
    out = json.loads(json.dumps(results))
    for r in out:
        for c in [r["best_chunk"], *r["passages"]]:
            c.pop("chunk_id", None)
            c.pop("original_content", None)
    return out


checker.check("search: same results, order and values as before (ignoring the two new keys)",
              without_new_keys(new) == json.loads(json.dumps(to_english(old))))
checker.check("search: chunk_id and the original database content are there",
              new[0]["passages"][0]["chunk_id"] == "DAN-001-001"
              and new[0]["passages"][0]["original_content"].startswith("Company: A"))
old_in = to_english(reference.buscar_no_post_mortem("DAN-001", "q", 2))
new_in = search.search_in_post_mortem("DAN-001", "q", 2)
checker.check("search_in_post_mortem: same passages, with chunk_id",
              [{k: v for k, v in d.items() if k not in ("chunk_id", "original_content")} for d in new_in] == old_in
              and [d["chunk_id"] for d in new_in] == ["DAN-001-001", "DAN-001-002"])


def select_list(sql):
    return sql.split("FROM", 1)[0]


def english_sql(sql):
    """The reference SQL with the column aliases and parameter names used now."""
    return sql.replace("AS resumo", "AS summary").replace("similaridade", "similarity").replace("(excluir)", "(exclude)")


checker.check("STEP1: the first 8 columns, DISTINCT ON, WHERE and ORDER BY are unchanged (chunk_id is the 9th)",
              select_list(search.STEP1).replace(", c.chunk_id", "") == select_list(english_sql(reference.ETAPA1))
              and search.STEP1.split("FROM", 1)[1] == english_sql(reference.ETAPA1).split("FROM", 1)[1])
checker.check("STEP2 and IN_POST_MORTEM: only the chunk_id column was added",
              search.STEP2.replace(", chunk_id FROM", " FROM").replace(" AS pos, c.chunk_id", " AS pos")
              == english_sql(reference.ETAPA2)
              and search.IN_POST_MORTEM.replace(" AS similarity, chunk_id", " AS similarity")
              == english_sql(reference.NO_POST_MORTEM))
row = FakeCursor()
row.execute(search.STEP1, {"q": None, "exclude": []})
checker.check("the benchmark still reads the similarity at r[7] (chunk_id at r[8])",
              row.rows[0][7] == 0.90 and row.rows[0][8] == "DAN-001-001")
shutil.rmtree(fake_busca_db.spec_dir, ignore_errors=True)

checker.finish()
