# E5 — Resultados dos smoke tests reais da instrumentação de contexto

**Data:** 01/12/2026 · **Base:** branch `skills` (instrumentação da seção 11 de
`E5_RAG_Context_Instrumentation_Plan.md`) · **Status:** três execuções reais concluídas e aprovadas [D]. A
instrumentação está encerrada [D].

Os números abaixo foram **recalculados diretamente dos arquivos** das execuções:
- **resultados** em `agents/orchestration/experiments/results/`;
- **traces** em `agents/orchestration/experiments/context_traces/`, que são locais e **não são versionados**. Os
  traces `text` têm texto do corpus, dos prompts e das respostas. Compartilhá-los, por exemplo num ZIP de revisão,
  exige autorização e uma verificação prévia de conteúdo sensível (segredos, dados pessoais).

Cada afirmação traz uma marcação:
- **[V] fato verificado automaticamente** (script, hash, teste);
- **[F] fato observado** nos arquivos;
- **[A] avaliação qualitativa** (leitura humana dos textos);
- **[D] decisão** (aprovação, escolha de método);
- **[H] hipótese** a verificar.

## 1. Execuções

| Execução | Runner | Entrada | Captura | Casos | Tempo |
|---|---|---|---|---|---|
| `research_scenarios_2026-12-01_224209_hybrid_rewrite` | Pesquisa isolada | `complete` (cenário A), rodada 1 da Triagem | `metadata` | DAN-104, DAN-125, DAN-211 | 12 s, 12 s, 11 s |
| `diagnosis_cases_2026-12-01_225008_loop` | Pesquisa → Diagnóstico, `--loop` | `concat` (cenário B), rodada 1 da Triagem | `text` | DAN-211 | 31 s |
| `diagnosis_cases_2026-12-01_225738_loop` | Pesquisa → Diagnóstico, `--loop` | `concat` (cenário B), rodada 1 da Triagem | `text` | DAN-125 | 25 s |

- **Pesquisa:** em todas as execuções fez 2 chamadas ao modelo. Os tokens por rodada foram:

  | Execução | DAN-104 | DAN-125 | DAN-211 |
  |---|---|---|---|
  | Isolada | 4.934 | 4.839 | 5.246 |
  | Integrada | — | 5.049 | 5.098 |

  Ficam na faixa do baseline da Fase 0A. **[F]**
- **Diagnóstico:** 1 turno, com a resposta válida na primeira tentativa. Os tokens continuam `null`, porque o
  cliente compartilhado com a Triagem não os devolve. **[F]**

## 2. Integridade e completude das capturas **[V]**

| Execução | Registros | Tamanho | SHA-256 (início) | Resumo `complete` | Esquema | Status dos registros | Falhas |
|---|---|---|---|---|---|---|---|
| isolada | 3 | 323.778 B | `610ff2de…` | sim | 2 | 3 × `complete`, `agent_status: ok` | 0 |
| DAN-211 | 2 | 749.676 B | `b6209475…` | sim | 2 | Pesquisa e Diagnóstico `complete` | 0 |
| DAN-125 | 2 | 595.658 B | `32663e02…` | sim | 2 | Pesquisa e Diagnóstico `complete` | 0 |

- O SHA-256 gravado no `.summary.json` confere com o arquivo nas três execuções.
- Todas as referências nos resultados têm `persisted: true`, `record_status: complete` e `status: complete`.
- Permissões: arquivos `0600` e diretórios `0700`; os traces são ignorados pelo git.
- No trace `metadata`, nenhuma chave `"text"`. A única string livre é a nota fixa `captured_at`.

## 3. Proveniência dos chunks **[V]**

Todas as passagens de todos os findings saíram `provenance_status: resolved`, com um único `chunk_id`:

| Execução | Passagens |
|---|---|
| isolada | 101 |
| DAN-211 | 41 |
| DAN-125 | 38 |
| **Total** | **180** |

Não houve chave ambígua, divergência de conteúdo nem proveniência ausente.

