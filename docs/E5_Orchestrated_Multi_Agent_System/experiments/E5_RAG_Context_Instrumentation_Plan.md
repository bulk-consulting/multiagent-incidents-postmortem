# E5 — Plano de instrumentação do contexto entregue aos agentes

**Data:** 01/12/2026 · **Status:** **encerrado**: implementado, revisado (seção 11) e validado por três smoke tests
reais aprovados (`E5_RAG_Context_Smoke_Test_Results_2026-12-01.md`); ainda sem commit. Uso seguinte: benchmark 4A
(`E5_RAG_Causal_Evidence_Benchmark_4A.md`). · **Base:** commit `abb7221`

**Objetivo:** registrar **exatamente** o que o Pesquisa e o Diagnóstico recebem, para investigar as perdas de
informação apontadas na auditoria (`E5_RAG_Diagnostic_Audit.md`, R1–R9), em vez de reconstruí-las por reprodução.

A instrumentação é **experimental, aditiva e desligada por padrão**. Ela não muda nenhuma ordenação, seleção,
conteúdo ou comportamento apresentado aos agentes.

## 1. Princípios

1. **Desligada por padrão.** O grafo principal, a API e os runners existentes, chamados sem a opção nova, se
   comportam exatamente como hoje.
2. **Três modos**, escolhidos por parâmetro explícito de execução (como o `prompt_mode`), **nunca** por variável
   global, porque os experimentos rodam casos em paralelo:
   - `off` (padrão): nada é registrado além do que já existe;
   - `metadata`: IDs, scores, posições, motivos de exclusão, hashes (SHA-256), tamanhos e tokens. **Sem texto.**
     Pode ir junto com os resultados;
   - `text`: tudo do `metadata`, mais o **texto efetivamente entregue**, redigido e gravado **fora do git**. Só nos
     runners experimentais.
3. **Sem consultas novas ao banco só para telemetria.** O que falta (o `chunk_id`) vem como coluna a mais das
   **mesmas** consultas SQL.
4. **O registro nunca vai ao modelo.** Ele viaja em `artifact` de `ToolMessage` e em chaves de estado próprias.
   Esses campos não fazem parte da carga enviada ao provedor, o que já é verificado para o `usage_metadata` em
   `test_agent_flow.py` e será verificado também para o `artifact`.
5. **Equivalência comprovada por teste:** com a instrumentação desligada, em `metadata` e em `text`, o modelo
   recebe as mesmas mensagens, as ferramentas fazem as mesmas buscas e os achados são os mesmos (seção 7).

## 2. O que já existe e pode ser reaproveitado

| Já existe | Onde | Limite |
|---|---|---|
| `llm_calls` por chamada: tokens, `finish_reason`, tempos, tamanhos, skills, hash do prompt de sistema | `agents/research/agent.py` (`_call_llm`, `agent`) | não guarda o texto das mensagens |
| `search_log`: os IDs de cada busca (top 10) e a consulta | `tools.py`, `agent.py` | sem scores e sem a lista apresentada |
| As listas, motivos e scores da 1ª busca | o benchmark (`rag_benchmark_lib.py`) | **reprodução**, não registro da execução |
| `messages` completos do Diagnóstico | `diagnosis.run_agent` devolve `(result, messages)` (`agents/diagnosis/agent.py:40-63`) | o runner integrado só guarda `prompt_chars` |
| Telemetria detalhada por chamada no Pesquisa isolado | `run_research_scenarios.py` (`llm_call_details`, `usage_total`) | o runner integrado não tem |

## 3. O que registrar

### 3.1 Pesquisa: recuperação (`find_similar_incidents`, `refinement_search`)

| Campo | Modo | Origem no código |
|---|---|---|
| Consultas recebidas, usadas e descartadas (com a regra `strip` e `[:MAX_QUERIES_PER_CALL]`) | metadata | `tools._search_with_queries` (`tools.py:120-136`) |
| Para cada consulta e para a busca da descrição: IDs, scores e posições do top 10 devolvido | metadata | `search_post_mortems` (`tools.py:74-87`); hoje os scores de cada consulta se perdem na junção |
| IDs excluídos e motivo: `seen` (`known_ids`) ou `hidden_experiment` (`HIDDEN_IDS`) | metadata | `tools.py:77`, `:141` |
| Lista consolidada antes do corte (extras ordenados) e lista apresentada, com o motivo de corte de cada candidato fora dela (`extras_limit`) | metadata | `tools.py:145-157` |
| Refinamento: candidatos de cada consulta, junção e o corte em `N_REFINEMENT_CANDIDATES` | metadata | `agent.refinement_search` (`agent.py:116-127`) |
| Ordem dos candidatos apresentados | metadata | idem |
| Texto apresentado de cada candidato (o bloco de `_incident_block`) e a mensagem inteira | **text** (com hash e tamanho em metadata) | `prompts.found_incidents_text`, `candidates_text` |
| Hash e tamanho da mensagem devolvida ao modelo | metadata | o conteúdo do `ToolMessage` |

