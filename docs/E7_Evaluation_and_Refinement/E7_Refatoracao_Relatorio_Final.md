# Relatório final da refatoração do Incident Copilot (E7)

Branch `refactor/core-cleanup` · baseline `53b4c2d` · HEAD `e67edfa` · tag histórica `e7-pre-refactor` · 7 de dezembro de 2026

> **Escopo deste documento.** Registra a etapa de refatoração (estado de 07/12/2026, até `e67edfa`). Os números de testes (883 verificações, 136 snapshots) e a situação das branches descrevem esse momento; a versão integrada (912 verificações, 137 snapshots) e a avaliação experimental estão em [E7_Relatorio_Final.md](E7_Relatorio_Final.md).

> **Como ler os números.** Todos os valores de Git (arquivos, linhas, commits) foram calculados diretamente com `git diff`, `git show` e `git ls-tree` entre `53b4c2d` e `e67edfa`. Os resultados de testes vêm das execuções das fases 9A–9E, com saídas preservadas em `evidencias_validacao_9/`. Os relatórios de revisão do Codex não estão arquivados em nenhum repositório: o que se sabe deles vem do registro das etapas em `agents/orchestration/tests/fixtures/README.md` e das notas do projeto. Onde um número não pôde ser verificado, o texto diz isso.

---

## 1. Resumo executivo e objetivos

**Objetivo.** Deixar o núcleo do Incident Copilot (os quatro agentes, o cliente LLM e o grafo) legível para estudo e apresentação até a entrega de 18/12, sem mudar o que o sistema faz. O código de produção misturava o fluxo real com instrumentação experimental (captura de contexto, modos de prompt, orçamento de achados, DeepInfra, telemetria nos clientes). Cada função se lia como dois programas ao mesmo tempo.

**Resultado.** Nove commits sobre o baseline, uma etapa por vez, com revisão independente do Codex antes de cada commit.

| Indicador | Baseline `53b4c2d` | HEAD `e67edfa` | Variação |
|---|---:|---:|---:|
| Código de produção (`agents/**/*.py`, sem testes, experimentos e runner de avaliação) | 5.529 linhas, 34 arquivos | 4.123 linhas, 33 arquivos | **−1.406 (−25,4 %)** |
| Runners experimentais em `orchestration/experiments/` | 21 arquivos, 5.594 linhas | 0 (dados preservados) | −5.594 |
| Suítes offline / checks | 52 suítes (sem os 5 testes com LLM real) | **40 suítes, 883 checks** | ver §5.4 |
| Provedores de LLM no código | NIM + DeepInfra | **somente NIM** (DeepInfra recusado com erro explícito) | — |
| Clientes HTTP de LLM | 1 dentro da Triage, reaproveitado pelos outros dois agentes | 1 em `agents/shared/llm_client.py` | — |
| Modos de prompt (`PROMPT_MODES`) | Research 4, Diagnosis 3, Triage 2, Reporting 2 | **1 por agente** | — |
| Prompts de sistema e as 7 `SKILL.md` | — | **byte a byte idênticos** (SHA-256 conferidos) | 0 |
| API, frontend, RAG, banco, datasets, ingestão | — | **sem nenhuma diferença** (`git diff` vazio) | 0 |

**Validação.** A regressão offline, os 136 snapshots de requisições e o manifesto de integridade passaram no HEAD. Depois, com LLM real: agentes individuais (9B), grafo integrado em três cenários (9C), API e frontend com demonstração manual do André (9D) e uma execução do runner de avaliação E7 (9E). Nenhuma falha funcional e nenhum erro de provedor (429, timeout, 5xx) apareceram nas execuções reais. Houve uma única retentativa, de validação do Reporting: na 9B, o cenário `gitlab_diagnosis_pt` precisou de 2 tentativas (§10). O banco `public` ficou idêntico, tabela a tabela, do início ao fim.

**O que este relatório não afirma.** As execuções reais são testes de fumaça. Um caso do runner E7 não é avaliação estatística da qualidade do sistema, e a consistência de citações não é faithfulness semântica (§10 e §12).

---

## 2. Arquitetura anterior e resultante

### 2.1 Antes (baseline `53b4c2d`)

O desenho de fundo já era bom: grafo com 6 nós ativos, decisões em código pequenas e isoladas (`diagnosis/rules.py`, `triage/validation.py`, `reporting/validation.py`), prompts montados a partir de skills, nenhuma importação de `orchestration/experiments/` por módulo de produção. O que atrapalhava o estudo era a instrumentação experimental costurada nas funções de produção:

| Problema | Onde estava |
|---|---|
| Captura de contexto experimental dentro do fluxo (cerca de 57 condicionais `cfg.on`, `meta is None`, `trace is not None`) | `research/agent.py`, `research/tools.py`, `diagnosis/agent.py`, `diagnosis/prompts.py` |
| DeepInfra em todas as camadas de LLM | `shared/llm_config.py` (246 linhas), `triage/llm.py` |
| Telemetria no cliente HTTP (`Reply.meta`, `call_meta`, `summarize_calls`) | `triage/llm.py` (262 linhas para um POST com retentativas) |
| Cliente HTTP dentro da Triage, importado pelo Diagnosis e pelo Reporting | `triage/llm.py`, `reporting/llm.py` (re-exportação), alias `chat` |
| Dependência invertida: config importava o transporte da Triage | `llm_config.py` |
| Prompt legado completo ao lado das skills (`BASE_HEAD`/`BASE_TAIL` fatiados do `SYSTEM_PROMPT`) | `prompts.py` dos quatro agentes |
| Modos de prompt: 4 no Research, 3 no Diagnosis, 2 na Triage e 2 no Reporting (com pastas `skills_procedural/`) | `research/prompts.py`, `diagnosis/prompts.py` |
| Redação de segredos dentro de um módulo experimental de 477 linhas | `shared/context_trace.py` |
| 21 runners experimentais e ~18 suítes de teste que importavam esses runners | `orchestration/experiments/`, `*/tests/` |

Havia também um **caminho real de segredo para o log**: o erro do Research subia sem máscara até `trace_error` e a API registrava o resumo.

### 2.2 Depois (HEAD `e67edfa`)

```text
agents/
  shared/
    llm_config.py        NIM somente; fábrica do ChatNVIDIA (125 linhas, era 246)
    llm_client.py        UM cliente HTTP para Triage, Diagnosis e Reporting (133 linhas)
    redaction.py         máscara de segredos, independente (64 linhas)
    skill_loader.py  prompt_builder.py   (código intacto; só docstrings)
    offline_guard.py  tests/
  orchestration/
    graph.py state.py trace.py run.py   (contratos intactos; docstrings e mapa nó→agente)
    experiments/         SOMENTE dados (results/, datasets/, postmortems/) + README com o índice
    tests/               snapshots de equivalência, manifesto, redaction, prompts de produção
    visual/              replays intactos
  triage/ research/ diagnosis/ reporting/
    prompts.py           BASE_HEAD + skills + BASE_TAIL, expostos por system_prompt()
    skills/              as 7 SKILL.md de produção, intactas
  evaluation/
    run_e7_eval.py       runner mínimo de avaliação E7 (novo; só pontos de entrada públicos)
rag/  api/  frontend/  datasets/   sem nenhuma alteração
```

