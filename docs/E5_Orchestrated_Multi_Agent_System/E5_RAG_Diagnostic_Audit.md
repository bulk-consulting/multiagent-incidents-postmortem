# E5 — Auditoria diagnóstica do RAG

**Data:** 01/12/2026 · **Código analisado:** branch `skills`, commit `2984c15` · **Status:** diagnóstico, sem
nenhuma alteração no código, no RAG ou no banco.

**Pergunta:** as falhas atribuídas à seleção do Agente Pesquisa vêm do modelo e dos prompts, ou de informação
insuficiente, perdida ou cortada pelo RAG antes de chegar aos agentes?

**Origem:** os experimentos A × C × D (`agents/orchestration/experiments/results/E5_comparacao_pesquisa_A_C_D_2026-12-01.md`)
mostraram que instruções procedurais mudaram o comportamento formal do modelo, mas não a recuperação nem a
seleção do incidente esperado.

### Tipos de evidência usados

| Marca | Significado |
|---|---|
| **[LOG]** | registrado nos JSONs dos experimentos |
| **[COD]** | comprovado pela implementação (arquivo:linha) |
| **[BD]** | consultado diretamente no banco, só leitura |
| **[REP]** | **reprodução** com o índice e o código atuais: as funções do agente (`tools._search_with_description`, `tools._search_with_queries`, `tools.passages_for_post_mortem`) ou uma consulta de ranking, executadas de novo com os textos registrados. **Não é o contexto histórico recebido naquela execução.** É o que o mesmo índice devolve hoje para os mesmos textos |
| **[HIP]** | hipótese ainda não verificada |
| **[ND]** | não determinável com a instrumentação atual |

**Validação das reproduções.** Para o DAN-018 e o DAN-125, a reprodução da 1ª busca (lista apresentada ao modelo)
concorda com o campo `found` dos registros em **54 de 54 rodadas**:
- 20 + 2 rodadas em que o esperado foi apresentado e o registro diz `found`;
- 29 rodadas com uma busca só, em que não foi apresentado e o registro diz "não found";
- 3 rodadas em que não foi apresentado na 1ª busca e foi encontrado numa 2ª.

Essa concordância é **evidência de consistência** entre o índice atual e o usado naquelas execuções, para esses
dois casos e para a lista da 1ª busca. **Não comprova** que todo o índice e todos os embeddings ficaram idênticos.
Ela cobre só os documentos e as consultas envolvidos, e um efeito pequeno em similaridade poderia não mudar a
lista. Não existe fingerprint histórico do corpus nem dos embeddings para comparar.

O benchmark do RAG (`E5_RAG_Retrieval_Benchmark.md`) passa a registrar fingerprints determinísticos (md5 do
conteúdo dos chunks e dos embeddings) para as próximas comparações. As reproduções continuam marcadas como [REP].

Nenhuma chamada ao LLM foi feita. As reproduções usam só o modelo de embeddings local e consultas de leitura.

---

## 1. Arquitetura atual do RAG

### 1.1 Ingestão e representação [COD] [BD]

| Etapa | Implementação | O que gera |
|---|---|---|
| Catálogo | `datasets/danluu-ingestion/scripts/build_catalog.py` | uma entrada por post-mortem do README de `danluu/post-mortems` (commit fixo), com empresa, URL, categoria e **descrição de uma linha** |
| Texto | `collect.py`, `extract.py`, `clean.py` (`src/danluu_ingestion/extractor.py`) | o texto limpo do post-mortem original |
| Chunks | `scripts/chunk.py` | chunk 0 = `summary`, a descrição do catálogo **sem cabeçalho** (linhas 161–163). Os demais = `text`: o cabeçalho `Company: … \| Title: … \| Category: …` (linha 160) mais grupos de parágrafos até `MAX_TOKENS = 450` tokens (linha 32), com `OVERLAP_TOKENS = 60` só ao dividir um parágrafo grande (linha 33). Uma seção longa repete o título (`## Root cause`) |
| Embeddings | `scripts/embed.py` (linha 100), `scripts/search.py` (linhas 20–40) | `Qwen/Qwen3-Embedding-0.6B`, 1.024 dimensões, normalizados. Chunks **sem prefixo**; consultas com a instrução `"Instruct: Given a description of a production incident, retrieve post-mortem passages about similar incidents\nQuery: "` (`rag/busca.py:36-37`); `max_seq_length = 1024` |
| Banco | `datasets/db/schema.sql` | `post_mortems` (id, empresa, título, URL, categoria, data) e `chunk` (id, post-mortem, tipo, conteúdo, `VECTOR(1024)`) |