### 3.2 Pesquisa: aprofundamento (`search_inside_incidents`) e achados

| Campo | Modo | Origem |
|---|---|---|
| Post-mortem, **`chunk_id`**, consulta responsável, origem (`llm`, `cause`, `fix`; `similar` para os trechos da Etapa 2), similaridade e posição no ranking interno | metadata | `_deep_searches`, `passages_for_post_mortem` (`tools.py:174-218`); o `chunk_id` exige a coluna nova em `busca.py` |
| Conteúdo original do chunk | **text** (hash e tamanho em metadata) | o `content` antes dos cortes |
| Trechos descartados e motivo: `duplicate_content`, `duplicate_start_300` (sobreposição), `too_short` (< 200), `limit_n` (já havia `n` trechos) | metadata | `_new_passages` (`tools.py:190-202`) |
| Trechos descartados ao montar o achado: repetidos com os similares e acima de `MAX_PASSAGES` | metadata | `_merge_passages` (`agent.py:370-384`) |
| Achados fora da saída: acima de `MAX_FINDINGS`, com o grupo de `_order_findings` de cada um | metadata | `build_findings` (`agent.py:410-427`) |
| Trechos incorporados aos achados (`chunk_id`, origem, ordem) | metadata | idem |
| Mensagens enviadas ao modelo em cada chamada (sistema, humanas, ferramentas) | **text** (em metadata: hash e tamanho por mensagem) | `_call_llm` (`agent.py:220-252`) |

### 3.3 Diagnóstico

| Campo | Modo | Origem |
|---|---|---|
| Achados recebidos (IDs, aprofundado, número de trechos) | metadata | `diagnosis.run_agent`, entrada `findings` |
| Achados incluídos no prompt e os **excluídos pelo limite global** de 30.000 caracteres, com a posição de cada um | metadata | `prompts.findings_text` (`agents/diagnosis/prompts.py:103-126`) |
| Por trecho: tamanho original, tamanho mostrado, se foi cortado (900) e o `chunk_id` | metadata | `_cut(..., MAX_PASSAGE_CHARS)` |
| Por resumo e `why`: tamanho original e mostrado (600 e 300) | metadata | idem |
| Trechos antes e depois do corte | **text** | idem |
| Prompt enviado ao modelo (sistema e usuário) e as respostas | **text** (em metadata: hash, tamanho e `prompt_chars`) | `messages`, já devolvido por `run_agent` |
| Tokens, quando disponíveis | metadata | depende do callback de métricas do cliente HTTP (Fase 0B do plano de skills); até lá, `None` |
| Configuração, modelo, rodada, número máximo de rodadas, identificador do caso e da execução | metadata | parâmetros de `run_agent` e do runner |

## 4. Desenho técnico

### 4.1 Transporte sem variáveis globais

- **Pesquisa:**
  - `run_agent(..., context_trace="off")` grava o modo no estado do subgrafo (chave `context_trace_mode`), como já
    é feito com `prompt_mode`;
  - as ferramentas leem o modo pelo `InjectedState` e devolvem o registro dentro do próprio `artifact`, numa chave
    `context_trace`;
  - o `build_findings` junta os registros dos artefatos e da `refinement_search` numa chave de estado
    `context_trace`, que o `run_agent` devolve;
  - com o modo `off`, nenhuma chave nova é criada.
- **Diagnóstico:** `run_agent(..., context_trace=None)`. Quando o chamador passa um `dict`, ele é preenchido;
  quando não passa, nada muda. O `dict` é da chamada, então execuções paralelas não se misturam.
- **O grafo principal** (`agents/orchestration/graph.py`) **não muda**: ele não passa os parâmetros novos, então
  tudo fica `off`.

### 4.2 Módulo compartilhado novo: `agents/shared/context_trace.py`

O módulo não depende de LangChain, LangGraph nem do provedor. Ele traz:
- **os modos válidos**, validados na entrada;
- **`text_record(text, mode)`:** sempre o SHA-256 e o tamanho; o texto só no modo `text`, e já redigido;
- **`redact(text)`:** troca por `[REDACTED]` chaves e tokens (`nvapi-…`, `sk-…`, `Bearer …`, `Authorization: …`),
  URLs com credencial (`postgres://usuario:senha@`) e os valores do `.env`, carregados só para a comparação e nunca
  registrados;
  - o hash é calculado sobre o texto **original**, para comparar execuções; o texto gravado é o redigido;
  - a versão das regras de redação fica no registro;
- **`TraceWriter`:** grava um arquivo JSONL por execução, com uma linha por rodada, num diretório explícito. O
  arquivo de resultados principal recebe só o caminho, o SHA-256 e a contagem de linhas. Tem um limite configurável
  de tamanho por arquivo, com aviso quando estoura;
- **o esquema versionado** (`schema_version`), para leituras futuras.

### 4.3 `chunk_id` sem consulta nova

