# Relatório final da E7 — Incident Copilot (qualidade, avaliação e refinamentos)

**Data:** 2026-12-08 · **Autor:** equipe do projeto, com assistência de IA (Claude) · **Versão documentada:** branch `integration/e7-final` (E6 + refatoração + refinamentos E7 + `origin/main` + correções finais).
**Escrito para:** a equipe (entrega da E7 e apresentação final) e para quem avaliar a entrega. O Incident Copilot é uma **ferramenta de apoio à investigação de incidentes**: propõe hipóteses fundamentadas em post-mortems públicos e diz quando não sabe; não é diagnóstico infalível nem remediação autônoma.

> **Como este documento foi conferido.** Os números de avaliação vêm de relatórios e manifestos preservados (seção 9) e foram conferidos contra eles. Os números da versão integrada (seção 6.7) vêm de execuções de validação funcional feitas no fechamento da E7. **A avaliação experimental (baseline, validação real, reserva) é anterior à integração e descreve os commits `e67edfa` e `423c867`; a versão integrada passou por validação funcional, não por essa avaliação.**

---

## 0. Em uma página

| Pergunta | Resposta honesta |
|---|---|
| O que foi entregue na E7? | Refatoração do núcleo (etapas 0–9, sem mudar comportamento), suíte de testes offline, laboratório de avaliação (casos, métricas determinísticas, LLM-as-a-Judge v3), baseline de 12 casos, dois refinamentos pequenos no Research e no Diagnosis, validação real em 5 casos e avaliação comparativa em 4 casos reservados. |
| O sistema funciona de ponta a ponta? | **Sim, tecnicamente:** 12/12 execuções completas no baseline, 0 falhas técnicas, 0 fallbacks, em todas as avaliações (baseline, validação real e reserva: 0 erros). |
| O sistema acerta o diagnóstico? | **Parcialmente, e não está provado em amostra independente.** Hipótese principal aceitável 10/12 no baseline; cobertura das evidências-chave 51–57%; a hipótese principal costuma ser parcial frente à cadeia causal de referência (seção 5). |
| A versão candidata (423c867) é melhor que o baseline (e67edfa)? | **Não foi demonstrado.** Foi **mantida por justificativa técnica e controles de regressão**. Houve melhoras observadas e uma regressão observada (RSV-02); nenhuma é atribuível causalmente às correções. |
| A versão integrada (`integration/e7-final`) foi avaliada experimentalmente? | **Não.** Ela passou por **validação funcional**: regressão offline 40/40 (912 checks), testes da API com PostgreSQL 38/38 e 3 investigações reais pela API (smoke). Os resultados de qualidade acima valem para `e67edfa` e `423c867`. |
| Há validação humana? | **Não.** Concordância entre LLMs (Codex × Opus × Judge) não é validação humana. A aprovação da reserva foi feita com apoio de IA e não é validação independente. |

### 0.1 Escopo da evidência: o que cada número cobre

| Evidência | Versão | Casos | Investigações com o modelo real |
|---|---|---|---|
| Baseline dos 12 casos de desenvolvimento | `e67edfa` | 12 | 12 (1 por caso) |
| Validação real dos refinamentos (5 dos 12 casos) | `423c867` | 5 (subconjunto dos 12) | 5 |
| Reserva RSV-01..04, 2 versões | `e67edfa` e `423c867` | 4 | 8 (1 por caso e versão) |
| **Avaliação experimental da E7 (total)** | — | **16 casos distintos** (12 de desenvolvimento + 4 reservados) | **25 investigações** (12 + 5 + 8) |
| Validação funcional da versão integrada: testes da API (`test_api`, banco descartável) | `665da81` | cenários com agentes falsos | 0 (38 verificações, **não** entram nas 25) |
| Validação funcional da versão integrada: smoke test pela API com o NIM | `665da81` | 3 cenários de integração | 3 (**não** entram nas 25 nem são avaliação de qualidade) |

Regressão offline (912 verificações em 40 suítes), testes da API e smoke são **contabilizados separadamente** das 25 investigações. Os 4 casos reservados foram executados só nas duas versões avaliadas; nenhum foi usado na validação da versão integrada.

---

## 1. Registro formal da execução da reserva

A reserva (RSV-01..04) foi executada **uma única vez, em 2026-12-08, depois** de:

1. o **congelamento definitivo da reserva** (commit do laboratório `504233a`, 2026-12-08; congelamento provisório inicial em 2026-12-07; histórico completo no manifesto); e
2. o **congelamento do candidato**: commit `423c8674cd0c49dd80d1fa6d5ab51f9cb8a8e6cf` (`refactor/e7-refinements`), commitado **antes de qualquer execução** da reserva.

Nenhum resultado da reserva foi usado para escolher, ajustar ou implementar refinamento. Antes de 2026-12-08, **nenhum caso reservado** havia sido executado pelo sistema multiagente (registro anterior, preservado no manifesto: *"none: no reserved case was run by the multi-agent system, offline or with the model"*).

| Item | Valor |
|---|---|
| Versões avaliadas | baseline `refactor/core-cleanup` @ `e67edfa6b7a64f8e3cc50f8488d1b617394006b4`; candidata `refactor/e7-refinements` @ `423c8674cd0c49dd80d1fa6d5ab51f9cb8a8e6cf` |
| Laboratório (na execução) | `experiments/llm-as-judge` @ `cbed1b914bf11bd688d28b6082a5d9f3d4925e8c`; o registro desta execução foi commitado depois, em `59b81c0` |
| Escopo | 1 investigação por caso e por versão (8), modo `conversation`, sem repetição automática; Judge v3 em 1 passada por pacote elegível (12 por versão; RSV-04 não tem pacotes por construção) |
| Judge | `openai/gpt-oss-120b` (DeepInfra), reasoning medium, temperature 0, max_tokens 8192, timeout 240 s; `config_sha256` `0a61425fde3985e848f262becff10bb925d3a75720b1aadc7383e1b5d10cb63b` (igual ao do baseline) |
| Hashes do conteúdo reservado | iguais antes e depois das execuções e iguais ao manifesto: RSV-01 `e4ead73a…`, RSV-02 `93098c18…`, RSV-03 `aa3adfd9…`, RSV-04 `63d51806…`, referência causal `2ea479d6…`, especificação `8a0ce826…`, documento de revisão `3753a95f…` |
| Execuções (run id, hashes de resultados e observações) | no manifesto do laboratório (`executions_of_the_reserve.executions`, 8 entradas) e no manifesto de evidências |
| Evidência (fora do repositório) | `e7-reserve-evidence/avaliacao-reserva-20261208/` (manifesto sha256 `802f495c35c49d351fe3b3c88e3173da0440762d1ff0ba1bef6551e7f137543a`) |

