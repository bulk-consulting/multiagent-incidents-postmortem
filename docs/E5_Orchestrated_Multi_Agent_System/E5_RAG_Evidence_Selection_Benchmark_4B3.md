# E5 — Benchmark nível 4B.3: seleção de chunks por relevância e diversidade (C × D)

**Data:** 02/12/2026 · **Base:** 4B.2 consolidado e viabilidade do 4B.3 aprovada
(`E5_RAG_Evidence_Selection_4B3_Feasibility.md`) · **Status:** **encerrado** [D]. Aprovado na revisão externa como experimento concluído; a estratégia D **não** foi
aprovada como melhoria do sistema. C continua candidata experimental, sem implantação em produção.

Não houve Diagnóstico, Pesquisa, buscas nem chamadas ao LLM, e o banco foi usado só em leitura. A única computação
nova autorizada foi o embedding local das descrições congeladas.

**Marcação:**
- **[V]** fato verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão;
- **[H]** hipótese.

## 1. Pergunta

Escolher os chunks por relevância à descrição do incidente e por diversidade semântica (D) preserva mais evidência
causal do que simplesmente ampliar os trechos que o agente escolheu (C, do 4B.1)? A comparação é só de **seleção**:
- os findings apresentados, a ordem, os incidentes aprofundados, os resumos, o `why` e a formatação são os de C;
- o orçamento **por finding** é o de C.

## 2. Método

**Arquivos:**

| Papel | Caminho |
|---|---|
| Script | `agents/orchestration/experiments/causal_selection_4b3.py` (reutiliza o 4A e o 4B.1) |
| Testes | `agents/orchestration/tests/test_causal_selection_4b3.py` |
| Resultado | `results/causal_selection_4b3_2026-12-02.json` (só IDs, números e hashes; sem prompts nem texto do corpus) |

**Passos:**
1. **Baseline C [V]:** nas 10 rodadas, o hash do texto dos findings e as métricas de cobertura de C reproduzem o 4B.1.
   Uma divergência interromperia a rodada; nenhuma ocorreu.
2. **Candidatos:**
   - os chunks de texto recuperados para o incidente, antes dos descartes, na rodada e nas anteriores do mesmo run
     (buscas, buscas internas, auto-deepen);
   - os chunks de C sempre entram, e os chunks de resumo (`-000`) ficam fora;
   - duplicatas são removidas pelo `chunk_id`, e cada ocorrência fica registrada como proveniência. Nas 32 listas de
     candidatos, são **287 IDs distintos de chunks, 350 participações** (um mesmo chunk pode estar em listas de rodadas
     diferentes) e **788 ocorrências**;
   - o texto vem do trace e é conferido contra o hash do corpus.
3. **Relevância [V]:** cosseno entre o embedding da descrição congelada e o embedding **guardado** de cada chunk.
   - A descrição é vetorizada com a própria função da recuperação (`rag/busca.vetorizar`): Qwen3-Embedding-0.6B,
     revisão `97b0c614…`, a mesma instrução de consulta, `max_seq_length` 1.024, normalizado.
   - **Conferência:** o embedding reproduz as similaridades capturadas na busca pela descrição em todas as rodadas,
     com diferença máxima de **0,0**.
   - O mesmo texto de descrição reutiliza o mesmo embedding.
   - Nenhum embedding do corpus foi recalculado.
4. **Seleção MMR [D]**, fixada antes:
   - o primeiro chunk é o mais relevante;
   - depois, o de maior `0,7 · relevância − 0,3 · maior cosseno com os já escolhidos`;
   - um candidato com cosseno ≥ 0,95 a um escolhido é rejeitado (quase duplicado);
   - empates são decididos pelo `chunk_id`;
   - ficam registrados a ordem, a relevância, a penalidade, o score e cada rejeitado com o motivo;
   - nem λ nem o limiar foram ajustados depois de ver a cobertura.
