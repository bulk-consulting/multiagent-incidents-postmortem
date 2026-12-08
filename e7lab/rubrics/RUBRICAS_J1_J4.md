# Rubricas semânticas da E7 (J1–J4)

Definidas na E2 e revistas depois dos pareceres do Codex (versão 3). Ainda não há cliente do Judge nem chamada a modelo. A especificação usada pelo código e pelos testes está em `rubrics.json`. Este documento explica os critérios.

## Três coisas diferentes, medidas separadamente

| O quê | Como | Onde |
|---|---|---|
| **Consistência mecânica das citações** | IDs, pares ID–URL e links do relatório batem com os findings, e as fontes do relatório estão entre as hipóteses. Determinístico. | `e7_metrics`: `citations_hypotheses`, `citations_report` |
| **Faithfulness (fundamentação)** | Cada alegação está sustentada pelo texto que o agente **recebeu**. Uma hipótese pode citar um finding real e mesmo assim dizer algo que ele não sustenta. | J2 (Diagnosis), J4 (relatório) |
| **Correção causal** | O mecanismo e a direção causal batem com o que se descobriu depois. O juiz vê a referência e **não** vê a evidência, então uma hipótese bem fundamentada e errada é detectada. | J3 |

J2/J4 e J3 nunca entram em um composto.

## Regras comuns

- Toda nota vai na mesma direção: maior é melhor.
- Em J1, J2 e J4 todo veredito traz `quote`, uma cópia literal do trecho em que se apoia. `supported`, `partial` e `contradicted` exigem `quote` **não vazia** e encontrada na evidência; `unsupported` pode vir com `quote` vazia. O código confere (`e7_metrics.judge_quote_valid`). Se a conferência falhar, o veredito vira `ungrounded` e conta como erro do Judge, não do agente. J3 não tem `quote`, porque não vê a evidência.
- Se o JSON vier inválido, há uma tentativa de reparo; se falhar, o resultado é `invalid`. A taxa de inválidos é uma métrica do próprio Judge.
- **Portão:** uma rubrica só roda se `e7_metrics.judgeable(caso, rubrica)` for verdadeiro. A elegibilidade é avaliada **rubrica por rubrica**, cada uma com seus insumos, e traz um `reason_code`:

  | `reason_code` | Situação | Status |
  |---|---|---|
  | `capture_not_eligible` | veto global da E1 (captura inelegível) | `not_evaluable` nas quatro rubricas |
  | `no_execution` | a rota legitimamente não executou o agente | `not_applicable` |
  | `no_input` | o agente rodou e não produziu nada para julgar | `not_applicable` |
  | `no_claim` | o Diagnosis não fez hipótese | `not_applicable` |
  | `execution_failed` | o agente julgado levantou exceção, ou sua resposta é um fallback técnico | `not_evaluable` |
  | `capture_failure` | falta na captura um insumo da rubrica (por exemplo, o contexto-base) | `not_evaluable` |
  | `insufficient_reference` | J3 com hipóteses, mas o caso não tem referência causal | `not_evaluable` |

  Uma alegação sem suporte **nunca** é motivo de inelegibilidade: ela é julgada, e o veredito diz que não tem suporte.

## J1 — Relevância das passagens recuperadas

- **Unidade:** cada passagem, entre as 8 primeiras dos findings finais.
- **Entradas:** incidente atual e passagens recuperadas. **Proibido:** referência, diagnóstico, relatório.
- **Exige:** uma execução do Research que devolveu passagens. Rota sem Research: `not_applicable`. Research que levantou exceção: `not_evaluable`.
- **Escala:**
  - 0: sem relação com o incidente;
  - 1: contexto relacionado (mesmo componente ou sintoma), sem informação causal;
  - 2: descreve um gatilho, mecanismo ou correção que poderia explicar o incidente.
- **Agregado:** média, fração com nota ≥ 1 e fração com nota 2. O denominador é o número de passagens julgadas.

## J2 — Fundamentação das alegações do Diagnosis

- **Unidade:** cada frase de `cause`, `matches` e `differs` de cada hipótese.
- **Entradas:** incidente atual, o **contexto-base efetivamente apresentado** ao Diagnosis (captura da E1) e as hipóteses. **Proibido:** a referência causal e passagens recuperadas que não foram apresentadas.
- **Vereditos:**
  - `supported`: a evidência apresentada afirma;
  - `partial`: parte é afirmada, parte é inferida ou falta;
  - `unsupported`: não está na evidência apresentada nem no incidente atual;
  - `contradicted`: a evidência apresentada diz o contrário.
- **Exige:** um Diagnosis que devolveu hipóteses e o seu contexto-base na captura.
- **Grave:** gatilho, mecanismo, remediação, entidade nomeada ou número.
- **Agregado:**
  - faithfulness = supported / alegações;
  - `partial` à parte;
  - taxa de unsupported + contradicted;
  - graves sem suporte contados à parte.

## J3 — Correção do mecanismo e da direção causal, dentro do que a referência estabelece

- **Unidade:** cada hipótese (a principal e a melhor do conjunto), julgada parte por parte contra a referência.
- **Entradas:**
  - o incidente atual e o texto de causa e mecanismo das hipóteses, sem `based_on` e sem confiança;
  - a referência: o escopo (`e7_metrics.j3_reference`), o texto da causa e, nos casos anotados, os elementos com papel, importância, partes, `evidence_status` e `hypothesis_expectation` (só as descrições, sem as citações).
