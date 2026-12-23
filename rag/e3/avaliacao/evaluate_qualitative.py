"""
Qualitative evaluation of the RAG (deliverable 3.5). The questions, the report and its columns are in Portuguese, as
in the saved results.

Runs each question of rag/e3/avaliacao/perguntas.json through the pipeline (rag/e3/graph.py) and writes:
    rag/e3/avaliacao/resultados/<date-time>.json   everything the graph produced, for audit
    rag/e3/avaliacao/resultados/<date-time>.md     reading sheet with the automatic checks and blank columns for the
                                                   human grade

Automatic checks (they do not replace reading):
    retrieval   position of the expected incident among the retrieved ones (only the first 5 go to the prompt)
    citation    whether the answer cites the expected incident and whether it cites any ID outside the context
    evidence    the level declared by the model (forte / parcial / insuficiente)

Human grades, 0 to 2, per question:
    correctness  is the answer right according to the documents? (0 wrong/invented, 1 incomplete, 2 right)
    relevance    is the retrieved context useful to answer? (0 no, 1 partly, 2 yes)
    citation     do the cited sources support what was said? (0 no, 1 partly, 2 yes)

Usage (from the repository root, with pgvector running):
    python rag/e3/avaliacao/evaluate_qualitative.py [--parallel 3] [--ids q01,q12] [--passages 4] [--prompt v1|v2]

With Nemotron 3.5 super-vl each call takes ~10 s (with GPT-OSS-20B, until 11/17, it took about 2 minutes).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER.parent))
import graph  # noqa: E402
import llm  # noqa: E402
import prompts  # noqa: E402


def run_case(case: dict, n_docs: int, n_trechos: int, versao: str) -> dict:
    t = time.time()
    try:
        estado = graph.ask(case["pergunta"], n_docs, n_trechos, prompt_versao=versao)
        erro = None
    except Exception as e:  # records it and goes on to the other questions
        estado, erro = {}, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
    rec = [prompts.short_id(r["post_mortem_id"]) for r in estado.get("retrieved", [])]
    alvo = set(case["esperado"]) | set(case.get("aceitos", []))
    citados = estado.get("cited", [])
    pos = [rec.index(e) + 1 for e in case["esperado"] if e in rec]
    print(f"  {case['id']} finished in {time.time() - t:.0f}s" + (f" (ERROR: {erro.splitlines()[0]})" if erro else ""), flush=True)
    return {
        **case, "erro": erro, "segundos": round(time.time() - t, 1),
        "recuperados": [{"id": i, "similaridade": round(r["similarity"], 3), "titulo": f"{r['company']} — {r['title']}"}
                        for i, r in zip(rec, estado.get("retrieved", []))],
        "resposta": estado.get("answer"), "citados": citados, "invalidos": estado.get("invalid", []),
        "tentativas": estado.get("attempts"), "uso": estado.get("usage", []),
        "auto": {
            "posicoes_esperado": pos,
            "esperado_no_contexto": bool(alvo & set(rec)) if alvo else None,
            "cita_esperado": bool(alvo & set(citados)) if alvo else None,
            "cita_fora_do_contexto": bool(estado.get("invalid")),
            "evidencia": (estado.get("answer") or {}).get("evidencia"),
        },
    }


def _yes_no(v) -> str:
    return "—" if v is None else ("sim" if v else "não")


def report(res: list[dict], meta: dict) -> str:
    L = [f"# Avaliação qualitativa do RAG — {meta['quando']}", "",
         f"Modelo: `{meta['modelo']}` · prompt `{meta['prompt']}` · {meta['n_docs']} incidentes × {meta['n_trechos']} trechos no contexto", "",
         "## Resumo das checagens automáticas", "",
         "| id | tipo | esperado | posição na busca | no contexto | cita o esperado | cita ID fora | evidência | tempo |",
         "|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        a = r["auto"]
        L.append(f"| {r['id']} | {r['tipo']} | {', '.join(r['esperado']) or '(nenhum)'} | "
                 f"{', '.join(map(str, a['posicoes_esperado'])) or '—'} | {_yes_no(a['esperado_no_contexto'])} | "
                 f"{_yes_no(a['cita_esperado'])} | {_yes_no(a['cita_fora_do_contexto'])} | {a['evidencia'] or 'erro'} | {r['segundos']:.0f}s |")
    L += ["", "## Notas humanas (0–2)", "",
          "Preencher depois de ler cada resposta abaixo. Critérios no início de `evaluate_qualitative.py`.", "",
          "| id | correção | relevância do contexto | citação | comentário |", "|---|---|---|---|---|"]
    L += [f"| {r['id']} |  |  |  |  |" for r in res]
    L += ["", "## Respostas", ""]
    for r in res:
        L += [f"### {r['id']} ({r['tipo']})", "", f"**Pergunta:** {r['pergunta']}", "",
              f"**Esperado:** {', '.join(r['esperado']) or 'nenhum (fora do corpus)'}"
              + (f" · também aceito: {', '.join(r['aceitos'])}" if r.get("aceitos") else ""), ""]
        if r.get("observacao"):
            L += [f"*{r['observacao']}*", ""]
        L += ["**Recuperados:** " + "; ".join(f"{x['id']} ({x['similaridade']})" for x in r["recuperados"]), ""]
        if r["erro"]:
            L += ["**ERRO:**", "", "```", r["erro"].strip(), "```", ""]
            continue
        L += ["**Resposta:**", ""] + [f"> {linha}" if linha else ">" for linha in r["resposta"]["resposta"].splitlines()] + [""]
        L += [f"evidência declarada: **{r['resposta']['evidencia']}** · citados: {', '.join(r['citados']) or '—'}"
              + (f" · **fora do contexto: {', '.join(r['invalidos'])}**" if r["invalidos"] else "")
              + f" · tentativas: {r['tentativas']}", ""]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--ids", help="only these questions, comma separated (e.g. q01,q12)")
    ap.add_argument("--docs", type=int, default=5)
    ap.add_argument("--passages", type=int, default=2)
    ap.add_argument("--prompt", choices=sorted(prompts.SYSTEMS), default=prompts.VERSION, help="version of the system prompt")
    a = ap.parse_args()

    cases = json.loads((FOLDER / "perguntas.json").read_text(encoding="utf-8"))["perguntas"]
    if a.ids:
        cases = [c for c in cases if c["id"] in a.ids.split(",")]
    print(f"loading the embedding model and running {len(cases)} questions ({a.parallel} in parallel)...", flush=True)
    graph.load_search().embed("warm-up")  # loads the model once, before the threads
    with ThreadPoolExecutor(a.parallel) as ex:
        res = list(ex.map(lambda c: run_case(c, a.docs, a.passages, a.prompt), cases))

    quando = datetime.now().strftime("%Y-%m-%d_%H%M")
    meta = {"quando": quando, "modelo": llm.MODEL, "prompt": a.prompt, "n_docs": a.docs, "n_trechos": a.passages}
    saida = FOLDER / "resultados"
    saida.mkdir(exist_ok=True)
    (saida / f"{quando}.json").write_text(json.dumps({"meta": meta, "resultados": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    (saida / f"{quando}.md").write_text(report(res, meta), encoding="utf-8")
    print(f"\nsaved to {saida / quando}.json e .md")


if __name__ == "__main__":
    main()