`rag/busca.py`:
- `ETAPA1`, `ETAPA2` e `NO_POST_MORTEM` passam a selecionar também `chunk_id`;
- os dicionários devolvidos ganham a chave `chunk_id`, e só isso. A ordem, os filtros, os limites e as
  similaridades são os mesmos.

Os consumidores atuais (`tools._passage`, `search_post_mortems`) **não** copiam o `chunk_id` para os trechos dos
achados. Ele vai só para o registro, então o estado, os achados, os checkpoints e os prompts ficam iguais.

### 4.4 Pontos de captura

| Arquivo | Mudança | Por que é necessária |
|---|---|---|
| `rag/busca.py` | coluna `chunk_id` nas 3 consultas e chave a mais nos dicionários devolvidos | é a única forma de identificar o chunk entregue sem consulta extra |
| `agents/research/tools.py` | (a) `_search_with_queries` e `_search_with_description` passam a poder devolver as listas de cada consulta com scores; (b) `find_similar_incidents` monta o registro de 3.1 quando o modo pede; (c) `_new_passages` ganha um parâmetro opcional `discarded` para os descartes com motivo; (d) `search_inside_incidents` monta o registro de 3.2 | é onde as listas, os cortes e os descartes acontecem; hoje só as listas finais sobrevivem |
| `agents/research/agent.py` | chaves de estado `context_trace_mode` e `context_trace`; parâmetro em `run_agent`; `refinement_search`, `_merge_passages`, `build_findings` e `_call_llm` registram o que lhes cabe | os descartes por `MAX_PASSAGES` e `MAX_FINDINGS`, os candidatos do refinamento e as mensagens enviadas só existem aqui |
| `agents/diagnosis/prompts.py` | `findings_text` passa a ser montado por uma função interna que devolve os blocos e o registro; `findings_text(findings)` continua devolvendo **exatamente** o mesmo texto | os cortes de 600, 300 e 900 e o limite global de 30.000 são aplicados aqui |
| `agents/diagnosis/agent.py` | parâmetro opcional `context_trace` em `run_agent`, preenchido com o registro de 3.3 | junta a entrada, o prompt e os turnos |
| `agents/shared/context_trace.py` (novo) | modos, hashes, redação e gravação | mantém o código dos agentes pequeno e as regras de segurança num lugar só |
| `agents/orchestration/experiments/run_research_scenarios.py` | opções `--context-trace off\|metadata\|text` e `--trace-dir` | é o runner do experimento isolado |
| `agents/orchestration/experiments/run_diagnosis_cases.py` | as mesmas opções, mais a telemetria por chamada do Pesquisa (`llm_call_details` e `usage_total`, como na Fase 0A), as skills ativas, o registro do Diagnóstico e, no modo `text`, o prompt | o experimento integrado hoje não registra tokens, skills nem contexto (seção 5) |
| `.gitignore` | ignorar `agents/orchestration/experiments/context_traces/` | os registros textuais ficam fora do git |
| Testes novos | `agents/shared/tests/test_context_trace.py`, `agents/research/tests/test_context_trace_equivalence.py`, `agents/diagnosis/tests/test_findings_text_trace.py` | seção 7 |

**Fora do escopo:** o grafo principal, a API, a Triagem, o Relatório, os prompts, as skills, os limites, os
embeddings e os chunks.

## 5. Experimento integrado

No `run_diagnosis_cases.py`, cada rodada (`rounds[]`) passa a ter, sem tirar nenhum campo atual:
- `research_llm_call_details` e `research_usage_total`: a mesma telemetria por chamada do Pesquisa isolado, com
  `prompt_mode`, `skills` e o hash do prompt;
- `research_context_trace`, só com `metadata`: listas, motivos e `chunk_id` (seção 3.1–3.2);
- `diagnosis_context_trace`: achados incluídos e excluídos, cortes, hash e tamanho do prompt;
- no modo `text`, a linha correspondente vai para o JSONL fora do git, e a rodada guarda só a referência (arquivo
  e linha).

**As consultas passam a ser gravadas inteiras.** Hoje o integrado as corta em 150 caracteres, o que impediu usá-las
no benchmark.

## 6. Segurança, tamanho e custo

- **Ativação:** desligada por padrão. O modo `text` só pode ser ligado nos dois runners experimentais. O grafo e a
  API não expõem a opção.
- **Credenciais:** nada da camada HTTP é registrado (headers, URL com chave, variáveis de ambiente). A redação é
  uma segunda barreira para o conteúdo dos textos.
- **O que pode conter:** os post-mortems são públicos. As descrições dos casos experimentais são reescritas e não
  têm dados reais de usuários. A captura textual não deve ser usada com conversas reais da API.
- **Onde fica:** `agents/orchestration/experiments/context_traces/` (ignorado pelo git) ou o diretório de
  `--trace-dir`, com retenção definida pela equipe e apagado ao fim da análise.
