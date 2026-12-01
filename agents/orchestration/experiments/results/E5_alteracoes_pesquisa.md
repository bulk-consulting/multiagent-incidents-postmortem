# E5 — Alterações experimentais do prompt do Agente Pesquisa (registro)

Este é o registro das diferenças entre cada configuração do plano de skills e o prompt legado (configuração A,
`agents/research/prompts.py`, `SYSTEM_PROMPT`, 1.968 caracteres, SHA-256 `2f098a6b…`). O plano exige que nenhuma
diferença passe sem registro (`docs/E5_Orchestrated_Multi_Agent_System/E5_Agent_Skills_Implementation_Plan.md`,
seção 14.1).

## Configuração B — `modular_all`

**Nenhuma diferença.** `BASE_HEAD` + as três skills + `BASE_TAIL` reproduzem o legado byte a byte. A equivalência é
verificada sem LLM por `agents/research/tests/test_skills.py` e `test_prompt_modes.py`. Por isso, B não precisa
rodar com o modelo.

## Configuração C — `conditional` (01/12/2026)

O código escolhe as skills antes de cada chamada ao modelo (`prompts.select_skills`). O texto das skills, o
`BASE_HEAD` e o `BASE_TAIL` são os mesmos de B. A única mudança é **quais passos entram**.

| Etapa | Há incidentes para avaliar? | Skills | Passos presentes | Caracteres (legado: 1.968) |
|---|---|---|---|---|
| 1ª rodada | não | `incident-search` | 1 | 1.576 (−392) |
| 1ª rodada | sim | `incident-search`, `incident-selection` | 1–4 | 1.931 (−37) |
| refinamento | não | `incident-search`, `research-refinement` | 1, 5 | 1.613 (−355) |
| refinamento | sim | as três | 1–5 | 1.968 (igual ao legado) |

Diferenças conhecidas, mantidas de propósito, para medir só o efeito da seleção de contexto:

1. **Lacunas na numeração.** Os passos mantêm o número original. A 1ª chamada mostra só o "1."; um refinamento sem
   candidatos mostra "1." e "5.". As skills não foram renumeradas.
2. **O `BASE_HEAD` continua igual.** Ele ainda diz "Sometimes you also receive a REQUEST" e descreve as duas
   ferramentas, mesmo quando a skill do pedido ou a da seleção não está presente.
3. **A regra "Queries in search style…" continua no `BASE_TAIL`**, presente em todas as etapas, e não dentro de
   `incident-search`.
4. **O que conta como incidente para avaliar:** os `refinement_candidates` da rodada ou pelo menos um incidente
   devolvido por `find_similar_incidents`. Uma busca vazia ou com erro não conta (`agent._has_candidates`).
5. **A etapa vem do `run_agent`:** é refinamento sempre que há o estado da rodada anterior (`previous`), mesmo que
   essa rodada não tenha achado nada ou que a busca de refinamento não traga nada novo.

**O que esperar de cada experimento:**
- **`run_research_scenarios.py`:** só roda 1ª rodada. Em C, a 1ª chamada perde os passos 2–5 (~390 caracteres,
  ~100 tokens pela estimativa de ~3,6 caracteres por token do baseline), e as chamadas seguintes perdem só o passo
  5 (37 caracteres). A `research-refinement` nunca entra nesse experimento.
- **`run_diagnosis_cases.py --loop`:** é o único que exercita o refinamento (rodadas 2 e 3).

A diferença de tokens esperada é pequena diante dos ~5,1 mil tokens por rodada do baseline. O que se mede em C é se
a seleção muda o comportamento do agente (consultas, aprofundamento, buscas repetidas), não a economia.