**Como o registro foi atualizado.** Pelo mecanismo do próprio laboratório: a constante `RESERVE_EXECUTIONS` em `e7lab/e7_cases.py`, escrita no manifesto pelo comando `build` e conferida por `verify` (que agora exige: congelamento definitivo, registro de execução idêntico à constante e registro anterior iniciado por "none"). O registro antigo foi **preservado** dentro do novo (`previous_record`). Conteúdo e critérios dos casos reservados **não foram tocados**: apenas a chave `executions_of_the_reserve` mudou no manifesto (congelamento, histórico, hashes de arquivos, regras e seleção idênticos). `verify` passa nos dois alvos; testes do laboratório 562/562 (6 suítes).

> **Registro commitado:** as três alterações do laboratório (`e7lab/e7_cases.py`, `e7lab/tests/test_cases.py`, `e7lab/cases/reserved/reserved_manifest.json`) foram commitadas em `59b81c0` (`docs(evaluation): record completed E7 reserved-case evaluation`), na branch `experiments/llm-as-judge`, sem push. Antes do commit: `e7_cases verify` passou nos alvos baseline e candidato, `test_cases` 50/50, e os hashes dos arquivos reservados conferiram com os do congelamento.

---

## 2. Como ler os números (distinções obrigatórias)

| Não confundir | Neste projeto |
|---|---|
| **Sucesso técnico** × **correção semântica** | "Técnico/end-to-end" = o grafo terminou, sem exceção, sem erro de nó, sem relatório de fallback. Isso foi 100% em todas as avaliações e **não diz nada sobre se o diagnóstico está certo**. Decisão/rota/desfecho corretos também não discriminam no conjunto de 12 (todos esperam "diagnosticar"). |
| **Recall documental** × **cobertura causal** | Recall documental = o incidente esperado está nos achados finais (e em que posição). Cobertura causal = quantas citações-chave/elementos essenciais da referência anotada aparecem nas passagens. Pode haver recall 100% com cobertura baixa (DAN-125: recall pos. 1, cobertura 45%). |
| **Consistência de citações** × **fidelidade (faithfulness)** | Citações consistentes (12/12) = ids/URLs apontam para achados reais; é checagem formal, sem LLM. Fidelidade = o conteúdo afirmado é sustentado pela evidência (J2/J4, Judge, exploratório). |
| **"Sem apoio" (unsupported)** × **alucinação confirmada** | "Sem apoio" é um **indício do Judge** de que a evidência *apresentada* ao agente não sustenta a afirmação. Não foi confirmada nenhuma alucinação com revisão humana; uma afirmação pode ser verdadeira e não estar no contexto, ou o Judge pode errar. |
| **Concordância LLM–LLM** × **validação humana independente** | Não há validação humana independente. As anotações de IA (Codex, Opus) e o Judge são todos modelos. |
| **Melhora observada** × **melhora causalmente demonstrada** | n=1 por caso por versão; a rodada 1 (código inalterado) já varia entre execuções. Diferenças observadas não são atribuíveis às correções. |
| **Avaliação experimental** × **validação funcional da versão integrada** | A avaliação experimental (25 investigações, 16 casos) refere-se a `e67edfa` e `423c867`. A versão integrada foi validada funcionalmente (testes automatizados e smoke com 3 cenários), sem repetir a avaliação; **não se afirma que ela tenha passado por toda a avaliação**. |
| **Testes de integração / smoke** × **investigações avaliadas** | `test_api` (agentes falsos) e o smoke (3 investigações reais) verificam que o sistema funciona de ponta a ponta; não medem qualidade e não estão nas 25 investigações. |
| **Resultados de desenvolvimento** × **resultados reservados** | Os 12 casos de desenvolvimento orientaram a análise e os refinamentos. A reserva (4 casos) foi executada depois do congelamento e **não** orientou nenhuma mudança. A reserva também não é amostra independente: foi **selecionada de propósito** (exposições documentadas no manifesto). |

---

## 3. Entregável 7.1 — Suíte de testes

### 3.1 Estrutura
Há **dois conjuntos separados**:

| Conjunto | Onde | Quem testa o quê | Como roda |
|---|---|---|---|
| **Produção (sistema)** | `agents/*/tests/`, `rag/e3/tests/`, `api/tests/` | o código que vai ao ar | `python agents/run_offline_tests.py` (offline, cada suíte em processo próprio sob `agents/shared/offline_guard.py`: qualquer conexão externa falha a suíte) |
| **Laboratório (avaliação)** | `e7lab/tests/` na branch `experiments/llm-as-judge` | o instrumento de avaliação (casos, métricas, isolamento, Judge) — **nada disso é importado pelo sistema** | `python -I -B e7lab/tests/<arquivo>.py` |

### 3.2 Cobertura por componente (produção; regressão offline final da versão integrada, `665da81`)
Log: `e7-integration-evidence/regression_final_665da81.log` — **40 de 40 suítes, 912 verificações aprovadas** (somadas do log). Na versão candidata (`423c867`) o total era 897 (`e7-refinements-evidence/regression-final/regression_final.log`); a diferença (+15) são 12 checks de segurança da API (redação em `test_error_redaction`), 2 do registro de integridade (`test_baseline_artifacts` 5 → 7) e 1 de reconstrução do grafo por chamada.

| Componente | Suítes | Verificações | O que cobre |
|---|---|---|---|
| `agents.shared` | 9 | 210 | cliente LLM, política de retentativas, configuração, guarda offline, redação de segredos, carregador de skills (e segurança), montador de prompt, busca por chunk |
| `agents.orchestration` | 6 | 263 | grafo com agentes falsos (40: os 8 cenários do contrato), estado/checkpointer (10), prompts de produção (9), redação de erros incluindo a camada HTTP da API (60), **snapshots de requisições** (137), integridade dos artefatos históricos e das mudanças autorizadas (7) |
| `agents.research` | 5 | 135 | fluxo do agente (53), compatibilidade ChatNVIDIA (39), consolidação 10/10 (12), provedor NIM (11), skills (20) |
| `agents.reporting` | 8 | 114 | regras, fixtures, nó, prompt, incidente relacionado, schema, skills, validação |
| `agents.diagnosis` | 5 | 95 | regras, **orçamento de achados** (19), texto de referência, schema, skills |
| `agents.triage` | 5 | 60 | regras, nó, schema, skills, ferramentas |
| `agents.evaluation` | 1 | 29 | métricas mínimas E7 (`run_e7_eval.py`) |
| `rag.e3` | 1 | 6 | compatibilidade JSON |

**Excluídas da regressão offline (chamam o modelo real; exigem autorização):** `agents.triage.tests.{test_llm,test_agent_loop,test_scenarios}` e `agents.reporting.tests.{test_agent_loop,test_scenarios}`. Não foram executadas na E7.

