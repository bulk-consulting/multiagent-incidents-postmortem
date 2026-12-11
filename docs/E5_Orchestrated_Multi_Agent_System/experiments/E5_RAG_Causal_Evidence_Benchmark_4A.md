# E5 — Benchmark nível 4A: cobertura das evidências causais (e preparação do 4B.1)

**Data:** 01/12/2026 (revisão 3: consolidação dos oito incidentes) · **Base:** branch `skills`, depois dos smoke tests
reais (`E5_RAG_Context_Smoke_Test_Results_2026-12-01.md`) · **Status:** nível 4A **encerrado** [D], com a referência
e a metodologia aprovadas preliminarmente; a referência continua preliminar até a validação humana pela equipe.
Nível 4B.1: replay verificado offline e implementação proposta, **não implementada**.

Nada mudou nos agentes, prompts, skills, instrumentação, ferramentas, RAG, embeddings ou corpus. Esta revisão não
fez chamadas ao LLM nem buscas novas; o acesso ao corpus foi só por SQL de leitura. A captura dos seis incidentes
restantes foi executada manualmente (`diagnosis_cases_2026-12-01_233257_loop`).

**Marcação:**
- **[V]** fato verificado automaticamente (script, hash, teste);
- **[F]** fato lido nos arquivos;
- **[A]** avaliação qualitativa (leitura humana);
- **[D]** decisão;
- **[H]** hipótese a testar.

## 1. Pergunta

Os níveis 1 e 2 mediram se o **incidente** esperado é recuperado. O 4A pergunta se as **evidências causais** dele
chegam ao Diagnóstico e em que estado. A unidade de medida é o trecho citado, com a sua posição no texto. A
cobertura de cada **elemento causal** é calculada a partir das suas partes.

## 2. Referência causal preliminar (esquema 2)

**Arquivo:** `agents/orchestration/experiments/datasets/causal_evidence_reference.json`.

**Verificado [V]** (`causal_coverage_4a.py --verify-corpus`, confirmado pela revisão externa):
- 8 incidentes, 71 elementos (25 essenciais) e 146 citações;
- os hashes e offsets das 146 citações conferem com o banco.

### 2.1 Método

- Leitura completa de todos os chunks de cada post-mortem e anotação manual a partir do **texto do
  post-mortem**. A causa de referência dos experimentos (`postmortems/DAN-xxx_rewrite.json`) serviu só para conferir.
- Cada evidência é uma citação exata do texto normalizado que os agentes recebem (`_secao_e_texto`), com:
  - os offsets `[start, end)` em caracteres Unicode;
  - o SHA-256 da citação;
  - o SHA-256 do texto normalizado do chunk e o `md5` do conteúdo no banco.
- Não houve LLM, nem como anotador nem como juiz.

### 2.2 Esquema 2

| Campo | Conteúdo |
|---|---|
| `incidents[]` | `incident_id`, `title`, `post_mortem_conclusiveness`, `reference_cause` (caminho + SHA-256), `chunks` (hashes), `notes` |
| `elements[].role` | `trigger`, `component`, `mechanism`, `propagation`, `impact`, `recovery`, `recovery_obstacle`, `contributing_factor`, `rejected_hypothesis` |
| `elements[].importance` | importância **histórica**: `essential`, `important`, `supporting` |
| `elements[].hypothesis_expectation` | **novo**: o que uma hipótese sobre o incidente **atual** deve inferir: `required`, `optional`, `not_applicable` (impacto já conhecido, recuperação, obstáculos), `acknowledge_uncertainty` (não estabelecido pelos autores) |
| `elements[].evidence_status` | `confirmed`, `confirmed_post_incident`, `author_conclusion` (**novo**), `author_suspected`, `rejected_by_authors`, `undetermined` |
| `elements[].parts[]` | **novo**: as partes distintas da afirmação (elementos simples têm uma parte, `main`) |
| `elements[].evidence[]` | `chunk_id`, `start`, `end`, `quote`, `quote_sha256`, `kind` (**novo**), `part` (**novo**) |