Decisões estruturais (as duas auditorias, Codex e Claude, convergiram nelas): **dois clientes de LLM permanecem** (HTTPX em três agentes; ChatNVIDIA no Research) e o **subgrafo do Research permanece**; o que sai é a instrumentação e as variantes. Pontos de injeção do grafo (`run_research`, `run_diagnosis`, `run_reporting`) e o `state.py` foram preservados porque `api/tests/test_api.py` e os snapshots dependem deles. Duas armadilhas que parecem telemetria e são lógica foram identificadas e mantidas: `llm_calls` (conta o `MAX_LLM_CALLS` e controla o fluxo) e `plan["deepen"]` (define a ordem dos achados).

**Mapa de execução (inalterado):** `triage → (pergunta ao analista | incidente relacionado | research) → diagnosis → (research de novo | pergunta ao analista | report) → fim`. Um erro de agente sempre termina em relatório inconclusivo.

### 2.3 Decisões do André que divergiram dos planos

Onde os planos divergiam, o André decidiu (registradas na memória do projeto):

- manter o campo `route` do estado e o validador opcional `validate_report_node` (contra a "Etapa 8" do plano Claude);
- manter a frequência atual de montagem do prompt do Research (lê as 3 skills a cada execução do nó `agent`, sem cache);
- manter a precedência das configurações de ambiente e não tocar nos `.env` pessoais;
- nenhum fallback silencioso de DeepInfra para NIM;
- manter na branch um runner mínimo de avaliação para os entregáveis 7.2 e 7.3 (implementado depois, sem usar os runners históricos);
- não alterar API, frontend, banco, datasets nem ingestão; sem abstrações novas só para reduzir linhas; sem push.

---

## 3. Alterações por etapa (0 a 9)

A numeração é a da execução. O plano Claude tinha 10 etapas (0 a 10) e o plano GPT tinha 9 (0 a 8); a execução combinou os dois, e as etapas "grafo e estado" do plano foram deliberadamente reduzidas a limpeza de documentação (Etapa 8) por decisão do André (§2.3).

| Etapa | Commit | O que foi feito | Equivalência |
|---|---|---|---|
| **0 Rede de proteção** | `9de236b` | Snapshots de equivalência (12 cenários + mensagens do Diagnosis), com servidor LLM falso em loopback: corpos HTTP, chamadas ao RAG, estado final e saída da demo. Manifesto SHA-256 de 1.456 arquivos protegidos. Tag `e7-pre-refactor`. Fixou a única mudança de teste prévia: `test_offline_guard` deixou de depender da chave real | baseline congelado |
| **1 Segurança do caminho de erro** | `da6221f` | `redact` saiu do módulo experimental para `shared/redaction.py`. Erros do Research, Reporting e resumos de trace são mascarados antes de truncar. Mudança intencional: o conteúdo do 4º retorno de `run_reporting_agent` (`problems`) passou a trazer a regra violada, sem o valor rejeitado | 55/55 suítes; snapshots 135/135 |
| **2 Separar experimentos** | `4b32e68` | Removidos os 21 runners (5.594 linhas) e 11 suítes só de runner; 7 suítes mistas adaptadas. Índice e instruções de reprodução em `experiments/README.md`. Criado o runner mínimo `agents/evaluation/run_e7_eval.py` (+ teste de 29 checks) | 45 suítes; 1.450 → 1.186 checks, comparados check a check |
| **3 Remover DeepInfra** | `5eba754` | `llm_config.py` só NIM; `LLM_PROVIDER=deepinfra` virou erro explícito (sem fallback). Saíram `_checked_base_url`, `use_exact_endpoint`, `chat_url`, `HTTP_CLIENT_PROVIDERS`, `ensure_whole_pipeline_supported`, `manifest_fields` | 1.195 → 1.149 checks; snapshots 135/135 |
| **4 Desinstrumentar o Diagnosis** | `8c31434` | `agent.py` 180 → 71 linhas (sem `trace_config`, `telemetry_out`); `prompts.py` sem o seletor `FINDINGS_BUDGET`. Orçamento dinâmico de achados intocado | 3.000 conjuntos aleatórios de achados idênticos ao código anterior |
| **5 Desinstrumentar o Research** | `f90af94` | `agent.py` 651 → 438 e `tools.py` 418 → 244 linhas (valores no momento do commit). Saíram `trace_config`, `HIDDEN_IDS`, `timings`, todo o meta/trace. `llm_calls` ficou com `{seconds, tool_calls}` por ser o contador de `MAX_LLM_CALLS` | diferencial HEAD × novo em **5.000 cenários aleatórios = 0 diferenças**; controle negativo = 82 diferenças em 300 |
| **6 Cliente HTTP compartilhado** | `abca473` | `triage/llm.py` → `shared/llm_client.py`; `reporting/llm.py` e `shared/context_trace.py` (477 linhas) removidos. Resposta do cliente passou de `Reply` (dict com `.meta`) para `dict` simples. Nova suíte `test_llm_retry_policy` (38 checks, relógio simulado), executada antes e depois da mudança com saída idêntica linha a linha | 968 checks; snapshots 135/135 |
| **7 Um caminho de prompt por agente** | `6f867d0` | Saíram `SYSTEM_PROMPT` legado, `PROMPT_MODES`, `modular_system_prompt`, `prompt_mode`, `select_skills`, `STAGES` e as 4 `SKILL.md` de `skills_procedural/`. Cada `prompts.py` expõe `system_prompt()` | os 4 prompts byte a byte iguais (`cmp` + SHA-256); snapshots 136/136; 883 checks |
| **8 Limpeza final e documentação** | `e67edfa` | Variáveis e imports mortos, parâmetros sem uso, docstrings do grafo (mapa nó→função→agente), READMEs, comentários de `requirements.txt` e `.env.example`; `httpx==0.28.1` declarado (já era a versão instalada) | 40 suítes / 883 checks; snapshots 136; manifesto 5 |
| **9 Validação final** | sem commit | Fases 9A–9E (§10). Nenhum arquivo do repositório alterado | ver §10 |

---

## 4. Histórico de commits

Todos de André Morotti, em 07/12/2026, sem linha `Co-Authored-By` (verificado: 0 ocorrências em `53b4c2d..HEAD`). Durante o desenvolvimento nada foi enviado ao remoto; as branches e a tag foram publicadas depois da validação final (§14).

| # | Commit | Mensagem | Arquivos | + | − |
|---|---|---|---:|---:|---:|
| 0 | `9de236b` | test: establish pre-refactoring baseline and equivalence safeguards | 19 | 14.152 | 4 |
| 1 | `da6221f` | refactor: centralize secret redaction and sanitize operational logs | 18 | 564 | 110 |
| 2 | `4b32e68` | refactor: separate historical experiments from core evaluation | 45 | 649 | 8.022 |
| 3 | `5eba754` | refactor: remove DeepInfra and simplify NIM configuration | 12 | 258 | 502 |
| 4 | `8c31434` | refactor: simplify Diagnosis and remove experimental instrumentation | 12 | 171 | 481 |
| 5 | `f90af94` | refactor: simplify Research and remove experimental instrumentation | 12 | 192 | 1.348 |
| 6 | `abca473` | refactor: centralize NIM HTTP client and remove experimental tracing | 28 | 712 | 1.306 |
| 7 | `6f867d0` | refactor: consolidate production prompts and remove experimental skill modes | 31 | 732 | 1.391 |
| 8 | `e67edfa` | refactor: finalize core cleanup and improve documentation | 18 | 62 | 45 |
| | | **Total (`git diff --shortstat 53b4c2d e67edfa`)** | **121** | **17.615** | **13.332** |