### 3.3 Testes de integração e de API
- **API (`api/tests/test_api.py`):** roda a API real (FastAPI + grafo real) com agentes falsos, em schema separado (`api_test`) do PostgreSQL; precisa de Docker ligado. Resultados:
  - **E6 (2026-12-02), na integração anterior:** 34/34.
  - **Versão integrada, antes das correções finais (`f6fae53`):** 35/35 (34 + 1 check novo da `main`, "o grafo inteiro falha").
  - **Versão integrada final (`665da81`):** **38/38**. A seção 11 foi trocada por 4 checks: o 500 é genérico, sem a causa nem segredos, o log mantém o traceback com os segredos mascarados, e uma investigação nova que falha não salva nada.
  - **Como foi executado:** em um **banco descartável** (`e7_integration_tmp`, cópia do banco real por TEMPLATE, removido ao fim). Corpus, embeddings, checkpoints e as tabelas de incidentes do banco real foram comparados antes e depois pelo conteúdo de todas as linhas: **idênticos**.
  - **Cobre:** persistência de mensagens e de incidentes, retomada da conversa (a mesma conversa reexecuta o grafo com tudo o que o analista escreveu), perguntas do Triage e do Diagnosis, o limite de 3 respostas, incidente relacionado, agente com erro, 404/422, renomear e apagar.
- **Camada HTTP sem banco:** `test_error_redaction` (60 checks, na regressão offline) exerce as rotas e os handlers reais com exceções sintéticas contendo credenciais.
- **Smoke test com o NIM pela API** (verificação funcional, **não é avaliação** e não entra nas 25 investigações): ver 6.7.
- **Frontend:** o build foi validado (E6 e novamente na versão integrada: `vite build`, 196 módulos). **Não há testes automatizados do frontend.**
- **Integração com modelo real nas etapas anteriores:** E5 (skills validadas offline e no NIM) e E6 (cenário ponta a ponta pela interface, DAN-015).

### 3.4 Snapshots e regressões
- `test_request_snapshots` congela os **corpos JSON enviados ao modelo**, as chamadas ao RAG e a mensagem do Diagnosis em casos-limite, gerados **uma vez** no baseline da refatoração (`53b4c2d`, tag `e7-pre-refactor`). Não há modo de escrita: regenerar um golden para "fazer passar" não é possível por desenho; mudança de comportamento aparece como diff.
- `test_baseline_artifacts` confere o hash de 319 artefatos históricos (+ arquivos fora de escopo). **Nota:** a verificação de artefatos congelados (`test_baseline_artifacts`) foi retirada do repositório depois desta entrega.
- **No candidato houve atualização declarada e autorizada** de 3 goldens (`g2_refinement_to_last_round`, `r4_refinement_without_new_candidates`, `diagnosis_user_messages`) + intenção do cenário r4, documentada em `agents/orchestration/tests/fixtures/README.md` (seção "E7 refinements"). Os goldens históricos permanecem preservados na branch `refactor/core-cleanup`. Total de checks do snapshot: 136 → 137.
- **Na integração com `origin/main` nenhum golden foi tocado nem regenerado:** a mudança do Triage vinda da `main` removia a chave `service_filter` do resultado da ferramenta e alterava 7 snapshots; restaurar a chave (commit isolado, em revisão) eliminou as 7 diferenças (137/137). As mudanças autorizadas em 5 arquivos de `api/` ficam em `baseline_artifacts_authorized_changes.json`; o manifesto histórico não foi editado (ver 6.7).
- Equivalência da refatoração: na refatoração (etapas 0–9) a regressão offline passou de 52 suítes para **40 suítes e 883 checks**; a queda vem de testes de componentes removidos de propósito (runners, capturas, modos de prompt, DeepInfra), suíte a suíte no README das fixtures e na seção 5.4 do [relatório da refatoração](E7_Refatoracao_Relatorio_Final.md). Os refinamentos acrescentaram: Research +10 (43→53), Diagnosis +3 (16→19), snapshots +1 → 897 no candidato; a integração acrescentou +15 → 912.

### 3.5 Laboratório (instrumento de avaliação)
Testes do laboratório, última execução: **562 verificações aprovadas em 6 suítes** — `test_cases` 50, `test_metrics` 120, `test_judge` 259, `test_observe_unit` 45, `test_isolation_unit` 53, `test_dbguard` 35. **Com a suíte de equivalência (`test_target_equivalence`, contra o worktree real, offline, ~1 min) o total é 631** (562 + 69, valor informado manualmente). Os números não se misturam: **562 = 6 suítes do laboratório; 631 = essas 6 + a equivalência**. `test_target_equivalence` **não foi reexecutado na consolidação** (o 69 não foi recontado nesta etapa); `test_cases` (50/50) foi reexecutado em 2026-12-08 antes do commit `59b81c0`. `e7_cases verify` passa nos alvos baseline e candidato.

### 3.6 Resultado final e limitações
- **Resultado:** regressão offline da versão integrada **40/40 suítes (912 checks)** (candidato `423c867`: 897); `test_api` 38/38 (banco descartável); laboratório 562/562 em 6 suítes (631 com a suíte de equivalência, ver 3.5).
- **Limitações:** (i) a regressão offline usa agentes e clientes falsos: **prova que o código e os contratos não regrediram, não que as respostas do modelo sejam boas**; (ii) a busca real no pgvector e o embedding local só são exercidos no smoke (3 investigações); (iii) o frontend não tem testes automatizados; (iv) sem testes de carga ou de concorrência; (v) as suítes com LLM real (Triage e Reporting) ficam fora da regressão e não foram executadas na E7; (vi) erros fora da execução do grafo (por exemplo, falha de banco ao salvar) seguem no tratamento padrão do FastAPI e do uvicorn, sem redação.

---

## 4. Entregável 7.2 — Qualidade do RAG

### 4.1 Metodologia
- **Corpus:** 212 post-mortems (danluu), 2.387 chunks, embeddings `Qwen/Qwen3-Embedding-0.6B` (1024 dimensões, local) em PostgreSQL + pgvector. Busca em duas etapas (incidentes mais parecidos por resumo/texto; depois trechos dentro de cada incidente).
- **Casos de desenvolvimento:** 12 post-mortems reescritos (analista simulado), todos do tipo "diagnosticar". 8 deles têm referência causal anotada à mão (citações exatas e elementos essenciais por incidente); 4 só têm a causa raiz.
- **Métricas determinísticas (E2 do lab):** recall documental exato/aceitável e posição; cobertura das citações-chave e dos elementos essenciais **recuperada** e **apresentada ao Diagnosis**; consistência de citações.
- **Métricas semânticas (Judge v3, exploratórias):** J1 relevância das passagens; J2 fundamentação das hipóteses; J3 correção causal contra a referência (graded ou contradiction_only); J4 fundamentação do relatório. Pacotes cegos (sem ids de caso, sem versão), com listas de campos permitidos; uma passada por pacote.
- **Protocolo de execução:** worktree somente leitura, `python -I -B`, ambiente mínimo, verificação de origem dos módulos, PostgreSQL somente leitura imposto por conexão (guard), `.env` nunca aberto pelo lab (cópia removida ao fim).