O que há no banco [BD]:
- **212 post-mortems** e **2.387 chunks**: 212 `summary` e 2.175 `text`.
- **Índices:** só as chaves primárias, **nenhum índice vetorial**. A busca percorre todos os chunks e é **exata**,
  então não há perda de recall por busca aproximada.
- **Resumos:** mediana de **246 caracteres** (de 37 a 912). 25 têm menos de 100 caracteres e 87 menos de 200. Só
  101 dos 212 contêm alguma palavra de sintoma ("error", "fail", "timeout", "slow", "unavailable", 5xx).
- **Chunks `text`:** mediana de **1.276 caracteres** (máximo 5.247). Por post-mortem, a mediana é de 8 chunks (de 1
  a 123; o DAN-072 tem 123).
- **Categoria:** 115 dos 212 estão como `Uncategorized`.

**A representação indexada não tem campos estruturados** de sintomas, gatilho, mecanismo, causa ou consequência [COD].
Eles só existem implícitos no texto e, às vezes, no resumo do catálogo. O resumo foi escrito por terceiros para um
README: a qualidade varia muito e ele não foi feito para comparação diagnóstica (seção 3.2).

### 1.2 Recuperação (`rag/busca.py`) [COD]

- **Etapa 1** (`ETAPA1`, linhas 39–47):
  - a distância de cosseno (`<=>`) entre a consulta e **todos** os chunks (`summary` e `text`);
  - `DISTINCT ON (post_mortem_id)` fica com o **melhor chunk de cada post-mortem**;
  - o Python ordena pela similaridade e corta em `n_docs` (linha 110);
  - incidentes da lista `excluir` saem no `WHERE` (linha 45).
- **Etapa 2** (`ETAPA2`, linhas 59–67): para os `n_docs` escolhidos, os `n_trechos` chunks `text` mais similares de
  cada um.
- **Busca dentro de um post-mortem** (`NO_POST_MORTEM`, linhas 51–57, e `buscar_no_post_mortem`, linhas 126–138):
  os `n` chunks `text` mais similares de um único post-mortem.
- **Não há busca lexical, híbrida nem reranking.** O ranking é só pela similaridade do melhor chunk.

---

## 2. Fluxo real de recuperação e aprofundamento [COD]

```mermaid
flowchart TB
    subgraph R1["1ª chamada de find_similar_incidents (tools.py:139-157)"]
        D["busca pela descrição<br/>top 10 (N_DOCS_PER_QUERY, :32)"] --> G["10 'garantidos'"]
        Q["até 2 consultas do LLM<br/>(:124 corta a 3ª em silêncio)<br/>top 10 de cada"] --> M["junta por incidente<br/>(maior similaridade) e ordena"]
        M --> X["tira os já garantidos<br/>e fica com 5 (EXTRA_FROM_LLM, :33, :152)"]
        G --> L["lista apresentada: até 15"]
        X --> L
    end
    L --> T["texto ao LLM: título + resumo<br/>(prompts.found_incidents_text, :209)"]
    T --> S["LLM escolhe até 3 (search_inside_incidents)"]
    S --> P["por incidente: 2 trechos da consulta do LLM + 1 da consulta fixa de causa<br/>+ 2 da consulta fixa de correção (tools.py:174-218)"]
    P --> F["build_findings (agent.py:410-427)<br/>até 7 trechos por incidente; até 8 incidentes"]
    F --> DG["Diagnóstico: findings_text<br/>(diagnosis/prompts.py:103-125)"]
```

### 2.1 As três listas

| Lista | Onde | Tamanho |
|---|---|---|
| **Recuperação bruta** | `ETAPA1`: os 212 post-mortems ordenados pela similaridade do melhor chunk | 212 (todos) |
| **Lista consolidada** | o top 10 da descrição, mais o top 10 de cada consulta do LLM, juntos por incidente com a maior similaridade (`tools.py:120-136`) | até 30 |
| **Lista apresentada ao LLM** | 1ª chamada: os 10 da descrição + os **5** primeiros extras das consultas (`tools.py:152`). Chamadas seguintes: os 10 primeiros das consultas (`:156`) | até 15 / 10 |

**Um incidente pode estar no top 10 de uma consulta do LLM e não chegar ao modelo** [COD]. Se a consulta não o
põe entre os 5 extras mais similares do conjunto, ele fica fora. O incidente cortado **não** entra na lista de
vistos: `known_ids` (`tools.py:95-105`) só inclui o que foi devolvido no artefato. Por isso ele pode voltar numa
busca seguinte da mesma rodada, o que aconteceu em 3 das 54 rodadas reproduzidas do DAN-018 e do DAN-125.

Outros pontos do fluxo [COD]:
- **Exclusão:** cada busca exclui os incidentes já vistos (`known_ids`). No refinamento, os vistos em rodadas
  anteriores (`seen_ids`) também saem da `refinement_search` (`agent.py:120`). Ser visto não significa ter sido
  aprofundado: todo incidente apresentado entra em `seen_ids`.
