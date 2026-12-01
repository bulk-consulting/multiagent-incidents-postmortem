# E6 — API (FastAPI) e Interface (React)

Versão simples: o usuário escreve no chat, a interface chama a API, a API roda o grafo do começo ao
fim, guarda a conversa e devolve o relatório.

```
React (frontend/react/)  ──HTTP──►  FastAPI (api/)  ──►  grafo dos 4 agentes (agents/orchestration/graph.py)
Streamlit (frontend/)    ──HTTP──►                       Triagem → Pesquisa → Diagnóstico → Relatório
                                    └─► data/incidents.json (conversas salvas)
```

## Como rodar

Na raiz do repositório, com o `.venv` ativo e `pip install -r requirements.txt`. Antes, ligar o Docker
(o Agente Pesquisa busca no PostgreSQL + pgvector) e conferir a chave do NIM no `.env`:

```powershell
uvicorn api.main:app --reload
```

Interface em React (precisa do Node.js; a primeira vez roda também `npm install`):

```powershell
cd frontend/react
npm run dev
```

- Interface React: http://localhost:5173 (lista de incidentes, Markdown, fontes, tema escuro; os textos da tela são em inglês)
- Interface Streamlit (alternativa simples): `streamlit run frontend/streamlit_app.py`, em http://localhost:8501
- Swagger (documentação automática da API): http://localhost:8000/docs
- Logs: no terminal da API aparece uma linha por agente (`[triage]`, `[research]`, `[diagnosis]`,
  `[report]`), com o tempo e o resumo do resultado. Uma investigação leva de 2 a 6 minutos com o NIM gratuito.

## Endpoints

Todos sob `/api/v1`.

| Método | Rota | Função |
|---|---|---|
| `GET` | `/health` | Verifica se a API está no ar |
| `POST` | `/incidents` | Recebe a mensagem, roda o grafo, salva a conversa e devolve o relatório |
| `GET` | `/incidents` | Lista os incidentes salvos (`incident_id`, `title`, `updated_at`, `kind`), os mais recentes primeiro |
| `GET` | `/incidents/{incident_id}` | Devolve um incidente com toda a conversa (`404` se não existe) |
| `DELETE` | `/incidents/{incident_id}` | Apaga um incidente salvo (`204`; `404` se não existe) |

Primeira mensagem de uma conversa: só `message`. A API cria o incidente e devolve o `incident_id`.
As mensagens seguintes enviam `message` e esse `incident_id`; a API já tem a conversa salva.

```json
{
  "message": "foi só o serviço de armazenamento de objetos",
  "incident_id": "INC-1a2b3c4d"
}
```

Uma interface que guarda a conversa sozinha pode enviar `history` (lista de `{role, content}`) em vez
do `incident_id`. Um `incident_id` que não existe → `404`.

A saída é `{incident_id, seconds, report}`, em que `report` tem sempre o formato do Agente Relatório
(`agents/reporting/schema.py`, classe `Report`). Entrada inválida (mensagem vazia, por exemplo) → `422`.

O campo `report.kind` diz que tipo de resposta é. Todas têm `summary` e `message` (o texto para o chat):

| `kind` | Quando | Quem monta |
|---|---|---|
| `diagnosis` | a evidência basta: causas, correção e fontes | Agente Relatório (LLM) |
| `inconclusive` | a evidência não basta, ou um agente falhou | Agente Relatório, ou código no grafo |
| `questions` | falta informação: as perguntas para o analista | código na API |
| `related_incident` | o problema já está em investigação | código (`agents/reporting/related.py`) |

## Organização (camadas da E1.4, seção 7)

| Pasta | O que faz |
|---|---|
| `api/main.py` | cria a aplicação FastAPI e registra as rotas |
| `api/endpoints/` | rotas HTTP (só entrada e saída) |
| `api/schemas/` | classes Pydantic de entrada e saída |
| `api/services/` | lógica: monta a entrada do grafo, roda o grafo, devolve o relatório |
| `api/storage.py` | lê e grava as conversas em `data/incidents.json` (fica atrás de poucas funções, para trocar por um banco depois) |
| `frontend/react/` | tela de chat em React + Vite; só conversa com a API |
| `frontend/streamlit_app.py` | tela de chat alternativa em Streamlit |

## Diferenças em relação à E1.4 (decididas para esta semana)

- **Síncrono:** o `POST /incidents` espera o grafo terminar e já devolve o relatório. A E1.4 propõe
  responder `202` e consultar o andamento depois (polling); fica para uma próxima versão.
- **Sem retomada:** quando o grafo pausa para perguntar (`interrupt()`), a API devolve as perguntas
  (tipo `questions`) e a execução termina ali. O analista responde com uma nova mensagem, que roda o
  grafo de novo com toda a conversa.
- **Limite de perguntas:** a API passa ao grafo as respostas que o analista já deu na conversa
  (`analyst_answers`: as mensagens depois da primeira). Com 3 respostas (`MAX_ANALYST_ROUNDS`), o grafo
  não pergunta mais e entrega o relatório com o que tem (inconclusivo, se a evidência não basta).
- **Idioma:** o texto fixo antes das perguntas sai em português ou inglês (os idiomas do projeto).
- **Conversa em arquivo JSON:** a API salva cada conversa em `data/incidents.json` (fora do git). A cada
  mensagem, junta tudo o que o usuário disse em uma única descrição e roda o grafo de novo; as respostas
  do sistema não entram nessa descrição. O estado do grafo não é guardado entre mensagens (cada execução
  usa um `thread_id` novo).
- **`incident_id`:** gerado pela API (`INC-xxxxxxxx`) na primeira mensagem; identifica a conversa salva.
  Ainda não existe banco de dados para os incidentes.
- **CORS:** a API aceita chamadas de `localhost:5173` e `127.0.0.1:5173` (o React em modo de desenvolvimento).

## Testes

```powershell
python -m api.tests.test_api
```

Roda a API com o grafo real, mas com agentes falsos (sem LLM e sem banco, em segundos), e confere que
cada final do grafo (`diagnosis`, `questions`, `related_incident`, agente com erro) vira o mesmo formato.

## Cenário para a demonstração

O analista vê o sintoma, não a causa. O post-mortem parecido é o do R2 da Cloudflare (DAN-015):
credenciais rotacionadas e publicadas no ambiente errado.

> o upload de arquivos está dando erro

> Desde as 21h40 todos os uploads para o nosso armazenamento de objetos falham: o PUT /objects
> devolve 401 Unauthorized com {"error": "invalid_credentials"} e mais ou menos um terço das
> leituras também falha. Não fizemos nenhum deploy hoje.
