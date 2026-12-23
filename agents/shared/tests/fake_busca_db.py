"""A fake pgvector database for rag/search.py and the reference copy of busca.py before the chunk_id change
(fixtures/busca_reference_abb7221.py.txt). No database, no embedding model.

    reference, busca = load()   # both modules wired to the fake database
"""
import importlib.util
import tempfile
from pathlib import Path

ref_path = Path(__file__).parent / "fixtures" / "busca_reference_abb7221.py.txt"
spec_dir = Path(tempfile.mkdtemp())
(spec_dir / "rag").mkdir()
(spec_dir / "rag" / "busca_reference.py").write_text(ref_path.read_text())
spec = importlib.util.spec_from_file_location("busca_reference", spec_dir / "rag" / "busca_reference.py")
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)

CHUNKS = [  # (post_mortem_id, chunk_id, type, content, similarity)
    ("DAN-001", "DAN-001-000", "summary", "Summary one", 0.80), ("DAN-001", "DAN-001-001", "text", "Company: A | Title: T | Category: C\n\n## Root cause\nx", 0.90),
    ("DAN-001", "DAN-001-002", "text", "Company: A | Title: T | Category: C\n\nOther", 0.70),
    ("DAN-002", "DAN-002-000", "summary", "Summary two", 0.85), ("DAN-002", "DAN-002-001", "text", "Company: B | Title: U | Category: C\n\nBody", 0.60),
    ("DAN-003", "DAN-003-000", "summary", "Summary three", 0.90),
]


class FakeCursor:
    def __init__(self):
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        with_id = "chunk_id" in sql
        summaries = {c[0]: c[3] for c in CHUNKS if c[2] == "summary"}
        if "DISTINCT ON" in sql:  # ETAPA1: best chunk per post-mortem, ordered by id
            best = {}
            for c in CHUNKS:
                if c[0] in params.get("exclude", params.get("excluir")):
                    continue
                if c[0] not in best or c[4] > best[c[0]][4]:
                    best[c[0]] = c
            self.rows = [(pm, "Co", "Ti", "url", summaries.get(pm), c[2], c[3], c[4]) + ((c[1],) if with_id else ())
                         for pm, c in sorted(best.items())]
        elif "row_number()" in sql:  # ETAPA2
            rows = []
            for pm in params["docs"]:
                texts = sorted([c for c in CHUNKS if c[0] == pm and c[2] == "text"], key=lambda c: -c[4])[:params["n"]]
                rows += [(c[0], c[3], c[4]) + ((c[1],) if with_id else ()) for c in texts]
            self.rows = rows
        else:  # NO_POST_MORTEM
            texts = sorted([c for c in CHUNKS if c[0] == params["doc"] and c[2] == "text"], key=lambda c: -c[4])[:params["n"]]
            self.rows = [(c[3], c[4]) + ((c[1],) if with_id else ()) for c in texts]

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return FakeCursor()


def to_english(value):
    """Renames the Portuguese keys and values of the reference results to the names rag/search.py uses now."""
    keys = {"resumo": "summary", "melhor_chunk": "best_chunk", "tipo": "type", "secao": "section",
            "similaridade": "similarity", "detalhes": "passages", "conteudo_original": "original_content"}
    if isinstance(value, list):
        return [to_english(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {keys.get(k, k): to_english(v) for k, v in value.items()}
    if "type" in out:
        out["type"] = {"resumo": "summary", "texto": "text"}[out["type"]]
    return out


def load():
    """(reference busca of abb7221, current rag.search), both reading the fake database."""
    from rag import search
    reference.vetorizar = search.embed = lambda text: [0.0]
    for module in (reference, search):
        module.register_vector = lambda con: None
        module.psycopg.connect = lambda *a, **k: FakeConnection()
    return reference, search