Os commits têm só a linha de assunto, sem corpo. O detalhe de cada etapa está em `agents/orchestration/tests/fixtures/README.md` (353 linhas, em inglês), que registra, suíte a suíte, o que saiu e por quê.

---

## 5. Comparação quantitativa baseline × HEAD

### 5.1 Totais do Git

`git diff --shortstat 53b4c2d e67edfa`: **121 arquivos alterados, 17.615 inserções, 13.332 remoções, saldo +4.283**.
Por status: 30 adicionados, 40 modificados, 50 removidos, 1 renomeado.

### 5.2 Por categoria (separando produção, testes, documentação e experimentos)

Calculado a partir de `git diff -M --numstat` com classificação por caminho. O total confere com o do Git.

| Categoria | Arquivos | A | M | D | + | − | Saldo |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Código de produção (`agents/**/*.py`)** | 24 | 2 | 19 | 3 | 542 | 1.948 | **−1.406** |
| **Experimentos** (`agents/orchestration/experiments/`) | 22 | 1 | 0 | 21 | 58 | 5.594 | **−5.536** |
| Skills procedurais experimentais (`skills_procedural/`) | 4 | 0 | 0 | 4 | 0 | 132 | −132 |
| **Testes (código)** | 48 | 11 | 14 | 22 | 3.151 | 5.587 | −2.436 |
| Fixtures e goldens de teste (inclui `fixtures/README.md`) | 15 | 15 | 0 | 0 | 13.478 | 0 | +13.478 |
| Runner de avaliação E7 (novo) | 1 | 1 | 0 | 0 | 301 | 0 | +301 |
| Documentação e configuração | 7 | 0 | 7 | 0 | 85 | 71 | +14 |
| **Total** | **121** | 30 | 40 | 50 | **17.615** | **13.332** | **+4.283** |

(A linha de testes tem 1 renomeação, `test_chatnvidia_compat_fake_deepinfra.py` → `test_chatnvidia_compat.py`, que entra na coluna de modificados no total do Git.)

**Leitura honesta do saldo.** O saldo positivo de +4.283 linhas é produzido por uma categoria: os **13.478 linhas de goldens** (≈1,9 MB em disco, ≈0,4 MB comprimidos pelo Git) adicionadas de propósito na Etapa 0 como rede de proteção de equivalência. **Sem os fixtures, o saldo é −9.195 linhas.** Ele se decompõe em:

| Parcela | Linhas |
|---|---:|
| Infraestrutura experimental removida (21 runners e 4 skills procedurais, 5.726 linhas, líquido do README de índice de +58) | −5.668 |
| Testes de runners e de instrumentação removidos, líquido dos testes novos | −2.436 |
| **Código de produção** | **−1.406** |
| Runner E7 novo | +301 |
| Documentação e configuração | +14 |
| Soma | −9.195 |

### 5.3 Redução do código de produção × remoção de infraestrutura experimental

São coisas diferentes e não devem ser somadas como "limpeza do núcleo":

- **Código de produção: −1.406 linhas (−25,4 %), de 5.529 para 4.123.** Contando só linhas não vazias, 4.309 → 3.145 (−27,0 %; inclui docstrings). Quase tudo que saiu era instrumentação ou variante experimental embutida no fluxo de produção (captura, telemetria, DeepInfra, modos de prompt, orçamento alternativo). O algoritmo de produção não foi reescrito. O plano GPT recomendou não usar 1.500 linhas como critério de sucesso, e este número foi resultado, não meta.
- **Infraestrutura experimental fora do núcleo: −5.668 linhas líquidas** (5.594 dos 21 runners + 132 das 4 skills procedurais, menos 58 do README de índice). Isso não reduz a complexidade do código lido em produção; tira do repositório ativo o que nunca era executado em produção. Está intacta na tag (§7).
- Há **dados** preservados: 163 arquivos de `results/`, `datasets/` e `postmortems/` permanecem nos mesmos caminhos, com os mesmos bytes (protegidos pelo manifesto).

### 5.4 Testes

| | Baseline | HEAD |
|---|---:|---:|
| Arquivos `test_*.py` em `agents/` e `rag/` | 57 | 45 |
| Suítes offline (excluindo as 5 que chamam a LLM real) | 52 | **40** |
| Linhas de código em `*/tests/*.py` | 8.856 (62 arquivos) | 6.420 (51 arquivos) |
| Checks nas suítes offline | 1.450 após as Etapas 0–1 (55 suítes; não medi o baseline puro) | **883** |
| Snapshots de equivalência | — | **136** |
| Manifesto de integridade | — | **5** |

A queda de 1.450 para 883 checks vem quase toda de testes de coisas que foram removidas de propósito (runners, capturas, modos de prompt, DeepInfra). A cada etapa o README das fixtures lista, suíte a suíte, o que saiu e por que, e os checks que não eram sobre código removido foram mantidos ou portados. Houve suítes novas: `test_request_snapshots` (136), `test_baseline_artifacts` (5), `test_error_redaction` (47), `test_llm_client` (43, portada), `test_llm_retry_policy` (38), `test_redaction` (4), `test_busca_chunk_id` (6), `test_production_prompts` (9) e `test_e7_eval` (29).

### 5.5 Tamanho dos principais módulos

| Módulo | Antes | Depois | Δ |
|---|---:|---:|---:|
| `research/agent.py` | 648 | 414 | −234 |
| `research/tools.py` | 418 | 244 | −174 |
| `research/prompts.py` | 231 | 139 | −92 |
| `diagnosis/agent.py` | 180 | 67 | −113 |
| `diagnosis/prompts.py` | 328 | 228 | −100 |
| `triage/llm.py` → `shared/llm_client.py` | 262 | 133 | −129 |
| `shared/llm_config.py` | 246 | 125 | −121 |
| `shared/context_trace.py` | 477 | removido | −477 |
| `shared/redaction.py` | — | 64 | +64 |
| `triage/prompts.py` | 113 | 70 | −43 |
| `reporting/prompts.py` | 241 | 211 | −30 |
| `reporting/agent.py` | 101 | 112 | +11 |
| `reporting/validation.py` | 86 | 102 | +16 |
| `orchestration/graph.py` | 312 | 327 | +15 (documentação) |
| `shared/skill_loader.py`, `prompt_builder.py`, `state.py`, `run.py` | — | — | 0 (só docstrings no loader e no builder) |

Por agente (linhas de produção): Triage 803 → 492 · Research 1.458 → 958 · Diagnosis 718 → 505 · Reporting 649 → 645 · Shared 1.045 → 648 · Orquestração 798 → 817.

O Reporting e a Orquestração não encolheram: não tinham instrumentação experimental relevante, e as pequenas altas vêm de documentação e da proteção de segredos (§6.6).

---

## 6. Simplificação dos componentes