- **Tamanho estimado**, a confirmar no 1º teste:
  - **`metadata`:** algumas dezenas de KB por rodada (~15 candidatos, 3 listas de 10, ~15 trechos, os achados);
  - **`text`:** ~70–120 KB por rodada (os trechos originais, os blocos dos candidatos, o prompt do Diagnóstico de
    ~18 mil caracteres e as mensagens de 2 a 3 chamadas). Isso dá alguns MB para as 36 rodadas de uma execução
    isolada.
- **Custo de execução:** hashes e serialização em memória, desprezíveis diante da latência do modelo (segundos
  por chamada). Não há consultas novas ao banco.

## 7. Testes de equivalência e de correção (propostos)

Todos offline, com o LLM falso e o corpus inventado de `test_agent_flow.py` e `test_prompt_modes.py`:

1. **Mesmo comportamento nos três modos:** o mesmo roteiro do LLM falso em `off`, `metadata` e `text` deve dar:
   - as mesmas mensagens enviadas ao cliente (conteúdo e ordem), incluindo o prompt de sistema;
   - as mesmas chamadas de busca (argumentos, exclusões e quantidade);
   - os mesmos `findings`, `seen_ids`, `plan` e `search_log`;
   - os mesmos campos atuais de `llm_calls`.
2. **Sem consultas extras:** o número de chamadas às funções de busca falsas é igual com e sem instrumentação.
3. **O registro não vai ao provedor:** o corpo montado pelo `ChatNVIDIA` (`_prepare_inputs_and_payload`, como no
   teste atual do `usage_metadata`) não contém `context_trace` nem `chunk_id`.
4. **`findings_text` idêntico:** para achados sintéticos com cortes de 600, 300 e 900 e com o limite global
   estourado, o texto depois da mudança é igual ao de antes (teste de referência gravado **antes** da mudança), e o
   registro lista corretamente os achados excluídos.
5. **`busca.py` aditivo:** com um cursor falso, `buscar` e `buscar_no_post_mortem` devolvem as mesmas chaves e
   valores de antes, mais `chunk_id`, na mesma ordem.
6. **Correção do registro:**
   - os descartes por duplicata, por tamanho e por limite em `_new_passages`;
   - os cortes por `MAX_PASSAGES` e `MAX_FINDINGS`;
   - o motivo `extras_limit`;
   - as consultas descartadas;
   - a refinement com e sem candidatos.
7. **Redação:** os padrões de segredo somem do texto gravado, e o hash continua sendo o do original.
8. **Isolamento:** execuções paralelas com modos diferentes não misturam registros (como o teste atual de modos de
   prompt).
9. **Padrão:** sem o parâmetro, o modo é `off` e nenhuma chave nova aparece no estado nem nos resultados.

Depois disso, um **smoke test real** pequeno (como os do benchmark), com `metadata`. As listas apresentadas
registradas na execução devem coincidir com as reproduzidas pelo benchmark para as mesmas consultas.

## 8. Ordem de implementação proposta

1. `agents/shared/context_trace.py` e os seus testes (redação, hashes, gravação).
2. O teste de referência do `findings_text` (antes de qualquer mudança) e o `chunk_id` em `busca.py`, com o teste
   aditivo.
3. A recuperação no Pesquisa (3.1), com os testes de equivalência 1–3.
4. O aprofundamento e os achados (3.2), com os testes 6.
5. O Diagnóstico (3.3), com o teste 4.
6. Os runners (seção 5) e o smoke test real.

Cada passo termina com toda a regressão offline verde.

## 9. Questões para a equipe

1. Retenção e local dos registros textuais (`context_traces/` ignorado ou fora do repositório).
2. Se o `metadata` das execuções futuras deve ir junto com os resultados versionados (tamanho moderado) ou também
   para o JSONL.
3. Se a captura do Relatório entra numa etapa seguinte. Ele tem outro responsável, e o corte de 1.200 caracteres dele é um dos
   achados da auditoria.
4. Tokens do Diagnóstico: depende do callback de métricas do cliente HTTP (Fase 0B do plano de skills). Fazer
   junto ou depois?

## 10. Implementação (01/12/2026)

A seção 11 substitui o que mudou depois da revisão externa (proveniência, `TraceWriter`, runners, esquema).

### 10.1 Decisões da revisão adotadas

- **Modos:** `off` (padrão), `metadata` e `text`. O `text` só é aceito com `allow_text=True`, que só os dois runners
  passam (`context_trace.experiment_config`); o grafo e a API nunca constroem uma configuração.
- **Registros textuais:** ficam locais, fora do git. O `metadata` vai para o mesmo JSONL, e os resultados guardam só
  a referência (arquivo, linha, status). Levá-lo aos resultados versionados fica para depois da revisão.
- **Relatório:** fora desta etapa.
- **Tokens do Diagnóstico:** o `call_llm_model` (`agents/triage/llm.py`) devolve só a mensagem e descarta o
  `usage` da resposta HTTP. O arquivo **não** foi alterado. O registro grava `usage: null`, com a explicação, até o
  callback da Fase 0B. Tokens ausentes nunca são estimados nem viram zero, e o mesmo vale para o Pesquisa.
