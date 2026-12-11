# E4 — Primeiro agente funcional

Os dois primeiros agentes implementados foram o **Triage** e o **Research**:

| Agente | O que faz | Ferramentas | Documentação |
|---|---|---|---|
| **Triage** | entende a mensagem do analista, pergunta o que falta e reconhece um incidente já em investigação | `list_investigations` | [agents/triage/README.md](../../agents/triage/README.md) |
| **Research** | busca post-mortems parecidos usando o pipeline RAG como ferramenta | `find_similar_incidents`, `search_inside_incidents` | [agents/research/README.md](../../agents/research/README.md) |

Cada README explica o papel do agente, as instruções, as ferramentas, a entrada, a saída e como testá-lo.
