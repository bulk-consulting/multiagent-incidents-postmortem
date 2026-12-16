# E6 — API (FastAPI) e Interface (React)

Versão simples: o usuário escreve no chat, a interface chama a API, a API roda o grafo do começo ao
fim, guarda a conversa e devolve o relatório.

```
React (frontend/react/)  ──HTTP──►  FastAPI (api/)  ──►  grafo dos 4 agentes (agents/orchestration/graph.py)
                                                          Triagem → Pesquisa → Diagnóstico → Relatório
                                    └─► PostgreSQL (tabelas incidents e messages)
```

## Como rodar

A instalação (ambiente virtual, `.env` e carga dos dados) está no [README principal](../README.md). Com o
ambiente `multiagent_env` ativado, o Docker ligado e a chave do NIM no `.env`, na raiz do repositório:

```bash
python -m api.db.init_db          # cria as tabelas dos incidentes (rodar de novo não apaga nada)
uvicorn api.main:app --reload     # liga a API
```

Interface em React, em outro terminal (precisa do Node.js):

```bash
cd frontend/react
npm install                       # só na primeira vez
npm run dev
```

Com os dois rodando, abra o chat em **http://localhost:5173**.

- Na tela do chat: lista de incidentes, Markdown, fontes e tema escuro; os textos são em inglês
- Swagger (documentação automática da API): http://localhost:8000/docs
- Logs: no terminal da API aparece uma linha por agente (`[triage]`, `[research]`, `[diagnosis]`,
  `[report]`), com o tempo e o resumo do resultado. Uma investigação leva de alguns segundos a alguns minutos.

## Endpoints

Todos sob `/api/v1`.

| Método | Rota | Função |
|---|---|---|
| `GET` | `/health` | Verifica se a API está no ar |
| `POST` | `/incidents` | Primeira mensagem: cria o incidente, roda o grafo, salva e devolve o relatório (`201`) |
| `POST` | `/incidents/alert` | Recebe um alerta estruturado e investiga em segundo plano (`202`) |
| `POST` | `/incidents/{incident_id}` | Mensagens seguintes da mesma conversa (`404` se não existe) |
| `GET` | `/incidents` | Lista os incidentes salvos (`incident_id`, `title`, `status`, `affected_service`, `created_at`, `updated_at`), os mais recentes primeiro |
| `GET` | `/incidents/{incident_id}` | Devolve um incidente com toda a conversa (`404` se não existe) |
| `PATCH` | `/incidents/{incident_id}` | Muda o título (`{"title": "..."}`, de 1 a 100 caracteres; `204`; `404` se não existe) |
| `DELETE` | `/incidents/{incident_id}` | Apaga um incidente salvo (`204`; `404` se não existe) |

As duas rotas `POST` de mensagem recebem o mesmo corpo. A primeira devolve o `incident_id`, usado no endereço das
mensagens seguintes; a API já tem a conversa salva.

```json
{
  "message": "foi só o serviço de armazenamento de objetos"
}
```

A saída é `{incident_id, seconds, report}`, em que `report` tem sempre o formato do Agente Relatório
(`agents/reporting/schema.py`, classe `Report`). Entrada inválida (mensagem vazia, por exemplo) → `422`.

O campo `report.kind` diz que tipo de resposta é. Todas têm `summary` e `message` (o texto para o chat):

| `kind` | Quando | Quem monta |
|---|---|---|
| `diagnosis` | a evidência basta: causas, correção e fontes | Agente Relatório (LLM) |
| `inconclusive` | a evidência não basta, ou um agente falhou | Agente Relatório, ou código no grafo |
| `questions` | falta informação: as perguntas para o analista | código na API |
| `related_incident` | o problema já está em investigação | código (`agents/reporting/related.py`) |

**Problema já em investigação.** A cada mensagem, a API entrega ao Triagem as **20 conversas salvas mais recentes**
(sem a conversa atual e sem as que só receberam este aviso). Se uma é o mesmo problema, a resposta é `related_incident` e traz `report.related_incident`
(`{incident_id, title}`); a tela mostra o botão **Open investigation**, que abre a conversa salva. Esse campo existe
só na resposta da API (`ChatReport`), não no `Report` dos agentes.

Depois do aviso, a mensagem seguinte na mesma conversa é uma **investigação nova**: o Triagem não compara mais com
as conversas salvas e só vale o que o usuário escreveu depois do aviso.

### Alerta estruturado

`POST /incidents/alert` recebe um alerta como o de uma ferramenta de monitoramento. Só `title` é obrigatório.

| Campo | Conteúdo |
|---|---|
| `title` | o que o alerta diz (até 200 caracteres); vira o título do incidente |
| `severity` | `P1`, `P2`, `P3` ou `P4` |
| `service` | serviço afetado |
| `source` | ferramenta que gerou o alerta |
| `started_at` | quando começou (texto) |
| `description` | detalhes (até 3.000 caracteres) |

A API transforma o alerta em uma mensagem de texto (`api/services/alert_text.py`) e segue o fluxo normal: a resposta
vem depois em `GET /incidents/{incident_id}`: a rota responde na hora `{incident_id, status: "investigating"}`,
o `status` muda quando a investigação termina (`failed` se ela quebrar). A mensagem começa com 🚨 (a tela a marca como alerta, e a lista se atualiza sozinha a cada 5 s;
o incidente aparece assim que o alerta chega), e a conversa continua em `POST /incidents/{incident_id}`. Os agentes não mudam. Um campo
desconhecido ou uma severidade fora da lista → `422`.