- Nenhuma dependência nova e nenhum serviço externo.

### 10.2 Arquitetura implementada

| Peça | Implementação |
|---|---|
| `agents/shared/context_trace.py` (novo) | modos e autorização; `TraceConfig` (modo + IDs) e `Capture`; `text_field` (o SHA-256 e o tamanho do **original** sempre; no `text`, a cópia redigida, com indicador e hash/tamanho dela quando a redação mudou algo); `redact` (padrões conhecidos + valores de **uma lista fechada** de chaves do `.env`, nunca gravados); `passage_key`; `chunk_record`; `message_record` (nunca grava o `artifact`); `TraceWriter` (JSONL por execução, cria um `.gitignore` com `*` no diretório, conta as falhas de escrita) |
| `rag/busca.py` | `chunk_id` como **última** coluna das 3 consultas: a similaridade continua em `r[7]` da `ETAPA1`, e `DISTINCT ON`, `ORDER BY`, filtros e limites não mudaram. Os dicionários ganham `chunk_id` e `conteudo_original` (o texto do banco antes de `_secao_e_texto`). Uma conferência só de leitura no banco real deu o mesmo top 10 e as mesmas similaridades salvos pelo benchmark |
| `agents/research/tools.py` | as funções de busca ganham um parâmetro opcional `meta`, **só passado com a captura ligada**; desligada, as buscas recebem exatamente os argumentos de antes. O `find_similar_incidents` registra as consultas recebidas, usadas e descartadas (hash e tamanho no `metadata`), as fontes com posições, scores e chunks, a lista consolidada, a apresentada (com o bloco de texto de cada candidato), os cortes (`extras_limit`, `per_call_limit`), os excluídos (`seen`, `hidden_experiment`) e a mensagem produzida. No `search_inside_incidents` e em `passages_for_post_mortem`, cada chunk recuperado tem um destino: `taken`, `duplicate_content`, `duplicate_start_300`, `too_short` ou `limit_n`. Os pedidos ignorados ficam com o motivo |
| `agents/research/agent.py` | `run_agent(..., trace_config=None)`. As chaves de estado (`context_trace_cfg`, `context_events` com redutor `Optional`, `context_trace`) **não existem** com a captura desligada. Registra também: as mensagens passadas ao cliente em cada tentativa (papéis, ordem, conteúdo, tool calls), com a resposta, o motivo do retry (`empty`, `malformed`), as skills, os tokens e o `finish_reason`; a `refinement_search`; o `_auto_deepen`; os descartes de `_merge_passages` (`MAX_PASSAGES`, mesmo texto de um similar); os grupos de `_order_findings` e os excluídos por `MAX_FINDINGS`; se cada resultado de ferramenta foi **lido** por uma chamada seguinte ao modelo (`consumed_by_llm`) |
| `agents/diagnosis/prompts.py` | `findings_text` passa a usar `_findings_blocks`, sem mudar o texto (teste de referência gravado **antes**, idêntico byte a byte). `findings_text_trace` traz os incluídos, os excluídos pelo limite de 30.000 e, por parte cortada, o tamanho original, o normalizado e o mostrado, o indicador de corte e a `passage_key` |
| `agents/diagnosis/agent.py` | `run_agent(..., trace_config=None, trace_out=None)`: achados recebidos, o registro do `findings_text`, o prompt (hash e tamanho; texto no modo `text`), cada turno com as mensagens passadas ao `call_llm_model`, a resposta, a validação (tipo do erro) e `usage: null`, e o resultado |
| Runners | `--context-trace off\|metadata\|text` e `--trace-dir` em `run_research_scenarios.py` e `run_diagnosis_cases.py`. O integrado também passa a guardar a telemetria por chamada do Pesquisa (`research_llm_call_details`, `research_usage_total`, com as skills) |
| `.gitignore` | os JSONs descompactados do benchmark (com exceção explícita para os manifestos) e o diretório padrão dos registros |

### 10.3 Identidade e proveniência

- **IDs de cada registro:**
  - `run_id` (o nome do arquivo de resultado);
  - `case`;
  - `variation`: a variação **da entrada experimental**, por exemplo `triage_round_2|concat`;
  - `research_round`: a rodada **real** de pesquisa ou refinamento do agente;
  - `agent`;
  - `prompt_mode`.
- **Contadores locais da execução:** o número da chamada ao modelo (`llm_call`), a tentativa dentro do nó, o
  `tool_call_id` e a posição da mensagem. Não há estado global.
- **Proveniência do chunk:**
  - o `chunk_id` não entra nos achados funcionais;
  - cada trecho tem uma `passage_key` (incidente, origem, fonte da consulta, hash da consulta e a similaridade exata
    devolvida pela busca), **que não depende do texto**;
  - o mapa `provenance` (`passage_key` → `chunk_id`) é montado na recuperação, no aprofundamento, na
    `refinement_search` e no `_auto_deepen`, e é **levado para a rodada seguinte** pelo `previous`;
  - os achados e o Diagnóstico registram a `passage_key` de cada trecho, então um chunk é seguido desde a busca até
    o corte de 900 caracteres no prompt do Diagnóstico.