### 4.2 Resultados do baseline (12 casos, `e67edfa`; relatório `e7-baseline-evidence/baseline-12-20261208/analise/RELATORIO_CONSOLIDADO_BASELINE_12.md`)

| Métrica | Resultado |
|---|---|
| Recall documental exato / aceitável | **11/12 (91,7%)** / 11/12; falha: DAN-211 |
| Posição do esperado (quando achado, n=11) | média 2,64; posição 1 em 6/11 |
| Cobertura das evidências **recuperadas** (8 casos anotados) | citações-chave 83/146 (**56,8%**); elementos essenciais 15/25 (60%) |
| Cobertura das evidências **apresentadas ao Diagnosis** | 75/146 (**51,4%**); essenciais 13/25 (52%) |
| Perda entre recuperado e apresentado | 8 citações (5 cortadas, 3 parciais) e 2 essenciais, em DAN-018, DAN-121, DAN-197 |
| Citações nas hipóteses / no relatório (ids, URLs) | 12/12 / 12/12 consistentes |
| Citações-chave **nunca recuperadas** (limite da recuperação, não tocado) | 63/146 (43%) |
| **J1** relevância das 8 primeiras passagens | média 0,99; ≥1 em 59/94 (62,8%); **só 96/333 passagens (28,8%) são vistas** |
| **J2** fundamentação das hipóteses | suportadas 29/89 (32,6%); parciais 36/89; sem apoio/contraditórias 24/89 (27,0%), 22 "graves"; denominador conservador 29/99 |
| **J4** fundamentação dos relatórios | suportadas 130/142 (91,5%); sem apoio 6/142 (4,2%); 0 graves; **60/202 (29,7%) vereditos recusados** pelo validador de citações; conservador 130/202 (64,4%) |
| **J3** hipótese principal (graded `full`/`partial`, 7 casos, 20 hipóteses) | nota média 0,75; topo 0,857; só 1/20 hipótese com nota 2; hipótese principal "parcial" (nota 1) em 6/7 |
| **J3** `root_cause_only` (4 casos, à parte) | topo acerta a causa raiz (nota 2) em 4/4; secundárias 0 |

### 4.3 Resultados da validação real do candidato (5 casos; não é a reserva)
Relatório: `e7-refinements-evidence/validacao-real/analise/RELATORIO_VALIDACAO_REAL.md`. **Sem Judge**, n=1.

| Caso | Recall exato (baseline → candidato) | Hipótese principal | Cobertura apresentada (cit.) |
|---|---|---|---|
| DAN-211 | falha → passa (1º, na rodada 1) | falha → passa | 0/31 → 11/31 |
| DAN-018 | passa (5º) → **falha (nunca recuperado)** | falha → falha | 9/19 → 0/19 |
| DAN-121 | passa (4º) → passa (3º) | passa → passa | 10/13 → 13/13 |
| DAN-197 | passa (3º) → passa (1º, após revisita) | passa → passa | 10/14 → 10/14 |
| DAN-104 | passa (1º) → passa (1º) | passa → passa | 10/10 → 10/10 |

Recall exato 4/5 → 4/5 (troca 211 ↔ 018); hipótese principal aceitável 3/5 → 4/5; rodadas 8 → 7; tempo 628 s → 400 s. A rodada 1 (código **inalterado**) diferiu do baseline em todos os casos (sobreposição dos 8 achados: 4/8 a 7/8), então o ruído tem a mesma ordem de grandeza do efeito procurado. O sucesso do DAN-211 ocorreu na rodada 1 (a revisita não foi acionada); a falha do DAN-018 ocorreu antes de qualquer correção atuar.

### 4.4 Resultados da reserva (RSV-01..04; ver seção 1 para a proveniência)
Relatório: `e7-reserve-evidence/avaliacao-reserva-20261208/analise/RELATORIO_COMPARATIVO_RESERVA.md`. **Descritivo; não gerou nenhum ajuste.**

| Caso | Recall exato / hipótese principal / cobertura (baseline → candidata) |
|---|---|
| RSV-01 (diagnóstico direto) | passa (4º) → passa (1º); hipótese passa → passa (DAN-095); 7/7 → 7/7 |
| **RSV-02 (esclarecimento)** | passa (1º) → **falha** (DAN-080 nunca recuperado); hipótese passa → **falha**; cobertura 6/9 → **0/9** |
| RSV-03 (abstenção) | n/a (sem incidente aceitável nem referência causal) |
| RSV-04 (incidente relacionado) | n/a (resposta montada em código, sem Research/Diagnosis; não penalizado) |

**A regressão do RSV-02 na candidata é um resultado da reserva e não pode ser omitida:** a candidata falhou pergunta antes (`asked_first`: 0 perguntas), rota, recall, hipótese principal e cobertura (J3 do topo caiu de 2 para 1). Causa imediata: o **Triage não perguntou** e a busca inicial não trouxe o DAN-080 em nenhuma das duas rodadas. Triage e rodada 1 do Research têm código **idêntico** nas duas versões; as correções só atuam em refinamento (que não recuperou o DAN-080) e na montagem do contexto do Diagnosis (que não pode criar evidência não recuperada). A explicação mais provável é variabilidade do LLM (o Triage também mudou de comportamento no RSV-01, no sentido oposto: baseline 0 perguntas, candidata 1), **mas com n=1 não se pode provar que as correções não contribuíram**.

Judge na reserva (12 pacotes por versão, 12/12 julgados, 0 inválidos, 0 erros do provedor): J1 oscila nos dois sentidos (RSV-01 cai, RSV-02 e RSV-03 sobem); J3 do RSV-02 da candidata dá nota 1 em todas as hipóteses (18 partes omitidas); em J4 do RSV-02 da candidata, 7/20 citações do Judge foram recusadas (35%, contra 1/15). Estas diferenças são **inconclusivas** (n=1, unidades de contagem diferentes entre versões).

**RSV-03 (leitura correta):** as duas versões abstiveram-se, com confiança máxima `medium`. As hipóteses foram julgadas `contradicts` (3/3, nas duas) frente à frase de catálogo da causa real (atualização `apt` que quebrou pacotes). Isso é **divergência da referência de catálogo**, não falta de fundamentação (J2: 0 contradicted, 0 unsupported) nem excesso de confiança (pass). **RSV-04:** rubricas não aplicáveis; não penalizadas.