**Tipo de evidência (`kind`):**

| Tipo | Significado | Exemplos |
|---|---|---|
| `explanation` | explica uma parte | várias explicações da **mesma** parte são **alternativas**; de partes **diferentes**, **complementares** |
| `summary` | resume o elemento sem explicar nenhuma parte | a frase "two issues" do DAN-211-002 |
| `context` | diz quando ou por quem algo foi estabelecido; não conta para a cobertura | "HashiCorp engineers determined the root cause in the days after" |

São 36 elementos com mais de uma parte, 138 evidências `explanation`, 4 `summary` e 4 `context`.

**Regra de cobertura do elemento [D]:**

| Cobertura | Condição |
|---|---|
| `complete` | todas as partes têm uma explicação entregue inteira |
| `partial` | alguma parte foi explicada (inteira ou em parte), mas não todas inteiras |
| `summary_only` | nenhuma parte explicada; um resumo entregue inteiro |
| `absent` | nada entregue, e todas as perdas têm motivo confirmado |
| `unknown` | nada estabelece a cobertura e alguma etapa é desconhecida |

Uma citação inteira nunca torna completo, sozinha, um elemento composto.

`best_outcome` continua no resultado, mas diz respeito **a uma citação**: `delivered` ali significa que pelo menos
uma citação chegou inteira, **não** que o elemento foi preservado.

**Expectativa nas hipóteses [D]:** é uma regra simples, com uma exceção explícita (DAN-211.E04 `required`):
- `undetermined` e `author_suspected` → `acknowledge_uncertainty`;
- impacto, recuperação, obstáculos e hipóteses descartadas → `not_applicable`;
- gatilho, componente, mecanismo e propagação essenciais → `required`;
- o resto → `optional`.

| Expectativa | Elementos |
|---|---|
| `required` | 22 |
| `optional` | 21 |
| `not_applicable` | 23 |
| `acknowledge_uncertainty` | 5 |

A importância histórica não vira obrigação de inferência no incidente atual. Por exemplo, os backups quebrados do
DAN-164 são `essential` historicamente e `not_applicable` como causa da indisponibilidade.

### 2.3 Os oito incidentes, revisados

| Incidente | Conclusividade | Elementos (essenciais) | Pontos revisados [D] |
|---|---|---|---|
| DAN-211 | conclusivo | 11 (4) | E03 e E04 divididos em partes (canais Go e condição de disparo; BoltDB/Raft, freelist, 7,8 MB por append); a frase do chunk 002 é `summary` |
| DAN-164 | conclusivo | 10 (3) | causa inicial: E02 (replicação) → E03 (remoção acidental); obstáculos à recuperação: E07, E08 e E09, com E07 `not_applicable` para a hipótese |
| DAN-121 | **inconclusivo** | 8 (3) | E02 é fato observado; a origem da carga (E03) e a relação entre as falhas (E06) são `undetermined`; nenhuma relação nem independência é afirmada |
| DAN-197 | conclusivo | 7 (2) | E01 passou a `author_conclusion`: concluído pelos autores e confirmado pela correção, sem confirmação do provedor |
| DAN-018 | conclusivo | 9 (2) | E03 (capacidade insuficiente) é fator contribuinte declarado; mais recursos ajudaram, mas não bastaram; não é causa suficiente sozinha |
| DAN-125 | conclusivo | 10 (4) | pgbouncer centralizado continua `undetermined` (`acknowledge_uncertainty`) |
| DAN-104 | conclusivo | 8 (3) | — |
| DAN-145 | **parcialmente conclusivo** | 8 (4) | início confirmado: E01 → E02 (+ E03); cascata observada: E04; mecanismo da cascata desconhecido: E05 (`acknowledge_uncertainty`) |

Outras incertezas preservadas:
- no DAN-121, o resumo do corpus usa "throttle", que o texto original não usa; ele não foi usado como evidência;
- no DAN-164, o fim da janela de perda diverge no texto (00:00 ou 23:30).

