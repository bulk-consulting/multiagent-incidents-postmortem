# E5 — Benchmark nível 4B.1: formatação do contexto e cobertura das evidências causais

**Data:** 01/12/2026 · **Base:** branch `skills`, nível 4A encerrado (`E5_RAG_Causal_Evidence_Benchmark_4A.md`) ·
**Status:** executado offline. Sem chamadas ao LLM, sem buscas novas, banco só em leitura. Nada mudou nos agentes,
prompts, skills, ferramentas, instrumentação, avaliador do 4A, RAG ou corpus.

**Marcação:**
- **[V]** fato verificado automaticamente (script, hash, teste);
- **[A]** avaliação qualitativa;
- **[D]** decisão;
- **[H]** hipótese.

## 1. Pergunta

Quanto das evidências causais **já recuperadas e selecionadas** se perde só na formatação do texto dos findings
(corte de 900 caracteres por trecho) e quanto se recupera com outra formatação? Recuperação, seleção de incidentes e
seleção inicial de chunks ficam iguais.

O 4B.1 **não roda o Diagnóstico**. Ele mede o que o Diagnóstico **receberia**. Um aumento de cobertura não prova um
diagnóstico melhor; isso fica para o 4B.2.

## 2. Método

**Arquivos:**

| Papel | Caminho |
|---|---|
| Script | `agents/orchestration/experiments/causal_format_4b1.py` |
| Testes | `agents/orchestration/tests/test_causal_format_4b1.py` |
| Resultado | `agents/orchestration/experiments/results/causal_format_4b1_2026-12-01.json` (métricas, identificadores, hashes e parâmetros; sem prompts, textos dos traces nem respostas do modelo) |

**Entradas:** as 10 rodadas congeladas dos três traces integrados `text` (8 casos; DAN-121 e DAN-018 com duas
rodadas).

**Passos:**
1. **Integridade [V]:** `.summary.json` (SHA-256 e completude), esquema 2, seleção explícita por run, caso,
   variação e rodada. É a mesma validação do avaliador do 4A.
2. **Reconstrução:** a mesma da verificação de viabilidade.
   - Do trace: ordem dos findings, `deepened`, resumo, `why`, conteúdo dos trechos, `query_source`.
   - Do corpus, em leitura: `company`, `title`, `section` e o texto dos findings que o trace não carrega.

   Um campo ausente interrompe a rodada; nada é preenchido por suposição.
3. **Guarda do baseline [V]:** a rodada só é avaliada se a reconstrução renderizada pelo código atual reproduzir os
   três SHA-256 capturados (texto dos findings, mensagem do usuário, prompt de sistema). A cópia local da formatação
   também precisa produzir, com os limites de A, o mesmo texto byte a byte. **10 de 10** rodadas passaram, nenhuma
   ficou de fora.
4. **Variantes:** 30 renderizações offline (3 variantes × 10 rodadas).
5. **Avaliação:**
   - para cada renderização, uma **cópia experimental** do registro do Diagnóstico (marcada `experimental`,
     `not_a_model_call: true`) recebe o texto mostrado da variante e a lista de findings excluídos;
   - `causal_coverage_4a.analyze`, **inalterado**, calcula a cobertura;
   - os traces originais não são alterados (hashes conferidos antes e depois).

### 2.1 Variantes [D]

| Variante | Regra |
|---|---|
| **A** | o código atual: 900 caracteres por trecho, 600 no resumo, 300 no `why`, 30.000 no total. Reproduz os hashes capturados |
| **B** | 2.000 por trecho, com a mesma regra global do código: a soma dos blocos fica até 30.000, e os findings seguintes saem com a nota "N more past incidents left out for length". Mesmas entradas e mesma ordem |
| **C** | os findings apresentados em A, com resumos e `why` iguais. A sobra até 30.000 **caracteres renderizados** (com rótulos, separadores e marcadores) vai para os trechos truncados, em passadas determinísticas |

**Distribuição do C, passo a passo:**
1. Em cada passada, a fatia é `⌊sobra / trechos que ainda podem crescer⌋`, dada na ordem de renderização (finding,
   depois posição).