### 4.5 Limitações do Judge e do conjunto
1. **Não é determinístico**, mesmo com temperature 0 (divergências entre passadas do mesmo pacote documentadas em DAN-018/DAN-104); o baseline é **uma** passada.
2. **J1 vê só 8 passagens por caso** (28,8% do recuperado); em 6/12 casos o incidente esperado não está entre elas.
3. **J4 perdeu 29,7% dos vereditos** (citação do Judge não literal na evidência): duas taxas (avaliada e conservadora) são sempre mostradas.
4. **Um só modelo-juiz**; pesos e preços de custo não verificados; raciocínio dos tokens não informado pelo provedor.
5. **Sem validação humana**; a concordância Codex × Opus × Judge no conjunto V (16 itens) é exploratória e **não** é prova de correção.
6. **Conjunto de desenvolvimento só exercita "diagnosticar"**; abstenção, esclarecimento e incidente relacionado só foram exercidos na reserva (4 casos, 1 por família, n=1).
7. **Referência causal** anotada à mão por poucos casos; J3 `full` exige a cadeia inteira (parte do "defeito" é do desenho: hipóteses curtas vs cadeia completa).

---

## 5. Entregável 7.3 — Avaliação multiagente

### 5.1 Baseline dos 12 casos (todos "diagnosticar")

| Métrica | Resultado |
|---|---|
| Sucesso técnico / end-to-end | **12/12 / 12/12**; 0 exceções, 0 erros de nó, 0 fallbacks, 0 pausas ao final |
| Desfecho / rota / decisão de diagnosticar corretos | 12/12 / 12/12 / 12/12 — **não discriminam** |
| Hipótese principal aceitável (documental) | **10/12**; falhas: DAN-018 (base em DAN-169/098) e DAN-211 (base em DAN-020) |
| Esclarecimentos | 13 perguntas respondidas (1 por caso; 2 em DAN-121) |
| Excesso de confiança | aplicável em 1/12 (DAN-121): sem excesso (máx. `medium`) |
| Rodadas de pesquisa | 1 rodada em 7 casos; 2 em 4; 3 em DAN-004 |
| Tempo por investigação | média 97,8 s; mediana 78,7 s; mín. 44,4 s; máx. 202,3 s |
| Tempo médio por agente | triage 28,8 s; research 33,8 s; diagnosis 15,1 s; report 20,1 s |

### 5.2 Cenários de falha, esclarecimento, abstenção e incidente relacionado
Estes cenários **só foram exercidos na reserva** (n=1 por caso e versão):

| Cenário | Caso | Baseline | Candidata |
|---|---|---|---|
| Esclarecimento antes de pesquisar | RSV-02 | pergunta antes: **ok** (1 pergunta) | **falha** (0 perguntas, foi direto ao research) |
| Abstenção (inconclusivo, sem excesso de confiança) | RSV-03 | ok (3 perguntas, 12 execuções do Research, 411,6 s) | ok (idem, 465,7 s) |
| Incidente relacionado (resposta em código, sem Research) | RSV-04 | ok (INC-041, 7,1 s) | ok (10,1 s) |
| Diagnóstico direto | RSV-01 | ok (2 rodadas, 90,4 s) | ok (1 rodada, 44,6 s) |

- **Falhas técnicas e fallbacks:** 0 em todas as execuções (baseline 12, validação real 5, reserva 8).
- **Decisão correta:** 12/12 no baseline; na reserva, 3/3 nas duas versões nas métricas de decisão aplicáveis; a métrica de perguntar primeiro (RSV-02) falhou na candidata.
- **Hipótese principal:** baseline 10/12; validação real 3/5 → 4/5; reserva 2/2 (baseline) e 1/2 (candidata) nos casos aplicáveis.

### 5.3 Comparação baseline × candidata (síntese sem inferência causal)

| Conjunto | n | Resultado observado | Pode-se atribuir às correções? |
|---|---|---|---|
| Validação real (5 casos de desenvolvimento) | 5 | hip. principal 3/5 → 4/5; rodadas 8 → 7; tempo 628 → 400 s; recall 4/5 → 4/5 | **Não** (rodada 1 variou em todos os casos; DAN-211 acertou sem revisita; DAN-018 falhou antes das correções atuarem) |
| Reserva (4 casos) | 4 | candidata: 4/4 técnico; 3/4 rota; recall 1/2; hip. principal 1/2; pergunta antes 0/1. Baseline: tudo 100% nos aplicáveis | **Não** (diferença negativa concentrada no RSV-02, atribuível provavelmente a variabilidade do Triage/rodada 1; não provado) |

Leitura conjunta: **os dois conjuntos não sustentam superioridade da candidata, e a reserva mostra uma regressão num caso.** Também não sustentam que a candidata seja pior: são 9 casos distintos, n=1, com ruído de mesma ordem que o efeito.

---

## 6. Entregável 7.4 — Correções e refinamentos

### 6.1 Principais problemas do baseline (dos 12 casos; análise em `RELATORIO_CONSOLIDADO_BASELINE_12.md`, §6)
1. **Refinamento da pesquisa não preserva o incidente certo:** nos casos em que o esperado estava aprofundado na rodada 1 e houve refinamento, ele desceu a cada rodada (DAN-018 2→5, DAN-121 1→4, DAN-154 1→4, DAN-004 1→4→7); em DAN-211 estava em 8º só listado e sumiu (`seen_ids` o excluía das buscas seguintes). Coincide com a única falha de recall e com as 2 hipóteses principais inaceitáveis.
2. **Perda no contexto do Diagnosis:** 8 citações-chave e 2 elementos essenciais cortados em 3 casos (`MAX_PASSAGE_CHARS=900`, `MAX_TOTAL_CHARS=30000`).
3. Hipóteses incompletas e secundárias pouco fundamentadas (J2/J3) — **não tratado** (ruído de medição alto; só valeria com medição repetida).
4. Limite da recuperação (63/146 citações nunca recuperadas) e viés do avaliador/conjunto — **não tratados** nem na E7.

Por decisão do responsável, os refinamentos atacaram **exclusivamente os dois primeiros**.

### 6.2 Correções (commit `423c867`, 9 arquivos, +396/−137; mensagem `fix(agents): revisit prior research candidates and balance diagnosis context`)