- **Busca da descrição repetida no refinamento:** a variável `first` (`tools.py:143-144`) é calculada por
  execução do subgrafo. Num refinamento em que o modelo chama `find_similar_incidents`, a busca pela descrição roda
  de novo, embora a `refinement_search` já tenha buscado com ela. Como os vistos são excluídos (incluindo os
  candidatos da `refinement_search`), essa busca **pode trazer candidatos inéditos**: incidentes que estavam abaixo
  do 10º lugar na `refinement_search` sobem quando os anteriores saem. **Não é possível classificá-la como
  desperdício** antes de medir o custo (uma busca e mais texto para o modelo) e o benefício (candidatos novos e
  relevantes). Aparece nos registros do DAN-018 e do DAN-004 (A), do DAN-121 (C) e do DAN-197 (D) [LOG].
- **Refinamento** (`agent.py:116-127`): o pedido do Diagnóstico e a descrição, top 10 de cada, juntos, e corte em
  10 candidatos (`N_REFINEMENT_CANDIDATES`, `:48`).

### 2.2 Aprofundamento (`tools.py:174-241`) [COD]

Para cada incidente escolhido (até 3, `:228`):
- a consulta do LLM busca até 5 chunks e fica com 2 novos;
- a consulta fixa de causa (`CAUSE_QUERY`, `:44`) fica com 1;
- a consulta fixa de correção (`FIX_QUERY`, `:45`) ordena o post-mortem inteiro e põe primeiro as seções de
  correção (`is_fix_passage`, `FIX_TITLE`, `:47-50`), ficando com 2.

Filtros: deduplicação pelo conteúdo e pelos primeiros 300 caracteres (por causa da sobreposição dos chunks), e
trechos com menos de 200 caracteres são descartados (`_new_passages`, `:190-202`).

**Selecionar não garante recuperar os trechos causais:** os trechos são os mais similares às três consultas, não
os que contêm a causa.

### 2.3 Achados (`agent.py:370-427`) [COD]

- Para cada incidente, os trechos do aprofundamento vêm antes dos similares, até `MAX_PASSAGES = 7`
  (`_merge_passages`, `:383`).
- Ordem dos incidentes: aprofundados agora, aprofundados em rodadas anteriores, os demais aprofundados e depois os
  outros por similaridade (`_order_findings`). O resultado é cortado em `MAX_FINDINGS = 8` (`:425`).
- Achados anteriores não aprofundados podem sair no refinamento.

---

## 3. Contexto efetivamente disponibilizado aos agentes

### 3.1 O que o LLM do Pesquisa recebe depois de `find_similar_incidents` [COD]

`prompts.found_incidents_text` (`agents/research/prompts.py:209-214`) e `_incident_block` (`:184-190`):

```
### [DAN-xxx] Empresa — Título
Summary: <resumo do catálogo, inteiro>
```

| Campo | Recebe? |
|---|---|
| ID, empresa, título | sim |
| Resumo do catálogo | sim, inteiro (de 37 a 912 caracteres) |
| Categoria | **não** |
| Similaridade ou posição | **não** (só a ordem da lista) |
| Trechos do documento (incluindo os 2 "similares" da Etapa 2 e o melhor chunk) | **não** |
| Sintomas, gatilho, mecanismo, causa, como campos | **não existem** |

Há uma exceção no refinamento: `candidates_text` (`:193-206`) acrescenta "Most similar passage" (300 caracteres)
**só** quando o resumo tem menos de 100 caracteres.

**Consequência para a skill `incident-selection`** [COD + BD]. O checklist pede componente, gatilho, sintomas
(inclusive o que continuou funcionando), mecanismo, sequência, contradições e lacunas. O modelo tem **só o título e
um resumo de ~250 caracteres** para isso:
- o componente costuma estar no resumo;
- o gatilho, às vezes;
- os sintomas aparecem em menos da metade dos resumos (101 de 212 têm alguma palavra de sintoma);
- a sequência quase nunca.

Exemplos [BD]:
- **DAN-197**, 181 caracteres: *"Azure published a breaking change that affected downstream systems like Metrist's service without warning them,
  the post covers how to identify the issue and how to recover from it."* Não menciona o sintoma (parâmetro
  rejeitado ao criar contêineres) nem o componente específico.
- **DAN-211**, 77 caracteres: *"Roblox end Oct 2021 73 hours outage. Issues with Consul streaming and BoltDB."*
- **DAN-184** (um candidato concorrente do DAN-197): um resumo de mais de 600 caracteres, cheio de detalhes. Isso
  dá aos candidatos níveis de informação muito diferentes.

