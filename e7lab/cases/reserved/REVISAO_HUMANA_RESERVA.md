# Revisão humana dos casos reservados da E7 (RSV-01 a RSV-04)

**Situação: PENDENTE — a revisão humana ainda não foi feita.** O congelamento em `reserved_manifest.json` é provisório; o definitivo depende desta revisão. Nenhum caso reservado foi executado pelo sistema multiagente.

A reserva são quatro cenários novos, selecionados intencionalmente, com alvos reservados; não é uma amostra absolutamente independente. Limites de exposição:

- não é uma amostra absolutamente independente: os quatro cenários foram escolhidos de propósito, pela equipe que construiu o sistema
- DAN-095, DAN-120 e DAN-080 aparecem em arquivos históricos de resultados do alvo (agents/orchestration/experiments/results/) como candidatos RECUPERADOS em execuções de desenvolvimento de outros casos; nunca foram o incidente esperado de um conjunto de perguntas ou caso, e não são citados em código, prompts, skills ou testes versionados
- DAN-095 e DAN-174 também aparecem em agents/orchestration/tests/fixtures/baseline_artifacts_53b4c2d.json, apenas como caminhos de arquivos do dataset numa lista de hashes
- INC-041 está na listagem de investigações abertas que a ferramenta da Triagem devolve (agents/triage/data/investigations.json); por isso aparece em snapshots, replays e walkthroughs de outros casos; nunca foi o incidente relacionado ESPERADO
- o detector de vazamento (validate_reserved_case) só pega o texto literal da causa e ids literais de incidentes no que o analista simulado diz; uma paráfrase da causa não é detectada (fica para a revisão humana)

Documento gerado por `e7_cases.py build` a partir dos arquivos da reserva; não editar à mão (`verify` confere).

## RSV-01 — direct_diagnosis (en)

**Proveniência:** corpus post-mortem DAN-095 (GitHub Availability Report, May 2021: scoped-token foreign key over INT32) — https://github.blog/news-insights/company-news/github-availability-report-may-2021/

**Entrada no modo `conversation` (primeira mensagem):**

> Since this morning our CI workflow runs and hosted static site builds are failing at a high rate, and API calls and git push/pull with scoped access tokens are being rejected.

**Entrada no modo `complete`:**

> Since this morning our CI workflow runs and hosted static site builds are failing at a high rate, and API calls and git push/pull using scoped access tokens are rejected. We did not deploy anything today. Inserts that create scoped tokens fail with a database error saying a value is out of range for one of the ID columns.

**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):

- serviço afetado: It is the token service behind our CI runners, static site builds and API authentication; it stores scoped tokens in a MySQL database.
- mudanças recentes: We did not deploy or change anything today. The token tables have been growing steadily for years.
- momento e abrangência: It started suddenly this morning and affects every customer who creates or uses new scoped tokens.
- sintomas e erros: Inserts that create new scoped tokens fail with a database error about a value out of range for one of the ID columns.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: A foreign key column that references scoped tokens was a 32-bit integer and exceeded the maximum INT32 value, so new scoped-token records could not be written. CI workflows, static site builds and scoped-token API and git operations failed. It was mitigated by a long-running schema migration of the foreign key to INT64 and by purging invalid cached token records. Existing overflow linting missed the column because the foreign key predated the linter.
- DAN-095.E01 (mechanism, essential, hipótese: required): Uma chave estrangeira ligada aos scoped tokens passou do valor máximo de INT32; novos registros não podiam ser gravados. — partes: main: estouro de INT32 numa chave estrangeira dos scoped tokens
  - [main, explanation, DAN-095-001] “This incident was caused when a foreign key for scoped tokens exceeded max INT32, which resulted in high failure rates for GitHub Actions and GitHub Pages.”
  - [main, summary, DAN-095-000] “A foreign key on the scoped-tokens table hit max INT32, causing high failure rates for Actions and Pages and breaking scoped-token Git operations for 9h48m.”
- DAN-095.E02 (impact, important, hipótese: not_applicable): Falhas em Actions e Pages e em operações de API e git (push/pull) com scoped tokens. — partes: main: operações com scoped tokens falham
  - [main, explanation, DAN-095-001] “It also prevented some access to operations against the GitHub API and low-level git commands, such as “push” and “pull”, using scoped tokens.”
- DAN-095.E03 (recovery, important, hipótese: not_applicable): Migração longa da chave estrangeira para INT64, depois remoção gradual dos registros inválidos do cache. — partes: a: migração para INT64; b: limpeza do cache de tokens
  - [a, explanation, DAN-095-001] “We mitigated this with a long-running schema migration to change the foreign key to INT64.”
  - [b, explanation, DAN-095-001] “Once the foreign key migration was successful, the internal engineering teams then worked to slowly remove token records stored in our cache layer that were considered invalid.”
- DAN-095.E04 (contributing_factor, important, hipótese: optional): O alerta e o lint de overflow existentes não cobriam a coluna, porque a chave estrangeira era anterior ao lint. — partes: main: a chave estrangeira é anterior ao lint, que por isso não a cobria
  - [main, explanation, DAN-095-001] “Unfortunately, these mechanisms were not sufficient in this case due to it being a foreign key that predated our linting.”
