"""Test: does GPT-OSS-20B on NIM call tools by itself (tool_choice="auto")? Historical experiment; the text sent to
the model, the questions and the report are in Portuguese, as in the saved results.

Question this test answered before the agents stage: if the model may CHOOSE between searching, answering or
registering, does it (1) call the search when it should, (2) pass valid arguments, (3) finish by registering the answer
with the tool, and (4) cite only IDs that came from the searches?

In the tests of 2026-11-09 the model only returned structured output reliably with the tool MANDATORY. Here it is free,
as an agent would be.

Setup (hand made loop in LangGraph, using ChatNVIDIA from langchain-nvidia-ai-endpoints):

    START -> agent -(asked for a tool)-> tools -(registered)-> END
               ^                           |
               +----(searched: go back)----+
    agent -(answered in text, without a tool)-> END   (counts as a failure)

Tools offered to the model:
    buscar_incidentes(consulta)   -> runs rag/search.py (5 incidents, 2 passages)
    registrar_resposta(...)       -> same schema of the E3 pipeline (answer, IDs, evidence)

Usage (needs Docker with Postgres running and NVIDIA_API_KEY in .env):
    python rag/e3/experimentos/auto_tool_test.py
    python rag/e3/experimentos/auto_tool_test.py --questions q07,q12
    python rag/e3/experimentos/auto_tool_test.py --model openai/gpt-oss-120b

Each call to the free NIM takes ~2 min; with 4 questions and 2 to 3 calls each, expect 20 to 30 min.
The result goes to rag/e3/experimentos/resultados/tool_auto_<date>.json and .md.
"""
from __future__ import annotations

import argparse
import json
import operator
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from dotenv import dotenv_values
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_nvidia_ai_endpoints import ChatNVIDIA
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import RetryPolicy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rag" / "e3"))
import graph  # noqa: E402  (reuses load_search() and normalize())
import prompts  # noqa: E402

DEFAULT_QUESTIONS = ["q07", "q08", "q10", "q12"]  # hard symptom x2, failing search, outside the corpus
MAX_SEARCHES = 3
ID_RE = re.compile(r"\bDAN-\d{3}\b")
OUTPUT_DIR = ROOT / "rag" / "e3" / "experimentos" / "resultados"

# --- tools (schemas in the OpenAI format, as in llm.py) --------------------------------

SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "buscar_incidentes",
        "description": ("Busca no histórico de postmortems os 5 incidentes mais parecidos com a consulta "
                        "e devolve o resumo e trechos de cada um, com o ID [DAN-123]. Pode ser chamada "
                        f"mais de uma vez com termos diferentes (no máximo {MAX_SEARCHES} vezes)."),
        "parameters": {
            "type": "object",
            "properties": {"consulta": {"type": "string",
                                        "description": "Texto da busca: sintomas, componentes, causa ou nome do serviço."}},
            "required": ["consulta"],
            "additionalProperties": False,
        },
    },
}
REGISTER_TOOL = {
    "type": "function",
    "function": {"name": prompts.TOOL_NAME, "description": prompts.TOOL_DESCRIPTION,
                 "parameters": prompts.ANSWER_SCHEMA},
}
TOOL_NAMES = {"buscar_incidentes", prompts.TOOL_NAME}


def fixed_name(nome: str) -> str:
    """GPT-OSS sometimes leaks the channel of the harmony format into the tool name:
    'registrar_resposta<|channel|>commentary', 'buscar_incidentescommentary'.
    If the name starts with a known tool name, that name is used."""
    if nome in TOOL_NAMES:
        return nome
    for conhecido in sorted(TOOL_NAMES, key=len, reverse=True):
        if nome.startswith(conhecido):
            return conhecido
    return nome