### 6.1 Diagnosis
`agent.py` 180 → 67. Mantém: montar mensagens, chamar o modelo, validar, repetir até `MAX_TURNS=3` com as mensagens de correção, decidir. Saíram `trace_config`, `trace_out`, `telemetry_out`, os registros de tokens por chamada e `FINDINGS_BUDGET`. Intactos: `rules.py`, `schema.py` (mesmos SHA-256), o orçamento dinâmico de achados (`_layout`, `_share_room`, 30.000 caracteres), o prompt e a skill.

### 6.2 Research
`agent.py` 648 → 414 e `tools.py` 418 → 244. Preserva: subgrafo de 4 nós, `RetryPolicy`, `ToolNode`, recusa/lembrete de aprofundamento, aprofundamento automático, consolidação 10+10, limite de 4 chamadas, a ordem dos achados (`plan["deepen"]`) e a forma de montar o prompt (uma vez por execução do nó `agent`). Saíram `HIDDEN_IDS`, `timings`, a captura de contexto e a proveniência.

### 6.3 Triage
`triage/llm.py` (262 linhas, com telemetria e DeepInfra) deixou de existir como módulo da Triage; o cliente passou para `shared/`. `agent.py` perdeu `else: pass`, um erro de digitação e uma variável sem uso. Regras, schema e skill não mudaram.

### 6.4 Reporting
`reporting/llm.py` (re-exportação de 6 linhas) removido. A única mudança de contrato aceita pelo André foi o **conteúdo** do 4º retorno de `run_reporting_agent` (`problems`): regra violada sem o valor rejeitado, para não vazar segredos truncados em logs. As mensagens de correção enviadas ao modelo e a validação (`validate_report`, verificada em 4.000 relatórios gerados) são idênticas. Os quatro valores de retorno de `run_reporting_agent` foram mantidos, mas a assinatura **perdeu o parâmetro `prompt_mode` na Etapa 7** (`run_reporting_agent(state, prompt_mode=DEFAULT_PROMPT_MODE)` no baseline, `run_reporting_agent(state)` no HEAD; o mesmo ocorreu nos outros três agentes), porque os modos de prompt deixaram de existir. A assinatura de `reporting_node(state)` não mudou.

### 6.5 Cliente LLM
Um único `shared/llm_client.py` (133 linhas) para Triage, Diagnosis e Reporting. Mesmos corpo, cabeçalhos, URL, `TIMEOUT` (15 s / 300 s de leitura), `ATTEMPTS` (3), `WAIT_SECONDS` (15), política de erros (rede, 429, 5xx e 200 sem `choices` repetem; outros 4xx não) e mensagens redigidas. A resposta passou de `Reply` (subclasse de dict com `.meta`) para um `dict`. `rag/limite_llm.py` e o ChatNVIDIA do Research não mudaram. As **camadas de retentativa não foram unificadas** (o plano manda adiar: mudaria latência e consumo) e agora têm teste próprio com relógio simulado. `llm_config.py` perdeu DeepInfra, rótulos de telemetria e `public_settings` (246 → 125 linhas).

### 6.6 Grafo e estado
`graph.py` e `state.py` sem mudança de lógica; `graph.py` ganhou uma docstring com o mapa nó→função→agente. `route` e `validate_report_node` ficaram, por decisão do André. `trace.py` ganhou a máscara de segredos no resumo de erro.

### 6.7 Prompts
Cada agente agora tem um só caminho: `BASE_HEAD` + skills + `BASE_TAIL`, montado por `system_prompt()`. Os quatro textos são **byte a byte idênticos** ao baseline:

| Agente | Bytes | SHA-256 (início) |
|---|---:|---|
| Triage | 3.448 | `ff1994b0` |
| Research | 1.968 | `2f098a6b` |
| Diagnosis | 5.005 | `430f7e35` |
| Reporting | 6.865 | `4ed84ac7` |

As 7 `SKILL.md` de produção estão intactas (SHA-256 conferidos na 9A). `skill_loader.py` e `prompt_builder.py` mudaram só em docstrings.

---

## 7. Componentes experimentais removidos e como recuperá-los

Removidos do código ativo: os 21 runners de `agents/orchestration/experiments/*.py` (4A–5: diagnóstico causal, seleção, benchmark de recuperação, avaliação integrada, replay etc.), as `skills_procedural/` (3 do Research, 1 do Diagnosis), os modos de prompt, a captura de contexto (`context_trace.py`, `TraceWriter`), o seletor de orçamento de achados do Diagnosis, `HIDDEN_IDS`, os metadados por chamada e o DeepInfra.

**Preservados no repositório:** os dados (`results/`, `datasets/`, `postmortems/`: 163 arquivos, mesmos bytes, protegidos pelo manifesto), os replays em `orchestration/visual/` e o README de `experiments/` com o índice e o protocolo.

**Recuperação.** A tag anotada local `e7-pre-refactor` aponta para o commit `53b4c2de5c625d24d35f382745e67e5557f86ef8` (o objeto da tag é `9287b12`). O baseline também é ancestral do HEAD, então o código removido continua acessível por `git show 53b4c2d:<caminho>` mesmo sem a tag.

```bash
# ler um arquivo removido
git show e7-pre-refactor:agents/orchestration/experiments/run_diagnosis_cases.py
# reproduzir um experimento, sempre numa worktree separada (nunca contra o código refatorado)
git worktree add ../incident-copilot-historical e7-pre-refactor
cd ../incident-copilot-historical
# o ambiente Python é o do repositório original (caminho absoluto abaixo): a worktree histórica não tem multiagent_env
# copiar o .env à mão (nunca commitar); os runs com DeepInfra precisam das variáveis DEEPINFRA_*
python -I agents/orchestration/experiments/run_diagnosis_cases.py --cases DAN-104 --loop
```

Ressalvas: um modelo remoto não repete as respostas (reproduz-se o protocolo, não os números); os níveis 4A–5 leem traces locais (`experiments/context_traces/`, ignorados pelo Git e só existentes no checkout original), então sem eles só rodam as partes offline; os experimentos com DeepInfra precisam das chaves DeepInfra.

---

## 8. Garantias de preservação funcional

O que foi **demonstrado** (não presumido):

1. **Prompts:** 4 prompts de sistema byte a byte iguais ao baseline e 7 `SKILL.md` com SHA-256 iguais (verificado de novo na 9A).
2. **Requisições HTTP:** 136 snapshots comparam, com servidor LLM falso e tipos estritos (`false ≠ 0`), os corpos enviados ao modelo, as chamadas ao RAG, o estado final, os achados, o relatório e a saída da demo, em 12 cenários. Esses cenários incluem 429 persistente (18 requisições do Diagnosis), 401 com fallback do Reporting, pausa e retomada duas vezes, incidente relacionado em português e falha total do Research. Os goldens nunca foram regenerados; o modo `--write` foi removido das suítes.
3. **Retentativas:** `test_llm_retry_policy` (38 checks, relógio simulado) deu a mesma saída antes e depois da mudança do cliente.
4. **Research:** 5.000 cenários aleatórios comparando o commit anterior e o novo (mensagens ao modelo, chamadas ao RAG com argumentos, estado final, `llm_calls`, saída impressa) = 0 diferenças; um controle negativo (um limite alterado) acusou 82 diferenças em 300.
5. **Diagnosis:** 3.000 conjuntos aleatórios de achados com texto idêntico ao código anterior.
6. **Configuração:** textos de `repr` e de erro de `LLM_PROVIDER` idênticos em 20.000 configurações aleatórias; `validate_report` idêntico em 4.000 relatórios.
7. **Fora do escopo:** `git diff 53b4c2d HEAD -- api frontend rag datasets docker-compose.yml` é vazio. O manifesto confere 1.456 arquivos protegidos (319 artefatos históricos, 1.135 fora de escopo, regras e schema do Diagnosis).

