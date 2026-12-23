# Incident Copilot — Manual Técnico

Este manual é para quem vai instalar, operar, manter ou evoluir o Incident Copilot. Para usar o sistema, veja o [Manual do Usuário](Manual_do_Usuario.md).

Cada seção resume o essencial e aponta para o documento com os detalhes.

## Sumário

1. [Visão geral](#1-visão-geral)
2. [Arquitetura](#2-arquitetura)
3. [Instalação e execução](#3-instalação-e-execução)
4. [Estrutura do repositório](#4-estrutura-do-repositório)
5. [Os agentes](#5-os-agentes)
6. [Pipeline de dados e busca](#6-pipeline-de-dados-e-busca)
7. [Banco de dados](#7-banco-de-dados)
8. [API](#8-api)
9. [Interface](#9-interface)
10. [Sistema de alertas](#10-sistema-de-alertas)
11. [Testes](#11-testes)
12. [Operação](#12-operação)
13. [Decisões de design e limitações](#13-decisões-de-design-e-limitações)
14. [Solução de problemas](#14-solução-de-problemas)

## 1. Visão geral

O Incident Copilot recebe a descrição de um incidente (texto livre no chat ou alerta estruturado), busca post-mortems públicos parecidos numa base vetorial, propõe hipóteses de causa e devolve um relatório com as fontes. Quando falta informação, pergunta ao analista; quando não há evidência, devolve um relatório inconclusivo.

| Componente | Tecnologia |
|---|---|
| Orquestração | LangGraph, com 4 agentes: Triage, Research, Diagnosis e Reporting |
| LLM | NVIDIA NIM, modelo `nvidia/nemotron-3.5-super-vl-120b-a12b` |
| Embeddings | `Qwen/Qwen3-Embedding-0.6B`, local, 1024 dimensões |
| Banco | PostgreSQL 17 + pgvector, em Docker |
| API | FastAPI + Pydantic, porta 8000 |
| Interface | React 18 + Vite, porta 5173 |
| Base de conhecimento | 212 post-mortems da danluu, 2.387 chunks |

As decisões de stack estão em [E1_4_Definicao_Stack_Tecnico_Projeto4.md](../E1_Planning_and_System_Design/E1_4_Definicao_Stack_Tecnico_Projeto4.md).

## 2. Arquitetura

```text
Analista ──► Frontend React (:5173) ──HTTP /api/v1──► FastAPI (:8000) ──► Grafo LangGraph
Sistema de alertas (:8100) ──POST /incidents/alert──►        │                 │
                                                             │                 ├─ Triage ─ Research ─ Diagnosis ─ Reporting
                                                             │                 │        (todos chamam o LLM no NVIDIA NIM)
                                                             │                 └─ Research ──busca vetorial──► pgvector (post_mortems, chunk)
                                                             └──► PostgreSQL (incidents, messages)
```

Fluxo de uma investigação:

```text
START → triage ─┬─ falta informação ───► ask_analyst (pausa) ──► triage
                ├─ já existe ──────────► related_incident ──► END
                ├─ erro ───────────────► report (inconclusivo)
                └─ problema novo ──────► research ──► diagnosis ─┬─ evidência basta ──────────► report
                                            ▲                    ├─ nova busca (até 3 rodadas) ► research
                                            └────────────────────┤
                                                                 ├─ faltam dados ─────────────► ask_analyst
                                                                 └─ limite ou erro ───────────► report (inconclusivo)
report ──► END
```

Princípios:
- Os agentes **não conversam entre si**: cada nó lê o estado compartilhado e escreve o resultado.
- **O roteamento é feito em código**, não pelo LLM.
- Uma investigação **sempre termina com uma resposta**: erro de agente vira relatório inconclusivo.
- **Memória:** o grafo não guarda estado entre mensagens. A cada mensagem, a API lê a conversa do banco e roda o grafo desde o início com tudo o que o usuário escreveu.

Detalhes do grafo: [agents/orchestration/README.md](../../agents/orchestration/README.md) e [E5_Estado_e_Formatos.md](../E5_Orchestrated_Multi_Agent_System/E5_Estado_e_Formatos.md).

## 3. Instalação e execução

### 3.1 Pré-requisitos

- Git e **Python 3.11 ou 3.12**.
- **Docker** com Docker Compose v2, em execução, e a **porta 5432 livre**.
- **Node.js 18+** e npm.
- Uma **chave do NVIDIA NIM**, gerada em build.nvidia.com.
- Espaço em disco para o `torch` e para o modelo de embeddings, baixado do Hugging Face na primeira busca.
- No Windows, o `torch` exige o Microsoft Visual C++ Redistributable atualizado.

### 3.2 Ambiente virtual e dependências

```bash
git clone https://github.com/bulk-consulting/multiagent-incidents-postmortem.git
cd multiagent-incidents-postmortem
python -m venv multiagent_env
source multiagent_env/bin/activate        # Windows (Git Bash): source multiagent_env/Scripts/activate
pip install -r requirements.txt
cp .env.example .env
```

No Windows (PowerShell), ative com `.\multiagent_env\Scripts\Activate.ps1` e copie o arquivo com `Copy-Item .env.example .env`. Em Linux e macOS, use `python3`. Sem GPU NVIDIA, instale antes o `torch` só para processador (instruções no `requirements.txt`).

### 3.3 Configuração (`.env`)

O `.env` nunca vai para o Git. Variáveis:

| Variável | Para quê |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | usuário, senha e banco criados pelo Docker Compose |
| `DATABASE_URL` | conexão usada pela API, pelo RAG e pela ingestão; **use `127.0.0.1`**, não `localhost` |
| `NVIDIA_API_KEY` | chave do NIM |
| `NVIDIA_BASE_URL`, `LLM_MODEL` | endereço e modelo do NIM (os valores do `.env.example` já servem) |
| `LLM_RPM` | chamadas por minuto ao LLM (padrão 10; o limite real do NIM varia) |
| `VITE_API_URL` | opcional, no frontend: endereço da API (padrão `http://127.0.0.1:8000/api/v1`) |

Cuidados:
- Usuário, senha e nome do banco aparecem **duas vezes**: nas variáveis `POSTGRES_*` e dentro de `DATABASE_URL`. Os dois lugares precisam combinar.
- O Docker só usa as variáveis `POSTGRES_*` na **primeira** criação do banco. Mudar a senha depois no `.env` não muda a do banco existente.
- As credenciais são lidas quando o processo começa: se mudar uma, reinicie o processo.
- Só o NVIDIA NIM é aceito como provedor. `LLM_PROVIDER` deve ficar sem definir (ou valer `nim`).

### 3.4 Carga dos dados (uma vez)

Os dados já estão no repositório. Só é preciso carregá-los no banco:

```bash
docker compose up -d
python datasets/danluu-ingestion/scripts/embed.py
```

O `embed.py` **apaga e recria** as tabelas `post_mortems` e `chunk`. As conversas (`incidents` e `messages`) não são tocadas.

### 3.5 Subir a aplicação

Com o ambiente virtual ativado, na raiz do repositório:

```bash
python -m api.db.init_db            # cria as tabelas das conversas (pode repetir)
uvicorn api.main:app --reload       # API em http://localhost:8000 (Swagger em /docs)
```

Em outro terminal:

```bash
cd frontend/react
npm install                         # só na primeira vez
npm run dev                         # interface em http://localhost:5173
```

Verificação: `GET http://127.0.0.1:8000/api/v1/health` deve responder `{"status": "ok"}`.

## 4. Estrutura do repositório

```text
.
├── agents/          # um agente por pasta (triage, research, diagnosis, reporting),
│                    # orchestration (grafo) e shared (LLM, skills, redação de segredos)
├── api/             # FastAPI: endpoints, schemas, services, db, errors, tests
├── alert_system/    # simulação de uma ferramenta de monitoramento
├── frontend/react/  # interface de chat
├── rag/             # busca no pgvector e limitador de chamadas ao LLM
├── datasets/        # ingestão dos post-mortems (danluu-ingestion/) e esquema do banco (db/)
├── docs/            # documentação por etapa (E1 a E8) e estes manuais
├── docker-compose.yml, requirements.txt, .env.example
```

Camadas da API: `endpoints → services → agents / db`. Os endpoints só tratam da entrada e da saída HTTP; o serviço roda o grafo e salva a conversa; só `api/db/storage.py` tem SQL.

## 5. Os agentes

| Agente | Responsabilidade | Entrega |
|---|---|---|
| **Triage** | Extrai sintomas e serviço afetado; decide se falta informação; compara com as conversas salvas para reconhecer um incidente já em andamento | Perguntas ao analista, aviso de incidente relacionado, ou a descrição pronta para a pesquisa |
| **Research** | Busca no RAG, escolhe quais post-mortems aprofundar e refina a busca quando o Diagnosis pede | Até 8 achados com trechos de evidência |
| **Diagnosis** | Formula hipóteses (o que bate e o que difere, confiança); decide se a evidência basta, se precisa de nova busca ou de dados do analista | Hipóteses com confiança, ou o próximo passo |
| **Reporting** | Escreve o relatório e valida o próprio texto (fontes reais, links, causas como hipóteses), com até 3 tentativas | Relatório `diagnosis` ou `inconclusive` |

Limites que evitam laços sem fim:

| Limite | Valor | Onde |
|---|---|---|
| Rodadas de pesquisa por investigação | 3 | `MAX_RESEARCH_ROUNDS`, `agents/orchestration/state.py` |
| Respostas do analista por investigação | 3 | `MAX_ANALYST_ROUNDS`, `agents/orchestration/graph.py` |
| Tentativas do Reporting | 3 | `MAX_ATTEMPTS` |
| Conversas salvas comparadas pela Triagem | 20 | `SAVED_INCIDENTS_LIMIT`, `api/db/storage.py` |

Cada agente monta o prompt com instruções base e *skills* (arquivos `SKILL.md` em `skills/`). Para mudar o comportamento de um agente, comece pela skill dele. Os prompts de produção são protegidos por *snapshots* (seção 11).

README de cada agente: [Triage](../../agents/triage/README.md), [Research](../../agents/research/README.md), [Diagnosis](../../agents/diagnosis/README.md), [Reporting](../../agents/reporting/README.md).

**Formato da resposta** (`Report`, em `agents/reporting/schema.py`):

| `kind` | Quando | Quem monta |
|---|---|---|
| `diagnosis` | a evidência basta | Reporting (LLM) |
| `inconclusive` | a evidência não basta, ou um agente falhou | Reporting ou código do grafo |
| `questions` | falta informação | código da API |
| `related_incident` | o problema já está em investigação | código (`agents/reporting/related.py`) |

## 6. Pipeline de dados e busca

**Ingestão** (`datasets/danluu-ingestion/`): coleta dos links do catálogo, extração do texto, limpeza, chunking e geração dos vetores. Tudo já está versionado em `data/`. Para repetir o processo inteiro, siga [datasets/danluu-ingestion/README.md](../../datasets/danluu-ingestion/README.md).

**Chunking** (`scripts/chunk.py`): o primeiro chunk de cada documento é o resumo do catálogo; os demais juntam parágrafos até **450 tokens** (contando o cabeçalho `Company | Title | Category`). Um título inicia um novo chunk, e uma seção longa repete o título. O overlap de 60 tokens só vale quando um parágrafo sozinho não cabe. Detalhes em [E2_3_Estrategia_Chunking.md](../E2_Infrastructure_and_Data_Ingestion/E2_3_Estrategia_Chunking.md).

**Embeddings:** `Qwen3-Embedding-0.6B`, 1024 dimensões, local. As consultas recebem uma instrução de tarefa; os chunks não. A busca lê até 1024 tokens por chunk.

**Busca em duas etapas** (`rag/search.py`):
1. Compara a consulta com todos os chunks e ranqueia os post-mortems pelo melhor chunk de cada um.
2. Dentro desses post-mortems, devolve os trechos de texto mais parecidos.

O agente Research usa duas ferramentas: `find_similar_incidents` (procura outros incidentes) e `search_inside_incidents` (procura causa e correção dentro de incidentes já encontrados). Não há índice vetorial: com 2.387 chunks, a busca exata é suficiente.

**Para atualizar a base:** adicione ou altere os documentos, refaça o chunking e rode `embed.py`, que recria as tabelas. Se trocar o modelo de embeddings, o tamanho do vetor muda (`VECTOR(1024)` em `datasets/db/schema.sql`) e a base inteira precisa ser regerada.

## 7. Banco de dados

Um único PostgreSQL guarda tudo.

| Tabela | Uma linha por | Criada por |
|---|---|---|
| `post_mortems` | documento da base de conhecimento | `embed.py` |
| `chunk` | trecho de documento, com o vetor | `embed.py` |
| `incidents` | conversa | `python -m api.db.init_db` |
| `messages` | mensagem do chat | `python -m api.db.init_db` |

Esquemas: [datasets/db/schema.sql](../../datasets/db/schema.sql) e [api/db/schema.sql](../../api/db/schema.sql). Campos e tipos: [E1.4, seção 6](../E1_Planning_and_System_Design/E1_4_Definicao_Stack_Tecnico_Projeto4.md).

Pontos importantes:
- `incidents.status` é o `kind` da última resposta (`diagnosis`, `inconclusive`, `questions`, `related_incident`). Nos alertas, também `investigating` e `failed`.
- Apagar um incidente apaga suas mensagens (`ON DELETE CASCADE`).
- `messages.agent_log` (JSONB) guarda o que cada agente fez e o que falhou, para quem desenvolve. Não vai para o chat. Para ver os últimos registros:

```bash
docker exec incident-copilot-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT incident_id, jsonb_pretty(agent_log) FROM messages WHERE agent_log IS NOT NULL ORDER BY message_id DESC LIMIT 3"'
```

## 8. API

Todas as rotas ficam sob `/api/v1`. O Swagger está em `http://localhost:8000/docs`.

| Método | Rota | Função | Resposta |
|---|---|---|---|
| `GET` | `/health` | Verifica se a API está no ar | `200` |
| `POST` | `/incidents` | Primeira mensagem: cria o incidente, roda o grafo e devolve o relatório | `201` |
| `POST` | `/incidents/alert` | Recebe um alerta estruturado e investiga em segundo plano | `202` |
| `POST` | `/incidents/{incident_id}` | Mensagem seguinte da mesma conversa | `200` / `404` |
| `GET` | `/incidents` | Lista os incidentes, os mais recentes primeiro | `200` |
| `GET` | `/incidents/{incident_id}` | Devolve um incidente com toda a conversa | `200` / `404` |
| `PATCH` | `/incidents/{incident_id}` | Muda o título (1 a 100 caracteres) | `204` / `404` |
| `DELETE` | `/incidents/{incident_id}` | Apaga um incidente | `204` / `404` |

Exemplo:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents -H "Content-Type: application/json" \
     -d '{"message": "Uploads fail with 401 invalid_credentials since 9:40 PM. No deploy today."}'
```

A resposta é `{incident_id, seconds, report}`, em que `report` segue o formato da seção 5.

Validação e erros:
- A mensagem tem de 1 a 5.000 caracteres, e os espaços nas pontas são removidos. Entrada inválida retorna `422`.
- Uma falha na investigação retorna `500` com uma mensagem genérica. **A causa nunca vai ao cliente**; fica no log do servidor, com os segredos mascarados.
- CORS: só `localhost:5173` e `127.0.0.1:5173`.

Documentação completa, com campos do alerta e exemplos: [api/README.md](../../api/README.md).

## 9. Interface

React 18 + Vite, em `frontend/react/`. Todas as chamadas à API ficam em `src/api.js`.

| Arquivo | Papel |
|---|---|
| `src/App.jsx` | tela principal e estado da conversa; atualiza a lista a cada 5 s |
| `src/components/IncidentList.jsx` | lista de conversas, com renomear e excluir |
| `src/components/MessageList.jsx`, `Message.jsx` | conversa e respostas em Markdown |
| `src/components/Sources.jsx` | caixa com as fontes da resposta |
| `src/components/OpenIncidentButton.jsx` | botão "Open investigation" |
| `src/components/ChatInput.jsx`, `Loading.jsx` | caixa de texto e indicador de espera |

Comandos: `npm run dev` (desenvolvimento) e `npm run build` (gera `dist/`). Os textos da interface são em inglês. Não há testes automatizados do frontend.

## 10. Sistema de alertas

`alert_system/` é uma aplicação separada (porta 8100) que **simula** uma ferramenta de monitoramento. Não há conexão com ferramentas reais.

```bash
python -m uvicorn alert_system.app:app --port 8100
```

Abra `http://localhost:8100`, dispare um alerta de exemplo (definidos em `alerts.py`) e acompanhe o incidente no chat. O endereço da API pode ser trocado com `COPILOT_URL`.

Como funciona na API:
1. `POST /incidents/alert` responde `202` na hora, salva o incidente como `investigating` e roda o grafo em segundo plano.
2. O alerta é convertido em texto (`api/services/alert_text.py`) e segue o mesmo fluxo; os agentes não mudam.
3. Ao terminar, o status passa a `diagnosis`, `inconclusive`, `questions` ou `related_incident` (ou `failed`).
4. Alertas com a mesma origem e o mesmo serviço, título parecido e menos de 5 minutos de diferença são agrupados no mesmo incidente (`api/services/alert_grouping.py`).

Limites: os grupos ficam em memória; se a API reiniciar durante uma investigação, o incidente fica em `investigating` e deve ser apagado; não há autenticação nem limite de taxa.

## 11. Testes

Execute da raiz, com o ambiente virtual ativado.

| O quê | Comando | Observação |
|---|---|---|
| Regressão offline | `python agents/run_offline_tests.py` | 39 suítes, sem modelo e sem rede. Sem `.env`, defina `DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy` |
| API | `python -m api.tests.test_api` | Usa o grafo real com agentes falsos. Precisa do Docker ligado. Usa o schema `api_test` e o apaga no fim |
| Grafo isolado | `python -m agents.orchestration.tests.test_graph` | Segundos |
| Com LLM real | `agents/{triage,reporting}/tests/` (`test_llm`, `test_agent_loop`, `test_scenarios`) | Fora da regressão; usam o NIM |
| Frontend | `cd frontend/react && npm run build` | Só o build é verificado |

No PowerShell, defina a variável com `$env:DATABASE_URL="..."` e use `$env:PYTHONUTF8=1` se houver erro de codificação.

Os *snapshots* em `agents/orchestration/tests/fixtures/request_snapshots/` guardam o que é enviado ao modelo e protegem os prompts de mudanças acidentais. **Não os edite nem regenere sem decisão da equipe.** Veja [fixtures/README.md](../../agents/orchestration/tests/fixtures/README.md).

A avaliação da qualidade está em [E7_Relatorio_Final.md](../E7_Evaluation_and_Refinement/E7_Relatorio_Final.md).

## 12. Operação

| Tarefa | Como |
|---|---|
| Ver o que um agente fez | Logs do terminal da API: uma linha por agente (`[triage]`, `[research]`, `[diagnosis]`, `[report]`), com tempo e resumo, sempre com o `incident_id`. O mesmo registro fica em `messages.agent_log` |
| Trocar o modelo do LLM | Mudar `LLM_MODEL` no `.env` e reiniciar a API |
| Ajustar a velocidade das chamadas ao LLM | `LLM_RPM` no `.env` |
| Mudar os limites de rodadas | Constantes da seção 5 |
| Parar o banco | `docker compose down` (os dados ficam no volume `pgdata`) |
| Subir o banco | `docker compose up -d` |

Segurança:
- As chaves e senhas ficam no `.env`, fora do Git. O banco só aceita conexões da própria máquina (`127.0.0.1:5432`).
- Chaves e senhas conhecidas são mascaradas nos logs, nos erros e no `agent_log` (`agents/shared/redaction.py`). Só são reconhecidos os formatos e as chaves conhecidas.
- Não há autenticação de usuários. O texto dos incidentes é enviado ao LLM no serviço da NVIDIA.

## 13. Decisões de design e limitações

**Decisões**
- Roteamento em código, não em LLM.
- Agentes sem diálogo entre si, comunicando-se pelo estado compartilhado.
- *Skills* em vez de prompts monolíticos.
- Só o NVIDIA NIM como provedor de LLM.
- Mensagens do chat são síncronas, e a conversa salva no banco é a única memória.
- Alertas são assíncronos, porque uma investigação leva minutos e quem envia o alerta não deve esperar.
- Refatoração protegida por *snapshots* e mascaramento de segredos.

**Limitações**
- A qualidade semântica não foi demonstrada em amostra independente. Os casos de desenvolvimento são post-mortems do próprio corpus, reescritos: medem a recuperação de um incidente conhecido, não a generalização.
- A hipótese principal muitas vezes é parcial frente à cadeia causal.
- Há variabilidade entre execuções.
- O corpus é único e em inglês (212 post-mortems).
- A latência vai de segundos a minutos.
- O frontend não tem testes automatizados.
- O sistema de alertas é uma simulação.
- Um alerta distinto dispara uma investigação cada; não há fila nem limite de concorrência.

## 14. Solução de problemas

| Sintoma | Causa provável | Solução |
|---|---|---|
| Cada conexão ao banco demora muito (cerca de 2 minutos) no Windows | `localhost` tenta IPv6 primeiro | Use `127.0.0.1` no `DATABASE_URL` |
| `docker compose up` falha ou o banco não conecta | Docker desligado ou porta 5432 ocupada | Abra o Docker e pare qualquer PostgreSQL local |
| Erro de autenticação no banco depois de mudar a senha no `.env` | O Docker só aplica `POSTGRES_*` na primeira criação | Mude a senha dentro do banco, ou apague o volume (`docker compose down -v`; **apaga todos os dados**) e recarregue |
| Erro de chave ou 401 do LLM | `NVIDIA_API_KEY` ausente ou inválida; credencial mudada com o processo ligado | Confira o `.env` e reinicie a API |
| `LLM_PROVIDER=deepinfra` dá erro | Só o NIM é aceito | Remova a variável |
| Respostas lentas ou erro 429 | Limite de chamadas do NIM | Reduza `LLM_RPM` e tente de novo |
| A primeira busca é muito lenta | O modelo de embeddings está sendo baixado | Aguarde; ele fica em cache depois |
| `torch` não instala ou não importa (Windows) | Falta o Visual C++ Redistributable | Instale a versão atualizada |
| Erro de codificação nos testes (Windows) | Console sem UTF-8 | Defina `PYTHONUTF8=1` |
| O frontend não fala com a API (erro de CORS) | Frontend em outra porta ou endereço | Use `localhost:5173` ou `127.0.0.1:5173`, ou ajuste `allow_origins` em `api/main.py` |
| A API responde `500` | Falha no grafo | Veja o traceback no terminal da API e o `agent_log` no banco |
| Incidente de alerta preso em `investigating` | A API reiniciou durante a investigação | Exclua o incidente |
| `PowerShell` bloqueia a ativação do ambiente virtual | Política de execução | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |

## 15. Onde ler mais

| Tema | Onde |
|---|---|
| Índice da documentação | [docs/README.md](../README.md) |
| Instalação completa e visão geral | [README.md](../../README.md) |
| API | [api/README.md](../../api/README.md) |
| Sistema de alertas | [alert_system/README.md](../../alert_system/README.md) |
| Ingestão dos dados | [datasets/danluu-ingestion/README.md](../../datasets/danluu-ingestion/README.md) |
| Busca no pgvector | [rag/README.md](../../rag/README.md) |
| Avaliação e refinamentos | [docs/E7_Evaluation_and_Refinement/](../E7_Evaluation_and_Refinement/) |