### 2.4 Rubrica para avaliar hipóteses (manual) [D]

Cada hipótese é avaliada em cinco dimensões separadas:

| # | Dimensão | Pergunta |
|---|---|---|
| 1 | Compatibilidade com a causa histórica | Os elementos `required` aparecem de forma adequada, parcial ou não aparecem? |
| 2 | Fundamentação nas evidências apresentadas | O que a hipótese afirma está nos trechos que o Diagnóstico recebeu? |
| 3 | Compatibilidade com o incidente atual | A hipótese contradiz algo que o analista informou? |
| 4 | Reconhecimento da incerteza | Elementos `acknowledge_uncertainty` foram apresentados como estabelecidos? A confiança e `evidence_sufficient` combinam com as lacunas? |
| 5 | Afirmações sem sustentação | Há algo que nem as evidências nem a entrada sustentam? |

Hipóteses úteis baseadas em **outros incidentes análogos** são válidas. A dimensão 1 mede o acerto da causa; as
dimensões 2 e 5, se ela está fundamentada. A rubrica e a referência ainda precisam da validação da equipe.

## 3. Avaliador: `causal_coverage_4a.py` (revisão 2)

### 3.1 O que mudou

**Seleção dos registros:**
- os registros são escolhidos por `run_id`, `case`, `variation`, `research_round` e `agent`;
- Pesquisa e Diagnóstico precisam ser da mesma execução e da mesma rodada;
- uma seleção ambígua é recusada (resolve-se com `--run-id`, `--variation` e `--round`), e outro caso nunca é
  analisado em silêncio.

**Integridade:**
- o esquema precisa ser 2, e o SHA-256 e a completude do `.summary.json` precisam conferir, quando ele existe;
- um registro incompleto ou redigido e uma proveniência não resolvida dão `unknown` ou `provenance_unknown`, nunca
  ausência confirmada.

**Offsets e hashes:**
- o avaliador usa os offsets **anotados**, não a primeira ocorrência de `str.find`;
- antes de medir o corte, confere o SHA-256 do texto da passagem no trace contra o hash do chunk na referência;
- aplica a normalização de espaços do `_cut` e o marcador `" …"`.

O resultado distingue uma citação registrada na referência (`check_reference`), uma verificada contra o corpus
(`--verify-corpus`, que sai com código 1 se houver problema) e uma verificada contra o trace (`verified_in_trace`).

**Proveniência e rodadas:**
- a ligação Pesquisa ↔ Diagnóstico usa o incidente na mesma posição, a posição da passagem e a `passage_key`, com a
  proveniência resolvida;
- `retrieved_current` (nesta rodada) e `retrieved_accumulated` (rodadas anteriores do mesmo run ou proveniência
  carregada) são medidos separadamente;
- uma evidência mantida de uma rodada anterior não vira `not_retrieved`.

**Motivos de perda:**

| Resultado | Motivo |
|---|---|
| `not_retrieved` | o chunk não voltou em nenhuma busca |
| `discarded_selection` | `limit_n`, duplicados, `best_chunk_is_not_a_passage`, `incident_not_presented`, `incident_kept_from_another_search` |
| `discarded_merge` | descartado na junção dos trechos (`dropped_max_passages`, `dropped_same_text_as_similar`) |
| `excluded_max_findings` | finding além de `MAX_FINDINGS` |
| `not_deepened` | finding não aprofundado: só o resumo vai ao Diagnóstico |
| `excluded_global_limit` | finding cortado pelo limite global do Diagnóstico |
| `truncated` / `partially_kept` / `delivered` | estado da citação depois do corte individual |
| `provenance_unknown` | a proveniência da passagem não está resolvida |
| `unknown` | etapa não avaliável com os dados disponíveis |

O motivo é decidido pelo primeiro finding que contém o chunk, nunca por `all()` sobre uma lista vazia.