## 4. Consultas executadas e descartadas **[F]**

| Execução | Consultas do modelo | Usadas | Descartadas |
|---|---|---|---|
| isolada (3 casos) | 2 por caso | 2 | 0 |
| DAN-211 integrado | 3 | 2 | 1 (`max_queries_per_call`): "shared service discovery cluster degraded backend applications slow" |
| DAN-125 integrado | 3 | 2 | 1 (`max_queries_per_call`): "PostgreSQL tier downgrade performance degradation site unavailability" |

A consulta descartada não é executada, então **não se sabe** em que posição ela traria o incidente esperado
nestas execuções.

## 5. Recuperação, consolidação e aprofundamento **[F]**

| Caso (entrada) | Posição do esperado: descrição / consulta 1 / consulta 2 | Apresentado | Aprofundado | Na posição 1 dos findings |
|---|---|---|---|---|
| DAN-104 (`complete`) | 5 / 5 / 6 | 5º | sim | sim |
| DAN-125 (`complete`) | 8 / fora do Top 10 / 1 | 8º | sim | sim |
| DAN-211 (`complete`) | 5 / fora / 4 | 5º | sim (com DAN-115) | sim |
| DAN-211 (`concat`) | 7 / 8 / fora | 7º | sim (com DAN-020 e DAN-148) | sim |
| DAN-125 (`concat`) | fora / fora / fora | **não apresentado** | não | não |

- **Consolidação.** Nos dois integrados, 9 incidentes foram cortados pelo limite de 5 extras (`extras_limit`). No
  DAN-125, o esperado não estava em nenhuma das três listas Top 10 executadas, então **a consolidação não foi
  responsável pela ausência**.
- **Aprofundamento do DAN-125 integrado.** O DAN-096 (MySQL/ProxySQL) foi apresentado em **14º** e escolhido em 1º
  para aprofundar, junto com DAN-003 e DAN-029.
- **Seleção de trechos** (resultado de cada chunk recuperado no aprofundamento):
  - em DAN-211, 6 trechos foram para o finding: 013 e 002 (consulta do modelo), 017 e 018 (correção), 007 e 012
    (similares). O 016 ficou fora por `limit_n` na busca de correções (3º recuperado, só 2 são tomados);
  - na busca pela causa, o 007 foi tomado e o 011, o 006 e o 012 ficaram fora por `limit_n`.

## 6. Evidências efetivamente entregues ao Diagnóstico **[F]**

| | DAN-211 integrado | DAN-125 integrado |
|---|---|---|
| Findings incluídos (`MAX_FINDINGS = 8`) | 8 de 15 | 8 de 15 |
| Findings aprofundados (com trechos no prompt) | 3 (DAN-211, DAN-020, DAN-148) | 3 (DAN-096, DAN-003, DAN-029) |
| Findings só com o resumo | 5 | 5 |
| Trechos no prompt (mostrados / originais, em caracteres) | 17 (13.116 / 19.939) | 15 (9.492 / 10.792) |
| Texto dos findings / limite global | 17.873 / 30.000 | 14.640 / 30.000 |
| Excluídos pelo limite global | nenhum | nenhum |
| Prompt do Diagnóstico | 18.995 caracteres | 15.771 caracteres |

Os 7 findings restantes de cada caso ficaram fora por `MAX_FINDINGS`, não pelo limite global.

## 7. Truncamentos individuais e globais **[F]**

**Limite global:** não foi atingido em nenhum caso.

**Limite individual (900 caracteres):**

| Caso | Finding | Trechos cortados | Detalhe |
|---|---|---|---|
| DAN-211 | DAN-211 | 4 de 6 | 013: 1.882 → 894; 002: 1.549 → 892; 018: 902 → 894; 012: 2.022 → 896 |
| DAN-211 | DAN-020 | 3 de 6 | |
| DAN-211 | DAN-148 | 4 de 5 | |
| DAN-125 | DAN-096 | 0 de 5 | |
| DAN-125 | DAN-003 | 1 de 4 | |
| DAN-125 | DAN-029 | 2 de 6 | |

