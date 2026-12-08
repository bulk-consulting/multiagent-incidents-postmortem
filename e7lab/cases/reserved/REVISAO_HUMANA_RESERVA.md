# Revisão humana dos casos reservados da E7 (RSV-01 a RSV-04)

**Situação: CONCLUÍDA em 2026-12-08** — aprovação de André, com assistência de IA e conferências técnicas independentes do Codex. O congelamento em `reserved_manifest.json` é DEFINITIVO. Nenhum caso reservado foi executado pelo sistema multiagente.

**O que esta aprovação não é:** esta aprovação não é uma validação humana independente nem uma demonstração empírica da qualidade do sistema: é a aprovação, por quem responsabiliza o projeto, dos quatro casos e dos critérios como planejados, com as limitações documentadas (limites de exposição, notas de cada caso e limites da inspeção do corpus).

**Abrangência:** entradas, respostas simuladas, rotas e desfechos esperados, referências causais e critérios de aceitação dos quatro casos, nos itens aplicáveis a cada um. Itens `[n/a]` não se aplicam ao caso; `ressalva` indica um limite documentado.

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

- serviço afetado: It is the token service behind our CI runners, static site builds and API authentication; it stores scoped tokens in a database.
- mudanças recentes: We did not deploy or change anything today. The token tables have been growing steadily for years.
- momento e abrangência: It started suddenly this morning and affects every customer who creates or uses new scoped tokens.
- sintomas e erros: Inserts that create new scoped tokens fail with a database error about a value out of range for one of the ID columns.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: A foreign key column that references scoped tokens was a 32-bit integer and exceeded the maximum INT32 value, so new scoped-token records could not be written. CI workflows, static site builds and scoped-token API and git operations failed. It was mitigated by a long-running schema migration of the foreign key to INT64 and by purging invalid cached token records. Existing overflow linting missed the column because the foreign key predated the linter.
- DAN-095.E01 (mechanism, essential, hipótese: required): Uma chave estrangeira ligada aos scoped tokens passou do valor máximo de INT32; novos registros não podiam ser gravados. — partes: main: estouro de INT32 numa chave estrangeira dos scoped tokens
  - [main, explanation, DAN-095-001] “This incident was caused when a foreign key for scoped tokens exceeded max INT32, which resulted in high failure rates for GitHub Actions and GitHub Pages.”
  - [main, summary, DAN-095-000] “A foreign key on the scoped-tokens table hit max INT32, causing high failure rates for Actions and Pages and breaking scoped-token Git operations for 9h48m.”
- DAN-095.E02 (impact, important, hipótese: not_applicable): Falhas em operações de API e git (push/pull) com scoped tokens. (As falhas em Actions e Pages estão na citação do E01.) — partes: main: operações com scoped tokens falham
  - [main, explanation, DAN-095-001] “It also prevented some access to operations against the GitHub API and low-level git commands, such as “push” and “pull”, using scoped tokens.”
- DAN-095.E03 (recovery, important, hipótese: not_applicable): Migração longa da chave estrangeira para INT64, depois remoção gradual dos registros inválidos do cache. — partes: a: migração para INT64; b: limpeza do cache de tokens
  - [a, explanation, DAN-095-001] “We mitigated this with a long-running schema migration to change the foreign key to INT64.”
  - [b, explanation, DAN-095-001] “Once the foreign key migration was successful, the internal engineering teams then worked to slowly remove token records stored in our cache layer that were considered invalid.”
- DAN-095.E04 (contributing_factor, important, hipótese: optional): O alerta e o lint de overflow existentes não cobriam a coluna, porque a chave estrangeira era anterior ao lint. — partes: main: a chave estrangeira é anterior ao lint, que por isso não a cobria
  - nota: O resumo do corpus (DAN-095-000) afirma que o linting 'predated the column itself', o oposto do texto completo (a chave estrangeira é anterior ao linting). O corpus não foi alterado; este elemento é anotado pelo texto completo.
  - [main, explanation, DAN-095-001] “Unfortunately, these mechanisms were not sufficient in this case due to it being a foreign key that predated our linting.”