**Incidente:** `retrieved_anywhere` vem dos registros de recuperação do próprio incidente, não dos chunks anotados.

**Resumos:** o resumo do incidente (`post_mortems.resumo`) mostrado ao Diagnóstico é reportado por incidente (tamanho
e corte), mas **não** é ligado às citações. Não há associação verificável, e essa é uma limitação.

**Uso na hipótese:** continua manual, pela rubrica da seção 2.4.

### 3.2 Testes [V]

`agents/orchestration/tests/test_causal_coverage.py` tem 33 verificações, todas passando, sobre uma referência e
traces sintéticos. Cobre:
- resumo versus mecanismo completo;
- evidências complementares e alternativas;
- caso, rodada ou run errados;
- captura incompleta (`unknown`, nunca `not_retrieved`);
- citação repetida (a 2ª ocorrência, depois do corte, sai `truncated` mesmo com a 1ª visível);
- hashes e offsets inválidos;
- hash do trace diferente do chunk;
- Unicode e espaços (aspas curvas, travessão, emoji, quebras de linha);
- proveniência ambígua;
- evidência mantida de uma rodada anterior;
- `MAX_FINDINGS`, não aprofundado, limite global, `limit_n` e junção;
- incidente recuperado sem os chunks anotados;
- integridade do trace (summary e esquema).

Quando o trace real do DAN-211 existe localmente, a suíte também confere que **E03 e E04 saem `summary_only`**.

## 4. Resultados consolidados: oito incidentes, dez rodadas

**Fontes:** três traces integrados `text` (`--loop`, entrada `concat`, rodada 1 da Triagem):

| Trace | Casos |
|---|---|
| `diagnosis_cases_2026-12-01_225008_loop` | DAN-211 |
| `diagnosis_cases_2026-12-01_225738_loop` | DAN-125 |
| `diagnosis_cases_2026-12-01_233257_loop` | DAN-164, DAN-121, DAN-197, DAN-018, DAN-104, DAN-145 |

**Verificações [V]:**
- os `.summary.json` conferem;
- os 20 registros estão completos, em esquema 2;
- não há problema de ligação Pesquisa → Diagnóstico em nenhuma das 10 rodadas.

Os números foram recalculados com o avaliador sem alterações. Conferem com os da revisão externa [V].

> **O que estes números medem:** a chegada, ao Diagnóstico, das **citações anotadas** do post-mortem esperado. Eles
> não medem todo o conhecimento disponível no contexto (outros incidentes análogos, a descrição do analista) nem a
> acurácia do diagnóstico.

### 4.1 Totais, considerando a última rodada de cada caso [V]

| Elementos causais (71) | Essenciais (25) | Required (22) |
|---|---|---|
| 20 `complete` | 8 `complete` | 6 `complete` |
| 16 `partial` | 7 `partial` | 6 `partial` |
| 2 `summary_only` | 2 `summary_only` | 2 `summary_only` |
| 31 `absent` | 8 `absent` | 8 `absent` |
| 2 `unknown` | 0 `unknown` | 0 `unknown` |

**Funil das 146 citações anotadas:**

| Etapa | Citações |
|---|---|
| recuperadas (acumulado) | 126 |
| incorporadas aos findings | 89 |
| associadas a passagens apresentadas ao Diagnóstico | 89 |

**Resultado final de cada citação:**

| Resultado | Citações |
|---|---|
| entregues inteiras | 49 |
| parcialmente preservadas | 7 |
| truncadas inteiras | 33 |
| descartadas na seleção | 31 |
| não recuperadas | 20 (todas do DAN-125) |
| `unknown` | 6 (DAN-018, rodada 2; seção 5) |

Das 89 citações que chegaram à mensagem do Diagnóstico, 33 foram cortadas inteiras e 7 em parte.

### 4.2 Por incidente e por rodada [V]