2. Se a sobra é menor que o número de trechos, 1 caractere vai para cada um dos primeiros.
3. Uma concessão que faria o texto passar do total é reduzida à metade até caber, porque o corte em fronteira de
   palavra pode crescer mais que a concessão. O trecho que não cabe nem com 1 caractere é congelado.
4. Um trecho que chega ao texto inteiro perde o marcador `" …"` e para de crescer; a fatia dele volta para os outros.
5. A distribuição termina quando nada mais pode crescer ou não há sobra.

O C nunca remove nem acrescenta findings ou chunks, e cada trecho de A é um prefixo do trecho de C.

Nenhuma variante lê a referência causal: ela só é carregada para avaliar, o que é verificado em teste.

### 2.2 Testes [V]

`test_causal_format_4b1` passou 21 de 21 verificações.

**Parte unitária (sem banco):**
- a cópia local é byte a byte `prompts.findings_text`, inclusive com exclusões pelo limite global;
- B registra as exclusões;
- a cópia experimental é marcada e não altera o original;
- C fica até 30.000, mantém os findings, a ordem e os trechos de A como prefixo, e é determinístico;
- redistribuição quando um trecho completa;
- sobra menor que o número de trechos (1 caractere para cada um dos primeiros);
- palavras inteiras que não cabem;
- contagem do marcador;
- formatação sem a referência.

**Parte de integração** (traces locais e banco em leitura):
- A reproduz os hashes nas 10 rodadas e os números do 4A;
- nenhuma variante passa de 30.000;
- B exclui o próprio DAN-018 na rodada 2;
- C apresenta os mesmos findings e não tem regressões;
- C mantém os trechos de A como prefixo;
- os traces ficam intactos.

## 3. Resultados

Rodadas do mesmo incidente não são somadas como observações independentes. Há três agrupamentos:

| Agrupamento | O que entra |
|---|---|
| (1) primeiras rodadas | as 8 rodadas 1 |
| (2) refinamento | as 2 rodadas 2 |
| (3) consolidação | a última rodada de cada caso; DAN-121 e DAN-018 entram com a rodada 2 |

### 3.1 Primeiras rodadas (8 casos) [V]

| | A | B | C |
|---|---|---|---|
| Elementos C / P / S / A | 20 / 16 / 2 / 33 | 41 / 13 / 0 / 17 | 41 / 13 / 0 / 17 |
| Essenciais (25) C / P / S / A | 8 / 7 / 2 / 8 | 15 / 6 / 0 / 4 | 15 / 6 / 0 / 4 |
| Required (22) completos | 6 | 13 | 13 |
| Citações entregues / parciais / truncadas | 49 / 7 / 33 | 89 / 0 / 0 | 89 / 0 / 0 |
| Citações descartadas na seleção / não recuperadas | 37 / 20 | 37 / 20 | 37 / 20 |
| Caracteres renderizados (soma) | 128.329 | 174.828 (+36%) | 175.503 (+37%) |
| Findings excluídos pelo limite global | 0 | 0 | 0 |
| Trechos ainda truncados | 72 | 8 | 0 |

**Transições A → B e A → C (idênticas) [V]:**

| Transição | Elementos |
|---|---|
| `absent → complete` | 13 |
| `partial → complete` | 8 |
| `absent → partial` | 3 |
| `summary_only → partial` | 2 |
| **Total de ganhos** | **26** |
| Regressões | 0 |

Ganharam 40 citações. **B × C:** nenhuma diferença de cobertura. B deixa 8 trechos acima de 2.000 caracteres ainda
truncados, sem efeito sobre as citações anotadas.

### 3.2 Rodadas de refinamento (DAN-121 r2 e DAN-018 r2) [V]

| | A | B | C |
|---|---|---|---|
| Elementos C / P / A / U | 6 / 4 / 5 / 2 | 8 / 0 / 4 / 5 | 10 / 3 / 2 / 2 |
| Required completos | 1 | 2 | 3 |
| Citações entregues / parciais / truncadas / excluídas pelo limite global / unknown | 14 / 2 / 10 / 0 / 6 | 13 / 0 / 0 / **13** / 6 | 20 / 2 / 4 / 0 / 6 |
| Caracteres (soma) | 50.926 | 49.972 | 59.997 |
| Findings excluídos pelo limite global | 6 | **9** | 6 |