Um resumo foi cortado (DAN-145, 670 → 600).

**O que o corte removeu no DAN-211** [V] (verificado pelos offsets anotados das citações, com o hash da passagem
conferido; detalhes em `E5_RAG_Causal_Evidence_Benchmark_4A.md`, onde a cobertura por elemento dá E03 e E04
`summary_only`):
- **Chunk 013:** o texto mostrado termina em "...HashiCorp engineers determined the root cause in the days after the
  …". A explicação específica do BoltDB (log do Raft, páginas livres, freelist) foi **removida**.
- **Chunk 012:** o texto mostrado termina em "...However through analysis of perf reports and flame graphs from …".
  Foram **removidos**:
  - a evidência de contenção nos caminhos de código do streaming;
  - a explicação dos canais Go;
  - o efeito dos servidores NUMA;
  - a desativação do streaming.
- **Chunk 016:** detalhes da freelist (3,8 GB vazios; 7,8 MB regravados a cada append) e do streaming. **Descartado
  antes**, por `limit_n` na busca de correções; não chegou ao finding.
- **Chunk 002:** a frase de resumo dos **dois mecanismos** ("Enabling a relatively new streaming feature... In
  addition, our particular load conditions triggered a pathological performance issue in BoltDB...") foi
  **entregue inteira**. O corte só atingiu o fim da lista, no item sobre o monitoramento.

## 8. Hipóteses geradas

### DAN-211

- **H1 [F]:** streaming + aumento de 50% da frota → contenção no cluster Consul compartilhado. Baseada em DAN-211,
  confiança `high`.
- **H2 [F]:** DAN-020, confiança `medium`.
- **H3 [F]:** DAN-148, confiança `low`.
- **Desfecho [F]:** `evidence_sufficient: true`, `next_step: report`.

**[A]** O diagnóstico está **parcialmente correto**:
- o gatilho, o componente e a contenção do streaming aparecem;
- o mecanismo de contenção fica genérico ("contention"), sem os canais Go;
- o BoltDB só aparece no campo `differs` de H1, como mecanismo não confirmado. O segundo mecanismo **não é
  desenvolvido como hipótese própria**.

**[H]** A falta do segundo mecanismo é compatível com o corte do chunk 013 e o descarte do 016. Só o resumo do
002 chegou. Não está provado que o texto completo mudaria a resposta; esse é o objetivo do nível 4B.

### DAN-125

- **H1 [F]:** downgrade do Postgres + host de pooling compartilhado → banco sem capacidade no pico. Baseada em
  DAN-096, confiança `high`.
- **H2 [F]:** esgotamento de conexões no pool compartilhado (DAN-096 e DAN-217), `medium`.
- **H3 [F]:** DAN-003, `low`.
- **Desfecho [F]:** `evidence_sufficient: true`, `next_step: report`, com lacunas declaradas (sem logs; momento do
  downgrade; limites do host de pooling).

**[A]** H1 identifica **parte da causa histórica**: o banco menor sem capacidade no pico. Mas:
- não cobre a cascata dos health checks e do bootstrap das instâncias, que é essencial na referência;
- trata o pooling centralizado como parte da causa, embora o post-mortem não o estabeleça;
- atribui confiança alta e encerra o caso com lacunas importantes.

**[F]** Antes disso, a Pesquisa já tinha pressuposto esgotamento de conexões:
- consulta de aprofundamento: "shared connection pool exhaustion ProxySQL MySQL root cause fix";
- justificativa: "very similar shared-pool exhaustion pattern".

O analista não confirmou esse mecanismo; só descreveu a troca para um host de pooling compartilhado e a lentidão do
Postgres.

**[A]** O diagnóstico útil (parcial) veio da descrição do analista e de um incidente análogo, sem o post-mortem
esperado. Recuperar o incidente esperado não é condição necessária para um diagnóstico útil, e estes dados também
não mostram que seria suficiente.

## 9. Diferença entre as entradas `complete` e `concat`

- **[F]** As duas vêm da mesma conversa de Triagem, rodada 1:
  - `complete` é a mensagem completa do operador (cenário A);
  - `concat` é a primeira mensagem colada às respostas do analista (cenário B).
- **[F]** No DAN-125:
  - a `complete` diz "Postgres CPU hit its ceiling... a major loss of web access";
  - a `concat` diz "People are locked out of their accounts... Postgres began slowing".

  Com `complete`, o esperado veio em 8º pela descrição e em 1º pela consulta 2, e foi aprofundado. Com `concat`, não
  apareceu em nenhuma busca.
- **[F]** No DAN-211:
  - a `complete` traz "database updates now take a couple of seconds... a single host is using unusually large
    amounts of CPU";
  - a `concat` começa por "Updates are taking much longer than usual".

  O esperado foi aprofundado nas duas.
- **[H]** O sintoma discriminante (CPU saturada, latência de escrita) presente só na `complete` explica parte da
  diferença. Com uma execução por entrada, isso não separa o efeito da entrada da variação do modelo nas consultas.
  É o mesmo padrão do DAN-197 na rodada 2 (auditoria do RAG).

## 10. Ausência de refinamento real nos integrados **[F]**

- Os dois integrados rodaram com `--loop`, mas o Diagnóstico respondeu `next_step: report` na rodada 1. Não houve
  segunda rodada de Pesquisa.
- Por isso, a `refinement_search`, a proveniência levada entre rodadas e a junção Pesquisa ↔ Diagnóstico de
  rodadas posteriores **não foram exercitadas com dados reais**. Elas só foram testadas offline.

## 11. Conclusões verificadas

| Afirmação | Resultado |
|---|---|
| DAN-211: esperado recuperado e aprofundado | **confirmado** [F] (7º apresentado; 1º nos findings) |
| DAN-211: chunk 013 (BoltDB/freelist) removido pelo corte | **confirmado** [V]: a explicação começa depois do ponto de corte (~894 caracteres) |
| DAN-211: chunk 012 (contenção em canais Go) removido pelo corte | **confirmado** [V] |
| DAN-211: chunk 016 descartado pelo limite da busca de correções | **confirmado** [F] (`limit_n`, 3º recuperado com 2 tomados) |
| DAN-211: chunk 002 (resumo dos dois mecanismos) entregue | **confirmado** [F] |
| DAN-211: Diagnóstico parcialmente correto, sem o segundo mecanismo como hipótese própria | **confirmado** [A] |
| DAN-211: limite global não atingido | **confirmado** [F] (17.873 / 30.000) |
| DAN-125: esperado ausente do Top 10 das três buscas executadas | **confirmado** [F] |
| DAN-125: consolidação não responsável pela ausência | **confirmado** [F] |
| DAN-125: terceira consulta descartada, ranking desconhecido | **confirmado** [F] |
| DAN-125: DAN-096 apresentado em 14º e aprofundado | **confirmado** [F] |
| DAN-125: Pesquisa pressupôs esgotamento de conexões não confirmado pelo analista | **confirmado** [F] (consulta e justificativa do aprofundamento) |
| DAN-125: Diagnóstico com parte da causa, confiança alta e lacunas importantes | **confirmado** [A] |
| DAN-125: nenhum finding excluído pelo limite global | **confirmado** [F] (7 excluídos por `MAX_FINDINGS`) |

## 12. Limitações

- Uma execução por caso e por entrada. A variação do modelo (consultas e escolha de aprofundamento) não foi medida.
- Os tokens do Diagnóstico continuam `null`.
- As avaliações [A] são leitura humana. A referência causal do nível 4A
  (`agents/orchestration/experiments/datasets/causal_evidence_reference.json`, esquema 2) foi aprovada
  preliminarmente e aguarda a validação humana da equipe. A rubrica das hipóteses está na seção 2.4 do documento 4A.
- O payload final enviado ao provedor e os retries internos do cliente não são capturados.