**Mudanças intencionais** (autorizadas e documentadas):

| Mudança | Etapa | Efeito |
|---|---|---|
| `problems` do 4º retorno de `run_reporting_agent` traz a regra, não o valor rejeitado | 1 | só afeta `report_problems`, `errors` e logs; as mensagens de correção ao modelo seguem iguais |
| Segredos mascarados em logs e em erros de nó | 1 | proteção nova; não altera decisões |
| `LLM_PROVIDER=deepinfra` vira erro explícito | 3 | antes funcionava; não há fallback para NIM |
| Resposta do cliente passa de `Reply` para `dict` | 6 | nenhum consumidor de produção lia `.meta` |
| A demo do Research passa a ler as 3 skills por execução do nó (era 0) | 7 | o texto enviado ao modelo é idêntico; muda só a leitura de arquivos; declarada no teste (`DECLARED_SKILL_READ_CHANGE`) |

**Limite dessa garantia.** A equivalência é demonstrada com **LLM falsa**. Com o modelo real as respostas variam (temperatura 1,0 no Research), então as execuções reais da fase 9 são testes de fumaça, não prova de equivalência estatística.

---

## 9. Regressões e problemas encontrados nas revisões, e correções

Cada etapa passou por revisão independente do Codex antes do commit. Os problemas abaixo foram achados e corrigidos antes de commitar (fonte: README das fixtures e notas do projeto; os textos das revisões em si não estão arquivados):

| Etapa | Problema | Correção |
|---|---|---|
| 0 | A deduplicação de corpos repetidos nos snapshots era insensível a tipo (`false` e `0` passavam como iguais; `enable_thinking: 0` no lugar de `false` passou despercebido em `g6`) | Comparação sensível a tipo (`first_difference`); controle negativo `g6_enable_thinking_zero` agora falha |
| 0 | Os modos `--write` das suítes de snapshot e de manifesto permitiam regravar goldens e hashes durante a refatoração; os hashes da worktree variavam com a normalização de fim de linha do Git | Modos `--write` removidos das duas suítes (nenhuma grava fixtures) |
| 1 | Fragmento de segredo escapava do mascaramento: o `ValidationError` do Pydantic corta o valor no meio; links rejeitados em `validate_report` também | `problems` = local + tipo do erro, sem valor; `check_report` devolve pares (regra, feedback); a suíte de mascaramento (`test_error_redaction`) chegou a 40 checks nesta correção e **terminou com 47 checks** no HEAD |
| 2 | 3 bloqueantes no runner E7: consistência de citação por par ID–URL, `None` (não avaliado) confundido com sucesso, métricas de conclusão calculadas só sobre os casos que rodaram | Citações por par e por link do texto; `None` = não avaliado com contagem; `completed`/`e2e_success` sobre todos os casos pedidos; campo `outcome`; limites no docstring. Também nesta etapa: o runner importava o helper privado `_urls_in` de `reporting/validation.py`, o que o acoplava a um detalhe interno do Reporting; esse import foi removido e o runner passou a ter a própria expressão regular de links, usando só pontos de entrada públicos |
| 6 | O cliente passou a devolver a resposta sem a conversão original do `Reply(dict)`: `message: []` virava erro ou passava errado | Cliente devolve `dict(choices[0]["message"])` (`[]` → `{}`; `None`/número/string = erro imediato sem retentativa); +14 checks, incluindo Reporting com `message=[]` seguido de relatório válido |
| 7 | O teste da demo inferia o número de ciclos de leitura pelas requisições HTTP | Fixado em 2 ciclos de 3 leituras (`DEMO_NODE_RUNS = 2`) |
| 8 | Imprecisões de documentação nos docstrings do grafo e do estado (`errors` depende do nó; `code_report_node` também roda sem `triage_result`; `report_attempts` incrementa também na última validação; versão do `httpx`) | Corrigidas antes do commit |

Dois erros operacionais meus durante a validação final, sem efeito no código nem no banco: na 9B, `python -I -m ...` falhou em 0,01 s com `ModuleNotFoundError` (o `-I` remove o diretório atual do `sys.path`; reexecutado sem `-I`); e um `pkill -f` casou com o próprio shell na 9C (sem consequência).

---

## 10. Resultados das fases 9A–9E

Todas com a worktree limpa em `e67edfa`. O `public` do banco ficou idêntico, tabela a tabela (contagem e md5 do conteúdo), em todo o processo.

### 9A — Regressão offline definitiva

| Verificação | Esperado | Obtido |
|---|---|---|
| Suítes offline | 40 | 40/40 |
| Checks | 883 | **883** |
| Snapshots de equivalência | 136 | **136/136** |
| Manifesto de integridade | 5 | **5/5** |
| Segurança (`test_error_redaction` 47, `test_skill_loader_security` 14, `test_offline_guard` 14) | — | passaram |
| Retentativas (`test_llm_retry_policy` 38, `test_llm_client` 43) | — | passaram |
| Runner E7 offline (`test_e7_eval`) | — | 29/29 |

Ambiente: `pip check` limpo. Divergências pré-existentes em relação a `requirements.txt` (já no baseline): **Pydantic 2.14.1** instalado contra 2.14.2 pinado e **NumPy 2.5.4** contra 2.4.6; as outras 14 versões conferem. API e frontend: dependências presentes, Node 26.14, modelo de embeddings em cache. Docker/PostgreSQL no ar (volume `treinamento_dell_pgdata`, do repositório original).

### 9B — Agentes individuais (LLM real, banco somente leitura)

| Teste | Resultado | Tempo |
|---|---|---:|
| Conexão com o NIM (`test_llm`) | resposta coerente | 1,6 s |
| Triage `duplicate`, `new_problem`, `vague` | 6/6 checks (INC-042 achado; suficiente; pede 3 informações) | 17 s |
| Research, demo `tail` | 2 chamadas, 20 candidatos, DAN-197 aprofundado, 8 achados | 7 s (28 s com carga do modelo) |
| Reporting `gitlab_diagnosis_pt` e `inconclusive_weak_evidence` | 11/11 checks (o 1º precisou de 2 tentativas) | 33 s |

Sem 429, timeout ou erro de provedor. **Retentativa observada:** o Reporting `gitlab_diagnosis_pt` precisou de **2 tentativas** (`attempts: 2`, dentro do limite de 3 do agente): a primeira resposta não passou na validação por regras e a correção a aceitou na segunda. O script não mostra o motivo da rejeição, e isso é um mecanismo normal do agente, não uma falha. Os demais cenários (`inconclusive_weak_evidence` e todo o resto da 9B) usaram 1 tentativa. O Diagnosis não foi testado isolado (não há script ao vivo isolado, e a decisão foi validá-lo dentro do grafo).