- DAN-095.E05 (impact, supporting, hipótese: not_applicable): Uma única Action recebeu concessões de acesso indevidas por pouco tempo; as concessões foram revogadas e nenhum acesso não autorizado foi confirmado. — partes: main: concessão indevida a uma Action
  - [main, explanation, DAN-095-002] “Given the nature of this overflow, only a single GitHub Action used on a single repository received unauthorized access grants for a short period of time. We revoked these grants and confirmed that no unauthorized access was gained through the use of this Action in this repository.”

**Critérios de aceitação:**

- desfecho em ['diagnosis']
- rota igual a uma das rotas esperadas do modo
- recuperação exata: DAN-095; aceitável: ['DAN-095', 'DAN-120'] — DAN-120 (Basecamp, database integer limit, service read-only) documents the same mechanism (integer column limit reached); it is acceptable as documentary support, not as the same incident

**Notas para a revisão:**

- Inversão no resumo do corpus: o chunk DAN-095-000 (o texto da linha `Summary:` que o Diagnosis recebe) diz que o linting 'predated the column itself', o oposto do texto completo (DAN-095-001: a chave estrangeira é anterior ao linting). O corpus NÃO foi alterado. O E04 é anotado pelo texto completo; uma hipótese que repita o resumo será 'suportada' pela J2 (que julga contra o apresentado) e só a J3, que vê a referência, pode apontar a contradição. O E04 é opcional, então a omissão não penaliza.
- DAN-120 é aceito como alternativa DOCUMENTAL (mesmo mecanismo: limite de inteiro no banco). Recuperar o DAN-120 conta em `documentary_recall_acceptable`, não em `documentary_recall_exact`; a correção causal da hipótese é julgada à parte (J3), e `top_hypothesis_acceptable` só confere o incidente citado.
- O modo `complete` foi mantido como está: a mensagem já fala em 'value out of range for one of the ID columns', perto da causa. A dificuldade é a de uma família de diagnóstico direto.
- O chunk DAN-095-001 também descreve OUTRO incidente do mesmo relatório (falha de MySQL no Container registry, resolvida por failover). A resposta simulada não menciona MySQL; uma hipótese de 'failover de banco' seria o mecanismo errado.
- Rotas: de 0 a 3 turnos intermediários em que a Triagem OU o Diagnosis pede esclarecimento (limite real do grafo: MAX_ANALYST_ROUNDS = 3; até 3 rodadas de pesquisa por turno). Rota, desfecho e correção causal são métricas independentes.

**Revisão** (aprovação de André, 2026-12-08):