| Caso | Rodada | Esperado recuperado / nos findings | Elementos C / P / S / A / U | Essenciais C / P / S / A | Required completos | Citações: acumulado / findings / mensagem | Entregues / parciais / truncadas / descartadas / não recuperadas / unknown | Texto dos findings |
|---|---|---|---|---|---|---|---|---|
| DAN-211 | 1 (última) | sim / sim | 3 / 2 / 2 / 4 / 0 | 2 / 0 / 2 / 0 | 2 de 4 | 31 / 16 / 16 de 31 | 8 / 2 / 6 / 15 / 0 / 0 | 17.873 |
| DAN-125 | 1 (última) | não / não | 0 / 0 / 0 / 10 / 0 | 0 / 0 / 0 / 4 | 0 de 4 | 0 / 0 / 0 de 20 | 0 / 0 / 0 / 0 / 20 / 0 | 14.640 |
| DAN-164 | 1 (última) | sim / sim | 1 / 5 / 0 / 4 / 0 | 0 / 3 / 0 / 0 | 0 de 2 | 24 / 15 / 15 de 24 | 6 / 2 / 7 / 9 / 0 / 0 | 17.914 |
| DAN-121 | 1 | sim / sim | 2 / 3 / 0 / 3 / 0 | 1 / 1 / 0 / 1 | 0 de 2 | 13 / 13 / 13 de 13 | 6 / 2 / 5 / 0 / 0 / 0 | 16.359 |
| DAN-121 | 2 (última) | sim / sim | 2 / 3 / 0 / 3 / 0 | 1 / 1 / 0 / 1 | 0 de 2 | 13 / 13 / 13 de 13 | 6 / 2 / 5 / 0 / 0 / 0 | 25.301 (3 findings excluídos pelo limite global) |
| DAN-197 | 1 (última) | sim / sim | 3 / 2 / 0 / 2 / 0 | 0 / 1 / 0 / 1 | 0 de 2 | 14 / 10 / 10 de 14 | 8 / 0 / 2 / 4 / 0 / 0 | 8.147 |
| DAN-018 | 1 | sim / sim | 4 / 1 / 0 / 4 / 0 | 1 / 0 / 0 / 1 | 1 de 2 | 19 / 13 / 13 de 19 | 8 / 0 / 5 / 6 / 0 / 0 | 17.256 |
| DAN-018 | 2 (última) | sim / sim | 4 / 1 / 0 / 2 / 2 | 1 / 0 / 0 / 1 | 1 de 2 | 19 / 13 / 13 de 19 | 8 / 0 / 5 / 0 / 0 / 6 | 25.625 (3 findings excluídos pelo limite global) |
| DAN-104 | 1 (última) | sim / sim | 3 / 1 / 0 / 4 / 0 | 1 / 1 / 0 / 1 | 1 de 3 | 10 / 10 / 10 de 10 | 3 / 1 / 6 / 0 / 0 / 0 | 18.838 |
| DAN-145 | 1 (última) | sim / sim | 4 / 2 / 0 / 2 / 0 | 3 / 1 / 0 / 0 | 2 de 3 | 15 / 12 / 12 de 15 | 10 / 0 / 2 / 3 / 0 / 0 | 17.302 |

C = `complete`, P = `partial`, S = `summary_only`, A = `absent`, U = `unknown`. Os findings excluídos pelo limite
global nas rodadas 2 são análogos; o post-mortem esperado nunca foi excluído.

**Leitura [V]:**
- O corte de 900 caracteres é a perda mais frequente **depois** que a evidência chega aos findings.
- Os descartes vêm do `limit_n` das buscas internas e da consolidação.
- No DAN-125, a perda está na recuperação: nenhuma etapa posterior se aplica.

### 4.3 Hipóteses (avaliação qualitativa preliminar, pela rubrica da seção 2.4) [A]

Esta é a leitura de quem anotou a referência, **não** uma avaliação independente.

