# Incident Copilot

Assistente multiagente de **apoio à investigação de incidentes de produção**. O analista de plantão descreve o problema em linguagem natural; o sistema busca post-mortems públicos parecidos, propõe hipóteses de causa **com as fontes** e entrega um relatório, ou diz com clareza que não sabe e pergunta o que falta.

> **Natureza do sistema.** É uma ferramenta de apoio: as hipóteses são fundamentadas em incidentes passados e devem ser verificadas pelo analista. Não é um diagnóstico infalível e não executa nenhuma ação na infraestrutura (sem remediação autônoma). A qualidade semântica **não foi demonstrada em amostra independente** (ver [Resultados](#resultados-da-e7) e [Limitações](#decisões-de-design-e-limitações-conhecidas)).

## Sumário
1. [Visão geral e objetivos](#visão-geral-e-objetivos) · 2. [Arquitetura](#arquitetura) · 3. [Os quatro agentes](#os-quatro-agentes) · 4. [Skills e ferramentas](#agent-skills-e-ferramentas) · 5. [Pipeline RAG](#pipeline-rag-e-postgresqlpgvector) · 6. [Tecnologias](#tecnologias) · 7. [Estrutura do repositório](#estrutura-do-repositório) · 8. [Pré-requisitos e configuração](#pré-requisitos-e-configuração) · 9. [Como rodar](#como-rodar) · 10. [API](#api-e-exemplos) · 11. [Testes](#testes-automatizados) · 12. [Resultados da E7](#resultados-da-e7) · 13. [Decisões e limitações](#decisões-de-design-e-limitações-conhecidas) · 14. [Documentação](#documentação-complementar)

## Visão geral e objetivos
- **Problema:** em um incidente, o conhecimento útil está espalhado em post-mortems públicos e na memória das pessoas; achar o caso parecido leva tempo.
- **O que faz:** triagem da mensagem (pergunta o que falta, reconhece incidente já em investigação), busca semântica em **212 post-mortems** (2.387 trechos, em inglês), diagnóstico com hipóteses ordenadas e relatório em português ou inglês, com links para as fontes.
- **O que não faz:** não age sobre a infraestrutura, não substitui o julgamento do analista, não garante que a causa proposta seja a real.
- **Objetivos do curso (Projeto 4):** sistema multiagente com RAG, orquestrado por LangGraph, com API e interface, avaliado e documentado (E1 a E7).

## Arquitetura

```mermaid
flowchart LR
  U[Analista] --> FE["Frontend React + Vite<br/>:5173"]
  FE -- "HTTP /api/v1" --> API["FastAPI<br/>:8000"]
  API --> G["Grafo LangGraph<br/>agents/orchestration"]
  G --> A1[Triage] & A2[Research] & A3[Diagnosis] & A4[Reporting]
  A2 -- "busca vetorial" --> DB[("PostgreSQL + pgvector<br/>post_mortems, chunk")]
  A1 & A2 & A3 & A4 -- "LLM" --> NIM["NVIDIA NIM<br/>Nemotron"]
  API --> DB2[("incidents, messages")]
```

Fluxo do grafo (`agents/orchestration/graph.py`):

```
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

- Os agentes **não conversam entre si**: cada nó lê o estado compartilhado e escreve o resultado; **quem roteia é código**, não LLM.
- **Intervenção humana:** quando faltam dados, o grafo pausa (`interrupt()`) e devolve perguntas ao analista. Na API, cada mensagem nova **reexecuta o grafo do início** com tudo o que o analista escreveu; no máximo 3 respostas por investigação (`MAX_ANALYST_ROUNDS`), depois disso o relatório é inconclusivo.
- Uma investigação **sempre termina com uma resposta**: erro de agente vira relatório inconclusivo.
- Diagramas adicionais: [fluxo do grafo](docs/E5_Orchestrated_Multi_Agent_System/e5_grafo_principal.svg), [arquitetura (E1.2)](docs/E1_Planning_and_System_Design/diagrama_detalhado.png) e o SVG de cada agente em `agents/*/`.

## Os quatro agentes

| Agente | Responsabilidade | Entrega |
|---|---|---|
| **Triage** (`agents/triage`) | extrai sintomas e serviço afetado; decide se falta informação; consulta as investigações em aberto para reconhecer um incidente já em andamento | perguntas ao analista, "incidente relacionado" ou a descrição pronta para a pesquisa |
| **Research** (`agents/research`) | busca no RAG, escolhe quais post-mortems aprofundar e refina a busca quando o Diagnosis pede (até 3 rodadas de pesquisa no total) | até 8 achados com passagens de evidência |
| **Diagnosis** (`agents/diagnosis`) | lê os achados e formula hipóteses de causa (o que bate e o que difere do caso passado, confiança); decide se a evidência basta, se precisa de nova busca ou de dados do analista | hipóteses com confiança, ou próximo passo |
| **Reporting** (`agents/reporting`) | escreve o relatório final e **valida o próprio texto** (fontes reais, links, causas = hipóteses do Diagnosis), com até 3 tentativas; se não consegue, monta um relatório inconclusivo em código | relatório `diagnosis` ou `inconclusive` |

Os relatórios de **incidente relacionado** (`agents/reporting/related.py`) e de **perguntas** (`api/services/incident_service.py`) são montados em código, no mesmo formato.

## Agent Skills e ferramentas

Cada agente monta o prompt de um só jeito (`system_prompt()`: base + skills). São **7 skills** em `agents/*/skills/`:

| Agente | Skills |
|---|---|
| Triage | `incident-triage` |
| Research | `incident-search`, `incident-selection`, `research-refinement` |
| Diagnosis | `causal-diagnosis` |
| Reporting | `diagnostic-report`, `inconclusive-report` |

**Ferramentas disponíveis** (as de busca são chamadas pelo LLM do Research; Diagnosis e Reporting não têm ferramentas):

| Agente | Ferramenta | Função |
|---|---|---|
| Triage | `list_investigations` | lista as investigações em aberto (dados de exemplo em `agents/triage/data/investigations.json`), opcionalmente por serviço; o resultado traz `service_filter`, uma `note` opcional e `investigations` |
| Research | `find_similar_incidents` | busca incidentes parecidos no pgvector a partir de consultas em texto |
| Research | `search_inside_incidents` | busca passagens dentro de post-mortems específicos |

## Pipeline RAG e PostgreSQL/pgvector
- **Ingestão** (`datasets/danluu-ingestion/`): catálogo → coleta → extração → limpeza → chunking → embeddings → carga no banco (documentada em [docs/E2](docs/E2_Infrastructure_and_Data_Ingestion/)).
- **Embeddings:** `Qwen/Qwen3-Embedding-0.6B`, local, 1.024 dimensões. Os vetores dos 2.387 trechos ficam versionados em `datasets/danluu-ingestion/data/embeddings/qwen3/` (gerá-los no processador leva cerca de 2 horas).
- **Banco:** PostgreSQL com a extensão pgvector (`docker-compose.yml`, imagem `pgvector/pgvector:0.8.7-pg17`; esquema em `datasets/db/schema.sql`). Tabelas do RAG: `post_mortems` e `chunk`; da API: `incidents` e `messages`; do checkpointer da demonstração: `checkpoints*`.
- **Busca em duas etapas** (`rag/busca.py`): primeiro os incidentes mais parecidos (pelo resumo e pelo texto); depois as passagens mais parecidas dentro de cada um. O modelo de embedding é baixado do Hugging Face na primeira busca e fica no cache local.
- `rag/limite_llm.py` limita as chamadas por minuto ao NIM (`LLM_RPM`) e espera quando o NIM devolve 429.

## Tecnologias
Python 3.12 · LangGraph 1.2 · `langchain-nvidia-ai-endpoints` (NVIDIA NIM, modelo `nvidia/nemotron-3.5-super-vl-120b-a12b`) · Pydantic 2 · FastAPI e Uvicorn · PostgreSQL 17 + pgvector (psycopg 3) · sentence-transformers e torch (embeddings locais) · React 18 + Vite 5 (+ `react-markdown`) · Docker Compose. Versões fixadas em [`requirements.txt`](requirements.txt) e [`frontend/react/package.json`](frontend/react/package.json).

## Estrutura do repositório

```
.
├── agents/
│   ├── triage/ research/ diagnosis/ reporting/   # um agente por pasta: agent, prompts, schema, skills/, tests/, README
│   ├── orchestration/                            # grafo LangGraph, estado, demonstração (run.py), testes e snapshots
│   ├── shared/                                   # cliente LLM, configuração, redação de segredos, carregador de skills
│   ├── evaluation/                               # avaliação mínima da E7 (run_e7_eval.py)
│   └── run_offline_tests.py                      # regressão offline (40 suítes)
├── api/                                          # FastAPI: main, endpoints, schemas, services, errors, db, tests
├── frontend/react/                               # interface de chat (React + Vite)
├── rag/                                          # busca no pgvector e limitador de chamadas; e3/ = entrega histórica da E3
├── datasets/                                     # ingestão dos post-mortems (danluu-ingestion/) e esquema do banco (db/)
├── docs/                                         # documentação por etapa (E1 a E7)
├── docker-compose.yml  requirements.txt  .env.example
```

## Pré-requisitos e configuração
- **Python 3.12**, **Docker** (PostgreSQL + pgvector), **Node.js 18+** (frontend; o build foi validado com Node 26) e uma **chave do NVIDIA NIM** (gerada em build.nvidia.com).
- No Windows, o torch exige o Microsoft Visual C++ Redistributable atualizado (ver comentários em `requirements.txt`).

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt                          # sem GPU NVIDIA: instale antes o torch só para CPU (ver requirements.txt)
cp .env.example .env                                     # Windows: copy .env.example .env  (o .env NUNCA vai para o Git)
```

**Variáveis de ambiente** (arquivo `.env` na raiz; `.env.example` traz os nomes, **sem valores reais**):

| Variável | Para quê |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | usuário, senha e banco criados pelo Docker Compose |
| `DATABASE_URL` | conexão usada pela API, pelo RAG e pela ingestão (use `127.0.0.1`, não `localhost`) |
| `NVIDIA_API_KEY` | chave do NIM |
| `NVIDIA_BASE_URL` | endereço da API do NIM |
| `LLM_MODEL` | modelo do NIM (`nvidia/nemotron-3.5-super-vl-120b-a12b`) |
| `LLM_RPM` | chamadas por minuto ao LLM (o limite real do NIM varia) |
| `LLM_PROVIDER` | **não defina**: só o NIM é suportado; qualquer outro valor dá erro explícito |
| `VITE_API_URL` | (opcional, frontend) endereço da API; padrão `http://127.0.0.1:8000/api/v1` |

As credenciais são lidas quando o processo começa: se mudar uma, reinicie.

## Como rodar

```bash
# 1. banco PostgreSQL + pgvector (cria o esquema do RAG na primeira vez)
docker compose up -d

# 2. carregar os 212 post-mortems e os vetores (uma vez)
python ./datasets/danluu-ingestion/scripts/embed.py      # ATENÇÃO: apaga e recria as tabelas post_mortems e chunk

# 3. tabelas das conversas da API (seguro repetir)
python -m api.db.init_db

# 4. backend (Swagger em http://localhost:8000/docs)
uvicorn api.main:app --reload

# 5. frontend, em outro terminal (http://localhost:5173)
cd frontend/react && npm install && npm run dev
```

Demonstração sem API nem interface (terminal; estado no Postgres):

```bash
python -I agents/orchestration/run.py "Requests are failing across an entire region." --incident DEMO-1
python -I agents/orchestration/run.py --resume DEMO-1 "It is our cloud object store..."   # responder depois
python -I agents/orchestration/run.py --show DEMO-1                                        # ver onde parou
python -I agents/orchestration/run.py "..." --memory                                       # sem estado no Postgres
```

Uma investigação leva de alguns segundos (incidente já em andamento ou pergunta ao analista) a alguns minutos, conforme as rodadas de pesquisa e o limite do NIM. Os textos da interface são em inglês.

## API e exemplos

Todas as rotas ficam sob `/api/v1` (Swagger em `/docs`). CORS liberado para `localhost:5173` e `127.0.0.1:5173`.

| Método | Rota | Função | Respostas |
|---|---|---|---|
| `GET` | `/health` | API no ar | `200 {"status": "ok"}` |
| `POST` | `/incidents` | 1ª mensagem: cria o incidente, roda o grafo, salva e devolve o relatório | `201`; `422` (mensagem vazia ou > 5.000 caracteres); `500` |
| `POST` | `/incidents/{incident_id}` | mensagens seguintes da mesma conversa | `200`; `404`; `422`; `500` |
| `GET` | `/incidents` | lista os incidentes (mais recentes primeiro) | `200` |
| `GET` | `/incidents/{incident_id}` | um incidente com a conversa inteira | `200`; `404` |
| `PATCH` | `/incidents/{incident_id}` | muda o título (`{"title": "..."}`, 1 a 100 caracteres) | `204`; `404`; `422` |
| `DELETE` | `/incidents/{incident_id}` | apaga o incidente e suas mensagens | `204`; `404` |

`POST` devolve `{incident_id, seconds, report}`. `report.kind` diz o tipo de resposta: `diagnosis` (causas, correção, prevenção e fontes), `inconclusive` (o que falta e o que verificar), `questions` (perguntas ao analista) ou `related_incident` (já em investigação). Todos têm `summary` e `message` (Markdown para o chat). Erros internos devolvem `500` com `{"detail": "The investigation failed (incident INC-…). The details are in the server log."}`: **a causa nunca vai ao cliente**; o log do servidor guarda o traceback com os segredos mascarados.

```bash
# 1ª mensagem (vaga): o Triage pergunta
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents -H "Content-Type: application/json" \
     -d '{"message": "o upload de arquivos está dando erro"}'
# → 201 {"incident_id": "INC-xxxxxxxx", "seconds": ..., "report": {"kind": "questions", ...}}

# resposta do analista, na mesma conversa
curl -s -X POST http://127.0.0.1:8000/api/v1/incidents/INC-xxxxxxxx -H "Content-Type: application/json" \
     -d '{"message": "Desde as 21h40 os PUT /objects devolvem 401 invalid_credentials. Não houve deploy hoje."}'

curl -s http://127.0.0.1:8000/api/v1/incidents                                   # lista
curl -s -X PATCH http://127.0.0.1:8000/api/v1/incidents/INC-xxxxxxxx -H "Content-Type: application/json" -d '{"title": "Uploads com 401"}'
curl -s -X DELETE http://127.0.0.1:8000/api/v1/incidents/INC-xxxxxxxx
```

Detalhes (camadas, banco, limites) em [`api/README.md`](api/README.md).

## Testes automatizados

| O quê | Como | Observação |
|---|---|---|
| **Regressão offline** (sem modelo, sem rede) | `python agents/run_offline_tests.py` | 40 suítes, 912 verificações; **snapshots** das requisições ao modelo (137) e integridade dos artefatos históricos incluídos. Sem `.env`, defina `DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy` (fictícia, nunca conectada) |
| **API** com o grafo real e agentes falsos | `python -m api.tests.test_api` | 38 verificações; precisa do Docker ligado; usa o schema `api_test` do banco de `DATABASE_URL`. **Para não tocar nos seus dados, aponte `DATABASE_URL` para um banco descartável** |
| Grafo isolado | `python -m agents.orchestration.tests.test_graph` | 40 verificações, segundos |
| Suítes com **LLM real** (Triage e Reporting) | em `agents/{triage,reporting}/tests/` (`test_llm`, `test_agent_loop`, `test_scenarios`) | fora da regressão; usam o NIM e exigem `.env` |
| Frontend | `cd frontend/react && npm run build` | só o build é verificado; **não há testes automatizados do frontend** |

Os snapshots não têm modo de escrita: uma diferença é uma mudança de comportamento e precisa ser declarada ([fixtures/README](agents/orchestration/tests/fixtures/README.md)). O laboratório de avaliação (casos, métricas, Judge) está na branch `experiments/llm-as-judge` (`e7lab/`).

## Resultados da E7

**Avaliação experimental:** 16 casos distintos (12 de desenvolvimento e 4 reservados, congelados antes de rodar) e **25 investigações** com o modelo real, sobre os commits `e67edfa` (baseline) e `423c867` (candidata). Métricas determinísticas e LLM-as-a-Judge **exploratório** (sem validação humana independente; concordância entre LLMs não é validação).

| Medida (baseline, 12 casos de desenvolvimento) | Resultado |
|---|---|
| Sucesso técnico / ponta a ponta (todas as 25 investigações) | 100%, sem falhas técnicas nem fallbacks |
| Incidente esperado entre os achados | 11/12 |
| Hipótese principal aceitável | 10/12 |
| Evidências-chave apresentadas ao Diagnosis | 51,4% (75/146) |
| Tempo por investigação | média 98 s (44–202 s) |

- **Refinamentos** (revisita de candidatos no Research; partilha do orçamento de contexto no Diagnosis): mantidos por **justificativa técnica e regressão automatizada, sem superioridade empírica demonstrada**. Houve melhoras e uma regressão observadas (RSV-02, o caso de esclarecimento), nenhuma atribuível causalmente às correções (n=1; a rodada 1 varia sozinha).
- **Reserva (4 casos, 2 versões):** abstenção e incidente relacionado corretos nas duas versões; a candidata regrediu no caso de esclarecimento.
- **Versão integrada (esta):** **validação funcional**, não avaliação experimental: regressão offline 40/40, testes da API 38/38 em banco descartável, build do frontend e 3 investigações reais pela API (incidente relacionado, esclarecimento com retomada, diagnóstico do DAN-104). **Não se afirma que a versão integrada tenha passado por toda a avaliação experimental.**
- Testes de integração e smoke são contabilizados à parte das 25 investigações.

Relatório completo (métodos, números por caso, limitações): [docs/E7_Evaluation_and_Refinement/E7_Relatorio_Final.md](docs/E7_Evaluation_and_Refinement/E7_Relatorio_Final.md); [resumo executivo](docs/E7_Evaluation_and_Refinement/E7_Resumo_Executivo.md).

## Decisões de design e limitações conhecidas

**Decisões:** roteamento em código, não em LLM · agentes sem diálogo entre si, comunicando-se pelo estado · skills em vez de prompts monolíticos · só NVIDIA NIM no sistema (a DeepInfra existe apenas como Judge no laboratório) · refatoração travada por snapshots das requisições ao modelo · redação de segredos em erros e logs (`agents/shared/redaction.py`) · API síncrona, com o grafo reexecutado a cada mensagem.

**Limitações:**
- Qualidade semântica não demonstrada em amostra independente; casos de desenvolvimento são post-mortems do próprio corpus, reescritos (medem recuperação de incidente conhecido, não generalização).
- 43% das citações-chave de referência nunca são recuperadas; hipóteses principais muitas vezes parciais frente à cadeia causal.
- Variabilidade entre execuções, inclusive no Triage e na primeira rodada de pesquisa.
- Corpus único, em inglês (212 post-mortems); as investigações em aberto do Triage vêm de um arquivo de exemplo.
- Latência de segundos a minutos com o NIM; API síncrona; frontend sem testes automatizados; `npm audit` registra 2 alertas (uma moderada, uma alta) no servidor de desenvolvimento do Vite.
- A redação de segredos reconhece só as formas e chaves conhecidas; erros fora da execução do grafo (por exemplo, falha de banco ao salvar) seguem o tratamento padrão do FastAPI.

## Documentação complementar

| Tema | Onde |
|---|---|
| Problema, arquitetura de agentes, dados, stack | [docs/E1_Planning_and_System_Design/](docs/E1_Planning_and_System_Design/) |
| Ambiente, ingestão, chunking, embeddings, validação | [docs/E2_Infrastructure_and_Data_Ingestion/](docs/E2_Infrastructure_and_Data_Ingestion/) |
| Pipeline RAG | [docs/E3_Functional_RAG_Pipeline/](docs/E3_Functional_RAG_Pipeline/), [rag/README.md](rag/README.md) |
| Contrato de estado, skills, benchmarks do RAG | [docs/E5_Orchestrated_Multi_Agent_System/](docs/E5_Orchestrated_Multi_Agent_System/) |
| Grafo e orquestração | [agents/orchestration/README.md](agents/orchestration/README.md) |
| API e interface | [api/README.md](api/README.md), [docs/E6_API_and_User_Interface/](docs/E6_API_and_User_Interface/) |
| Avaliação, refinamentos e integração da E7 | [docs/E7_Evaluation_and_Refinement/](docs/E7_Evaluation_and_Refinement/) |
| Snapshots e regressão | [agents/orchestration/tests/fixtures/README.md](agents/orchestration/tests/fixtures/README.md) |
