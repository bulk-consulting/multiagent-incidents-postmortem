# E5 — Benchmark nível 3: representação dos candidatos (auditoria e viabilidade)

**Data:** 02/12/2026 · **Base:** auditoria diagnóstica do RAG (`E5_RAG_Diagnostic_Audit.md`, item R3), traces
integrados `text` e o run isolado `metadata` · **Status:** investigação offline. Não houve chamadas ao LLM nem
buscas, e o banco foi usado só em leitura. **Nenhuma variante foi implementada.**

**Marcação:**
- **[V]** verificado automaticamente;
- **[COD]** código;
- **[A]** avaliação;
- **[D]** decisão ou proposta;
- **[H]** hipótese.

## 1. Escopo: o que o nível 3 mede (e o que não mede)

O pipeline tem quatro etapas, e cada nível mede uma delas:

| Etapa | Pergunta | Nível |
|---|---|---|
| Recuperação do incidente | o incidente esperado volta nas buscas? | 1 e 2 (benchmark do RAG) |
| Consolidação dos candidatos | ele sobrevive aos limites (10 da descrição + 5 extras, 2 consultas)? | 1 e 2 |
| **Representação de cada candidato** | **o que o Pesquisa lê de cada candidato antes de decidir** | **3** |
| Decisão de aprofundamento | quais o Pesquisa escolhe aprofundar | 5 (seleção controlada, futuro) |
| Evidência entregue ao Diagnóstico | o que chega ao Diagnóstico | 4 (4A, 4B.1–4B.3, encerrados) |

O nível 3 trata **só** da informação apresentada ao Pesquisa **antes** da decisão de aprofundar.

## 2. A representação atual [COD]

| Momento | Função | O que cada candidato mostra | Limites |
|---|---|---|---|
| Resultado de `find_similar_incidents` (1ª chamada e seguintes) | `prompts.found_incidents_text` → `_incident_block` | `[ID] empresa — título` e `Summary:` com o resumo **inteiro** do catálogo (chunk `summary`) | sem corte no resumo; até 15 candidatos na 1ª chamada (10 da descrição + 5 extras) e 10 nas seguintes |
| 1ª mensagem do refinamento | `prompts.refinement_message` → `candidates_text` | o mesmo, numerado; **só se o resumo tiver menos de 100 caracteres**, mais "Most similar passage:" com os **300** primeiros caracteres do melhor chunk de texto (ou da 1ª passagem, se o melhor for o próprio resumo) | 10 candidatos (`N_REFINEMENT_CANDIDATES`) |

**O que não aparece:**
- a **similaridade** e a **posição** de cada candidato;
- a **consulta de origem** (descrição ou consulta do modelo);
- a categoria;
- **nenhum trecho** na 1ª busca, mesmo quando o melhor chunk recuperado é um trecho de texto.

A ordem da lista é a única pista de relevância: primeiro os da descrição, depois os extras.

**Ressalva da auditoria anterior (R3):** os resumos do catálogo têm mediana de **246** caracteres; **25** dos 212
têm menos de 100 [V]. Eles diferem muito em quantidade de informação (por exemplo, DAN-211 com 77 caracteres e
DAN-184 com mais de 600).

## 3. O que os traces mostram [V]

Foram 13 resultados de `find_similar_incidents` nas 10 rodadas integradas, mais os 3 casos do run isolado
(`complete`, `metadata`).

| Caso (entrada) | Rodada | Esperado: posição na lista | Aprofundado? | Representação (caracteres) | Resumo do esperado | Citações anotadas do esperado já presentes nos chunks recuperados nessa fase |
|---|---|---|---|---|---|---|
| DAN-211 (`concat`) | 1 | 7º de 15 | sim | 5.245 | 77 | 11 de 31 (E01, E02, E03 essenciais) |
| DAN-125 (`concat`) | 1 | **não recuperado** | — | 5.911 | 184 | 0 de 20 |
| DAN-164 (`concat`) | 1 | 2º | sim | 5.001 | 178 | 6 de 24 (E02, E03) |
| DAN-121 (`concat`) | 1 | 2º | sim | 5.943 | 335 | 12 de 13 (E02, E03, E05) |
| DAN-197 (`concat`) | 1 | 1º | sim | 6.383 | 181 | 7 de 14 (E01, E02) |
| DAN-018 (`concat`) | 1 | **11º** | sim (2º escolhido) | 5.343 | 216 | 5 de 19 |
| DAN-104 (`concat`) | 1 | 7º | sim | 6.637 | 663 | 8 de 10 (E01, E02, E03) |
| DAN-145 (`concat`) | 1 | 1º | sim | 6.117 | 670 | 6 de 15 (E01, E02) |
| DAN-104 (`complete`) | 1 | 5º | sim | 6.265 | 663 | 10 de 10 |
| DAN-125 (`complete`) | 1 | 8º | sim | 5.567 | 184 | 4 de 20 (E01, E02) |
| DAN-211 (`complete`) | 1 | 5º | sim | 5.150 | 77 | 10 de 31 (E01, E03, E04) |