def fix_names(msg: AIMessage) -> int:
    """Fixes the names in msg.tool_calls and in the raw tool_calls (additional_kwargs), which is what ChatNVIDIA
    sends back to NIM in the history. Returns how many names were fixed."""
    n = 0
    for c in msg.tool_calls:
        novo = fixed_name(c["name"])
        if novo != c["name"]:
            c["name"], n = novo, n + 1
    for c in msg.additional_kwargs.get("tool_calls", []):
        f = c.get("function", {})
        if "name" in f:
            f["name"] = fixed_name(f["name"])
    return n

# Same rules as v2, but the context now comes from the searches the model itself makes.
_regras = prompts.SYSTEM_V2.split("Regras:", 1)[1].split("Ao terminar", 1)[0].strip()
SYSTEM = f"""Você é um assistente de análise de incidentes de produção para times de SRE.
Você recebe uma pergunta e tem acesso a uma base histórica de postmortems públicos pela ferramenta \
buscar_incidentes. O CONTEXTO, nas regras abaixo, é o texto devolvido pelas suas buscas. Cada incidente \
tem um ID no formato [DAN-123].

Como trabalhar:
- Antes de responder, busque com buscar_incidentes. Se o resultado não trouxer o que a pergunta pede, \
pode buscar de novo com outros termos (no máximo {MAX_SEARCHES} buscas).
- Ao terminar, registre a resposta com a ferramenta {prompts.TOOL_NAME}. Não responda só em texto.

Regras:
{_regras}"""


class State(MessagesState):
    pergunta: str
    buscas: Annotated[list[dict], operator.add]       # {"consulta", "ids", "segundos"}
    chamadas_llm: Annotated[list[dict], operator.add]  # {"segundos", "tool_calls", "invalidas", "texto"}
    final: dict


def build_graph(modelo: str, chave: str, base_url: str, espera_inicial: float = 15.0, fix: bool = False):
    llm = ChatNVIDIA(model=modelo, api_key=chave, base_url=base_url, temperature=1.0,
                     max_completion_tokens=2048, timeout=300)
    llm_with_tools = llm.bind_tools([SEARCH_TOOL, REGISTER_TOOL], tool_choice="auto")

    def agent(estado: State) -> dict:
        t = time.time()
        msg = llm_with_tools.invoke([SystemMessage(SYSTEM)] + estado["messages"])
        info = {"segundos": round(time.time() - t, 1),
                "tool_calls": [{"nome": c["name"], "args": c["args"]} for c in msg.tool_calls],
                "invalidas": [{"nome": c.get("name"), "args": c.get("args"), "erro": c.get("error")}
                              for c in msg.invalid_tool_calls],
                "texto": (msg.content or "")[:500] if isinstance(msg.content, str) else str(msg.content)[:500]}
        info["nomes_corrigidos"] = fix_names(msg) if fix else 0  # info keeps the original name
        print(f"[agent] {info['segundos']}s · tools: {[c['nome'] for c in info['tool_calls']] or 'none'}"
              + (f" · {len(info['invalidas'])} malformed call(s)" if info["invalidas"] else "")
              + (f" · {info['nomes_corrigidos']} name(s) fixed" if info["nomes_corrigidos"] else ""), flush=True)
        return {"messages": [msg], "chamadas_llm": [info]}

    def run_tools(estado: State) -> dict:
        ultima: AIMessage = estado["messages"][-1]
        saidas, buscas, final = [], [], None
        feitas = len(estado.get("buscas", []))
        for c in ultima.tool_calls:
            if c["name"] == "buscar_incidentes":
                consulta = str(c["args"].get("consulta", "")).strip()
                if feitas + len(buscas) >= MAX_SEARCHES:
                    texto = f"Limite de {MAX_SEARCHES} buscas atingido. Registre a resposta com o que já encontrou."
                elif not consulta:
                    texto = "Consulta vazia. Informe o texto da busca."
                else:
                    t = time.time()
                    rec = graph.load_search().search(consulta, 5, 2)
                    ids = [prompts.short_id(r["post_mortem_id"]) for r in rec]
                    buscas.append({"consulta": consulta, "ids": ids, "segundos": round(time.time() - t, 1)})
                    print(f"[search] {consulta!r} -> {ids}", flush=True)
                    texto = prompts.build_context(rec)
                saidas.append(ToolMessage(texto, tool_call_id=c["id"]))
            elif c["name"] == prompts.TOOL_NAME:
                final = graph.normalize(c["args"])
                saidas.append(ToolMessage("Resposta registrada.", tool_call_id=c["id"]))
            else:
                saidas.append(ToolMessage(f"Ferramenta desconhecida: {c['name']}", tool_call_id=c["id"]))
        out = {"messages": saidas, "buscas": buscas}
        if final is not None:
            out["final"] = final
        return out

    def after_agent(estado: State) -> Literal["tools", "__end__"]:
        return "tools" if estado["messages"][-1].tool_calls else END

    def after_tools(estado: State) -> Literal["agent", "__end__"]:
        return END if estado.get("final") else "agent"

    g = StateGraph(State)
    g.add_node("agent", agent, retry_policy=RetryPolicy(max_attempts=3, initial_interval=espera_inicial,
                                                          backoff_factor=2.0, jitter=True))
    g.add_node("tools", run_tools)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", after_agent, ["tools", END])
    g.add_conditional_edges("tools", after_tools, ["agent", END])
    return g.compile()