### 10.4 Fidelidade e limites da captura

- **As mensagens são capturadas como passadas ao cliente:** `ChatNVIDIA.invoke` no Pesquisa e `call_llm_model` no
  Diagnóstico. A serialização do `ChatNVIDIA` para o provedor acontece **depois**, então o registro **não** é o
  payload final do provedor. Um teste confere que esse payload não contém nada da captura.
- **Mensagem produzida não é mensagem consumida:** o conteúdo devolvido por uma ferramenta é registrado como
  `message_produced`, e `consumed_by_llm` diz se houve uma chamada ao modelo depois dele. Depois de
  `search_inside_incidents` não há.
- **Retries:** os do `_call_with_retry` (resposta vazia ou malformada) são registrados. Os do `RetryPolicy` do nó,
  os do `call_llm_model` e as esperas do `limite_llm` não são visíveis aqui.

### 10.5 Falhas

Cada passo da captura roda protegido:
- uma falha vira `capture_failure` (etapa + tipo do erro, **sem a mensagem**), e o registro fica `status:
  incomplete`, com a lista `failures`;
- uma falha de escrita é contada pelo `TraceWriter` (`complete: false`);
- os achados, as decisões e o roteamento não mudam (teste com falha forçada).

### 10.6 Testes (offline)

| Arquivo | Verificações |
|---|---|
| `agents/diagnosis/tests/test_findings_text_reference.py` (gravado antes da mudança) | 11 |
| `agents/shared/tests/test_context_trace.py` (modos, redação em cópia, chaves, gravação, proteção do `--trace-dir`, falha de escrita, equivalência do `busca.py` com a versão original e o `r[7]` do benchmark) | 28 |
| `agents/research/tests/test_context_trace_equivalence.py` (5 cenários × 3 modos: mensagens, buscas, achados e decisões iguais; payload do cliente sem a captura; `metadata` sem texto; redação; rastreabilidade de chunk até o Diagnóstico; `_auto_deepen`; proveniência entre rodadas; tokens ausentes e retries; falha forçada; isolamento entre execuções paralelas; runner) | 62 |
| `agents/diagnosis/tests/test_diagnosis_context_trace.py` (mesmas mensagens, resultado e roteamento; corte global; tokens `null`; `metadata` sem texto; falha forçada) | 18 |

Também passou a regressão de todos os testes existentes, incluindo os 42 do benchmark. O runner integrado foi
verificado offline, com o modelo e a busca falsos: 2 rodadas, 4 registros completos e a proveniência mantida na
rodada 2.

## 11. Correções após a revisão externa (01/12/2026)

A revisão externa aprovou a arquitetura e pediu as correções abaixo, todas feitas e testadas offline. Continuam
valendo:
- nenhuma mudança em prompts, skills, modelos, parâmetros e comportamento do RAG, limites dos agentes ou
  `agents/triage/llm.py`;
- nenhuma dependência nova;
- os tokens do Diagnóstico continuam `null`.

### 11.1 Proveniência dos chunks

**Defeito.** A `passage_key` não identifica o chunk. Dois chunks diferentes do mesmo incidente, com a mesma consulta,
a mesma origem e a mesma similaridade, têm a mesma chave. O mapa resolvia isso em silêncio: o primeiro vencia na
recuperação e o último no aprofundamento e entre rodadas.

No corpus atual não há chunks com conteúdo ou embedding idênticos dentro de um incidente (consulta só de leitura
em 01/12), então isso exigiria um empate exato de `float`.

**Correção** (`context_trace.add_provenance`, `merge_provenance`, `resolve_chunk`):
- uma chave que aponta para outro chunk vira `ambiguous` (`chunk_id: null`) e guarda **todos** os candidatos, cada
  um com o `content_sha256` do texto normalizado;
- um candidato sem `chunk_id` é identificado pelo hash do conteúdo, para que dois chunks diferentes sem ID não se
  fundam;
- mapas já ambíguos (de rodadas anteriores) são unidos candidato a candidato, e a ordem da união não importa;
- o hash do conteúdo só é comparado com os candidatos **daquela chave**. Ele nunca associa chunks fora desse
  conjunto.

Os achados funcionais **não mudaram**. Cada passagem do registro tem `provenance_found` (a chave existe) e
`provenance_status`. Uma chave encontrada não significa chunk identificado:

| `provenance_status` | Quando | `chunk_id` |
|---|---|---|
| `resolved` | um candidato, com `chunk_id`, e o hash do conteúdo confere | o do chunk |
| `resolved_by_content` | chave ambígua; exatamente um dos candidatos dela tem o hash da passagem | o do chunk |
| `ambiguous` | chave ambígua; nenhum (`ambiguity_reason: no_content_match`) ou mais de um (`multiple_content_matches`) candidato tem o hash | `null` |
| `content_mismatch` | um candidato, mas o hash não é o da passagem: o chunk real não foi registrado | `null` |
| `chunk_id_missing` | o chunk foi determinado, mas o registro dele não tem `chunk_id` | `null` |
| `absent` | não há entrada para a chave | `null` |