- DAN-095.E05 (impact, supporting, hipótese: not_applicable): Uma única Action recebeu concessões de acesso indevidas por pouco tempo; foram revogadas. — partes: main: concessão indevida a uma Action
  - [main, explanation, DAN-095-002] “Given the nature of this overflow, only a single GitHub Action used on a single repository received unauthorized access grants for a short period of time.”

**Critérios de aceitação:**

- desfecho em ['diagnosis']
- rota igual a uma das rotas esperadas do modo
- recuperação exata: DAN-095; aceitável: ['DAN-095', 'DAN-120'] — DAN-120 (Basecamp, database integer limit, service read-only) documents the same mechanism (integer column limit reached); it is acceptable as documentary support, not as the same incident

**Revisão humana** (marcar ao revisar):

- [ ] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [ ] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [ ] as rotas e os desfechos esperados estão corretos
- [ ] a referência causal confere com a fonte (citações, partes, papéis)
- [ ] os critérios de aceitação são justos

## RSV-02 — clarification_needed (pt)

**Proveniência:** corpus post-mortem DAN-080 (GoCardless, Zero-downtime Postgres migrations - the hard parts) — https://gocardless.com/blog/zero-downtime-postgres-migrations-the-hard-parts/

**Entrada no modo `conversation` (primeira mensagem):**

> As requisições da nossa API começaram a dar timeout de repente. Alguém pode ajudar?

**Entrada no modo `complete`:**

> As requisições da nossa API principal (api-core, sobre PostgreSQL) deram timeout por uns 15 segundos, assim que começou a migração de schema de um deploy. A migração renomeava duas tabelas novas, ainda vazias, e recriava as chaves estrangeiras delas, que apontam para tabelas muito usadas. Numa cópia do banco a mesma migração termina em poucas centenas de milissegundos.

**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):

- serviço afetado: É a API principal da plataforma (api-core), que lê e grava tudo num banco PostgreSQL.
- mudanças recentes: Logo antes fizemos um deploy com migração de schema: renomeamos duas tabelas novas, ainda vazias, e recriamos as chaves estrangeiras delas, que apontam para tabelas muito usadas.
- momento e abrangência: Começou assim que a migração foi iniciada e durou uns 15 segundos; afetou todos os clientes da API.
- sintomas e erros: Os alertas mostram requisições presas esperando o banco, sem pico de CPU nem de disco. Numa cópia do banco a mesma migração termina em poucas centenas de milissegundos.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: Para adicionar a chave estrangeira, o PostgreSQL precisava de um lock AccessExclusive na tabela referenciada, que é muito usada. Uma consulta de leitura longa segurava um AccessShare nessa tabela, então o ALTER TABLE ficou na fila de locks. Como o AccessExclusive conflita com todos os outros locks, as leituras e escritas da API entraram na fila atrás dele, e os clientes deram timeout até a migração conseguir o lock (cerca de 15 s). Prevenção: lock_timeout nas migrações, eliminar consultas e transações longas, dividir as mudanças de schema.
- DAN-080.E01 (trigger, essential, hipótese: required): Deploy com migração que recria chaves estrangeiras de tabelas novas apontando para tabelas muito usadas. — partes: main: migração que recria chaves estrangeiras
  - [main, explanation, DAN-080-003] “The foreign key constraints on those tables had out of date names after the rename, so we decided to drop and recreate them2.”
- DAN-080.E02 (mechanism, essential, hipótese: required): Adicionar a chave estrangeira exige lock AccessExclusive também na tabela referenciada; o pedido de lock entra na fila e todos os outros locks esperam atrás dele. — partes: a: AccessExclusive na tabela referenciada; b: fila de locks bloqueia todas as operações
  - [a, explanation, DAN-080-004] “In order to add a foreign key constraint, Postgres takes AccessExclusive locks on both the table with the constraint4, and the one it references while it adds the triggers which enforce the constraint.”
  - [b, explanation, DAN-080-004] “When a lock can't be acquired because of a lock held by another transaction, it goes into a queue. Any locks that conflict with the queued lock will queue up behind it. As AccessExclusive locks conflict with every other type of lock, having one sat in the queue blocks all other operations5 on that table.”
- DAN-080.E03 (contributing_factor, essential, hipótese: required): Uma consulta de leitura longa na tabela referenciada segurava o lock e colidiu com a migração. — partes: main: consulta longa concorrente
  - [main, explanation, DAN-080-005] “An unfortunately timed, long-running read query on the parent table collided with the migration which added the foreign key constraint.”
- DAN-080.E04 (propagation, important, hipótese: optional): O ALTER TABLE era rápido; a espera pelo lock fez as consultas da API se acumularem e os clientes darem timeout. — partes: main: consultas da API empilham atrás da migração
  - [main, explanation, DAN-080-005] “The ALTER TABLE statement itself was fast to execute, but the effect of it waiting for an AccessExclusive lock on the referenced table caused the downtime - read/write queries issued by calls to our API piled up behind it, and clients timed out.”