### 9C — Grafo integrado (`run.py --memory`, InMemorySaver)

| Cenário | Sequência de nós | Tempo | Resultado |
|---|---|---:|---|
| 1. DAN-104 completo | triage → research → diagnosis → report | 39,7 s | diagnóstico, confiança alta, DAN-104 aprofundado e citado |
| 2. INC-042 relacionado | triage → related_incident | 7,7 s | `related_incident`; sem Research, Diagnosis ou Reporting |
| 3. Pausa humana ("Requests are failing across an entire region.") | triage → ask_analyst (2 perguntas) → retomada no mesmo processo → triage → research → diagnosis → report | 73,8 s | diagnóstico alto citando DAN-104 |

Contagens do banco antes e depois idênticas. `run.py` não expõe as consultas ao RAG nem a contagem de chamadas à LLM.

### 9D — API e frontend

- `api/tests/test_api.py` (agentes simulados, sem LLM): **34/34**. O schema `api_test` foi criado e removido pelo próprio teste.
- Demonstração manual do André pelo React, com a API da worktree em 127.0.0.1:8000 e o Vite do repositório original em :5173, num schema exclusivo `api_validation`, RAG somente leitura e sem checkpointer:

| Incidente | Tempo | Resultado |
|---|---:|---|
| DAN-104 completo | 49,9 s | diagnóstico com 3 causas: DAN-104 alta, DAN-036 média, DAN-106 baixa |
| INC-042 | 16,9 s | `related_incident` |
| Pausa humana | 9,9 s + 22,2 s | perguntas, depois diagnóstico com DAN-104 alta |

Reabrir conversas, renomear e F5 (recarregar) foram aprovados. Logs: sem `ERROR`, 429, timeout ou fallback, e os três relatórios na 1ª tentativa do Reporting (`attempts: 1`); só o aviso do Hugging Face Hub sobre `HF_TOKEN`. HTTP: 23 × 200, 3 × 201, 1 × 204. Os 3 incidentes e 8 mensagens foram exportados e conferidos contra o banco; o schema foi removido com autorização do André, sem dependências externas.

### 9E — Runner de avaliação E7 (uma execução)

`python -m agents.evaluation.run_e7_eval --cases DAN-104 --start complete`: **60,0 s**, saída 0. Sequência: triage 16,6 s → research 24,3 s → diagnosis 8,5 s → report 10,5 s.

**Métricas estruturais (o sistema completou?):** `outcome=diagnosis`; `completed` = 1,0; `e2e_success` = 1,0; 0 erros de nó; 0 fallback; sem pausa; 0 casos com exceção.

**Métricas de recuperação (o RAG trouxe o certo?):** DAN-104 na posição 1 de 8 achados e aprofundado; `chunk_relevance` = 0,75 (3 de 4 passagens esperadas contêm uma citação de referência); 10 de 10 citações de evidência de referência encontradas; 3 de 3 elementos causais essenciais cobertos.

**Consistência de citações (verificação mecânica de identificadores e links):** hipóteses e relatório consistentes; 0 IDs desconhecidos, 0 pares ID–URL errados, 0 links desconhecidos. **Isto não é faithfulness.** Mede que o que foi citado existe nos achados, não que a afirmação seja sustentada pela fonte.

**Avaliação semântica: não realizada.** Nenhuma métrica do runner diz se a causa está correta; o JSON guarda a causa principal e a causa real de referência lado a lado para um juiz humano ou o LLM-as-a-Judge.

**JSON:** estrutura (`commit`, `start`, `cases`, `rows`, `summary`) validada; `commit` = HEAD; sem valores nulos nas métricas avaliadas; soma dos nós ≈ tempo total.

> **Isto foi um teste de funcionamento do runner, com N = 1.** Não estima taxa de acerto, não é avaliação quantitativa da E7 e não serve para comparar versões. O Research tem temperatura 1,0, e outra execução do mesmo caso pode variar.

---

## 11. Limitações conhecidas e pendências não bloqueantes

**Pendências registradas (nenhuma foi implementada):**

1. **`agents/evaluation/results/` não está no `.gitignore`.** O runner E7 cria o diretório e grava nele um JSON por execução; sem a regra, cada execução deixa um arquivo não rastreado. Nas validações, o JSON foi movido para a pasta de evidências e o diretório removido. **Pendente: acrescentar a regra ao `.gitignore`** (mudança de configuração que ficou para decisão do André).
2. **Versões divergentes de `requirements.txt`:** Pydantic 2.14.1 × 2.14.2 e NumPy 2.5.4 × 2.4.6 (pré-existente). Corrigir o ambiente ou o arquivo exige decisão, e a suíte passa com o instalado.
3. **Aviso do Hugging Face Hub** ("unauthenticated requests… HF_TOKEN") em todo uso do Research: indica contato de rede com o Hub mesmo com o modelo em cache. Não afeta o resultado.
4. **Banner da demo do Research** diz "2,494 passages" (texto fixo em `agents/research/demo.py:131`), enquanto a tabela `chunk` tem 2.387 linhas. Cosmético; a origem dos dois números não foi investigada.
5. **Sugestões adiadas pelo Codex na Etapa 8:** mover `Checker` (`agents/triage/tests/checks.py`, usado por ~30 testes de todos os agentes) para `shared/`; `BuiltPrompt.skills/chars/sha256` sem consumidor de produção (só o próprio teste); o ramo `trigger` de `_triggers_line`; o Diagnosis devolver só o resultado (hoje `(result, messages)`); os wrappers `_run_*` do grafo e o `hasattr` do grafo; caminhos `.venv/Scripts` em docstrings e testes.
6. **Adiado do plano Claude para depois de 18/12:** mover `research_node`/`diagnosis_node` para `node.py` (quebra os pontos de injeção de `api/tests`); cliente único para os quatro agentes (muda o que a LLM recebe); trocar o subgrafo do Research por laço Python; unificar retentativas e limitador; unificar `code_report_node` e `fallback_report`; mover `limite_llm` para `shared/`; limpar `rag/busca.py`.
7. **Arquivos da Mari alterados** (precisam de aviso e revisão dela antes da integração): `triage/llm.py` (movido para `shared/llm_client.py`), `triage/agent.py`, `triage/prompts.py`, `reporting/agent.py`, `reporting/llm.py` (removido), `reporting/node.py`, `reporting/prompts.py`, `reporting/validation.py`, os READMEs e os testes `reporting/tests/test_agent_rules.py` (um check virou dois), `test_prompt.py`, `test_skills.py`, `triage/tests/test_skills.py` e `test_llm.py`. Os monkeypatches `.chat` viraram `.call_llm_model`.

**Limitações da validação:**

- **Cobertura parcial dos testes reais.** Na 9B, 3 dos 6 cenários de Triage e 2 dos 5 de Reporting; `triage/tests/test_agent_loop` e `reporting/tests/test_agent_loop` não foram executados. O Diagnosis só foi exercitado dentro do grafo.
- **Contagem de chamadas à LLM** não é observável sem instrumentar o código (só o Research reporta; a demo mostrou 2).
- **Poucas execuções reais:** 3 cenários de grafo, 3 incidentes pela interface e 1 execução do runner. Servem para detectar quebras, não para estimar qualidade.
- **O `.env` existe na worktree** (copiado pelo André); é ignorado pelo Git.
- **Publicação:** a branch de refatoração, a branch do Judge e a tag foram enviadas ao GitHub em 07/12/2026 depois da validação final (§14). A integração em `integration/e6` ou `main` ainda não foi feita.
- **`test_api` precisa do banco** e não faz parte da regressão offline; foi executado na 9D.