**B no refinamento:**
- **DAN-121 r2:** apresenta 4 findings em vez de 5 (exclui DAN-109). O esperado continua apresentado, com ganhos
  (6 elementos).
- **DAN-018 r2:** apresenta 3 findings em vez de 5 e **exclui o próprio DAN-018**, que estava em 5º. Todas as
  citações dele viram `excluded_global_limit`.
  - Regressões: 2 elementos `complete → absent` (E05, E09).
  - Mudanças para `unknown`: 3 elementos (E01, E02, E08). Sem nenhuma citação entregue, as 6 citações `unknown` (os
    chunks descartados na rodada 1, seção 5 do 4A) passam a decidir a classificação.

**C no refinamento:**
- usa até 30.000 e 29.997 caracteres, mantém os 5 findings de A e não tem regressões;
- ganhos: 6 elementos (3 `partial → complete`, 2 `absent → partial`, 1 `absent → complete`);
- a sobra (cerca de 4,5 mil caracteres) não cobre todo o corte: 29 trechos continuam truncados.

### 3.3 Consolidação: última rodada de cada caso (8 casos) [V]

| | A | B | C |
|---|---|---|---|
| Elementos C / P / S / A / U | 20 / 16 / 2 / 31 / 2 | 34 / 11 / 0 / 21 / 5 | **36 / 14 / 0 / 19 / 2** |
| Essenciais C / P / S / A / U | 8 / 7 / 2 / 8 / 0 | 13 / 6 / 0 / 5 / 1 | 14 / 6 / 0 / 5 / 0 |
| Required (22) completos | 6 | 11 | **12** |
| Citações entregues / parciais / truncadas | 49 / 7 / 33 | 76 / 0 / 0 | 83 / 2 / 4 |
| Citações excluídas pelo limite global | 0 | 13 | 0 |
| Citações descartadas na seleção / não recuperadas / unknown | 31 / 20 / 6 | 31 / 20 / 6 | 31 / 20 / 6 |
| Caracteres (soma) | 145.640 | 176.805 (+21%) | 187.085 (+28%) |
| Findings excluídos pelo limite global | 6 | 9 | 6 |

**Comparações [V]:**

| Comparação | Ganhos | Regressões | Mudanças para `unknown` | Citações (+ / −) |
|---|---|---|---|---|
| A × B | 22 | 2 (`complete → absent`) | 3 | +35 / −13 |
| A × C | 22 | **0** | 0 | +36 / 0 |
| B × C | 4 (C melhor) | 3 (B melhor: 1 `complete → partial`, 2 `complete → absent`, todos no DAN-121 r2) | 3 voltam de `unknown` | +13 / −3 |

**Onde B é melhor que C:** só no DAN-121 r2. B troca um finding análogo (DAN-109) por trechos mais longos do esperado.
C, preso à sobra de cerca de 4,7 mil caracteres, corta parte deles. **Onde C é melhor que B:** no DAN-018 r2, porque
B exclui o esperado.

### 3.4 Por caso e rodada [V]