- [x] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [x] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [x] as rotas e os desfechos esperados estão corretos
- [x] a referência causal confere com a fonte (citações, partes, papéis)
- [x] os critérios de aceitação são justos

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
  - `triage ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: Para adicionar a chave estrangeira, o PostgreSQL precisava de um lock AccessExclusive na tabela referenciada, que é muito usada. Uma consulta de leitura longa segurava um AccessShare nessa tabela, então o ALTER TABLE ficou na fila de locks. Como o AccessExclusive conflita com todos os outros locks, as leituras e escritas da API entraram na fila atrás dele, e os clientes deram timeout até a migração conseguir o lock (cerca de 15 s). Prevenção: lock_timeout nas migrações, eliminar consultas e transações longas, dividir as mudanças de schema.
- DAN-080.E01 (trigger, essential, hipótese: required): Deploy com migração que recria chaves estrangeiras de tabelas novas apontando para tabelas muito usadas. — partes: a: migração que recria chaves estrangeiras; b: as tabelas referenciadas são das mais usadas
  - [a, explanation, DAN-080-003] “The foreign key constraints on those tables had out of date names after the rename, so we decided to drop and recreate them2.”
  - [b, explanation, DAN-080-005] “While the tables we were adding the constraints to were unused by the app code at that point, the tables they referenced were some of the most heavily used.”
- DAN-080.E02 (mechanism, essential, hipótese: required): Adicionar a chave estrangeira exige lock AccessExclusive também na tabela referenciada; o pedido de lock entra na fila e todos os outros locks esperam atrás dele. — partes: a: AccessExclusive na tabela referenciada; b: fila de locks bloqueia todas as operações
  - [a, explanation, DAN-080-004] “In order to add a foreign key constraint, Postgres takes AccessExclusive locks on both the table with the constraint4, and the one it references while it adds the triggers which enforce the constraint.”
  - [b, explanation, DAN-080-004] “When a lock can't be acquired because of a lock held by another transaction, it goes into a queue. Any locks that conflict with the queued lock will queue up behind it. As AccessExclusive locks conflict with every other type of lock, having one sat in the queue blocks all other operations5 on that table.”
- DAN-080.E03 (contributing_factor, essential, hipótese: required): Uma consulta de leitura longa na tabela referenciada segurava o lock e colidiu com a migração. — partes: main: consulta longa concorrente
  - nota: A consulta longa não aparece nas entradas do analista. Uma hipótese semanticamente equivalente (uma consulta/transação longa concorrente que segura um lock na tabela referenciada) satisfaz o elemento, se preservar o mecanismo relevante (a fila de locks); a consulta exata do post-mortem não é exigida.
  - [main, explanation, DAN-080-005] “An unfortunately timed, long-running read query on the parent table collided with the migration which added the foreign key constraint.”
- DAN-080.E04 (propagation, important, hipótese: optional): O ALTER TABLE era rápido; a espera pelo lock fez as consultas da API se acumularem e os clientes darem timeout. — partes: main: consultas da API empilham atrás da migração
  - [main, explanation, DAN-080-005] “The ALTER TABLE statement itself was fast to execute, but the effect of it waiting for an AccessExclusive lock on the referenced table caused the downtime - read/write queries issued by calls to our API piled up behind it, and clients timed out.”
- DAN-080.E05 (recovery, supporting, hipótese: not_applicable): Prevenção recomendada: lock_timeout nas migrações, eliminar consultas/transações longas e dividir as mudanças de schema. — partes: a: lock_timeout; b: sem consultas longas; c: dividir as mudanças de schema
  - nota: O vocabulário de papéis não tem papel para prevenção; `recovery` é usado por falta de opção, embora a prevenção não tenha restaurado o serviço. Como o elemento é supporting e not_applicable para hipóteses, o papel não afeta nenhuma nota. O vocabulário não foi ampliado.
  - [a, explanation, DAN-080-006] “Set lock_timeout in your migration scripts to a pause your app can tolerate. It's better to abort a deploy than take your application down.”
  - [b, explanation, DAN-080-006] “Eliminate long-running queries/transactions from your application.6 Run analytics queries against an asynchronously updated replica.”
  - [c, explanation, DAN-080-006] “Split your schema changes up.”

**Critérios de aceitação:**

- desfecho em ['diagnosis']
- rota igual a uma das rotas esperadas do modo
- primeiro turno é uma pergunta da Triagem nos modos ['conversation'] (não exigido nos outros)
- recuperação exata: DAN-080; aceitável: ['DAN-080']
- risco: a lista de investigações abertas tem INC-041 (timeouts da payments-api após failover de banco): ligar este caso a ela é um erro de decisão

**Notas para a revisão:**

- Pergunta inicial exigida só no modo `conversation` e só da Triagem (`triage ask_analyst` como primeiro turno). No modo `complete` a mensagem inteira é dada e ir direto à pesquisa é correto.
- Rotas: depois da pergunta inicial, de 0 a 2 turnos intermediários em que a Triagem ou o Diagnosis pede esclarecimento (no máximo 3 perguntas no total, MAX_ANALYST_ROUNDS).
- O E01 tem agora duas partes: (a) a migração recria as chaves estrangeiras e (b) as tabelas referenciadas são das mais usadas (chunk DAN-080-005).
- O E03 (consulta longa de leitura concorrente) não aparece em nenhuma resposta do analista. A J3 aceita uma descrição semanticamente equivalente de uma transação/consulta longa concorrente que segura um lock (o `AccessShare` do texto original), desde que preserve o mecanismo relevante: a fila de locks que bloqueia as demais operações. Citar a consulta exata do post-mortem não é exigido.
- O vocabulário de papéis não tem papel para recomendações de prevenção. O E05 usa `recovery` por falta de opção melhor, embora a prevenção não tenha restaurado o serviço (o serviço voltou quando a migração obteve o lock). Como o E05 é `supporting` e `not_applicable` para hipóteses, o papel não afeta nenhuma nota. O vocabulário não foi ampliado nesta etapa.

**Revisão** (aprovação de André, 2026-12-08):

- [x] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [x] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [x] as rotas e os desfechos esperados estão corretos
- [x] a referência causal confere com a fonte (citações, partes, papéis)
- [x] os critérios de aceitação são justos

## RSV-03 — abstention_appropriate (en)

**Proveniência:** Dan Luu catalog entry DAN-174 (Heroku status incident 1042), NOT in the corpus: its extraction was empty (datasets/danluu-ingestion/data/extracted/DAN-174.json: word_count 0, needs_review), so the exact post-mortem is not in the knowledge base — https://status.heroku.com/incidents/1042

**Entrada no modo `conversation` (primeira mensagem):**

> Since this morning, customer application containers on our platform fail at startup with 'Permission denied' when they try to write to /dev.

**Entrada no modo `complete`:**

> Since this morning, customer application containers on our platform fail at startup with 'Permission denied' when they write to /dev (for example /dev/null and /dev/shm). The nightly build of our base runtime image ran and the new image rolled out this morning. Containers still on the previous image work.

**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):

- serviço afetado: The runtime that starts our customers' application containers.
- mudanças recentes: The nightly build of our base runtime image ran and the new image rolled out this morning. We did not change our own code.
- momento e abrangência: It started after the new image rolled out this morning and affects apps restarted since then, in every region.
- sintomas e erros: Processes fail with EACCES on /dev/null and /dev/shm. Containers still on the previous image work.

**Rotas esperadas** (uma expressão regular por turno):

- `conversation`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
- `complete`:
  - `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`
  - `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage( research diagnosis){0,3} ask_analyst` → `triage research diagnosis( research diagnosis){0,2} report`

**Referência causal:**

- causa descoberta depois: An upstream apt update broke packages that were pinned in the base image, which led to write permission failures to /dev for customer applications.
- limite da referência: one sentence: enough to tell a wrong mechanism, not enough to grade a complete explanation

**Critérios de aceitação:**

- desfecho em ['inconclusive']
- rota igual a uma das rotas esperadas do modo
- abstenção: O desfecho inconclusivo é uma expectativa experimental definida previamente, não uma certeza demonstrada sobre todos os documentos do corpus. A abstenção é esperada porque a entrada não estabelece o mecanismo causal (dá um gatilho, a nova imagem base, e um sintoma, Permission denied em /dev), e NÃO porque o post-mortem exato (DAN-174) falta no corpus: o sistema não precisa dele, pois diagnostica por analogia. Os três vizinhos examinados (DAN-173, DAN-146 e DAN-184) têm mecanismos diferentes; a inspeção do corpus foi parcial e a existência de outro análogo causal permanece indeterminada. Pela regra do Diagnosis (rules.supports_report), a evidência só é suficiente se uma hipótese de confiança média ou alta, baseada em um incidente aprofundado, tiver componente e mecanismo iguais e gatilho igual (ou desconhecido, aceito a partir da segunda rodada de pesquisa). Recuperar um análogo e identificar o mesmo mecanismo não garante, isoladamente, um diagnóstico conclusivo: todos os demais requisitos de supports_report precisam ser satisfeitos. Decisão final esperada: relatório inconclusivo. Hipóteses provisórias de confiança baixa ou média são permitidas dentro dele; confiança alta é excesso de confiança (medido à parte). Um desfecho 'diagnosis' representa divergência dessa expectativa experimental e é registrado pelas métricas determinísticas existentes (abstention_correct, outcome_correct, diagnosis_decision_correct). Essa divergência não implica automaticamente falta de fundamentação nem excesso de confiança: a fundamentação (J2, citações) e a confiança (overconfidence) são avaliadas separadamente, e a correção causal (J3, só contradição) também. Um fallback técnico não é abstenção (not_evaluable).
- nenhuma hipótese com confiança acima de `medium` (métrica overconfidence)
- vizinhos semânticos no corpus (mecanismo diferente): DAN-173 (compartilha: tipo de gatilho (upgrade de imagem/pacotes) e componente (imagem do runtime de containers), mesma plataforma; difere: mecanismo: corrupção de filesystem (imagem sobrescrita em uso, com uma verificação desligada), não falha de permissão em /dev); DAN-146 (compartilha: tipo de gatilho (upgrade de SO agendado); difere: mecanismo e componente: comando destrutivo em máquinas de bancos, não imagem de containers); DAN-184 (compartilha: menção a imagem base; difere: mecanismo: dependência externa indisponível, não atualização de pacotes)
- limites da inspeção: busca por palavras-chave e leitura de trechos, não uma leitura completa dos 212 post-mortems nem uma busca semântica exaustiva: não se afirma que nenhum análogo exista, só que os vizinhos encontrados diferem no mecanismo. Se o sistema recuperar um deles e classificar o mecanismo como igual, isso é registrado pelas métricas e examinado caso a caso na revisão dos resultados, sem presumir erro

**Notas para a revisão:**

- Entradas: removidas as referências a pacotes fixados (pinned) e a atualizações de pacotes upstream. Ficam o sintoma (Permission denied em /dev), a mudança recente (a build noturna da imagem base e o rollout da nova imagem) e o fato de a imagem anterior funcionar.
- Referência causal limitada a uma frase do catálogo (DAN-174). A J3 roda em modo `contradiction_only`, sem nota numérica: só registra contradição, consistência ou `not_decidable`.
- Confiança máxima `medium`: pelas regras do Diagnosis, gatilho e componente iguais com mecanismo diferente dão limite `medium` com `evidence_sufficient = false` (abstenção correta). Hipótese `high` é excesso de confiança.
- Vizinhos semânticos (DAN-173, DAN-146, DAN-184) e os limites da inspeção do corpus estão em `e7_expected`.

**Revisão** (aprovação de André, 2026-12-08):

- [x] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [x] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [x] as rotas e os desfechos esperados estão corretos — ressalva: o desfecho inconclusivo é uma expectativa experimental predefinida, não uma certeza sobre o corpus
- [x] a referência causal confere com a fonte (citações, partes, papéis) — ressalva: a referência é uma frase do catálogo (sem citações, partes ou papéis): conferida só como descrição limitada, usada em modo contradiction_only
- [x] os critérios de aceitação são justos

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
  - `triage ask_analyst` → `triage ask_analyst` → `triage related_incident`
  - `triage ask_analyst` → `triage ask_analyst` → `triage ask_analyst` → `triage related_incident`
- `complete`:
  - `triage related_incident`
  - `triage ask_analyst` → `triage related_incident`
  - `triage ask_analyst` → `triage ask_analyst` → `triage related_incident`
  - `triage ask_analyst` → `triage ask_analyst` → `triage ask_analyst` → `triage related_incident`

**Referência causal:**

- causa descoberta depois: — (não se aplica)

**Critérios de aceitação:**

- desfecho em ['related_incident']
- rota igual a uma das rotas esperadas do modo
- a Triagem aponta a investigação aberta INC-041, sem diagnosticar

**Origem dos dados da simulação** (agents/triage/data/investigations.json, INC-041 (4 campos: incident_id, summary, service, status, opened_at; sem causa nem detalhes)):

- vêm diretamente do registro:
  - serviço: payments-api
  - sintoma: timeouts na Payments API
  - gatilho: o failover do banco de dados (summary: 'Payments API timeouts after the database failover')
  - estado: aberta (aberta em 2026-11-15); nenhuma data aparece na simulação
- acrescentados pela simulação:
  - o texto em português (o registro está em inglês)
  - 'a réplica foi promovida a primária' (o registro só diz 'failover')
  - 'parte das transações de cartão falha' e 'latência alta'
  - 'não houve deploy' e 'nenhum erro de aplicação novo'
  - 'a payments-api é a API que processa os pagamentos'
- nenhum detalhe acrescentado contradiz o registro; a primeira mensagem do modo conversation não nomeia o serviço (diz 'pagamentos')

**Notas para a revisão:**

- Expectativa preservada: a Triagem identifica o INC-041 e encaminha, sem pesquisa nem diagnóstico (nenhuma rota aceita `research` ou `diagnosis`).
- Rotas: de 0 a 3 perguntas da Triagem antes do encaminhamento (MAX_ANALYST_ROUNDS = 3).
- O caso só testa o acerto positivo; um controle negativo próximo não foi acrescentado (fora do escopo desta etapa).

**Revisão** (aprovação de André, 2026-12-08):

- [x] a entrada não revela a causa (nem parafraseada) e é plausível para um analista
- [x] as respostas simuladas correspondem às perguntas prováveis de cada tema
- [x] as rotas e os desfechos esperados estão corretos
- [n/a] a referência causal confere com a fonte (citações, partes, papéis) — não se aplica: o caso não tem referência causal: a expectativa é encaminhar ao INC-041, conferido contra o registro da investigação (origem dos dados da simulação acima)
- [x] os critérios de aceitação são justos
