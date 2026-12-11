# E5 — Sistema multiagente orquestrado

Quatro agentes (Triage, Research, Diagnosis e Reporting) trabalham em sequência sobre um estado compartilhado. Quem decide
o próximo passo é o grafo (LangGraph), em código.

![Grafo principal](e5_grafo_principal.svg)

| O que você procura | Onde |
|---|---|
| Como o grafo funciona e como rodar a demonstração | [agents/orchestration/README.md](../../agents/orchestration/README.md) |
| Cada agente em detalhe | [Triage](../../agents/triage/README.md), [Research](../../agents/research/README.md), [Diagnosis](../../agents/diagnosis/README.md), [Reporting](../../agents/reporting/README.md) |
| Contrato do estado e formatos entre agentes | [E5_Estado_e_Formatos.md](E5_Estado_e_Formatos.md) |
| Registros de experimentos: planos, protocolos e benchmarks | [experiments/](experiments/) |