As passagens ambíguas também trazem `candidate_chunk_ids`, `content_matches` e `resolution`.

**Junção com o Diagnóstico.** `context_trace.link_passages(research, diagnosis)` junta pelo incidente, pela rodada
(registros de rodadas diferentes são recusados), pela posição do trecho e pela `passage_key`. Uma chave igual em
outra posição, ou outro incidente na mesma posição, não é ligada. O `chunk_id` e o status vêm sempre do registro da
Pesquisa; o Diagnóstico não escolhe um chunk.

### 11.2 Saída `--json` da E3

`rag/e3/grafo.py --json` passou a gravar `saida_json(estado)`. É uma **cópia** de `recuperados` sem `chunk_id` e
`conteudo_original` em `melhor_chunk` e `detalhes`, e o resto fica na mesma ordem. O estado do grafo e os resultados
do RAG mantêm as chaves. Um teste mostra que o JSON gravado é, byte a byte, o JSON que o código histórico gravava
com a `busca.py` de `abb7221`.

### 11.3 `TraceWriter`

Tudo é validado no `__init__`. Os runners criam o writer **antes** do modelo de embedding e do cliente do LLM.

- **Diretório:**
  - o caminho é resolvido (`expanduser` + `resolve`) e precisa ser um diretório, ou ainda não existir;
  - o `run_id` só aceita letras, dígitos, `_`, `-` e `.`.
- **Dentro de um repositório git:**
  - um diretório com arquivos rastreados é **recusado**;
  - o caminho exato do trace precisa ser ignorado pelo git (`git check-ignore`) e não pode estar rastreado. Se não
    estiver protegido, a execução é recusada com o motivo (por exemplo, um `.gitignore` existente sem `*`).
- **`.gitignore`:**
  - um existente nunca é alterado;
  - um `.gitignore` com `*` só é criado num diretório novo ou que só contém arquivos da captura (`*.jsonl`,
    `*.summary.json` e o próprio `.gitignore`);
  - um diretório com arquivos não relacionados só é aceito se o git já o ignora (por exemplo, sob
    `experiments/context_traces/`).
- **Fora de um repositório:** qualquer diretório funciona. Não se cria `.gitignore` ao lado de arquivos não
  relacionados.
- **Criação exclusiva:**
  - o trace (`<run_id>.jsonl`) é criado com `O_EXCL`, permissão `0600`, e o diretório novo com `0700`;
  - um `run_id` existente (trace ou resumo) é recusado com mensagem clara. Nada é anexado a um arquivo antigo.
- **Limite:**
  - `max_bytes`, padrão de 200 MiB, contado em bytes UTF-8 com a quebra de linha e verificado dentro do lock;
  - um registro que não cabe não é escrito (nenhuma linha parcial) e é registrado como
    `{"stage": "write", "error_type": "SizeLimit"}`;
  - não há rotação.
- **Falhas:** `write()` e `summary()` nunca lançam exceção. A leitura do arquivo e o hash no `summary()` são
  protegidos (`summary_failures`, etapa `summary_read`).
- **Resumo final:** `finish()` grava `<run_id>.summary.json` (exclusivo, `0600`) com os registros, os bytes escritos,
  o tamanho, o SHA-256, o limite, as falhas e `complete`. Os runners o chamam no fim, sem depender só do terminal.

### 11.4 Runners

**Nomes dos resultados:**
- com a captura desligada, o nome histórico (minutos) e o comportamento de antes;
- com a captura ligada, o nome tem segundos e precisa ser novo, e o arquivo é reservado com `O_EXCL` **depois** de o
  writer ser aceito. Um diretório recusado não deixa arquivo em `results/`;
- o diretório padrão e o `run_id` dos traces vêm desse nome, então uma execução capturada nunca reutiliza resultados
  ou traces anteriores.

**Referência de cada captura** (`context_trace.persist`): `line`, `persisted`, `agent_status` (e
`agent_error_type`), `record_status` e `status`. Ela separa três falhas:

| Falha | Como aparece | Resultado funcional |
|---|---|---|
| do agente | `agent_status: failed` (só o tipo do erro, no trace) | a linha de erro de sempre (`error`) |
| da produção da telemetria | `record_status: incomplete`, com as `failures` do registro | inalterado |
| da persistência | `persisted: false` e `line: null`, quando `write()` devolve `None` | inalterado |

`status` só é `complete` sem nenhuma das três falhas: um registro `complete` do agente não basta se a escrita falhou.
No integrado, as capturas da rodada que falhou ficam em `error_context_trace`.

**Correção no runner integrado.** Sem `--loop`, as rodadas não são salvas, e a linha recebia só alguns campos da
última rodada; a referência `context_trace` e a telemetria por chamada se perdiam. Agora esses campos experimentais
também vão para a linha.

