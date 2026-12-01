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

## Configuração D — `conditional_procedural` (01/12/2026)

A seleção é a mesma de C (`prompts.select_skills`), assim como o `BASE_HEAD` e o `BASE_TAIL`. **Muda só o texto das
três skills**, que fica numa pasta separada (`agents/research/skills_procedural/`), com os mesmos nomes lógicos. As
skills de C (`agents/research/skills/`) ficaram intactas.

| Etapa | Há incidentes para avaliar? | Skills | C (caracteres) | D (caracteres) | D − C | ≈ tokens a mais |
|---|---|---|---|---|---|---|
| 1ª rodada | não | `incident-search` | 1.576 | 3.069 | +1.493 | ~355 |
| 1ª rodada | sim | `incident-search`, `incident-selection` | 1.931 | 4.961 | +3.030 | ~720 |
| refinamento | não | `incident-search`, `research-refinement` | 1.613 | 4.556 | +2.943 | ~700 |
| refinamento | sim | as três | 1.968 | 6.448 | +4.480 | ~1.070 |

Os tokens são estimados a ~4,2 caracteres por token, a razão medida na comparação A × C. Numa rodada típica da
Pesquisa isolada (1ª chamada sem candidatos e 2ª com candidatos), D deve acrescentar ~1.080 tokens de entrada aos
~5,0 mil de C, cerca de 20%. Esse aumento será medido nos experimentos.

O que muda em relação a C:
1. **Cada skill é autocontida:** começa com um título próprio e numera os passos de 1 a n. Não há lacunas de
   numeração nem referências a passos de outra skill. Em D, o `BASE_HEAD` ("How to work:") é seguido de uma linha
   em branco antes da primeira skill.
2. **`incident-search`** (227 → 1.720 caracteres):
   - extrair componente, sintomas que discriminam (inclusive o que continua funcionando), gatilho e dependências;
   - separar o que a descrição dá como observado (erros, horários, mudanças confirmadas) das causas só suspeitas;
   - 2 consultas complementares;
   - termo técnico equivalente quando a descrição parafraseia;
   - evitar termos genéricos e não amarrar todas as consultas a uma causa suposta;
   - usar as consultas para ângulos que a busca automática pela descrição pode perder;
   - buscar no máximo duas vezes antes de aprofundar.
3. **`incident-selection`** (355 → 1.892 caracteres):
   - ler todos os incidentes listados (a ordem em que aparecem não garante relevância para o diagnóstico);
   - checklist: componente, gatilho, sintomas, mecanismo, sequência, contradições, lacunas;
   - informação ausente não é contradição;
   - até 3 incidentes complementares numa só chamada, porque aprofundar encerra a rodada;
   - a consulta de aprofundamento busca o detalhe a comparar, já que o código já busca a causa e a correção;
   - `why` específico.
4. **`research-refinement`** (37 → 1.487 caracteres):
   - o REQUEST descreve evidência que falta, e a causa citada nele é hipótese;
   - instruções condicionais ao que o modelo vê: **se** a conversa lista incidentes novos, eles vêm da busca automática
     com o REQUEST e a descrição (que não acontece quando não há achados anteriores, porque o `route_start` pula a
     `refinement_search`);
   - incidente visto não é o mesmo que incidente aprofundado;
   - com candidatos relevantes, chamar `search_inside_incidents` direto, sem `find_similar_incidents` antes;
   - sem candidatos relevantes, buscar com consultas voltadas à lacuna do REQUEST, sem repetir a busca automática
     quando ela aconteceu;
   - o objetivo é evidência útil, não volume.
5. **Mantidos de C de propósito, para isolar o efeito do conteúdo:**
   - a mesma ativação;
   - o `BASE_HEAD`, que ainda menciona o REQUEST e as duas ferramentas;
   - o `BASE_TAIL`, com a regra de consultas e a "Note".
   - A `incident-search` de D remete a essa nota em vez de repeti-la.
6. **Sem conteúdo dos casos experimentais:** nenhum ID, nenhuma empresa dos 12 casos, nenhuma causa real e nenhuma
   consulta pensada para um documento específico. Isso é verificado por teste (`test_procedural_mode.py`). O único
   exemplo de termo técnico, "disk full", não aparece em nenhum dos 12 casos. Ele substituiu, em 01/12, o
   "certificate expired", que atribuía uma causa a um sintoma. O "read replica" sugerido na revisão foi descartado
   porque "replica" aparece nos casos DAN-164 e DAN-211.