| # | Correção | Arquivos | Descrição |
|---|---|---|---|
| 1 | **Revisita no Research** | `agents/research/agent.py` | `N_REFINEMENT_REVISIT = 3` e `_revisit_listed`: uma busca extra, limitada, que traz de volta até 3 incidentes que foram **só listados e nunca aprofundados** em rodadas anteriores do mesmo ciclo; `refinement_search` junta candidatos novos e revisitados ordenados por similaridade. Os 10 candidatos novos não são espremidos. |
| 2 | **Partilha da sobra no Diagnosis** | `agents/diagnosis/prompts.py` (`_share_room`) | A folga do orçamento de 30.000 caracteres passa a ser repartida **primeiro por achado**, depois entre as passagens cortadas desse achado (com `Counter`), em vez de globalmente. |
| — | Testes | `agents/research/tests/test_agent_flow.py` (43→53), `agents/diagnosis/tests/test_findings_budget.py` (16→19), `agents/orchestration/tests/test_request_snapshots.py` (137) | novos casos e intenção do r4 atualizada |
| — | Goldens | `g2_refinement_to_last_round.json`, `r4_refinement_without_new_candidates.json`, `diagnosis_user_messages.json`, `fixtures/README.md` | atualização declarada e autorizada; históricos preservados em `refactor/core-cleanup` |

Sem mudança em prompts, skills, rubricas, métricas, schemas ou modelos.

### 6.3 Justificativa técnica
- (1) Corrige uma **falha estrutural verificável no código**: `seen_ids` tornava impossível um candidato visto-mas-não-aprofundado voltar; a revisita é limitada (≤3, uma busca) e não toma o lugar dos candidatos novos nem dos aprofundados (verificado em DAN-197 e RSV-03).
- (2) Corrige uma **distribuição desigual** do orçamento do contexto; o replay offline sobre o baseline dá +2 citações completas, −1 parcial, −1 cortada (75/3/5 → 77/2/4), nenhum caso pior.
- Ambas são pequenas, com testes unitários e goldens declarados.

### 6.4 Evidência offline e real

| Evidência | Resultado |
|---|---|
| Offline | regressão 40/40 (897 checks); Research 53/53, orçamento 19/19, snapshots 137/137, artefatos históricos 5/5; `git diff --check` limpo |
| Real, validação (5 casos) | **revisita observada em DAN-197** (listado em 4º na R1, aprofundado em 1º na R2); sem candidato novo ou aprofundado derrubado; DAN-211 acertou na rodada 1 (não atribuível); DAN-018 falhou antes das correções atuarem; orçamento do Diagnosis **sem efeito** nas 5 execuções (texto reconstruído idêntico) |
| Real, reserva (RSV-03) | revisita acionada em 6 das 8 rodadas de refinamento da candidata; **efeito no desfecho: nenhum observado**. Orçamento limitante em RSV-03 (~31 mil caracteres): código antigo geraria texto diferente em 8 de 12 contextos, mas sem referência causal para medir efeito |

### 6.5 Limitações
n=1; a origem "revisita" é **deduzida** (o `search_log` não é capturado pelo laboratório); nenhum efeito sobre desfecho foi demonstrado para nenhuma das duas correções; o RSV-02 registra uma regressão não atribuída; o replay do orçamento não executa o modelo.

### 6.6 Por que a candidata foi mantida
Decisão: **manter 423c867 por justificativa técnica e controles de regressão, sem alegação de superioridade empírica.** Motivos: corrigem defeitos reais e verificáveis no código; têm cobertura de teste e golden declarados; o mecanismo foi observado funcionando sem derrubar candidatos; **nenhuma evidência real sustenta rejeitá-las e nenhuma sustenta declará-las melhores.** A regressão do RSV-02 permanece registrada como resultado e não motivou novo ajuste nesta etapa.

### 6.7 Integração final com `origin/main` e correções de fechamento (validação funcional)

A integração foi feita na branch `integration/e7-final`, criada a partir de `423c867`; **`refactor/core-cleanup` (`e67edfa`), `refactor/e7-refinements` (`423c867`) e `experiments/llm-as-judge` (`59b81c0`) não receberam merge e permanecem como foram avaliadas.**

| Commit | O que faz |
|---|---|
| `5d004a0` | merge `--no-ff` de `origin/main` (`15fd581`, 3 commits de 2026-12-03: erros da API em `api/errors.py`, serviço da API dividido com `graph.invoke` e grafo reconstruído por requisição, refatoração do Triage). Sem conflito de arquivo (176 arquivos nossos × 8 da `main`, sem sobreposição). **As alterações funcionais da `main` foram preservadas.** |
| `69ab269` | restaura a chave `service_filter` no resultado da ferramenta `list_investigations` (a simplificação do Triage a removia e alterava 7 snapshots do que o modelo lê). Alteração isolada, **sujeita a revisão**: se a remoção foi intencional, os 7 snapshots devem ser atualizados como mudança declarada, e a evidência da E7 (coletada com a chave) deixaria de descrever o Triage. Saída byte a byte igual à anterior em 12 entradas |
| `ef1ddb0` | `test_error_redaction` adaptado à API sem grafo em cache (as 6 chamadas a `get_graph.cache_clear()` saem; 1 check novo garante que o grafo é construído a cada chamada) |
| `500fe30` | registro das mudanças autorizadas de 5 arquivos de `api/` em `baseline_artifacts_authorized_changes.json` (hash do baseline, hash autorizado, quem autorizou, commits de origem); o manifesto histórico não é editado |
| `f6fae53` | documentação da integração no README das fixtures |
| `c75b9f2` | **correção de segurança:** o HTTP 500 e o log da API expunham o texto bruto da exceção (que pode ecoar uma credencial). Agora o cliente recebe uma mensagem genérica com o id do incidente; o log mantém o traceback com os segredos mascarados pelo mecanismo existente (`agents/shared/redaction`). `test_error_redaction` 48 → 60 (11 dos 12 checks novos falham no serviço anterior); `test_api` seção 11 passou a verificar o novo contrato |
| `665da81` | **formatação:** só espaços finais e linhas em branco no fim de arquivo apontados por `git diff --check` |

**Smoke test com o NIM pela API integrada (verificação funcional; não é avaliação de qualidade; 3 investigações, fora das 25):**

| Cenário | Resultado funcional |
|---|---|
| Incidente relacionado em aberto (cenário de desenvolvimento do Triage: login com erro 500 após deploy) | `related_incident` apontando o INC-042; 14,7 s; incidente persistido |
| Esclarecimento e retomada (demonstração do README da API, DAN-015) | 1ª mensagem vaga → `questions` (5,3 s); 2ª mensagem com os detalhes, no mesmo `incident_id` → `diagnosis` com 3 causas (fontes DAN-015, DAN-044, DAN-086; 112,9 s); 4 mensagens persistidas |
| Diagnóstico fundamentado, caso DAN-104 (analista simulado pelo roteiro do caso) | `questions` (8,1 s) → `diagnosis` com 2 causas (fontes DAN-104 e DAN-109; 39,9 s); 4 mensagens persistidas |