**Estar disponível não é ter recebido evidência suficiente para ser selecionado.**

### 3.2 O que o LLM recebe depois de `search_inside_incidents` [COD]

`passages_text` (`prompts.py:217-227`) corta cada trecho em 700 caracteres. Mas, depois de `search_inside_incidents`,
o roteamento vai direto para `build_findings` (`agent.after_tools`, `agent.py:307-315`). **O modelo não é chamado
de novo nessa rodada**, então esse texto, na prática, não é lido por ele, a não ser que a mesma resposta também
tenha chamado `find_similar_incidents`.

### 3.3 O que chega ao Diagnóstico [COD]

`findings_text` (`agents/diagnosis/prompts.py:103-125`):
- **aprofundados:** resumo (até 600 caracteres), o `why` (até 300) e **cada trecho cortado em 900 caracteres**
  (`MAX_PASSAGE_CHARS`, `:12`), com o rótulo da origem (`about the cause`, `about the fix`, `found by a query`,
  `similar`);
- **não aprofundados:** só o resumo, mais "(not deepened: no passages)". Os 2 trechos similares que eles têm nos
  achados **não são mostrados**;
- **corte global de 30.000 caracteres** (`MAX_TOTAL_CHARS`, `:13`): o bloco que passaria do limite e todos os
  seguintes saem, com a nota "(n more past incidents left out for length)".

O Relatório recebe todos os trechos cortados em 1.200 caracteres, sem limite global
(`agents/reporting/prompts.py:133`, `:199`).

**Os cortes versus o tamanho real dos chunks** [BD]:

| Corte | Onde | Chunks `text` maiores que o corte | Fração do texto recuperado que fica de fora |
|---|---|---|---|
| 700 | o LLM do Pesquisa (`passages_text`) | 75% | 48% |
| 900 | o Diagnóstico | **66%** | **37%** |
| 1.200 | o Relatório | 53% | 23% |

**Estes números são estatísticas do corpus inteiro** (os 2.175 chunks `text`). Eles **não são** a proporção de
chunks efetivamente cortados entre os trechos recuperados e apresentados nos experimentos. Essa proporção depende
de quais chunks as consultas trazem, que tendem a ser seções longas como *Root cause* e *Timeline*, e **não foi
medida** [ND]:
- os registros não guardam os trechos entregues;
- uma estimativa por reprodução é o nível 4 do benchmark.

Só há um dado pontual: no DAN-164 (seção 4), os 5 trechos reproduzidos têm de 1.194 a 1.927 caracteres, todos
acima de 900. É um caso escolhido, não uma estimativa.

O chunk é ranqueado pelo embedding dele **inteiro** (até 450 tokens), mas o consumidor só lê o começo. **A parte
que fez o chunk ser recuperado pode estar depois do corte** (DAN-211, seção 4).

Tamanho do prompt do Diagnóstico [LOG]: os registros têm `prompt_chars` por rodada (mediana de ~18–19,5 mil). Em
3 rodadas de A e 4 de C e de D, ele passou de 29 mil, perto ou acima do limite dos achados, então o corte global
provavelmente agiu nelas (seção 4, DAN-018).

---

## 4. Análise dos casos problemáticos

### DAN-125: falha recorrente de recuperação

- **[LOG]** Recuperado em 3, 1 e 3 de 9 observações (A, C, D). Quando recuperado, quase sempre aprofundado. No
  integrado, A e D não o recuperaram. C o recuperou na `refinement_search` (5º de 10), mas não o selecionou, e ele
  ficou fora dos 8 achados.
- **[BD]** Está bem representado. O resumo (184 caracteres) descreve o mecanismo: *"Database capacity downgrade in
  an attempt to minimise AWS spend resulted in lack of capacity to support Buildkite customers at peak, leading to
  cascading collapse of dependent servers."* Tem 11 chunks `text`.
- **[REP]** A descrição da conversa o põe em **30º** (via resumo, similaridade 0,617 contra 0,642 do 10º), nas 3
  rodadas. As consultas do LLM variam muito: de 2º a 73º. As que falam de esgotamento de conexões sem mencionar a
  redução do plano o põem, em geral, entre 32º e 73º. As que mencionam a redução do plano ("tier downgrade",
  "smaller tier"), entre 2º e 19º.
- **[REP] O limite de 5 extras:** em **8** das 27 rodadas, o DAN-125 estava no top 10 de uma consulta do LLM na 1ª
  busca e foi **cortado** pelo limite de 5 extras. Nas outras 15 rodadas sem sucesso, ficou fora do top 10 de todas
  as buscas. Exemplos de corte (posição entre os extras): A1 r1 (8º de 13), A2 r2 (6º de 15), A3 r3 (10º de 15), C2
  r1 (9º de 14).