5. **Orçamento:**
   - mesmo número de chunks de C por finding;
   - limites distribuídos em passadas iguais dentro do orçamento do finding;
   - total renderizado a ±2% do de C e nunca acima de 30.000;
   - sem preenchimento artificial.
6. **Avaliação, só depois da seleção e da renderização:**
   - o avaliador do 4A, sem alterações, roda sobre **cópias contrafactuais** marcadas como experimentais;
   - nas buscas internas dos incidentes afetados, os chunks escolhidos ficam `taken` e os outros `not_selected_4b3`,
     com o resultado capturado preservado em `captured_outcome`;
   - nada apresenta esses chunks como enviados ao modelo na execução original.

### 2.1 Variante secundária D_fill (declarada)

**Por quê:** com o mesmo número de chunks, o D ficou **abaixo** do orçamento em 7 das 10 rodadas (de −2,4% a −7,6%).
Os chunks escolhidos eram mais curtos do que os de C, e essas rodadas não atendem à equivalência.

**Regra do D_fill:** continua a **mesma ordem do MMR** com candidatos reais até ocupar o orçamento de cada finding (o
último pode ser cortado). Os chunks a mais são registrados (13 no total, em 6 findings).

**Uso:** é uma variante **secundária**, para separar o efeito da seleção do efeito do orçamento não usado. Não
substitui o D.

## 3. Equivalência do orçamento [V]

| Rodada | D: total vs. C | D equivalente? | D_fill vs. C |
|---|---|---|---|
| DAN-211 r1 | −2,41% | não | +0,62% |
| DAN-125 r1 | −0,33% | sim | −0,33% |
| DAN-164 r1 | −5,52% | não | +0,69% |
| DAN-121 r1 | −3,31% | não | +0,24% |
| DAN-121 r2 | −0,22% | sim | −0,22% |
| DAN-197 r1 | −0,01% | sim | −0,01% |
| DAN-018 r1 | −7,60% | não | +0,56% |
| DAN-018 r2 | −4,38% | não | 0,00% (um corte no total de 30.000) |
| DAN-104 r1 | −4,04% | não | +0,22% |
| DAN-145 r1 | −6,03% | não | +0,40% |

- Nenhuma renderização passou de 30.000.
- O D fez a mesma quantidade de chunks que o C em todos os findings, e o D_fill ficou dentro de ±2% em todas as
  rodadas.
- **Comparação principal do D:** só as 3 rodadas equivalentes (seção 4.4). As outras 7 ficam como **não
  equivalentes**, mostradas à parte.

## 4. Resultados [V]

As rodadas do mesmo incidente não são somadas como observações independentes.

### 4.1 Primeiras rodadas (8 casos)

| | C | D | D_fill |
|---|---|---|---|
| Elementos C / P / A | 41 / 13 / 17 | 39 / 14 / 18 | 38 / 16 / 17 |
| Essenciais C / P / A | 15 / 6 / 4 | 12 / 6 / 7 | 12 / 8 / 5 |
| Required completos (de 22) | 13 | 11 | 11 |
| Citações entregues | 89 | 83 | 82 |
| Caracteres (soma) | 175.503 | 168.305 | 176.131 |

| Comparação | Ganhos | Regressões | Citações (+ / −) |
|---|---|---|---|
| C × D | 4 | 7 | +17 / −22 |
| C × D_fill | 4 | 7 | +19 / −23 |

### 4.2 Refinamento (DAN-121 r2, DAN-018 r2)

| | C | D | D_fill |
|---|---|---|---|
| Elementos C / P / A / U | 10 / 3 / 2 / 2 | 10 / 3 / 2 / 2 | 10 / 3 / 2 / 2 |
| Required completos | 3 | 1 | 1 |
| Citações entregues | 20 | 20 | 20 |

- C × D: 1 ganho, 1 regressão e 2 mudanças envolvendo `unknown`.
- No DAN-018 r2, as mudanças para `unknown` vêm de chunks dos findings mantidos da rodada 1: o avaliador do 4A marca
  `unknown` para recuperações só de rodadas anteriores, a mesma regra aplicada ao C.