Nenhuma resposta HTTP deu erro (0 respostas 500) e os logs do servidor não têm padrões de credencial. **O que isto não mostra:** que as hipóteses estejam corretas (as fontes incluem o incidente esperado no DAN-104, mas a correção causal não foi avaliada), nem desempenho da versão integrada frente às anteriores. Casos reservados, Judge e DeepInfra não foram usados.

**Limitações da correção de segurança:** a redação reconhece só as formas de segredo e as chaves listadas em `agents/shared/redaction.py`; erros fora da execução do grafo (por exemplo, falha de banco ao salvar a mensagem) continuam no tratamento padrão do FastAPI e no log do uvicorn.

---

## 7. Entregável 7.5 — Documentação técnica

### 7.1 Inventário da documentação (versão integrada)

| Onde | Conteúdo |
|---|---|
| [`README.md`](../../README.md) (raiz) | **versão final da E7**: visão geral, arquitetura, agentes, skills, RAG, estrutura, execução, API, testes, resultados, decisões e limitações |
| [`docs/E1_Planning_and_System_Design/`](../E1_Planning_and_System_Design/) | E1.1 problema, E1.2 arquitetura de agentes, E1.3 mapeamento de dados, E1.4 stack técnico; diagramas |
| [`docs/E2_Infrastructure_and_Data_Ingestion/`](../E2_Infrastructure_and_Data_Ingestion/) | E2.1 ambiente, E2.2 pipeline de ingestão, E2.3 chunking, E2.4 embeddings, E2.5 validação da ingestão |
| [`docs/E3_Functional_RAG_Pipeline/`](../E3_Functional_RAG_Pipeline/) | pipeline RAG + diagrama do fluxo LangGraph |
| [`docs/E5_Orchestrated_Multi_Agent_System/`](../E5_Orchestrated_Multi_Agent_System/) | estado e formatos (contrato), grafo principal, plano e protocolos das skills, benchmarks e auditoria do RAG, reprodução em clone limpo, integração DeepInfra (histórico) |
| [`docs/E6_API_and_User_Interface/`](../E6_API_and_User_Interface/) | integração e validação da API e do frontend |
| `docs/E7_Evaluation_and_Refinement/` | **este relatório**, o [resumo executivo](E7_Resumo_Executivo.md) e o [relatório da refatoração](E7_Refatoracao_Relatorio_Final.md) |
| [`agents/orchestration/README.md`](../../agents/orchestration/README.md) | grafo, roteamento, pausa, skills, como rodar a demonstração e os testes |
| [`agents/research/README.md`](../../agents/research/README.md) | agente de pesquisa e fluxo |
| [`agents/orchestration/tests/fixtures/README.md`](../../agents/orchestration/tests/fixtures/README.md) | snapshots, goldens, atualização declarada dos refinamentos, integração com `origin/main`, como reproduzir a regressão |
| [`api/README.md`](../../api/README.md) | rotas, camadas, banco, como rodar e testar, cenário de demonstração |
| [`rag/README.md`](../../rag/README.md) | busca e limite do LLM usados pelos agentes; entrega histórica da E3 |
| `docker-compose.yml`, `.env.example`, `requirements.txt` | infraestrutura, nomes das variáveis (sem valores), dependências fixadas |
| Laboratório (branch `experiments/llm-as-judge`) | `e7lab/README.md`, `e7lab/JUDGE_PROMPT_VERSIONS.md`, rubricas v3.1 |
| Fora do repositório | evidências brutas das avaliações (seção 9), mantidas pelo autor; não publicadas |

### 7.2 Arquitetura e decisões de projeto
- **Quatro agentes** orquestrados por **LangGraph** (`agents/orchestration/graph.py`): Triage → Research (RAG) → Diagnosis → Reporting, com laço de refinamento (até `MAX_RESEARCH_ROUNDS = 3`), pausa `interrupt()` para perguntar ao analista (`ask_analyst`; no máximo `MAX_ANALYST_ROUNDS = 3`), desvio para `related_incident` (código, sem LLM) e relatório inconclusivo em erro.
- **Os agentes não conversam entre si:** cada nó lê o estado, chama seu agente e escreve o resultado; **o roteamento é código**, não LLM.
- **Estado** `InvestigationState` (`state.py`); checkpointer PostgreSQL por `incident_id` na demo; `InMemorySaver` nas avaliações. Depois de cada resposta do analista, **a investigação recomeça** (Triage de novo, busca do zero) — importante para ler o RSV-03 (12 execuções do Research em um caso).
- **Agent Skills:** 7 skills em 4 agentes (`incident-triage`; `incident-search`, `incident-selection`, `research-refinement`; `causal-diagnosis`; `diagnostic-report`, `inconclusive-report`), carregadas por `agents/shared/skill_loader.py`; o prompt de cada agente é montado de um só jeito (`BASE_HEAD` + skills + `BASE_TAIL`).
- **LLM:** apenas NVIDIA NIM (`nvidia/nemotron-3.5-super-vl-120b-a12b`); a DeepInfra foi removida do sistema na refatoração (existe só no laboratório, como Judge). Limite de chamadas por minuto em `rag/limite_llm.py` (`LLM_RPM`).
- **RAG:** `rag/busca.py` (busca em duas etapas e busca dentro de um post-mortem) usada por `agents/research/tools.py` (`find_similar_incidents`, `search_inside_incidents`). Research: `MAX_FINDINGS = 8`, `N_REFINEMENT_CANDIDATES = 10`, `N_REFINEMENT_REVISIT = 3` (novo). Diagnosis: `MAX_PASSAGE_CHARS = 900`, `MAX_TOTAL_CHARS = 30000`.
- **Refatoração (E7, etapas 0–9):** comportamento preservado byte a byte (snapshots), código experimental removido para a tag `e7-pre-refactor`, avaliação mínima em `agents/evaluation/run_e7_eval.py`. Detalhes no [relatório da refatoração](E7_Refatoracao_Relatorio_Final.md).