- **[COD]** Em A e C, consultas extras foram descartadas pelo limite de 2 (`tools.py:124`). Na reprodução, uma das
  descartadas o punha em 16º (A2 r1).
- **[HIP]** Consultas que repetem o mecanismo suposto pelo modelo (esgotamento de conexões), e não o gatilho
  (redução do plano do banco), afastam o caso. Isso é coerente com a reprodução, mas o efeito causal não foi
  testado.
- **[ND]** O que o modelo leu do DAN-125 em C, quando ele apareceu no refinamento, e por que não o escolheu. Os
  registros não guardam o texto apresentado nem o raciocínio.

### DAN-018: recuperação e seleção

- **[LOG]** Recuperado em 6, 5 e 7 de 9; aprofundado em 5 de 9 nas três configurações. Quando recuperado, o
  `found_position` registrado vai de 11 a 15.
  - Atenção: `found_position` é a posição na **lista acumulada** das buscas da rodada (`new_post_mortems`: a 1ª
    busca, depois a 2ª), **não** o ranking de uma consulta individual.
  - Uma posição de 11 a 15 numa rodada com uma busca só significa que o DAN-018 entrou como extra da 1ª busca,
    nunca entre os 10 da descrição. Na reprodução, a descrição o põe em 38º. No integrado: em A, perguntou
  ao analista; em C, relatório incorreto sem citá-lo; em D, relatório com hipótese `high` citando o DAN-018, mas
  com a causa errada.
- **[BD]** O resumo (216 caracteres) é preciso: *"A React component bug in the dashboard caused excessive API calls to the Tenant Service…"*.
  Os termos da conversa reescrita ("account backend", "management console") são outros, de propósito.
- **[REP]** A descrição o põe em **38º** nas 3 rodadas, então ele depende das consultas do LLM. Em **5** das 27
  rodadas, foi cortado pelo limite de 5 extras, mesmo estando no top 10 de uma consulta (por exemplo, C1 r1: 8º nas
  duas consultas, 6º de 8 extras, cortado). Em A e C, 3ªs consultas descartadas o punham em 3º (A2 r2), 5º (C3 r1) e
  4º (C1 r3).
- **[LOG] [REP]** Seleção em D (2 observações): estava entre os candidatos e não foi aprofundado.
- **[LOG] Corte global no Diagnóstico (A, rodada 3):** `prompt_chars = 30.465`, com o DAN-018 em **8º** dos 8
  achados. **[HIP]** O bloco do DAN-018 provavelmente foi cortado pelo limite de 30.000, o que explicaria o
  Diagnóstico não usá-lo. **[ND]** Não dá para confirmar, porque o texto do prompt não é registrado.
- **[ND]** Se o resumo do DAN-018 permite distingui-lo dos outros candidatos depende do que estava na lista
  apresentada, que não foi registrada no experimento isolado.

### DAN-197: recuperação constante, seleção falha numa variação

- **[LOG]** Recuperado em 27 de 27 observações. Na rodada 2, aprofundado em 1 de 9, sempre em **2º lugar** na lista
  apresentada. Nas rodadas 1 e 3, aprofundado sempre.
- **[LOG] A diferença está na entrada:** a conversa da rodada 1 contém *"Requests to provision containers keep
  getting rejected because a parameter is deemed unacceptable"*. A rodada 2 é a mesma conversa **sem essa frase**.
  Sobra "monitoramos um banco hospedado; o provisionamento falha; US East primeiro".
- **[REP]** Para o texto da rodada 2, o 1º é o DAN-106 (*"…outage across all US East Availability Zones…"*, AWS),
  o 2º o DAN-197 e o 3º o DAN-184 (a queda da AWS em us-east-1). O resumo do DAN-197 não fala em sintoma nem em
  parâmetro; os da AWS falam em "US East". Os `why` registrados mostram o modelo escolhendo por "US-EAST-1" e
  "provisioning subsystem".
- **Interpretação:**
  - **[COD + LOG]** Sem o sintoma que distingue o caso, a representação do candidato (só o resumo) não oferece
    informação para preferir o DAN-197 aos incidentes regionais da AWS. Isso é limite da entrada (a variação da
    Triagem) e da representação, não só do modelo.
  - **[HIP]** Com um trecho do documento na lista apresentada (por exemplo, o melhor chunk), o DAN-197 ficaria
    reconhecível. Não testado.

### DAN-164: recuperado, aprofundado e citado; hipóteses causais desiguais

- **[LOG]** Recuperado, aprofundado e citado nas três configurações. A hipótese cita a remoção do diretório errado
  só em C.
- **[BD]** O resumo diz: *"…tired admin deleted the wrong directory, six hours of data lost."* 11 dos 24 chunks
  mencionam a remoção.