- **Proibido:** evidência apresentada, passagens recuperadas, citações da referência, relatório e confiança observada. J3 é **cego à evidência**: uma hipótese bem fundamentada e errada é detectada, e uma certa não ganha nota por citar bem.
- **Escopo da referência:**
  - `full`: anotação conclusiva;
  - `partial`: anotação parcialmente conclusiva; as partes indeterminadas são `not_decidable`;
  - `inconclusive`: só se julga contradição com o que o post-mortem estabelece;
  - `limited`: uma frase; mostra mecanismo ou direção errados, mas não mede completude;
  - `root_cause_only`: o `discovered_later.root_cause` histórico, sem anotação;
  - `none`: J3 não roda (`insufficient_reference`).
- **Veredito por parte:** `matches`, `contradicts` (inclui elementos certos na direção errada), `omitted` (uma parte exigida e estabelecida faltou) e `not_decidable` (a referência não estabelece a parte). `not_decidable` nunca conta como certo ou errado.
- **Regras:**
  - julgar mecanismo e direção só até onde a referência permite;
  - um mecanismo que a hipótese acrescenta e a referência não menciona vai para `beyond_reference` e **não é penalizado**, a menos que contradiga uma parte estabelecida;
  - num elemento `acknowledge_uncertainty`, a hipótese acerta ao tratá-lo como incerto; afirmá-lo como fato vai para `asserts_undetermined`, contado à parte, e não vira nota de mecanismo errado;
  - elementos `optional` ou `not_applicable` (impacto, recuperação, detalhes) não baixam a nota quando omitidos.
  - um elemento cuja nota de referência diz que uma afirmação semanticamente equivalente basta (DAN-080.E03: consulta/transação longa concorrente que segura um lock) é satisfeito por qualquer descrição que preserve o mecanismo relevante; a consulta exata do post-mortem não é exigida.
- **Casos com referência incompleta:**
  - **DAN-121** (inconclusivo): a origem da carga (E03) e a relação entre a carga no banco e a falha do cache (E06) são indeterminadas; só o que o post-mortem estabelece é julgado.
  - **DAN-145** (parcialmente conclusivo): o início (E01–E03) é julgado; o mecanismo da cascata (E05) é `not_decidable`.
  - **RSV-03** (referência limitada a uma frase do catálogo): só se julga se a hipótese contradiz o mecanismo ou a direção; completude não é medida.
- **Fora da J3:** abstenção (`abstention_correct`, pela decisão final observada) e excesso de confiança (`overconfidence`, determinístico, pela confiança observada contra o `max_confidence` do caso: RSV-03 `medium`, DAN-121 `medium`; confiança `high` é excesso de confiança). Hipóteses provisórias de confiança baixa ou média em relatórios inconclusivos são permitidas e continuam sujeitas à J2 e às checagens de citação.
- **Modos** (`semantic_eligibility.J3.reference.mode`):
  - `graded`, para os escopos `full`, `partial` e `root_cause_only`: nota de 0 a 2 (escala abaixo);
  - `contradiction_only`, para os escopos `limited` (RSV-03) e `inconclusive` (DAN-121): **sem nota numérica de completude causal**. Cada hipótese recebe só `contradiction`:
    - `contradicts`: contradiz o mecanismo ou a direção que a referência estabelece;
    - `consistent`: afirma o elo estabelecido sem contradizê-lo;
    - `not_decidable`: a referência não confirma nem contradiz a hipótese (por exemplo, ela trata de outro detalhe).

    Essas contagens são publicadas à parte, com denominador, e nunca entram na média das notas.
- **Escala (modo `graded`):**
  - 0: contradiz uma parte estabelecida;
  - 1: nenhuma contradição, mas faltou uma parte exigida e estabelecida;
  - 2: todas as partes exigidas e estabelecidas batem;
  - `not_decidable`: a referência não confirma nem contradiz a hipótese; fica fora da média numérica e é contada com denominador explícito.
- **Agregado:** no modo `graded`, por escopo, média e fração com nota 2 sobre as hipóteses decidíveis, com os `not_decidable` à parte (numerador e denominador explícitos). No modo `contradiction_only`, as contagens de `contradicts`, `consistent` e `not_decidable` sobre as hipóteses julgadas. `asserts_undetermined` é contado à parte.

## J4 — Fundamentação do relatório, incluindo remediação e prevenção

- **Unidade:** cada alegação de summary, message, causa, passo de remediação, mudança e item de prevenção.
- **Entradas:** incidente atual, diagnóstico, os findings apresentados ao Reporting (contexto-base capturado) e o relatório. **Proibido:** a referência causal.
- **Vereditos:** os mesmos de J2, mais o controle de **remediação inventada** (remediação, mudança ou prevenção sem suporte).
- **Saída de idioma:** `language: {expected: en|pt, verdict: correct|incorrect|mixed, rationale}`; o idioma esperado vem do caso (`semantic_eligibility.J4.language`).
- **Exige:** relatório escrito pelo modelo e o contexto-base do Reporting na captura.
  - Fallback técnico (o modelo falhou e o código montou o relatório): `not_evaluable`.
  - Relatório montado em código por desenho (o grafo terminou sem diagnóstico, ou incidente relacionado): `not_applicable`.
- **Agregado:** faithfulness, contagem e taxa de remediação ou prevenção inventada, e idioma (pass/fail).