Limites: se a API for reiniciada durante a investigação, o incidente fica em `investigating` (apague-o); e o alerta não traz logs, métricas nem traces.

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents/alert -H "Content-Type: application/json" \
     -d '{"title": "Uploads fail with 401 Unauthorized", "severity": "P1", "service": "object storage",
          "description": "PUT /objects returns invalid_credentials. No deploy today."}'
```

**Alertas repetidos.** Um alerta com a mesma `source` e o mesmo `service` de outro recebido há menos de 5 minutos, e
com título parecido (comparação das palavras com `difflib`, sem LLM), não abre uma investigação nova: a resposta traz o
`incident_id` do primeiro e `grouped: true` (`api/services/alert_grouping.py`). Os grupos ficam em memória, e o texto do
alerta agrupado vai só para o log (o título), não para a conversa.

### Erros

Um erro interno devolve `500` com uma mensagem genérica: **a causa nunca vai ao cliente**. O log do servidor guarda o
detalhe, com os segredos mascarados.

### Exemplos

```bash
# 1ª mensagem (vaga): o Triage pergunta
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents -H "Content-Type: application/json" \
     -d '{"message": "o upload de arquivos está dando erro"}'
# → 201 {"incident_id": "INC-xxxxxxxx", "seconds": ..., "report": {"kind": "questions", ...}}

# resposta do analista, na mesma conversa
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents/INC-xxxxxxxx -H "Content-Type: application/json" \
     -d '{"message": "Desde as 21h40 os PUT /objects devolvem 401 invalid_credentials. Não houve deploy hoje."}'
```

## Organização (camadas da E1.4, seção 7)

| Pasta | O que faz |
|---|---|
| `api/main.py` | cria a aplicação FastAPI e registra as rotas |
| `api/endpoints/` | rotas HTTP (só entrada e saída) |
| `api/schemas/` | classes Pydantic de entrada e saída |
| `api/errors.py` | os erros da API e a resposta HTTP de cada um (`404`, `500`) |
| `api/services/` | lógica: monta a entrada do grafo, roda o grafo, devolve o relatório |
| `api/db/` | banco de dados: `schema.sql` (tabelas), `init_db.py` (cria as tabelas) e `storage.py` (todo o SQL) |
| `frontend/react/` | tela de chat em React + Vite; só conversa com a API |

## Banco de dados

O mesmo PostgreSQL do projeto (`DATABASE_URL` no `.env`), com duas tabelas próprias:

| Tabela | Uma linha por | Campos |
|---|---|---|
| `incidents` | conversa | `incident_id`, `title`, `status`, `affected_service`, `created_at`, `updated_at` |
| `messages` | mensagem do chat | `message_id`, `incident_id`, `role`, `content`, `report` (JSON), `seconds`, `agent_log` (JSON) |

- `status` é o `kind` da última resposta.
- `affected_service` vem do Agente Triagem; fica vazio quando ele não identifica o serviço.
- Apagar um incidente apaga também as suas mensagens.
- `agent_log` é para quem desenvolve e não vai para o chat: `steps` (o que cada agente fez e quanto demorou) e
  `errors` (qual agente falhou e por quê), com os segredos mascarados. Se o grafo inteiro falhar, nada é salvo e o
  detalhe fica só no log do servidor. Para ver os últimos registros:

```bash
docker exec incident-copilot-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT incident_id, jsonb_pretty(agent_log) FROM messages WHERE agent_log IS NOT NULL ORDER BY message_id DESC LIMIT 3"'
```

## Diferenças em relação à E1.4

- **Síncrono:** o `POST /incidents` espera o grafo terminar e já devolve o relatório. A E1.4 propõe
  responder `202` e consultar o andamento depois (polling); fica para uma próxima versão.
- **Sem pausa e retomada:** o grafo não guarda estado entre mensagens. A cada mensagem ele roda do
  começo, com tudo o que o usuário escreveu na conversa (as respostas do sistema não entram). Quando os
  agentes precisam de informação, a API devolve as perguntas (tipo `questions`).
- **Limite de perguntas:** as mensagens depois da primeira contam como respostas (`analyst_answers`).
  Com 3 respostas (`MAX_ANALYST_ROUNDS`), o grafo não pergunta mais e entrega o relatório com o que tem
  (inconclusivo, se a evidência não basta).
- **Idioma:** o texto fixo antes das perguntas sai em português ou inglês (os idiomas do projeto).
- **`incident_id`:** gerado pela API (`INC-xxxxxxxx`) na primeira mensagem; identifica a conversa salva.
- **CORS:** a API aceita chamadas de `localhost:5173` e `127.0.0.1:5173` (o React em modo de desenvolvimento).

## Testes

```bash
python -m api.tests.test_api
```

Roda a API com o grafo real, mas com agentes falsos (sem LLM, em segundos). Precisa do Docker ligado; usa
um schema separado (`api_test`), sem tocar nos incidentes reais, e confere que
cada final do grafo (`diagnosis`, `questions`, `related_incident`, agente com erro) vira o mesmo formato.

## Cenário para a demonstração

O analista vê o sintoma, não a causa. O post-mortem parecido é o do R2 da Cloudflare (DAN-015):
credenciais rotacionadas e publicadas no ambiente errado.

> o upload de arquivos está dando erro

> Desde as 21h40 todos os uploads para o nosso armazenamento de objetos falham: o PUT /objects
> devolve 401 Unauthorized com {"error": "invalid_credentials"} e mais ou menos um terço das
> leituras também falha. Não fizemos nenhum deploy hoje.