**Rodadas 2 (DAN-121 e DAN-018):** o esperado **não aparece porque é excluído de propósito**. Ele já estava nos
findings da rodada 1 (`excluded.seen`), o que é regra do refinamento, não falha de recuperação.

**Leituras:**
1. **[V] Nos 10 casos de 1ª rodada em que o esperado foi apresentado, ele foi aprofundado.** Os traces existentes
   **não contêm nenhuma falha de seleção** causada pela representação. A única ausência (DAN-125 `concat`) é falha
   de **recuperação**: nenhuma representação melhor o teria trazido.
2. **[V] Informação disponível que não é mostrada.** Na fase de candidatos, o melhor chunk e as passagens similares
   do esperado já contêm evidência anotada, inclusive de elementos essenciais, que o resumo não traz.
   - Exemplo: no DAN-211, o resumo tem 77 caracteres, e os chunks recuperados nessa fase têm 11 citações (gatilho,
     componente, mecanismo 1).
   - Esse texto existe **antes** da decisão, mas a representação atual o descarta.
3. **[A] Fidelidade e poder de distinção dos resumos** (leitura dos resumos e dos post-mortems):

| Caso | Resumo do catálogo | Avaliação |
|---|---|---|
| **DAN-197** | 181 caracteres: "Azure published a breaking change that affected downstream systems…" | não fala do sintoma (parâmetro rejeitado ao criar contêineres) nem do componente. Na variação de entrada sem o sintoma (rodada 2 da Triagem, experimentos anteriores, sem trace), o modelo escolheu incidentes regionais da AWS em 8 de 9 observações. **Problema de representação + entrada** |
| **DAN-018** | 216 caracteres: "A React component bug in the dashboard caused excessive API calls to the Tenant Service…" | preciso e com mecanismo, mas usa termos diferentes da conversa reescrita ("account backend", "management console"). Nos traces, apresentado em 11º e aprofundado. Nos experimentos anteriores, ficou fora em parte das rodadas, sobretudo por **consolidação** (limite de 5 extras) |
| **DAN-125** | 184 caracteres: "Database capacity downgrade… lack of capacity… cascading collapse of dependent servers" | fiel ao início da cadeia, sem a cascata de health checks e bootstrap. Nos traces, a ausência na entrada `concat` é **recuperação**; com `complete`, apresentado em 8º e aprofundado. No experimento anterior em que apareceu no refinamento e não foi escolhido, o texto apresentado não foi registrado |
| **DAN-121** | 335 caracteres | inclui "throttle requests" e timeouts de serviços sem cache, o que o post-mortem **não diz**: o resumo do catálogo não é totalmente fiel. Mesmo assim, o caso foi apresentado em 2º e aprofundado |

**Conclusão da auditoria [A]:**
- A representação atual **pode** impedir uma boa escolha quando a entrada não traz o sintoma que distingue o caso
  (DAN-197, rodada 2) e quando o resumo é curto ou genérico.
- Os traces atuais não contêm esse tipo de falha: nos 10 casos em que o esperado foi apresentado, ele foi escolhido.
- As ausências medidas estão na **recuperação** (DAN-125 `concat`) e na **consolidação** (experimentos anteriores).

## 4. Viabilidade de replay da decisão [V]

| O que congelar | Disponível? | Fonte |
|---|---|---|
| Descrição, triagem e pedido | sim | arquivos de resultados e mensagens capturadas |
| Consultas do modelo | sim (`text`: texto; `metadata`: hash) | `llm_calls[].response.tool_calls` |
| Candidatos recuperados, ordem e consolidação | sim | `sources`, `consolidated`, `presented`, `cut` |
| **Representação apresentada** | **reconstruída do corpus com o hash exato em 13 de 13** (`text` e `metadata`) | `found_incidents_text` com `company`, `title` e resumo do banco; hash = `message_produced.sha256` |
| A mesma mensagem consumida pelo modelo | sim: o hash do `ToolMessage` na chamada seguinte é igual ao produzido, em 13 de 13 | `llm_calls[].messages` |
| Histórico completo antes da decisão de aprofundar | **sim nos traces `text`** (texto e hash de cada mensagem: sistema, usuário, tool call, resultado); nos `metadata` só os hashes | `llm_calls[k].messages` da chamada que decide |
| 1ª mensagem do refinamento | sim (`text`) | `llm_calls[0].messages[1]` |