- **[REP]** Para as consultas de aprofundamento registradas (quase iguais em A, C e D), os mesmos 5 trechos:
  - **o 1º (Root cause analysis, consulta do LLM) diz, na posição 372 e portanto dentro do corte de 900:** *"The
    database directory of the primary database was removed by accident, instead of removing the database
    directory of the secondary."*;
  - o trecho da consulta de causa fala do secundário "wiped" (posição 125);
  - o `rm -rf` (posição 1.631, num trecho de correção) é um comentário genérico e fica **depois** do corte.
- **Interpretação:** **[REP]** A evidência causal central **chegou** ao Diagnóstico nas três configurações, no
  resumo e num trecho. A diferença entre as hipóteses de A, C e D **não** se explica por perda no RAG. É uma
  variação de como o Diagnóstico usou a evidência (temperatura 0, mas com achados vizinhos diferentes em cada
  execução).
- **[ND]** O prompt exato do Diagnóstico de cada execução não foi registrado.

### DAN-211 (complementar): completude causal

- **[LOG]** Citado com confiança `high` nas três configurações. As hipóteses falam do streaming do Consul e da
  carga, não do BoltDB.
- **[BD]** O resumo tem 77 caracteres e cita "Consul streaming and BoltDB". 5 dos 25 chunks mencionam o BoltDB.
- **[REP]** As consultas registradas (A e D) incluem "BoltDB". O 1º trecho recuperado ("Root Causes Found") menciona
  o BoltDB, **mas depois do corte de 900**. Dos 5 trechos, só o de "Telemetry Improvements" mostra "BoltDB" dentro
  do corte, e só de passagem.
- **Interpretação:** **[REP + COD]** A explicação do segundo problema foi recuperada e **cortada antes do
  Diagnóstico**. É um exemplo direto da perda causada pelo corte de caracteres.

### DAN-121 (complementar): post-mortem sem causa definitiva