---

## 12. Observações de qualidade para futuros experimentos com LLM-as-a-Judge

Observações feitas durante as execuções reais; **nenhuma é defeito de código comprovado**, e nenhuma foi avaliada por um juiz independente.

1. **Citação consistente ≠ afirmação fiel.** A métrica `citations_*` do runner só verifica IDs, pares ID–URL e links. O Judge deve avaliar, para cada causa, se o texto é sustentado pelas passagens citadas, e se as passagens são relevantes.
2. **Remediação e prevenção repetidas.** No cenário `gitlab_diagnosis_pt` (9B), as 13 "ações de correção" e a lista "Como prevenir" saíram idênticas, e vários itens são genéricos para uma perda de dados por exclusão (por exemplo, "Recuperar réplicas de produção"). Vale uma rubrica para distinguir "como foi corrigido" de "como prevenir".
3. **Hipóteses secundárias.** No cenário 3 da 9C, a segunda causa (confiança média) citava a mesma fonte (DAN-104) e sugeria uma causalidade invertida: a cobrança "esgotando" o armazenamento, quando no incidente foi o contrário. Na demonstração (9D), o DAN-104 foi a causa alta, e as causas média (DAN-036) e baixa (DAN-106) vieram de outros incidentes. **O conteúdo dessas duas não foi verificado** quanto à plausibilidade. A calibração da confiança nas hipóteses secundárias é um bom alvo de avaliação.
4. **Terminologia herdada da fonte.** Os relatórios do DAN-104 falam em S3, EC2, EBS e Lambda mesmo quando a mensagem do analista não os citava, porque vêm do texto do post-mortem do corpus. O Judge deve decidir se isso é fidelidade à fonte ou vazamento indevido para o caso do analista.
5. **Referência de causa raiz.** O JSON do runner guarda `top_cause` e `reference_root_cause` (do campo `discovered_later` do caso), prontos para o juiz. Só 8 dos 12 casos têm anotação de evidência (`causal_evidence_reference.json`), e `chunk_relevance` é uma correspondência textual, não relevância semântica.
6. **Analista simulado.** O runner escolhe as respostas por palavras-chave e cobre só o modo `conversation`; o modo `complete` (usado na 9E) não exercita as perguntas.
7. **Checkpoint × API.** O runner retoma com checkpoint (`Command(resume=...)`), enquanto a API reconstrói o estado a cada mensagem a partir do histórico. O caminho pelos agentes é o mesmo, mas a continuidade não é idêntica; os resultados de um não valem automaticamente para o outro.
8. **Variância.** Temperatura 1,0 no Research: repetir cada caso várias vezes e reportar a distribuição, não um valor. Não comparar a execução de 9E com a de 9C/9D como se fossem repetições controladas.
9. **Comparação com DeepInfra.** O baseline e a worktree `experiments/llm-as-judge` mantêm o DeepInfra; a branch refatorada não o tem. Comparações NIM × DeepInfra devem rodar cada lado no seu commit (`53b4c2d` ou a tag para DeepInfra).
10. **Diagnóstico de erro de recuperação.** `outcome`, erros de nó e `fallback_report` são registrados à parte: um relatório inconclusivo é um desfecho, não um erro técnico. O Judge não deve contar `inconclusive` como falha automaticamente.

---

## 13. Inventário de evidências e reprodução

### 13.1 Evidências

Pasta: pasta de evidências local (fora do repositório, não publicada; sem credenciais: varredura dos valores do `.env` e de padrões `nvapi-`, `Bearer`, URL com senha e `api_key/password/secret/token`).

| Subpasta ou arquivo | Conteúdo |
|---|---|
| `9a_offline/offline_full.txt` | saída das 40 suítes |
| `9b_agentes/` | `9b_1_llm`, `9b_2_triage`, `9b_3_research`, `9b_4_reporting` (saídas completas) |
| `9c_grafo/` | os 3 cenários do grafo e as contagens do banco antes e depois |
| `9d_demonstracao/` | `test_api`, logs da API e do Vite, os 3 incidentes e a lista em JSON, fingerprints do `public` (antes, após o teste, final, após a remoção do schema) |
| `9e_runner_e7/` | `e7_eval_complete_2026-12-07_1422.json`, `9e_log.txt`, fingerprint final |
| `RESUMO.md` | tabela de sequências e tempos da demonstração |
| `launch_api_validation.py`, `drop_api_validation.py` | launcher temporário da API (schema `api_validation`) e remoção com guardas |
| `fingerprint.py`, `dbcounts.py` | verificação somente leitura do banco (contagem e md5 por tabela) |

Dentro do repositório: `agents/orchestration/tests/fixtures/README.md` (registro das etapas e regras dos snapshots), `agents/orchestration/experiments/README.md` (índice dos experimentos), `agents/evaluation/run_e7_eval.py` (docstring com métricas e limites).

### 13.2 Como reproduzir

Da raiz da worktree, com o Python do ambiente virtual (`python`).

```bash
# 9A — regressão offline (sem .env: usar uma DATABASE_URL fictícia, nunca conectada)
DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy python agents/run_offline_tests.py
python -m agents.shared.offline_guard agents.orchestration.tests.test_request_snapshots   # 136 snapshots
python -m agents.shared.offline_guard agents.orchestration.tests.test_baseline_artifacts  # manifesto, 5 checks

# Testes reais: exigem .env (NVIDIA_API_KEY etc.) e autorização. Sempre com o banco somente leitura:
export PGOPTIONS="-c default_transaction_read_only=on"
python -m agents.triage.tests.test_llm                                         # 9B (sem -I com -m)
python -m agents.triage.tests.test_scenarios duplicate vague new_problem
python -I agents/research/demo.py --example tail --pause 0
python -m agents.reporting.tests.test_scenarios gitlab_diagnosis_pt inconclusive_weak_evidence
python -I agents/orchestration/run.py --memory "<mensagem>"                    # 9C (usar sempre --memory)
python -m agents.evaluation.run_e7_eval --cases DAN-104 --start complete       # 9E
```

Observações de uso:

- **Nunca** rodar `run.py` sem `--memory` contra o banco real: ele grava em `public.checkpoints` (1.118 linhas reais).
- **API real:** não há como escolher o schema por configuração (`storage.DB_SCHEMA` é constante). Usar o launcher do scratchpad (arquivo em `evidencias_validacao_9/`): ele cria um schema exclusivo, trava `storage.connect()` nele e sobe o uvicorn. Com `PGOPTIONS` somente leitura, o RAG não escreve, mas a conexão do `storage` (com `options` explícito) continua gravável, só no seu schema. O `docker compose` roda **só no repositório original**.
- **Frontend:** `npm run dev -- --host 127.0.0.1 --port 5173 --strictPort` em `frontend/react` do repositório original (idêntico ao baseline; `node_modules` só existe lá).
- **Runner E7:** grava em `agents/evaluation/results/` (não ignorado pelo Git): mover o JSON e remover o diretório para manter a worktree limpa (pendência 1).
- **Integridade do banco:** `fingerprint.py` gera contagem e md5 de cada tabela de `public`; comparar o antes e o depois.