**Replay de uma decisão:**
- o histórico capturado é reapresentado ao modelo do Pesquisa, trocando **só** o `ToolMessage` de
  `find_similar_incidents` pela variante;
- a reprodução do baseline é verificada pelo hash de cada mensagem;
- **sem nenhuma busca nova**: os trechos das variantes vêm dos chunks já recuperados, que estão no corpus.

Nos traces `metadata`, o histórico não pode ser reproduzido exatamente: os argumentos das tool calls estão só em
hash. Nada é inventado nesses casos.

## 5. Variantes mínimas (propostas, não implementadas) [D]

**Mantidas fixas:** os candidatos, a ordem, a consolidação e o restante do histórico. Os trechos **nunca** são
escolhidos com a referência causal nem com o ID esperado.

| Variante | Representação de cada candidato | Custo estimado (15 candidatos) | Riscos |
|---|---|---|---|
| **A** | atual (ID, empresa, título, resumo) | 5,0 a 6,6 mil caracteres por lista | — |
| **B** | A + o **melhor chunk de texto recuperado** para o candidato (ou a 1ª passagem similar, se o melhor foi o resumo), com **300 caracteres**: a mesma regra e o mesmo tamanho já usados no refinamento | cerca de +4,5 mil (≈ +80%) | os 300 primeiros caracteres podem não conter a parte relevante (o mesmo problema de corte do nível 4); o melhor chunk depende da consulta que trouxe o candidato |
| B-inteiro (referência de custo) | A + o melhor chunk inteiro (mediana de 0,9 a 1,7 mil por candidato) | cerca de +18 mil por lista | quadruplica a mensagem; nas chamadas seguintes o histórico acumula |
| **C** (orçamento igual a A) | **não é viável sem perder informação**: com cerca de 5,5 mil caracteres para 15 candidatos, um trecho por candidato só cabe cortando os resumos ou removendo candidatos | — | mudaria os candidatos ou cortaria resumos, misturando efeitos |

**Proposta:**
- comparar **A × B**;
- tratar C como **orçamento limitado** (por exemplo, B com um teto total fixado antes, como +25%), registrado como
  variante distinta, e não como "igual a A".

## 6. Plano experimental mínimo [D]

**Fase 3a, offline (sem chamadas):**
- **Dados:** os 13 resultados de `find_similar_incidents` e as 2 mensagens de refinamento já capturados (10 rodadas,
  8 incidentes), mais os 3 casos `metadata` (só nas medidas que não precisam de texto).
- **Métrica principal, de cobertura de informação, só do esperado:** quais citações anotadas e elementos essenciais
  ficam **visíveis** na representação, por offsets no trecho mostrado.
  - Os resumos não estão anotados, então o que o resumo cobre é registrado por leitura manual, separado do resto.
- **Custo:** caracteres por lista e o crescimento acumulado do histórico.
- **Leitura:** é **informação disponível antes da seleção**, não qualidade da decisão.

**Fase 3b, replay da decisão (precisa de autorização: chamadas reais ao modelo do Pesquisa, uma por decisão, sem
buscas):**
- a chamada que decide o aprofundamento é reapresentada com A e com B;
- a métrica é a escolha (o esperado está entre os aprofundados?), a ordem e o `why`;
- são poucas repetições, e os resultados são descritivos.
- **Limite dos traces atuais:** como o esperado já foi escolhido em todos os 10 casos apresentados, o replay
  nesses traces mede **estabilidade e efeitos colaterais** (troca de escolhas, custo), e não a correção de falhas.
- **Para estudar falhas de seleção,** são necessárias **capturas novas** das variações difíceis já documentadas:
  DAN-197 com a entrada da rodada 2 da Triagem, que falhou em 8 de 9 observações; DAN-018 entrando como extra. São
  execuções integradas `text`, com autorização.

**Relação com o nível 5 (seleção controlada):** o nível 3 define **o que** o Pesquisa lê. O nível 5 congela os
candidatos e a representação e compara **regras de decisão** (o modelo, regras fixas, outras instruções) sobre as
mesmas entradas. Os replays da fase 3b são a base do nível 5: o mesmo congelamento, só trocando o decisor.

**Quando as chamadas reais ao Pesquisa são necessárias:** só na fase 3b e no nível 5, com autorização. A fase 3a
roda inteira com os dados coletados.

## 7. Limitações

- Os traces atuais não têm falhas de seleção para corrigir: os casos difíceis vêm de experimentos anteriores, sem
  trace do texto apresentado.
- A medida de informação disponível usa a referência causal preliminar e só do esperado. A informação dos
  candidatos concorrentes não é avaliada.
- Os resumos não estão anotados; a fidelidade é avaliada por leitura.
- A variante B usa o começo do melhor chunk; a parte relevante pode estar depois do corte.
