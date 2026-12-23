"""
Two-step search in the ingestion database (tables post_mortems and chunk, see datasets/db/schema.sql).

Step 1: compares the question with all chunks (summary and text) and ranks the post-mortems by the best chunk of
        each one. Returns n_docs distinct post-mortems, each with its summary (the summary chunk, which is the
        summary of the danluu catalog).
Step 2: inside those post-mortems, compares the question only with the text chunks and returns the n_passages most
        similar ones of each (details and literal evidence for the prompt).

The question becomes a vector with the same model and the same instruction as datasets/danluu-ingestion/scripts/
search.py (Qwen3-Embedding-0.6B). The one-step search of that script returns loose chunks, which can all come from
the same post-mortem; the RAG prompt needs distinct post-mortems.

Connection: DATABASE_URL in the .env at the repository root.

Usage (from the repository root):
    python rag/search.py "text of the question" [--docs 5] [--passages 2]
"""
from __future__ import annotations

import argparse
import os
import re
import threading
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

MODEL = "Qwen/Qwen3-Embedding-0.6B"
QUERY_PREFIX = ("Instruct: Given a description of a production incident, retrieve post-mortem passages "
                "about similar incidents\nQuery: ")

STEP1 = """
SELECT DISTINCT ON (c.post_mortem_id) c.post_mortem_id, p.company, p.title, p.source_url, s.content AS summary,
       c.chunk_type, c.content, 1 - (c.embedding <=> %(q)s) AS similarity, c.chunk_id
FROM chunk c
JOIN post_mortems p USING (post_mortem_id)
LEFT JOIN chunk s ON s.post_mortem_id = c.post_mortem_id AND s.chunk_type = 'summary'
WHERE NOT (c.post_mortem_id = ANY(%(exclude)s))
ORDER BY c.post_mortem_id, c.embedding <=> %(q)s
"""

# Text passages of one post-mortem only, from the most to the least similar to the query (used by the Research RAG
# agent to look for the cause and the fix inside a post-mortem it has already found).
IN_POST_MORTEM = """
SELECT content, 1 - (embedding <=> %(q)s) AS similarity, chunk_id
FROM chunk
WHERE chunk_type = 'text' AND post_mortem_id = %(doc)s
ORDER BY embedding <=> %(q)s
LIMIT %(n)s
"""

STEP2 = """
SELECT post_mortem_id, content, similarity, chunk_id FROM (
    SELECT c.post_mortem_id, c.content, 1 - (c.embedding <=> %(q)s) AS similarity,
           row_number() OVER (PARTITION BY c.post_mortem_id ORDER BY c.embedding <=> %(q)s) AS pos, c.chunk_id
    FROM chunk c
    WHERE c.chunk_type = 'text' AND c.post_mortem_id = ANY(%(docs)s)
) t WHERE pos <= %(n)s
ORDER BY post_mortem_id, similarity DESC
"""

# chunk_id (the last column of the three queries, so the others do not move) identifies the delivered chunk. The
# returned dictionaries have the keys "chunk_id" and "original_content" (the database text before
# _section_and_text); the agents do not use them.

# Text chunks start with "Company: ... | Title: ... | Category: ...". In the prompt, the incident block already shows
# company and title, so the header is removed from the passage.
HEADER = re.compile(r"\ACompany: [^\n]*\n+")

_model = None
# One embedding at a time: with several threads calling the model on the GPU at the same time, encode sometimes
# fails with "expected mat1 and mat2 to have the same dtype" (float x BFloat16).
_lock = threading.Lock()


def search(question: str, n_docs: int = 5, n_passages: int = 2, exclude: list[str] | None = None) -> list[dict]:
    """Two-step search. `exclude`: IDs of post-mortems that must not come back (for example, already seen)."""
    q = embed(question)
    with psycopg.connect(os.environ["DATABASE_URL"]) as con:
        register_vector(con)
        with con.cursor() as cur:
            cur.execute(STEP1, {"q": q, "exclude": list(exclude or [])})
            step1 = sorted(cur.fetchall(), key=lambda r: -r[7])[:n_docs]
            docs = [r[0] for r in step1]
            cur.execute(STEP2, {"q": q, "docs": docs, "n": n_passages})
            passages: dict[str, list] = {}
            for post_mortem_id, content, similarity, chunk_id in cur.fetchall():
                section, text = _section_and_text(content)
                passages.setdefault(post_mortem_id, []).append(
                    {"section": section, "content": text, "similarity": float(similarity),
                     "chunk_id": chunk_id, "original_content": content})
    results = []
    for post_mortem_id, company, title, url, summary, chunk_type, content, similarity, chunk_id in step1:
        section, text = _section_and_text(content)
        results.append({"post_mortem_id": post_mortem_id, "company": company, "title": title, "url": url,
                        "summary": summary,
                        "best_chunk": {"type": "summary" if chunk_type == "summary" else "text", "section": section,
                                       "content": text, "chunk_id": chunk_id, "original_content": content},
                        "similarity": float(similarity), "passages": passages.get(post_mortem_id, [])})
    return results


def search_in_post_mortem(post_mortem_id: str, query: str, n: int = 2) -> list[dict]:
    """The n passages of post_mortem_id most similar to the query (same format as "passages")."""
    q = embed(query)
    with psycopg.connect(os.environ["DATABASE_URL"]) as con:
        register_vector(con)
        with con.cursor() as cur:
            cur.execute(IN_POST_MORTEM, {"q": q, "doc": post_mortem_id, "n": n})
            rows = cur.fetchall()
    results = []
    for content, similarity, chunk_id in rows:
        section, text = _section_and_text(content)
        results.append({"section": section, "content": text, "similarity": float(similarity), "chunk_id": chunk_id,
                        "original_content": content})
    return results


def embed(question: str) -> np.ndarray:
    """The vector of a question."""
    with _lock:
        return _embed(question)


def _embed(question: str) -> np.ndarray:
    global _model
    if _model is None:
        import torch
        from sentence_transformers import SentenceTransformer
        kwargs = {} if torch.cuda.is_available() else {"model_kwargs": {"dtype": torch.float32}}
        _model = SentenceTransformer(MODEL, **kwargs)
        _model.max_seq_length = 1024
    return _model.encode(QUERY_PREFIX + question, normalize_embeddings=True).astype(np.float32)


def _section_and_text(content: str) -> tuple[str, str]:
    """Removes the header and, if the passage starts with a title ("## Root cause"), uses it as the section."""
    text = HEADER.sub("", content, count=1).strip()
    first_line = text.split("\n", 1)[0]
    section = first_line.lstrip("#").strip() if first_line.startswith("#") else ""
    return section, text


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question", nargs="+")
    ap.add_argument("--docs", type=int, default=5)
    ap.add_argument("--passages", type=int, default=2)
    a = ap.parse_args()
    for k, r in enumerate(search(" ".join(a.question), a.docs, a.passages), 1):
        print(f"{k}. {r['post_mortem_id']}  {r['similarity']:.3f}  {r['company']} — {r['title']}")
        if r["summary"]:
            print(f"   summary: {r['summary'][:160]}")
        best = r["best_chunk"]
        section = f" [{best['section']}]" if best["type"] == "text" and best["section"] else ""
        print(f"   found by the {best['type']}{section}")
        for p in r["passages"]:
            print(f"   text [{p['section'] or '—'}] {p['similarity']:.3f}: {p['content'][:150].replace(chr(10), ' ')}")
        print()


if __name__ == "__main__":
    main()