---

## 14. Estado das branches, worktrees e da tag

| Item | Estado |
|---|---|
| `refactor/core-cleanup` | HEAD `e67edfa`; 9 commits sobre `53b4c2d`; **publicada** no `origin` com upstream `origin/refactor/core-cleanup` (remoto `e67edfa6b7a64f8e3cc50f8488d1b617394006b4`); worktree local **limpa** |
| `integration/e6` | `53b4c2d` no remoto, conferido por `git ls-remote` em 07/12/2026, e igual ao local; é ancestral direto da refatoração. Não foi alterada. O repositório original (`treinamento_dell`) tem arquivos locais não rastreados (`ARVORE_DO_PROJETO.md`, `research_scenarios_*.json` de 01–02/12) |
| `experiments/llm-as-judge` | `53b4c2d` (nenhum commit novo; o conteúdo já estava no remoto), limpa; **publicada** com upstream `origin/experiments/llm-as-judge`; mantém o DeepInfra |
| Tag `e7-pre-refactor` | anotada, **publicada** no `origin`; objeto da tag `9287b120680f31f6ef2efcdb5a7039f7b3910ef5` → commit `53b4c2de5c625d24d35f382745e67e5557f86ef8` |
| `origin/main` | **avançou em 03/12**: `15fd581` (eram `19b388c`). Três commits novos da Mari (`c7ae018` "Simplify API error handling and triage tool", `6cd006e` e `15fd581` "update small comment") alteram 8 arquivos: `agents/triage/node.py`, `agents/triage/tools.py`, `api/README.md`, `api/endpoints/incidents.py`, `api/errors.py` (novo), `api/main.py`, `api/services/incident_service.py` e `api/tests/test_api.py`. O baseline `53b4c2d` **não** contém esses commits e `origin/main` não é ancestral de `refactor/core-cleanup`; o merge-base é `19b388c`. Nenhum desses arquivos foi alterado pela refatoração (interseção vazia), então não há conflito textual previsível. A `main` local continua em `1dfe488` (não foi alterada) |
| Remoto | `origin` = `github.com/bulk-consulting/multiagent-incidents-postmortem`. Em 07/12/2026 foram enviadas, sem *force*, exatamente três referências novas (nenhuma existia antes): `refs/heads/refactor/core-cleanup`, `refs/heads/experiments/llm-as-judge` e `refs/tags/e7-pre-refactor`. Links: <https://github.com/bulk-consulting/multiagent-incidents-postmortem/tree/refactor/core-cleanup>, <https://github.com/bulk-consulting/multiagent-incidents-postmortem/tree/experiments/llm-as-judge> e <https://github.com/bulk-consulting/multiagent-incidents-postmortem/tree/e7-pre-refactor> |
| Banco | `incident_copilot` só com o schema `public`, idêntico ao início da validação final; `api_test` e `api_validation` removidos |

Nenhum arquivo `.env`, credencial ou saída do runner está versionado. O `.env` da worktree é ignorado pelo Git.

---

## 15. Conclusão técnica e recomendações para integração

**Conclusão.** A refatoração cumpriu o objetivo declarado: o código de produção que o André precisa estudar e apresentar ficou 25,4 % menor, sem os dois "programas misturados", e com um caminho único por agente, um cliente HTTP compartilhado, um provedor e um prompt por agente. A equivalência não foi presumida: está demonstrada por prompts e skills byte a byte idênticos, 136 snapshots de requisições, diferenciais de 5.000 e 3.000 cenários aleatórios, o teste de retentativas com relógio simulado e o manifesto de arquivos protegidos. A mudança de comportamento intencional foi pequena, listada (§8) e autorizada. As execuções reais não mostraram falha funcional nem problema de provedor.

Duas ressalvas de honestidade: (1) a equivalência é demonstrada com LLM falsa; com o modelo real só há testes de fumaça, e (2) a redução de linhas do código de produção (−1.406) é muito menor que a remoção total do repositório (−9.195 sem fixtures), e a maior parte da diferença é infraestrutura experimental movida para a tag, não simplificação do que roda em produção.

**Recomendações para a integração:**

1. **Avisar a Mari antes de integrar** (§11, pendência 7): os arquivos dela mudaram, os monkeypatches `.chat` viraram `.call_llm_model`, e o conteúdo de `problems` do Reporting mudou. Ela deve revisar Triage e Reporting.
2. **Caminho de integração (estado do remoto conferido em 07/12/2026):** `refactor/core-cleanup` é descendente direto de `integration/e6`, que no remoto continua em `53b4c2d`. Por isso o fast-forward de `integration/e6` para a refatoração é possível **enquanto esse estado se mantiver** (reconfirmar com `git ls-remote origin` no momento da integração). **Já a `main` avançou**: ela tem 3 commits da Mari (03/12) que não estão em `integration/e6` nem na refatoração e alteram a API e as ferramentas da Triage. Integrar a refatoração na `main` exige trazer esses commits (merge ou PR), e não é um fast-forward. Não há arquivo em comum, mas há efeitos esperados e que precisam ser tratados de forma consciente: (a) `test_baseline_artifacts` protege os SHA-256 de `api/`, e os arquivos de API alterados pela Mari vão falhar o manifesto, que só deve ser atualizado com declaração explícita; (b) `api/tests/test_api.py` mudou e deve rodar de novo; (c) os snapshots que exercitam as ferramentas da Triage devem ser revistos. Rodar a 9A completa depois do merge. **Preferir merge preservando os 9 commits** (um por etapa) e não *squash*, porque o histórico por etapa é a trilha de auditoria.
3. **Tag publicada:** `e7-pre-refactor` já está no remoto, então quem clonar o repositório consegue recuperar os experimentos removidos pela tag ou pelo hash do baseline.
4. **Fazer pequena mudança de `.gitignore`** para `agents/evaluation/results/` em commit separado, antes de qualquer nova execução do runner.
5. **Antes de integrar, rodar de novo a 9A** (40 suítes, 883 checks, 136 snapshots, manifesto 5) e conferir `git status` limpo. Esta verificação foi repetida imediatamente antes da publicação das branches (40/40, 883, 136, 5/5, em `evidencias_validacao_9/pre_push_offline.txt`).
6. **Não misturar as frentes:** a branch `experiments/llm-as-judge` continua no baseline e no DeepInfra. Se for usá-la para comparar NIM × DeepInfra, manter cada lado no seu commit (§12, item 9). Para rodar o Judge sobre o código refatorado, partir do HEAD e usar `run_e7_eval.py` e os campos `top_cause` e `reference_root_cause` do JSON.
7. **Antes de usar números da E7 em material de entrega**, rodar o runner com os 12 casos e múltiplas repetições (modo `conversation` incluído) e reportar a distribuição, com a avaliação semântica feita por humano ou Judge. O resultado da 9E não serve para isso.
8. **Decidir sobre as divergências de ambiente** (Pydantic e NumPy) ao integrar, para que o ambiente de quem clonar o repositório coincida com `requirements.txt`.