**Telemetria nova do integrado.** Em `research_llm_call_details`, os argumentos e nomes das tool calls do modelo
ficam só com hash e tamanho em **todos** os modos, inclusive no `text`. O texto, redigido, fica apenas no JSONL
protegido do `TraceWriter`. O
runner isolado mantém o formato histórico do `llm_call_details`.

**Filtros do runner isolado.** `run_research_scenarios.py` ganhou `--cases` e `--rounds`:
- os espaços são removidos e os duplicados descartados;
- casos, rodadas e entradas desconhecidos dão erro claro, e uma seleção vazia também;
- tudo é validado antes dos modelos;
- sem filtros, o conjunto é exatamente o original (108 jobs, mesma ordem);
- o `--cases` do integrado passou a ter a mesma limpeza e validação contra os 12 casos.

### 11.5 Metadata sem conteúdo textual

O título da seção do chunk passou a ser registrado com hash e tamanho no `metadata`, e redigido no `text`. Uma
varredura de todos os campos, num teste adversarial com texto livre em todo lugar onde o modelo ou o corpus escrevem,
encontrou e corrigiu mais três:

| Campo | Antes | Agora |
|---|---|---|
| `section` dos chunks | texto do corpus | `text_field` |
| `post_mortem_id` de pedidos ignorados do `search_inside_incidents` (escrito pelo modelo) | em claro | em claro só com formato de ID (`DAN-123`); senão, `text_field` (`id_field`) |
| nome, argumentos e erro de `invalid_tool_calls` | nome em claro, argumentos ausentes | `name_field` / `text_field` |
| `based_on` do resultado do Diagnóstico | em claro | `id_field` |

Ficam em claro só identificadores, enums, números, hashes e as notas fixas do código (`captured_at`, `usage_note`,
`retries_note`, `note`). Os logs históricos não mudaram.

### 11.6 Esquema dos registros

`SCHEMA_VERSION` passou de `"1"` para `"2"`; `REDACTION_VERSION` continuava `"1"` (**atualização de 02/12/2026: passou a `"2"`**, quando a proteção incluiu `DEEPINFRA_API_KEY` e as chaves exportadas no ambiente; os traces anteriores mantêm `"1"`). As mudanças do v2:
- **passagens dos achados:** `provenance_status`, mais os campos de ambiguidade (`candidate_chunk_ids`,
  `content_matches`, `resolution`, `ambiguity_reason`);
- **entradas de `provenance`:** `content_sha256`, ou `{ambiguous, candidates[]}`;
- **`chunk_record.section`:** virou um objeto `text_field`;
- **campos escritos pelo modelo:** pela regra de `id_field` / `name_field`, um valor pode ser uma string (ID ou nome)
  ou um objeto `text_field`;
- **envelope de cada linha:** `agent_status` (e `agent_error_type`);
- **arquivo novo:** `<run_id>.summary.json`.

### 11.7 Testes

| Arquivo | Verificações |
|---|---|
| `agents/research/tests/test_passage_key_collision.py` (colisão; os seis estados; nenhum e vários hashes; `chunk_id` ausente; união de mapas ambíguos; rodadas; dedup; junção Pesquisa ↔ Diagnóstico) | 38 |
| `agents/shared/tests/test_trace_writer.py` (dentro e fora do repo; `.gitignore` existente; arquivos rastreados e não relacionados; destino existente; caminho resolvido; `0600`/`0700`; limite com multibyte; escritas paralelas; falha de escrita; falha de leitura no `summary()`; resumo final; `persist`) | 35 |
| `agents/orchestration/tests/test_runner_capture.py` (filtros; validação antes dos modelos; nomes; referência incompleta quando `write()` falha; falha do agente; modo off; integrado ponta a ponta com o Diagnóstico real e cliente falso) | 30 |
| `agents/research/tests/test_metadata_no_text.py` (adversarial: nenhum texto livre no `metadata`; o mesmo texto redigido no `text`) | 15 |
| `rag/e3/tests/test_json_compat.py` (JSON da E3 byte a byte e estado intacto) | 6 |
| `agents/research/tests/test_context_trace_equivalence.py` (+2: todas as passagens normais `resolved`) | 64 |

A regressão completa tem 30 suítes e 686 verificações, todas verdes, incluindo os 42 testes do benchmark e a
equivalência funcional nos três modos.

### 11.8 Limitações restantes

- Tudo foi verificado offline. O empate exato de similaridade só foi provocado nos testes.
- Os tokens do Diagnóstico continuam `null` até a Fase 0B (`agents/triage/llm.py` não foi alterado).
- O payload final do provedor não é capturado (seção 10.4).
- Os retries do `RetryPolicy`, do `call_llm_model` e do `limite_llm` não aparecem.
- A proteção do diretório depende do executável `git`. Dentro de um repositório sem `git` disponível, o writer recusa.
- O limite de tamanho vale por arquivo de trace; não há rotação nem limite global.
- O `--cases` do integrado aceita só os 12 casos da lista `CASES`.