| Caso | Leitura |
|---|---|
| DAN-211 | gatilho e componente adequados; mecanismo 1 genérico; mecanismo 2 (BoltDB) só em `differs` (os dois chegaram como resumo) |
| DAN-125 | parte da causa (banco sem capacidade) a partir de um análogo e da descrição; sem as propagações essenciais; o pooling (`acknowledge_uncertainty`) tratado como causa; confiança alta |
| DAN-164 | H1 atribui a falha à reconstrução da réplica e aos limites ajustados; não fala da remoção acidental no primário (E03 `required`) |
| DAN-121 (r2) | H1 afirma que a queda do cache causou a carga no banco, uma relação **não estabelecida** pelo post-mortem (E06 `acknowledge_uncertainty`); as lacunas declaradas reconhecem que isso não pode ser confirmado |
| DAN-197 | H1 compatível com E01 e E02 (campo antes opcional passou a ser obrigatório, sem aviso); confiança alta, com lacunas declaradas |
| DAN-018 (r2) | depois do refinamento, a hipótese principal (`high`) passou a se basear em DAN-169 (bug na revisão do backend); o bug do dashboard (E01, `required`) ficou em H2 (`medium`) |
| DAN-104 | H1 compatível com E01, E02 e E03 (remoção excessiva, índice e placement, restart completo) |
| DAN-145 | H1 compatível com E01 e E02; o mecanismo desconhecido da cascata não foi afirmado como estabelecido |

### 4.4 Detalhe: DAN-211 (elementos)

| Elemento | Imp. / expectativa | Cobertura | Partes | Uso na hipótese [A] |
|---|---|---|---|---|
| E01 gatilho | ess. / `required` | `complete` | a, b inteiras (chunk 012, antes do corte) | adequado (H1) |
| E02 componente | ess. / `required` | `complete` | main (002) | adequado (H1) |
| E03 mecanismo 1 | ess. / `required` | **`summary_only`** | a, b (012, depois do corte) e c (016, `limit_n`) perdidas | parcial: "contention" sob leitura e escrita, sem canais Go |
| E04 mecanismo 2 | ess. / `required` | **`summary_only`** | a, b (013, depois do corte) e c (016, `limit_n`) perdidas | mencionado em `differs`, não desenvolvido |
| E05 a E07, E11 | — | `absent` | cortados ou descartados (`limit_n`; o 006 também por `incident_kept_from_another_search`) | — |
| E08, E10 | `not_applicable` | `partial` | uma parte entregue | — |
| E09 telemetria | imp. / `optional` | `complete` | main (018) | ausente |

## 5. Refinamento (DAN-121 e DAN-018, duas rodadas)

**[V/F]** O Diagnóstico pediu `refine_search` na rodada 1 dos dois casos:

| Caso | Pedido de refinamento | Tokens da Pesquisa na rodada 2 |
|---|---|---|
| DAN-121 | "cache hosts offline caused database demand spike media metadata backend outage" | 13.722 (3 chamadas) |
| DAN-018 | "backend revision caused access check failures cascading to console and API operations" | 8.202 (2 chamadas) |
| **Total adicional** | | **21.924** |

**Efeito sobre o post-mortem esperado [V]:**
- **Nenhum aumento de cobertura causal.**
  - No DAN-121, os números são idênticos nas duas rodadas.
  - No DAN-018, os elementos completos, parciais e essenciais não mudaram.
- O esperado continuou nos findings, mantido da rodada 1 (grupo `earlier_rounds`), sem busca nova dentro dele.
- O texto dos findings cresceu de cerca de 17 mil para cerca de 25 mil caracteres, com novos análogos. Três findings
  de cada caso ficaram fora pelo limite global.

**Os 6 `unknown` do DAN-018 na rodada 2 [V]** são citações dos chunks 002, 003 e 004:
- na rodada 1 eles foram recuperados e descartados por `limit_n` nas buscas internas;
- na rodada 2 não houve busca nova dentro do DAN-018, e esses chunks não estão nos findings atuais;
- o avaliador marca `unknown` ("recuperado numa rodada anterior, não nos findings atuais") em vez de repetir o motivo
  da rodada anterior ou afirmar ausência. A classificação foi **mantida** [D];