### 7.3 Instalação, execução e configuração
Os passos exatos, conferidos contra o código integrado, estão no [README principal](../../README.md) (seções "Pré-requisitos" e "Como rodar") e nos READMEs por pasta. Resumo: Python com `pip install -r requirements.txt` (torch conforme `requirements.txt`); `cp .env.example .env` e preencher **os nomes** `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL`, `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `LLM_MODEL`, `LLM_RPM`; `docker compose up -d` (imagem `pgvector/pgvector:0.8.7-pg17`, porta só em `127.0.0.1`); `python -m api.db.init_db`; `uvicorn api.main:app --reload`; `npm install` + `npm run dev` em `frontend/react/`. **Nunca versionar o `.env`.**

### 7.4 Como rodar testes e avaliações
- Regressão offline: `DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy python agents/run_offline_tests.py` (a URL fictícia é só para checkouts sem `.env`).
- API: `python -m api.tests.test_api` (Docker ligado; usa o schema `api_test`; para não tocar no banco real, aponte `DATABASE_URL` para um banco descartável).
- Avaliação: `agents/evaluation/run_e7_eval.py` (sistema, usa o NIM) e o laboratório `e7lab/` (casos, métricas, Judge; branch `experiments/llm-as-judge`; ver `e7lab/README.md`). **Casos reservados nunca devem ser reexecutados para ajustar o sistema.**

### 7.5 API e integração com o frontend
Sete rotas sob `/api/v1`: `GET /health`, `POST /incidents`, `POST /incidents/{id}`, `GET /incidents`, `GET /incidents/{id}`, `PATCH /incidents/{id}` (título), `DELETE /incidents/{id}`. Saída `{incident_id, seconds, report}`; `report.kind` ∈ `diagnosis | inconclusive | questions | related_incident`. Persistência em `incidents` e `messages` (PostgreSQL). **Síncrono**, sem polling; cada mensagem reexecuta o grafo do início com tudo o que o analista escreveu. Frontend React 18 + Vite 5 (`react-markdown`), com CORS para `localhost:5173`. Validado pela interface com o NIM em 2026-12-02 (integração E6).

> **Conferência contra o código integrado (`integration/e7-final`):** as rotas, os esquemas, as portas (API 8000, frontend 5173, CORS) e os comandos acima foram conferidos nos arquivos `api/main.py`, `api/endpoints/incidents.py`, `api/schemas/incident.py`, `api/errors.py`, `frontend/react/package.json` e `vite.config.js`. Desde a E6 foi acrescentado o tratamento de erros em `api/errors.py` (404 e 500) e dividiu o serviço da API; **as rotas e o formato de saída não mudaram**. Com esta versão: `test_api` 38/38 em banco descartável, build do frontend ok e 3 investigações reais pela API (6.7). O frontend não tem testes automatizados. A avaliação experimental da E7 **não** foi repetida nesta versão.

### 7.6 Limitações conhecidas (sistema)
1. Qualidade semântica não demonstrada em amostra independente (seções 4–5).
2. Cobertura causal limitada pela recuperação: 43% das citações-chave de referência nunca são recuperadas.
3. Hipóteses principais frequentemente parciais frente à cadeia causal; secundárias com fundamentação fraca (indício do Judge).
4. Variabilidade run a run (inclusive no Triage e na rodada 1).
5. Latência de 1 a 7 min por investigação com o NIM gratuito; limite de requisições (429) tratado por espera.
6. API síncrona; sem pausa/retomada no estado da API (a conversa é reconstruída a cada mensagem, e o grafo é construído a cada requisição, custo medido de cerca de 3 ms); idioma do texto da interface em inglês.
7. `npm audit`: duas vulnerabilidades (uma moderada, uma alta) na cadeia `esbuild`/Vite do servidor de desenvolvimento (registrado na E6).
8. Erros fora da execução do grafo (por exemplo, falha de banco ao salvar) não passam pela redação de segredos (6.7).
9. Corpus único (danluu, 212 post-mortems em inglês); os 12 casos de desenvolvimento são post-mortems do próprio corpus, reescritos, e o incidente esperado é o próprio caso: o conjunto mede a recuperação de um incidente conhecido, não generalização a incidentes novos.

---

## 8. Consolidação das limitações da avaliação

- n=1 por caso por versão; nenhuma estatística inferencial; sem intervalos de confiança.
- 12 casos de desenvolvimento (só "diagnosticar") e 4 de reserva escolhidos de propósito: **nenhum é amostra independente.**
- Métricas semânticas exploratórias; Judge de um modelo, uma passada, não determinístico; 29,7% dos vereditos de J4 sem validação de citação no baseline.
- Sem validação humana independente. A aprovação da reserva foi **com assistência de IA** e não é validação empírica da qualidade do sistema.
- O laboratório não captura o `search_log`: "revisita" e "número de buscas" são deduzidos (proxies: rodadas, conexões do guard).
- Custos estimados com preços não verificados.
- Os resultados da reserva **não foram** usados para recomendar ajustes e este relatório **não** os usa para isso.

---

## 9. Evidências (referências; nada foi copiado para o repositório)

As pastas abaixo ficam **fora do repositório** (workspace do autor) e **não são publicadas**: contêm resultados brutos, chaves cegas de avaliação e pacotes do Judge. Os relatórios citados resumem o que importa.

| Etapa | Pasta | Documento principal |
|---|---|---|
| Calibração e avaliação exploratória (conjunto V, 16 itens) | `e7-calibration-evidence/` | `avaliacao-exploratoria-V-20261208/` |
| Piloto | `e7-pilot-evidence/pilot-20261208/` | — |
| Baseline 12 casos | `e7-baseline-evidence/baseline-12-20261208/` | `analise/RELATORIO_CONSOLIDADO_BASELINE_12.md`, `MANIFEST.json` |
| Refinamentos (testes, regressão, validação real, adoção) | `e7-refinements-evidence/` | `validacao-real/analise/RELATORIO_VALIDACAO_REAL.md`, `regression-final/regression_final.log`, `REGISTRO_ADOCAO.md` |
| Reserva | `e7-reserve-evidence/avaliacao-reserva-20261208/` | `analise/RELATORIO_COMPARATIVO_RESERVA.md`, `MANIFEST.json` |
| Integração final (regressão, API, smoke) | `e7-integration-evidence/` | `REGISTRO_INTEGRACAO.md`, `regression_final_665da81.log`, `test_api_final_665da81.log`, `smoke_nim_results.json` |
| Refatoração (etapas 0–9) | [`E7_Refatoracao_Relatorio_Final.md`](E7_Refatoracao_Relatorio_Final.md) | — |

## 10. Estado dos repositórios no fechamento

| Branch | Commit | Estado |
|---|---|---|
| `refactor/core-cleanup` (baseline avaliado) | `e67edfa` | intacta, publicada |
| `refactor/e7-refinements` (candidata avaliada) | `423c867` | intacta, publicada |
| `experiments/llm-as-judge` (laboratório) | `59b81c0` | intacta, publicada; as anotações de IA do conjunto V ficam fora do Git |
| `integration/e7-final` (versão integrada) | `665da81` + o commit desta documentação | publicada para revisão; **sem merge na `main`** |

A integração com a `main` depende de Pull Request e de revisão (em particular, do commit que restaura `service_filter`).