### 4.3 Última rodada de cada caso (8 casos)

| | C | D | D_fill |
|---|---|---|---|
| Elementos C / P / A / U | **36** / 14 / 19 / 2 | 35 / 15 / 19 / 2 | 35 / 16 / 18 / 2 |
| Essenciais completos (de 25) | **14** | 11 | 10 |
| Required completos (de 22) | **12** | 10 | 9 |
| Citações entregues | **83** | 77 | 76 |

| Comparação | Ganhos | Regressões | Citações (+ / −) |
|---|---|---|---|
| C × D | 4 | 6 | +13 / −18 |
| C × D_fill | 5 | 6 | +14 / −19 |

### 4.4 Comparação principal do D: só as rodadas equivalentes (DAN-125 r1, DAN-121 r2, DAN-197 r1)

| | C | D |
|---|---|---|
| Elementos C / P / A | 9 / 3 / 13 | 10 / 3 / 12 |
| Required completos | 1 | 1 |

- C × D: **1 ganho, 0 regressões** (DAN-197.E07: `absent → complete`, pelo chunk 006, descartado na execução
  original).
- O DAN-125 continua sem cobertura, e no DAN-121 r2 o D escolhe os mesmos chunks que o C.
- Nessas rodadas a amostra é muito pequena para uma conclusão.

### 4.5 Características da seleção (32 findings aprofundados)

| | C | D | D_fill |
|---|---|---|---|
| Chunks | 168 | 168 | 181 |
| Chunks em comum com C | — | 115 | 123 |
| Seções distintas (soma por finding) | 127 | 131 | 139 |
| Relevância média à descrição | 0,581 | 0,591 | 0,589 |
| Redundância média (cosseno entre pares) | 0,742 | 0,732 | 0,732 |
| Rejeitados por quase duplicação | — | 11 | 11 |

O D aumenta pouco a relevância e a diversidade (+0,01 e −0,01). A relevância em relação à descrição separa pouco os
chunks escolhidos pelo agente dos outros candidatos [V].

## 5. Casos de interesse

| Caso | O que se observou [V] | Leitura [A] |
|---|---|---|
| **DAN-211** | o D escolheu 007, 012, 015, 004, 006 e 009. O **chunk 016 não foi selecionado** naturalmente, e o 013 (BoltDB) saiu | E04 passa de `partial` para **`absent`** e E09 de `complete` para `absent`; ganham E07 (`absent → complete`) e E11 (`absent → partial`). Os mecanismos essenciais **não** foram preservados por inteiro |
| **DAN-125** | os 10 elementos continuam `absent` em C, D e D_fill | a perda está na recuperação, fora do alcance da seleção |
| **DAN-164** | o D (mesmo número de chunks) regride (E07, E10). O D_fill acrescenta 001 e 016 e ganha E06 (`partial → complete`), sem regressões | a seleção só ajuda quando sobra orçamento para chunks a mais |
| **DAN-018 r1** | o D escolhe o 002 (descartado por `limit_n` na execução original) e ganha E08, mas tira o **001 (bug do dashboard)**, e E01/E04 regridem | é a substituição de um chunk originalmente útil |
| **DAN-197** | o D escolhe o 006 (originalmente descartado): E07 `absent → complete` | é um ganho por evidência descartada na execução original |
| **DAN-145** | o D troca o 004 pelo 003: E05 `complete → partial` | regressão |

**O que continua faltando:**
- **Por recuperação:** as 20 citações do DAN-125.
- **Por seleção ou orçamento:** com C, 31 citações ficam descartadas na seleção (última rodada). O D recupera algumas
  delas (DAN-197-006, DAN-018-002), mas perde outras que o C entregava, e o saldo é negativo.

## 6. Conclusão [D]

- **A regra de seleção D, do jeito que foi fixada, não preserva mais evidência causal que o C.**
  - Nas primeiras rodadas e na consolidação, D e D_fill têm **mais regressões que ganhos** e menos elementos
    essenciais e `required` completos.
  - Nas 3 rodadas equivalentes do D, o resultado é neutro ou levemente positivo (1 ganho), com uma amostra pequena
    demais.