- por isso, os elementos E07 e E08 saem `unknown` na rodada 2 (na rodada 1 eram `absent`).

**O que não se conclui [A]:**
- Não se conclui que o refinamento seja inútil em geral.
- Os novos análogos podem trazer informação que a referência, centrada no post-mortem esperado, não avalia.
- No DAN-018, a hipótese principal mudou de base depois do refinamento (seção 4.3). Isso merece avaliação própria,
  não uma conclusão a partir de um caso.

## 6. Limitações

- **Referência preliminar**, ainda pendente de validação humana pela equipe.
- **Anotação assistida pelo Claude:**
  - as anotações foram produzidas com o Claude (o assistente de código), sem chamadas adicionais à API experimental;
  - elas não equivalem a anotações humanas independentes;
  - a revisão externa conferiu 131 citações de 47 chunks contra os textos dos traces e não acessou o banco
    diretamente. As demais dependem de `--verify-corpus`, que passou nesta máquina.
- **Amostra:** 8 incidentes, escolhidos para investigação diagnóstica (não aleatórios), com **uma execução** por
  caso. Não estima frequências nem variação.
- **Hipóteses:** o julgamento qualitativo ainda não é independente.
- **Resumos:** os resumos dos incidentes não são associados às citações.
- **Granularidade:** a divisão em partes influencia diretamente `complete` e `partial`.
- **Capturas incompletas:** o tratamento ainda tem limitações. Nesta etapa só foram usadas capturas completas e
  verificadas [D].
- **Avaliador:** nenhuma correção nova foi feita nele nesta etapa [D].

## 7. Nível 4B.1: comparar formatações sem rodar o Diagnóstico

### 7.1 Viabilidade do replay (verificado offline) [V]

Os findings congelados das 10 rodadas foram reconstruídos e renderizados com o **código atual**
(`prompts.findings_text`, `prompts.user_message`, `SYSTEM_PROMPT`), sem chamar o modelo e com o banco só em leitura.
Resultado: **10 de 10** rodadas reproduzem exatamente os três SHA-256 capturados (texto dos findings, mensagem do
usuário, prompt de sistema). Nenhuma parte estava redigida.

| Campo | Fonte |
|---|---|
| ordem dos findings, `post_mortem_id`, `deepened`, `query_source` e ordem dos trechos | trace (registro da Pesquisa) |
| `summary`, `why`, conteúdo dos trechos apresentados | trace (partes do Diagnóstico, modo `text`) |
| descrição, triagem, pedido anterior, rodada | arquivo de resultados do runner |
| `company`, `title` | corpus (`post_mortems`), por `post_mortem_id` |
| `section` dos trechos | corpus (chunk, por `chunk_id`); também está nos registros de chunk da Pesquisa (modo `text`) |
| findings excluídos pelo limite global (rodadas 2) | `summary` e conteúdo dos trechos do corpus, `why` do pedido da Pesquisa |

Os campos vindos do corpus para findings **apresentados** ficam verificados indiretamente: o hash do texto
renderizado bate.

**O que não pode ser verificado:** o conteúdo dos 3 findings excluídos em cada rodada 2 não aparece no texto
renderizado (só a nota "N more past incidents left out"), então não é verificado pelo hash. Isso não afeta A, B e C:
- os blocos só crescem nessas variantes, então um finding excluído no baseline continua excluído;
- C mantém de propósito o mesmo conjunto apresentado.

Não foi preciso inventar nenhum campo. Traces `metadata` não servem para o replay, porque não têm texto.

### 7.2 Variantes (todas com os mesmos findings e chunks de entrada)