- **[BD]** Só 3 chunks. O post-mortem diz que a causa ainda estava sendo investigada (*"we're still doing the
  forensics"*).
- **[REP]** As consultas registradas recuperam os 3 chunks. Dois deles têm a informação relevante (`cache`, carga
  do banco) depois do corte de 900.
- **[LOG]** Em C e D, o DAN-121 foi aprofundado, mas ficou fora de todas as hipóteses.
- **[HIP]** Com pouca evidência causal visível, o Diagnóstico prefere incidentes com mecanismo explícito.

---

## 5. Problemas comprovados

| # | Problema | Evidência | Efeito observado |
|---|---|---|---|
| R1 | **Limite de 5 extras na 1ª busca:** incidentes no top 10 de uma consulta do LLM são cortados antes de chegar ao modelo | [COD] `tools.py:33`, `:152`; [REP] validado em 54/54 rodadas | 13 das 32 ausências do DAN-018 e do DAN-125 na 1ª busca |
| R2 | **3ª consulta descartada em silêncio** | [COD] `tools.py:124`; [LOG] 56/113 chamadas em A, 31/111 em C | [REP] consultas descartadas que punham o esperado em 3º a 5º (DAN-018) |
| R3 | **Candidatos apresentados só com título e resumo do catálogo:** sem trechos, sem categoria, sem similaridade; resumos curtos e desiguais | [COD] `prompts.py:184-214`; [BD] mediana de 246 caracteres, 25 com menos de 100 | DAN-197 r2: o candidato certo, sem sintomas, compete com resumos da AWS |
| R4 | **Corte de trechos em 700, 900 e 1.200 caracteres,** com chunks de mediana 1.276 | [COD] `research/prompts.py:181`, `diagnosis/prompts.py:12`, `reporting/prompts.py:133`; [BD] 66% dos chunks **do corpus** passam do corte do Diagnóstico (a proporção entre os trechos efetivamente entregues não foi medida) | [REP] DAN-211: a explicação do BoltDB recuperada e cortada |
| R5 | **Corte global de 30.000 caracteres no Diagnóstico,** que remove os últimos achados | [COD] `diagnosis/prompts.py:13`, `:121-123`; [LOG] 3–4 rodadas por configuração acima de 29 mil | provável no DAN-018 (A, rodada 3), com o esperado em 8º (seção 4) |
| R6 | **Achados não aprofundados chegam ao Diagnóstico só com o resumo** | [COD] `diagnosis/prompts.py:110-119` | os trechos similares desses achados ficam invisíveis ao Diagnóstico |
| R7 | **O texto devolvido por `search_inside_incidents` não é lido pelo LLM na mesma rodada** | [COD] `agent.py:307-315` | o corte de 700 no Pesquisa não afeta nenhuma decisão; esse texto custa e não é usado |
| R8 | **Busca pela descrição repetida no refinamento** quando o modelo chama `find_similar_incidents` (comportamento comprovado; efeito ainda não medido) | [COD] `tools.py:143-146`; [LOG] DAN-018 e DAN-004 (A), DAN-121 (C), DAN-197 (D) | uma busca a mais, que, por excluir os vistos, pode trazer candidatos inéditos; custo e benefício a medir |
| R9 | **A representação indexada não tem campos estruturados** (sintomas, gatilho, mecanismo) | [COD] `chunk.py`, `schema.sql` | a comparação depende do resumo livre |

E um problema de entrada, não do RAG: **a variação da Triagem pode tirar o sintoma que distingue o caso** (DAN-197
r2) [LOG].

---

## 6. Hipóteses ainda não verificadas

- **H1.** Mostrar um trecho do documento (o melhor chunk ou o "similar" que já é recuperado) junto do resumo
  melhora a seleção, sobretudo quando o resumo é curto ou genérico.
- **H2.** Ranquear pelo melhor chunk favorece post-mortems longos: mais chunks dão mais chances de um deles ser
  similar (o DAN-072 tem 123 chunks).
- **H3.** O cabeçalho `Company | Title | Category` repetido em todos os chunks `text` dilui o embedding de chunks
  curtos.
- **H4.** Consultas que fixam um mecanismo suposto, em vez do gatilho ou do componente, pioram a recuperação
  (coerente com o DAN-125; não testado de forma controlada).
- **H5.** Uma busca lexical ou híbrida recuperaria casos parafraseados (o DAN-018 tem vocabulário diferente da
  conversa por construção).
- **H6.** No DAN-018 (A, rodada 3), o corte global removeu o esperado do prompt do Diagnóstico.
- **H7.** O corte em 900 caracteres explica parte das hipóteses incompletas (DAN-211 comprovado; os demais, não
  verificados).

---

## 7. Limitações da instrumentação

| O que falta | Consequência |
|---|---|
| A Pesquisa isolada não registra os IDs devolvidos por cada consulta, a lista consolidada nem a lista apresentada | a perda entre a recuperação e a apresentação só pode ser **reproduzida**, não lida do registro |
| Não há registro do texto apresentado ao LLM, só o tamanho (`messages_chars`) | não dá para ver o que o modelo leu de cada candidato |
| O experimento integrado guarda os IDs de cada busca (top 10) e as consultas cortadas em 150 caracteres, mas não os trechos nem o prompt do Diagnóstico | a cobertura de evidências e o corte global não são verificáveis historicamente |
| `busca.py` não devolve o `chunk_id` dos trechos | não dá para dizer exatamente quais chunks foram entregues |
| O integrado não registra tokens, skills nem as chamadas do Pesquisa por rodada | — |
| As reproduções dependem do índice continuar igual (`embed.py` apaga e recria as tabelas a cada carga) e de embeddings determinísticos | validado só para a 1ª busca do DAN-018 e do DAN-125 (54/54) |

---

## 8. Proposta de benchmark isolado do RAG (não implementado)

**Princípios:**
- roda sem LLM nos níveis 1–4;
- usa os textos e consultas já registrados nos 12 JSONs e o mesmo índice;
- os resultados são separados por fonte da consulta;
- **nenhum ajuste específico por caso**;
- **as perguntas da E4 não são um conjunto independente** da E5. Verificação feita em
  `datasets/danluu-ingestion/evaluation/questions.json`, a suíte da E2 de onde vêm os arquivos
  `agents/research/experiments/questions_*.json`:
  - os **12** post-mortems da E5 são o esperado de **50 das 295** perguntas;
  - nas 20 perguntas "difíceis" da E4, 17 apontam para eles;
  - o corpus é o mesmo.

  Para uma validação mais próxima de independente, usar só as perguntas cujo esperado **não** é um dos 12 da E5. O
  benchmark separa os dois grupos (`e4|target_in_e5` e `e4|target_not_in_e5`). Mesmo esse subconjunto compartilha
  o corpus e a suíte de criação.

| Nível | O que isola | Entradas | Métricas |
|---|---|---|---|
| 1. **Qualidade das consultas e recuperação** | o ranking do índice para cada texto | as 36 descrições, mais todas as consultas registradas (incluindo as 3ªs descartadas), marcadas por fonte (descrição, LLM, descartada) e configuração | posição do esperado, Recall@1/5/10/15/20, MRR, similaridade do esperado e diferença para o 10º e para o 1º |
| 2. **Consolidação** | o que se perde entre o top 10 de cada consulta e a lista apresentada | reexecução de `_search_with_description` + `_search_with_queries` + a regra de extras | recall bruto contra recall apresentado, número de cortes pelo limite de 5 extras e pelo limite de 2 consultas; simulações *what-if* offline do limite (sem mudar o código do agente) |
| 3. **Suficiência da representação** | se o texto apresentado permite comparar | as listas apresentadas reproduzidas | por candidato: tamanho do resumo e presença de componente, gatilho, sintoma e mecanismo, com rubrica manual numa amostra e, se útil, um extrator determinístico de palavras-chave como sinal fraco |
| 4. **Recuperação dos trechos no aprofundamento** | se os trechos certos são recuperados e sobrevivem aos cortes | para os 12 esperados, marcar **uma vez** os chunks com evidência causal (lista de `chunk_id`) | cobertura de evidência (fração dos chunks causais entre os trechos entregues), posição do primeiro chunk causal, posição da frase causal dentro do chunk em relação aos cortes de 700, 900 e 1.200, e efeito do corte global por rodada |
| 5. **Seleção do LLM** (depois, com LLM) | a seleção com a mesma lista | listas apresentadas congeladas (níveis 2–3); variações contrafactuais: resumo só contra resumo + trecho; esperado na posição 1 contra a posição 10 | taxa de seleção do esperado com a lista fixa, repetida |

Latência: medir o tempo de `buscar` e `buscar_no_post_mortem` por chamada. A busca é exata, sobre 2.387 vetores.

**Instrumentação mínima proposta** (aditiva, desligada por padrão, para decidir com a equipe):
1. **Em cada chamada de `find_similar_incidents`:** as consultas recebidas e as usadas (marcando as descartadas);
   para cada consulta, os IDs e as similaridades do top 10; a lista consolidada; a lista apresentada (IDs, motivo
   de corte); e o hash e o tamanho do texto devolvido ao LLM.
2. **Em cada chamada de `search_inside_incidents`:** o `chunk_id`, a similaridade e a fonte de cada trecho, além
   de quanto do trecho sobrevive a cada corte. Isso exige que `busca.py` devolva o `chunk_id`.
3. **No Diagnóstico:** o hash e o tamanho do prompt, quais achados entraram, quais saíram pelo corte global e
   quantos caracteres de cada trecho foram mostrados.
4. **No experimento integrado:** gravar o detalhe por chamada do Pesquisa (como na Fase 0A) e as skills ativas.
5. **Modo experimental opcional de captura de conteúdo** (desligado por padrão, ligado só por um parâmetro explícito
   do runner, nunca em produção): grava o **texto efetivamente entregue** ao modelo em cada chamada (o prompt de
   sistema, as mensagens, os resultados das ferramentas e o prompt do Diagnóstico), além dos hashes, tamanhos e IDs
   dos itens 1–3. Isso permite auditar o contexto real em vez de reproduzi-lo. Cuidados de proteção de dados:
   - **redação antes de gravar:** chaves e tokens (`nvapi-…`, `sk-…`, `Bearer …`), URLs de banco com credencial e
     variáveis do `.env`, por expressões regulares testadas; o hash é calculado sobre o texto original, para
     permitir comparação, e o texto gravado é o redigido;
   - **onde fica:** fora do git (pasta ignorada ou scratchpad), com retenção definida e apagada ao fim da análise;
   - **o que contém:** o conteúdo dos post-mortems é público, mas as descrições de incidentes reais de usuários (na
     API) não devem ser capturadas. O modo vale só para os casos experimentais;
   - **registro do modo:** cada arquivo diz que a captura estava ligada e qual versão da redação foi usada.

---

## 9. Próximos passos priorizados

1. **Benchmark dos níveis 1 e 2** (sem LLM, barato): mede quanto da falha de recuperação é ranking e quanto é
   consolidação (R1, R2). Já há evidência forte de que R1 importa.
2. **Instrumentação mínima** (itens 1–3 da seção 8), para que as próximas execuções registrem o que hoje só pode
   ser reproduzido.
3. **Benchmark do nível 4,** com a marcação manual dos chunks causais dos 12 casos: mede a cobertura de evidências
   e o efeito dos cortes (R4, R5).
4. **Benchmark do nível 3** e, depois, do **nível 5:** separa representação e seleção (R3, H1).
5. **Só depois, decidir mudanças,** com a equipe e testadas contra o benchmark. Candidatas derivadas dos problemas,
   não dos casos:
   - limites de consolidação (R1);
   - aviso ou rejeição de consultas excedentes (R2);
   - um trecho junto do resumo (R3);
   - cortes alinhados ao tamanho dos chunks ou cortes por frase (R4);
   - orçamento do Diagnóstico priorizando trechos causais (R5, R6).
6. **Não voltar a comparar variações de prompt do Pesquisa** antes dos passos 1–4, porque parte das falhas que os
   prompts tentavam corrigir acontece antes do modelo.