- **O D_fill**, com o mesmo orçamento efetivo, também não supera o C. O resultado do D não se explica só pelo
  orçamento não usado.
- **Leitura [H]:** a relevância em relação à descrição e a diversidade semântica não identificam os trechos de
  mecanismo melhor do que as escolhas do agente, que usam consultas próprias (do modelo, de causa e de correção). As
  regressões vêm justamente da troca de chunks úteis.
- **Não** se recomenda o D para produção nem um 4B.4 com o Diagnóstico real usando esta regra.

## 7. Limitações

- **Regra única:** λ = 0,7 e o limiar de 0,95 foram fixados antes e não ajustados. Outras regras sem rótulos (por
  exemplo, relevância às consultas de causa e correção, ou C mais complemento) não foram testadas.
- **Relevância:** só em relação à descrição congelada do incidente, sem a triagem nem os pedidos de refinamento.
- **Equivalência:** só 3 rodadas do D atendem ao critério. O D_fill é uma variante secundária, declarada depois de
  ver a falta de equivalência (mas antes de ver a cobertura dele).
- **Rodadas 2:** os chunks de findings mantidos de rodadas anteriores aparecem como `unknown` quando não são
  escolhidos, pela mesma regra do avaliador do 4A.
- **Medida:** cobertura das citações anotadas, não qualidade do diagnóstico.
- **Referência e amostra:** a referência continua preliminar e a amostra é pequena (8 incidentes).

## 8. Testes [V]

`test_causal_selection_4b3` passou 20 de 20 verificações.

**Unitários:**
- fórmula do MMR;
- desempate pelo `chunk_id`;
- limiar de quase duplicação (acima e abaixo de 0,95);
- rejeição além do número de chunks;
- distribuição do orçamento;
- conjunto de candidatos (deduplicação, ocorrências, resumo excluído, rodadas anteriores, chunks de C incluídos);
- preservação dos findings;
- D_fill registrado;
- isolamento dos rótulos;
- o avaliador reconhece como entregue um chunk descartado na execução original e classifica como perda de seleção
  um chunk de C não escolhido;
- cópias marcadas como experimentais, com os originais intactos.

**Integração:**
- C reproduz o 4B.1 nas 10 rodadas;
- o embedding reproduz as similaridades capturadas;
- limites de 30.000 e ±2% atendidos;
- rodadas não equivalentes listadas à parte;
- traces intactos.

## 9. Ressalvas da revisão externa (encerramento)

**Confirmado pela revisão externa [V]:**
- 15 de 15 testes unitários;
- os hashes da referência e do resultado do 4B.1;
- os hashes e as métricas de C nas 10 rodadas;
- a reconstrução dos 32 conjuntos de candidatos, sem divergências (287 IDs distintos, 350 participações, 788
  ocorrências);
- os resultados consolidados.

**Ressalvas registradas:**
- **Equivalência:** a comparação principal do D tem só **três** rodadas equivalentes.
- **D_fill:** é uma análise **secundária**.
- **Efeitos não isolados:** o D muda a seleção e também a **distribuição individual de caracteres** entre os chunks
  (cada chunk escolhido recebe uma parte diferente do orçamento do finding).
- **Orçamento individual:** há uma divergência de **1 caractere** no orçamento do finding DAN-029 em DAN-018 r1
  (orçamento 4.715, D 4.716), causada pelo corte em fronteira de palavra. Não afeta o limite global.
- **Arredondamento:** a diferença entre as similaridades capturadas e as recalculadas é reportada com arredondamento
  de **seis casas decimais** (o "0,0" é o valor arredondado).
- **Testes de integração:** a revisão externa **não executou** os 5 testes que dependem do banco e do modelo local de
  embeddings. Eles passaram nesta máquina.

O algoritmo não foi alterado e os resultados não foram recalculados [D].