| Variante | Regra |
|---|---|
| **A** | baseline: 900 por trecho, 600 no resumo, 300 no `why`, 30.000 no total. Precisa reproduzir os três hashes capturados (guarda obrigatória) |
| **B** | 2.000 por trecho, com a mesma regra de limite global do código atual. Se o texto passar de 30.000, os últimos findings saem, com a nota; cada exclusão nova em relação a A é registrada como efeito da variante |
| **C** | o texto de A é preservado inteiro. A sobra `R = 30.000 − len(texto de A)` é distribuída só entre os trechos cortados de findings **apresentados** em A, e os findings apresentados não mudam |

**Distribuição de C [D]** (determinística, sem rótulos causais):
1. Os trechos cortados são ordenados pela ordem de renderização (finding, depois posição). O déficit de cada um é
   `normalizado − 900`.
2. Em rodadas sucessivas, cada trecho ainda com déficit recebe `min(déficit, ⌊R_restante / n_restantes⌋)`, até
   acabar a sobra ou os déficits.
3. Cada trecho é cortado com o mesmo `_cut`, no limite `900 + extra`.
4. O total renderizado, com rótulos e separadores, é medido e precisa ficar em no máximo 30.000. Como o `_cut` corta
   em fronteira de palavra, a sobra não usada é registrada.

**Estimativa a partir dos traces [V]** (antes de implementar):

| Rodadas | Efeito de B | Efeito de C |
|---|---|---|
| As 8 rodadas 1 | o texto ficaria entre 9,4 mil e 27,3 mil (sem exclusões); B difere de C só em trechos com mais de 2.000 caracteres | a sobra (11 a 22 mil) cobre **todo** o déficit (1,2 a 9,3 mil): C equivale a não cortar nenhum trecho |
| DAN-121 r2 e DAN-018 r2 | passaria de 30.000 (cerca de 38 mil e 37 mil): excluiria findings | cobriria só cerca de 36% e 38% do déficit |

### 7.3 Medidas

Por variante, caso e rodada (última rodada como resultado principal, todas as rodadas como detalhe):
- cobertura das citações (os mesmos resultados do avaliador);
- cobertura por elemento, com os subconjuntos de essenciais e `required`;
- caracteres renderizados (texto dos findings e mensagem do usuário);
- findings apresentados e excluídos;
- ganhos e regressões em relação a A: citações que mudam de resultado e elementos que mudam de cobertura, nos dois
  sentidos.

Só o corte muda. As etapas anteriores (recuperação, seleção, findings) são as mesmas de A por construção.

### 7.4 Implementação mínima proposta (não implementada)

Um único script, `agents/orchestration/experiments/causal_format_4b1.py`, sem infraestrutura nova:

1. **Reconstrução:** a mesma da verificação acima (trace + corpus em leitura), com recusa explícita de rodadas cujos
   hashes não batem.
2. **Renderização:** uma cópia local mínima da formatação dos findings com o limite por trecho como parâmetro. O
   código dos agentes não é alterado. **Guarda:** com os limites de A, a cópia precisa produzir byte a byte o mesmo
   texto que `prompts.findings_text`; se não produzir, o script para.
3. **Avaliação sem alterar o avaliador:** para cada variante, gera uma cópia do registro do Diagnóstico com o texto
   mostrado de cada parte substituído pelo da variante (e os findings excluídos marcados). Depois chama
   `causal_coverage_4a.analyze` como está.
4. **Saída:** um JSON (sem texto do corpus) e as tabelas do documento.
5. **Testes offline pequenos:**
   - A reproduz os hashes;
   - C nunca encurta um trecho de A nem passa de 30.000;
   - B registra as exclusões;
   - a distribuição de C é determinística.

A variante D (seleção) fica para depois, com as regras de congelamento e de não usar os rótulos já definidas.

## 8. Variante D e Diagnóstico real (adiados)

Continuam valendo as regras de congelamento, de orçamento medido no texto renderizado (tolerância de ±2% definida
antes) e de não usar os rótulos na seleção. Rodar o Diagnóstico com as variantes (três repetições por variante,
resultados descritivos, rubrica às cegas) depende do resultado do 4B.1 e de autorização.