def evaluate(q: dict, estado: dict, erro: str | None, segundos: float) -> dict:
    buscas = estado.get("buscas", [])
    chamadas = estado.get("chamadas_llm", [])
    final = estado.get("final")
    recuperados = {i for b in buscas for i in b["ids"]}
    citados = sorted(set(final.get("incidentes_citados", [])) | set(ID_RE.findall(final.get("resposta", "")))) if final else []
    esperado = q.get("esperado", [])
    if final:
        termino = "registrou" + (" (com erro depois)" if erro else "")
    elif erro:
        termino = "erro"
    elif chamadas and not chamadas[-1]["tool_calls"]:
        termino = "texto_sem_ferramenta"
    else:
        termino = "parou_sem_registrar"
    return {
        "id": q["id"], "tipo": q.get("tipo"), "pergunta": q["pergunta"], "esperado": esperado,
        "termino": termino, "erro": erro, "segundos": round(segundos, 1),
        "chamou_busca": bool(buscas), "n_buscas": len(buscas), "consultas": [b["consulta"] for b in buscas],
        "chamadas_llm": len(chamadas),
        # JSON inválido (invalid_tool_calls) + nome de ferramenta que não existe (ex.: "registrar_resposta<|channel|>commentary")
        "chamadas_malformadas": sum(len(c["invalidas"]) + sum(t["nome"] not in TOOL_NAMES for t in c["tool_calls"])
                                    for c in chamadas),
        "esperado_recuperado": any(e in recuperados for e in esperado) if esperado else None,
        "cita_esperado": any(e in citados for e in esperado) if esperado else None,
        "citados": citados, "fora_das_buscas": [c for c in citados if c not in recuperados],
        "evidencia": final.get("evidencia") if final else None,
        "resposta": final.get("resposta") if final else (chamadas[-1]["texto"] if chamadas else None),
        "detalhe": {"buscas": buscas, "chamadas_llm": chamadas},
    }