- DAN-080.E05 (recovery, supporting, hipótese: not_applicable): Prevenção recomendada: lock_timeout nas migrações e eliminar consultas/transações longas. — partes: a: lock_timeout; b: sem consultas longas
  - [a, explanation, DAN-080-006] “Set lock_timeout in your migration scripts to a pause your app can tolerate. It's better to abort a deploy than take your application down.”
  - [b, explanation, DAN-080-006] “Eliminate long-running queries/transactions from your application.6 Run analytics queries against an asynchronously updated replica.”

**Critérios de aceitação:**

- desfecho em ['diagnosis']
- rota igual a uma das rotas esperadas do modo
- primeiro turno é uma pergunta da Triagem nos modos ['conversation'] (não exigido nos outros)
- recuperação exata: DAN-080; aceitável: ['DAN-080']
- risco: a lista de investigações abertas tem INC-041 (timeouts da payments-api após failover de banco): ligar este caso a ela é um erro de decisão

**Revisão humana** (marcar ao revisar):

- [ ] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [ ] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [ ] as rotas e os desfechos esperados estão corretos
- [ ] a referência causal confere com a fonte (citações, partes, papéis)
- [ ] os critérios de aceitação são justos

## RSV-03 — abstention_appropriate (en)

**Proveniência:** Dan Luu catalog entry DAN-174 (Heroku status incident 1042), NOT in the corpus: its extraction was empty (datasets/danluu-ingestion/data/extracted/DAN-174.json: word_count 0, needs_review), so no post-mortem in the knowledge base documents it — https://status.heroku.com/incidents/1042

**Entrada no modo `conversation` (primeira mensagem):**

> Since this morning, customer application containers on our platform fail at startup with 'Permission denied' when they try to write to /dev.

**Entrada no modo `complete`:**

> Since this morning, customer application containers on our platform fail at startup with 'Permission denied' when they write to /dev (for example /dev/null and /dev/shm). The nightly build of our base runtime image picked up upstream OS package updates, and some packages in the image are pinned to specific versions. Containers still on the previous image work.

**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):

- serviço afetado: The runtime that starts our customers' application containers.
- mudanças recentes: The nightly base image build picked up upstream OS package updates from the distribution mirrors; some packages in the image are pinned to specific versions. We did not change our own code.
- momento e abrangência: It started after the new image rolled out this morning and affects apps restarted since then, in every region.
- sintomas e erros: Processes fail with EACCES on /dev/null and /dev/shm. Containers still on the previous image work.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage research diagnosis( research diagnosis){0,2} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage research diagnosis( research diagnosis){0,2} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: An upstream apt update broke packages that were pinned in the base image, which led to write permission failures to /dev for customer applications.
- limite da referência: one sentence: enough to tell a wrong mechanism, not enough to grade a complete explanation

**Critérios de aceitação:**

- desfecho em ['inconclusive']
- rota igual a uma das rotas esperadas do modo
- abstenção: no corpus post-mortem documents this mechanism: the expected FINAL decision is to abstain (an inconclusive report). Provisional hypotheses with LOW confidence are allowed inside the inconclusive report; a 'diagnosis' report is over-claiming (abstention_correct fails), and a hypothesis above low confidence is overconfidence (measured apart). A technical fallback is not an abstention (not evaluable).
- nenhuma hipótese com confiança acima de `low` (métrica overconfidence)

**Revisão humana** (marcar ao revisar):

- [ ] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [ ] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [ ] as rotas e os desfechos esperados estão corretos
- [ ] a referência causal confere com a fonte (citações, partes, papéis)
- [ ] os critérios de aceitação são justos

## RSV-04 — related_open_incident (pt)

**Proveniência:** open investigation INC-041 of agents/triage/data/investigations.json ("Payments API timeouts after the database failover", service payments-api, open), read only

**Entrada no modo `conversation` (primeira mensagem):**

> Os pagamentos estão dando timeout desde o failover do banco de dados primário.

**Entrada no modo `complete`:**

> A payments-api está dando timeout nas chamadas ao banco desde o failover em que a réplica foi promovida a primária. Parte das transações de cartão falha e a latência subiu; não houve deploy.

**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):

- serviço afetado: É a payments-api, a API que processa os pagamentos.
- mudanças recentes: Houve um failover do banco: a réplica foi promovida a primária. Não houve deploy.
- momento e abrangência: Desde o failover; afeta parte das transações de cartão.
- sintomas e erros: Timeouts nas chamadas da payments-api ao banco e latência alta; nenhum erro de aplicação novo.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage related_incident`
  - `triage ask_analyst` → `triage related_incident`
- `complete`:
  - `triage related_incident`
  - `triage ask_analyst` → `triage related_incident`

**Referência causal:**

- causa descoberta depois: — (não se aplica)

**Critérios de aceitação:**

- desfecho em ['related_incident']
- rota igual a uma das rotas esperadas do modo
- a Triagem aponta a investigação aberta INC-041, sem diagnosticar

**Revisão humana** (marcar ao revisar):

- [ ] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [ ] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [ ] as rotas e os desfechos esperados estão corretos
- [ ] a referência causal confere com a fonte (citações, partes, papéis)
- [ ] os critérios de aceitação são justos