| Caso | Rodada | A: C / P / S / A / U | B | C | Required completos A / B / C | Caracteres A / B / C | Findings apresentados A / B / C | Trechos truncados A / B / C |
|---|---|---|---|---|---|---|---|---|
| DAN-211 | 1 | 3 / 2 / 2 / 4 / 0 | 4 / 4 / 0 / 3 / 0 | 4 / 4 / 0 / 3 / 0 | 2 / 2 / 2 | 17.873 / 24.675 / 24.696 | 8 / 8 / 8 | 11 / 1 / 0 |
| DAN-125 | 1 | 0 / 0 / 0 / 10 / 0 | 0 / 0 / 0 / 10 / 0 | 0 / 0 / 0 / 10 / 0 | 0 / 0 / 0 | 14.640 / 15.940 / 15.940 | 8 / 8 / 8 | 3 / 0 / 0 |
| DAN-164 | 1 | 1 / 5 / 0 / 4 / 0 | 5 / 3 / 0 / 2 / 0 | 5 / 3 / 0 / 2 / 0 | 0 / 2 / 2 | 17.914 / 27.046 / 27.174 | 8 / 8 / 8 | 13 / 1 / 0 |
| DAN-121 | 1 | 2 / 3 / 0 / 3 / 0 | 8 / 0 / 0 / 0 / 0 | 8 / 0 / 0 / 0 / 0 | 0 / 2 / 2 | 16.359 / 25.308 / 25.524 | 8 / 8 / 8 | 11 / 3 / 0 |
| DAN-121 | 2 | 2 / 3 / 0 / 3 / 0 | 8 / 0 / 0 / 0 / 0 | 5 / 1 / 0 / 2 / 0 | 0 / 2 / 1 | 25.301 / 28.808 / 30.000 | 5 / 4 / 5 | 16 / 1 / 15 |
| DAN-197 | 1 | 3 / 2 / 0 / 2 / 0 | 4 / 2 / 0 / 1 / 0 | 4 / 2 / 0 / 1 / 0 | 0 / 0 / 0 | 8.147 / 9.354 / 9.354 | 8 / 8 / 8 | 3 / 0 / 0 |
| DAN-018 | 1 | 4 / 1 / 0 / 4 / 0 | 7 / 2 / 0 / 0 / 0 | 7 / 2 / 0 / 0 / 0 | 1 / 2 / 2 | 17.256 / 22.687 / 22.891 | 8 / 8 / 8 | 8 / 1 / 0 |
| DAN-018 | 2 | 4 / 1 / 0 / 2 / 2 | 0 / 0 / 0 / 4 / 5 | 5 / 2 / 0 / 0 / 2 | 1 / 0 / 2 | 25.625 / 21.164 / 29.997 | 5 / 3 / 5 | 16 / 2 / 14 |
| DAN-104 | 1 | 3 / 1 / 0 / 4 / 0 | 8 / 0 / 0 / 0 / 0 | 8 / 0 / 0 / 0 / 0 | 1 / 3 / 3 | 18.838 / 27.275 / 27.381 | 8 / 8 / 8 | 14 / 2 / 0 |
| DAN-145 | 1 | 4 / 2 / 0 / 2 / 0 | 5 / 2 / 0 / 1 / 0 | 5 / 2 / 0 / 1 / 0 | 2 / 2 / 2 | 17.302 / 22.543 / 22.543 | 8 / 8 / 8 | 9 / 0 / 0 |

## 4. Perguntas específicas

**DAN-211: os mecanismos essenciais passaram de `summary_only` para `complete`?** **Não.** Passaram para `partial`
[V], em B e em C:
- as partes a e b (chunks 012 e 013, antes cortados) agora chegam inteiras;
- a parte c dos dois mecanismos (chunk 016: condição de muitos streams com churn alto; freelist de 7,8 MB regravada
  a cada append) foi **descartada antes da formatação**, por `limit_n` na busca de correções;
- nenhuma formatação recupera um chunk que não entrou nos findings.

**Evidências que continuam ausentes por perdas anteriores à formatação [V].** Nas primeiras rodadas com C, **nenhuma**
citação anotada fica truncada: todo o incompleto restante vem de seleção ou recuperação.

| Caso | Elementos incompletos em C | Causa |
|---|---|---|
| DAN-125 | 10 `absent` | post-mortem não recuperado |
| DAN-211 | E03 e E04 `partial`; E06, E07 e E11 `absent`; E08 e E10 `partial` | chunks 016, 006, 010 e 011 descartados na seleção |
| DAN-164 | E05 e E08 `absent`; E06, E07 e E09 `partial` | descartes na seleção |
| DAN-197 | E01 e E02 `partial` (`required`); E07 `absent` | descartes na seleção |
| DAN-018 | E07 e E08 `partial` | descartes na seleção |
| DAN-145 | E04 e E08 `partial`; E06 `absent` | descartes na seleção |

DAN-121 e DAN-104 ficam completos em C.

**B exclui findings nas rodadas de refinamento?** **Sim** [V]:
- DAN-121 r2 exclui mais um análogo;
- DAN-018 r2 exclui mais dois findings, entre eles o post-mortem esperado, com regressões de cobertura.