def report_md(meta: dict, res: list[dict]) -> str:
    s = lambda b: "sim" if b else ("—" if b is None else "não")  # noqa: E731
    linhas = [f"# Teste tool_choice=auto — {meta['data']}", "",
              f"Modelo: `{meta['modelo']}` · máximo de {MAX_SEARCHES} buscas · temperatura 1,0 · "
              f"correção de nomes: {'sim' if meta.get('corrigir_nomes') else 'não'}", "",
              "| pergunta | término | buscas | chamadas ao LLM | malformadas | esperado recuperado | cita esperado | fora das buscas | evidência | tempo |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        linhas.append(f"| {r['id']} ({r['tipo']}) | {r['termino']} | {r['n_buscas']} | {r['chamadas_llm']} | {r['chamadas_malformadas']} | "
                      f"{s(r['esperado_recuperado'])} | {s(r['cita_esperado'])} | {', '.join(r['fora_das_buscas']) or '—'} | "
                      f"{r['evidencia'] or '—'} | {r['segundos']}s |")
    linhas += ["", "## Detalhe", ""]
    for r in res:
        linhas += [f"### {r['id']} — {r['termino']}", "", f"**Pergunta:** {r['pergunta']}", ""]
        for i, b in enumerate(r["detalhe"]["buscas"], 1):
            linhas.append(f"- busca {i}: `{b['consulta']}` → {', '.join(b['ids'])}")
        if r["erro"]:
            linhas.append(f"- erro: `{r['erro']}`")
        linhas += ["", f"**Resposta** (evidência: {r['evidencia'] or '—'}):", "", (r["resposta"] or "(vazia)"), ""]
    return "\n".join(linhas)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--questions", default=",".join(DEFAULT_QUESTIONS), help="comma separated IDs (default: %(default)s)")
    ap.add_argument("--model", default=None, help="default: LLM_MODEL from .env or openai/gpt-oss-20b")
    ap.add_argument("--fix-names", action="store_true",
                    help="fixes tool names with the leaked harmony channel (e.g. registrar_resposta<|channel|>commentary)")
    a = ap.parse_args()

    env = dotenv_values(ROOT / ".env")
    chave = env.get("NVIDIA_API_KEY")
    if not chave:
        sys.exit(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")
    modelo = a.model or env.get("LLM_MODEL", "openai/gpt-oss-20b")
    base_url = env.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")

    todas = {q["id"]: q for q in json.loads((ROOT / "rag" / "e3" / "avaliacao" / "perguntas.json").read_text(encoding="utf-8"))["perguntas"]}
    ids = [i.strip() for i in a.questions.split(",") if i.strip()]
    faltando = [i for i in ids if i not in todas]
    if faltando:
        sys.exit(f"questions that do not exist: {faltando}")

    g = build_graph(modelo, chave, base_url, fix=a.fix_names)
    resultados = []
    for i in ids:
        q = todas[i]
        print(f"\n=== {i} ({q.get('tipo')}): {q['pergunta']}", flush=True)
        estado, erro, t = {}, None, time.time()
        try:
            for parte in g.stream({"pergunta": q["pergunta"], "messages": [HumanMessage(q["pergunta"])]},
                                  stream_mode="values", config={"recursion_limit": 30}):
                estado = parte
        except Exception as e:  # records it and goes on to the next question
            erro = f"{type(e).__name__}: {str(e)[:300]}"
            print(f"[error] {erro}", flush=True)
        r = evaluate(q, estado, erro, time.time() - t)
        resultados.append(r)
        print(f"--> outcome: {r['termino']} · searches: {r['n_buscas']} · cites expected: {r['cita_esperado']} · "
              f"outside the searches: {r['fora_das_buscas'] or 'none'}", flush=True)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data = datetime.now().strftime("%Y-%m-%d_%H%M")
    meta = {"data": data, "modelo": modelo, "max_buscas": MAX_SEARCHES, "perguntas": ids,
            "corrigir_nomes": a.fix_names}
    (OUTPUT_DIR / f"tool_auto_{data}.json").write_text(json.dumps({"meta": meta, "resultados": resultados},
                                                             ensure_ascii=False, indent=2), encoding="utf-8")
    (OUTPUT_DIR / f"tool_auto_{data}.md").write_text(report_md(meta, resultados), encoding="utf-8")
    print(f"\nresult saved to {OUTPUT_DIR / f'tool_auto_{data}.md'}")


if __name__ == "__main__":
    main()