Nas primeiras rodadas, B não exclui nada.

**C preserva mais conhecimento sem aumentar o limite global?** **Sim**, dentro do que foi medido [V]:
- o limite de 30.000 fica igual (máximo renderizado: 30.000);
- todo o conteúdo e os findings de A são mantidos;
- nenhuma regressão em nenhuma rodada;
- na consolidação, C tem a maior cobertura: 36 elementos completos, 12 dos 22 `required`;
- o custo foi de +28% de caracteres no texto dos findings (+37% nas primeiras rodadas);
- nas rodadas 1, a sobra já cobria todo o corte, então C equivale a não truncar trechos.

**DAN-125 continua sem cobertura do post-mortem esperado?** **Sim** [V]:
- os 10 elementos continuam `absent` nas três variantes;
- B e C só alongam os trechos de análogos (+1.300 caracteres);
- a perda está na recuperação, fora do alcance da formatação.

## 5. Custos de contexto [V]

| Agrupamento | A | B | C |
|---|---|---|---|
| Texto dos findings: média por rodada, primeiras rodadas | 16.041 | 21.854 | 21.938 |
| Texto dos findings: média por rodada, refinamento | 25.463 | 24.986 | 29.999 |

- A mensagem do usuário cresce na mesma medida (o prefixo é igual).
- Os tokens de entrada do Diagnóstico não são medidos: o cliente não os devolve (Fase 0B). Não há estimativa de
  tokens.

## 6. Limitações

- **Sem Diagnóstico:** cobertura maior não é diagnóstico melhor; a resposta do modelo a mais contexto (atenção,
  confusão com análogos, confiança) não foi medida (4B.2).
- **Referência preliminar e granularidade:** a referência ainda espera validação humana, e a divisão em partes
  influencia `complete` e `partial`.
- **Amostra:** pequena e escolhida para investigação, com uma execução por caso; 10 rodadas de 8 casos.
- **Medida:** só as citações anotadas do post-mortem esperado. O ganho ou perda de informação útil em análogos não é
  medido. O B, ao excluir análogos, pode perder informação que a referência não avalia.
- **`unknown`:** as 6 citações do DAN-018 r2 continuam `unknown` em todas as variantes. No B, por isso, elementos
  sem entrega viram `unknown` e não `absent`.
- **Findings excluídos em A:** o conteúdo dos findings excluídos nas rodadas 2 vem do corpus e não é verificável por
  hash. Nenhuma variante os apresenta: B só exclui mais e C mantém o conjunto de A.
- **Resumos:** os resumos dos incidentes continuam fora da ligação com as citações.
- **Regra do C:** é uma regra possível entre várias, decidida antes da execução e sem rótulos. Não foi otimizada.

## 6.1 Ressalva: como o limite de 30.000 é contado em A e B [V]

- **Como o código atual conta** (`_findings_blocks`), e com ele as variantes A e B: o limite global vale para a
  **soma dos blocos** dos findings. Os separadores `"\n\n"` entre blocos e a nota de exclusão ("N more past
  incidents left out for length") ficam de fora, então o texto renderizado pode passar um pouco de 30.000.
- **Caso sintético:** a revisão externa reproduziu um texto de 30.045 caracteres.
- **Renderizações reais:** nenhuma das 30 do 4B.1 passou de 30.000. O maior texto de B foi de 28.808 caracteres
  (soma dos blocos 28.757).
- **Variante C:** controla o texto **efetivamente renderizado**, com rótulos, separadores e marcadores.
- **Decisão [D]:** o comportamento de A não foi alterado; A continua sendo o código de produção.

## 7. Próximos passos

- **4B.2:** rodar o Diagnóstico real com A e C, com as mesmas entradas e três repetições por variante. O protocolo
  e o runner estão preparados (`E5_RAG_Context_Formatting_Diagnosis_4B2.md`); a execução real aguarda autorização.
- **Variante D (seleção)**, para as perdas anteriores à formatação. Os dados indicam que, depois do C, a maior parte
  do que falta vem do `limit_n` das buscas internas e da consolidação [A].
