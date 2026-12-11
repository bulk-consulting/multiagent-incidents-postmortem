# Incident Copilot

Assistente multiagente de **apoio à investigação de incidentes de produção**. O analista de plantão descreve o problema em linguagem natural; o sistema busca post-mortems públicos parecidos, propõe hipóteses de causa **com as fontes** e entrega um relatório, ou diz com clareza que não sabe e pergunta o que falta.

> **Natureza do sistema.** É uma ferramenta de apoio: as hipóteses são fundamentadas em incidentes passados e devem ser verificadas pelo analista. Não é um diagnóstico infalível e não executa nenhuma ação na infraestrutura. A qualidade semântica **não foi demonstrada em amostra independente** (ver [Decisões de design e limitações](#decisões-de-design-e-limitações-conhecidas)).

## Sumário
1. [Visão geral](#visão-geral) · 2. [Arquitetura](#arquitetura) · 3. [Pré-requisitos e configuração](#pré-requisitos-e-configuração) · 4. [Como rodar](#como-rodar) · 5. [API](#api) · 6. [Testes](#testes) · 7. [Decisões de design e limitações](#decisões-de-design-e-limitações-conhecidas) · 8. [Documentação](#documentação)

## Visão geral
- **Problema:** em um incidente, o conhecimento útil está espalhado em post-mortems públicos e na memória das pessoas; achar o caso parecido leva tempo.
- **O que faz:** triagem da mensagem (pergunta o que falta, reconhece incidente já em investigação), busca semântica em **212 post-mortems** (2.387 trechos, em inglês), diagnóstico com hipóteses ordenadas e relatório em português ou inglês, com links para as fontes.
- **O que não faz:** não age sobre a infraestrutura, não substitui o julgamento do analista, não garante que a causa proposta seja a real.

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

O caminho de uma investigação:

```mermaid
flowchart TD
  S([Mensagem do analista]) --> T[Triage]
  T -- "falta informação" --> Q[Pergunta ao analista]
  Q -- "resposta" --> T
  T -- "já existe" --> REL[Incidente relacionado]
  T -- "problema novo" --> R[Research]
  T -- "erro" --> REP[Reporting]
  R --> D[Diagnosis]
  R -- "falhou sem achados" --> REP
  D -- "nova busca (até 3 rodadas)" --> R
  D -- "faltam dados" --> Q
  D -- "evidência basta, limite ou erro" --> REP
  REL --> E([Resposta ao analista])
  REP --> E
```

- Os agentes **não conversam entre si**: cada nó lê o estado compartilhado e escreve o resultado; **quem roteia é código**, não LLM.
- **Intervenção humana:** quando faltam dados, o grafo pausa (`interrupt()`) e devolve perguntas ao analista. Na API, cada mensagem nova **reexecuta o grafo do início** com tudo o que o analista escreveu; no máximo 3 respostas por investigação, depois disso o relatório é inconclusivo.
- Uma investigação **sempre termina com uma resposta**: erro de agente vira relatório inconclusivo.

### Os quatro agentes

| Agente | Responsabilidade | Entrega |
|---|---|---|
| **Triage** (`agents/triage`) | extrai sintomas e serviço afetado; decide se falta informação; consulta as investigações em aberto para reconhecer um incidente já em andamento | perguntas ao analista, "incidente relacionado" ou a descrição pronta para a pesquisa |
| **Research** (`agents/research`) | busca no RAG, escolhe quais post-mortems aprofundar e refina a busca quando o Diagnosis pede (até 3 rodadas) | até 8 achados com passagens de evidência |
| **Diagnosis** (`agents/diagnosis`) | formula hipóteses de causa (o que bate e o que difere do caso passado, confiança); decide se a evidência basta, se precisa de nova busca ou de dados do analista | hipóteses com confiança, ou próximo passo |
| **Reporting** (`agents/reporting`) | escreve o relatório final e **valida o próprio texto** (fontes reais, links, causas = hipóteses), com até 3 tentativas; se não consegue, monta um relatório inconclusivo em código | relatório `diagnosis` ou `inconclusive` |

Há duas coisas diferentes:

- **Skills** (`agents/*/skills/`): arquivos de texto com instruções, que entram no prompt do agente. Não são ferramentas.
- **Ferramentas:** funções que o LLM pode chamar durante a investigação:

| Agente | Ferramenta | Função |
|---|---|---|
| Triage | `list_investigations` | lista as investigações em aberto (dados de exemplo em `agents/triage/data/investigations.json`), opcionalmente por serviço |
| Research | `find_similar_incidents` | busca incidentes parecidos no pgvector a partir de consultas em texto |
| Research | `search_inside_incidents` | busca passagens dentro de post-mortems específicos |

### Pipeline RAG
- **Dados:** 212 post-mortems públicos, já coletados, extraídos, divididos em trechos (chunks) e transformados em vetores. Tudo fica versionado em `datasets/danluu-ingestion/data/`.
- **Embeddings:** `Qwen/Qwen3-Embedding-0.6B`, local, 1.024 dimensões. O modelo é baixado do Hugging Face na primeira busca e fica no cache local.
- **Banco:** PostgreSQL 17 com pgvector (`docker-compose.yml`). Tabelas do RAG: `post_mortems` e `chunk`; da API: `incidents` e `messages`.
- **Busca em duas etapas** (`rag/busca.py`): primeiro os incidentes mais parecidos; depois as passagens mais parecidas dentro de cada um.

### Tecnologias e estrutura

Python · LangGraph · NVIDIA NIM (modelo `nvidia/nemotron-3.5-super-vl-120b-a12b`) · Pydantic · FastAPI e Uvicorn · PostgreSQL + pgvector (psycopg 3) · sentence-transformers e torch · React 18 + Vite · Docker Compose. Versões em [`requirements.txt`](requirements.txt) e [`frontend/react/package.json`](frontend/react/package.json).

```
.
├── agents/        # triage, research, diagnosis, reporting (um por pasta), orchestration (grafo) e shared
├── api/           # FastAPI: endpoints, schemas, services, db, tests
├── frontend/react/# interface de chat (React + Vite)
├── rag/           # busca no pgvector e limitador de chamadas ao NIM
├── datasets/      # ingestão dos post-mortems (danluu-ingestion/) e esquema do banco (db/)
├── docs/          # documentação por etapa (E1 a E7)
└── docker-compose.yml  requirements.txt  .env.example
```

## Pré-requisitos e configuração

- **Git** e **Python 3.11 ou 3.12**.
- **Docker** aberto (o Docker Desktop precisa estar em execução) e a **porta 5432 livre**: se você já tem um PostgreSQL local nessa porta, pare-o antes.
- **Node.js 18+** (frontend).
- Uma **chave do NVIDIA NIM** (gerada em build.nvidia.com).
- No Windows, o `torch` exige o Microsoft Visual C++ Redistributable atualizado (ver `requirements.txt`).

Os comandos deste README são para um terminal **bash** (Linux, ou Git Bash no Windows). Baixe o repositório e entre na pasta:

```bash
git clone https://github.com/bulk-consulting/multiagent-incidents-postmortem.git
cd multiagent-incidents-postmortem
```

Crie o ambiente virtual e instale as dependências:

```bash
python -m venv multiagent_env        # no Linux, se `python` não existir, use python3
source multiagent_env/Scripts/activate   # Windows (Git Bash)
source multiagent_env/bin/activate       # Linux: use esta linha no lugar da anterior
pip install -r requirements.txt      # sem GPU NVIDIA: instale antes o torch só para CPU (ver requirements.txt)
cp .env.example .env
```

Depois, abra o `.env` e troque a senha e a chave. O `.env` **nunca** vai para o Git.

| Variável | Para quê |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | usuário, senha e banco criados pelo Docker Compose |
| `DATABASE_URL` | conexão usada pela API, pelo RAG e pela ingestão (use `127.0.0.1`, não `localhost`) |
| `NVIDIA_API_KEY` | chave do NIM |
| `NVIDIA_BASE_URL`, `LLM_MODEL` | endereço e modelo do NIM (os valores do `.env.example` já servem) |
| `LLM_RPM` | chamadas por minuto ao LLM (o limite real do NIM varia) |
| `VITE_API_URL` | (opcional, frontend) endereço da API; padrão `http://127.0.0.1:8000/api/v1` |

> **Atenção:** o usuário, a senha e o nome do banco aparecem **duas vezes**: nas variáveis `POSTGRES_*` e dentro de `DATABASE_URL`. Os dois lugares precisam combinar. O Docker só usa as variáveis `POSTGRES_*` na **primeira** vez que cria o banco: mudar a senha depois no `.env` não muda a do banco que já existe.

As credenciais são lidas quando o processo começa: se mudar uma, reinicie.

## Como rodar

Faça os passos na ordem, com o ambiente virtual ativado.

### 1. Dados (uma vez)

Os dados já estão no repositório, então **não é preciso coletar nem extrair nada**: só carregar no banco. Eles ficam no próprio repositório para facilitar o trabalho em equipe; em uma versão de produção ficariam em um armazenamento de objetos (por exemplo, S3).

```bash
docker compose up -d                                      # banco PostgreSQL + pgvector
python datasets/danluu-ingestion/scripts/embed.py         # carrega os 212 post-mortems e os vetores
```

> `embed.py` **apaga e recria** as tabelas `post_mortems` e `chunk`. As conversas da API (`incidents` e `messages`) não são tocadas.

Para repetir a ingestão inteira (coleta, extração, limpeza, chunks e vetores), siga o guia [`datasets/danluu-ingestion/README.md`](datasets/danluu-ingestion/README.md).

### 2. Aplicação

```bash
python -m api.db.init_db                  # cria as tabelas das conversas (seguro repetir)
uvicorn api.main:app --reload             # API: http://localhost:8000/docs
```

Em outro terminal:

```bash
cd frontend/react
npm install
npm run dev                               # interface: http://localhost:5173
```

Uma investigação leva de alguns segundos (incidente já em andamento ou pergunta ao analista) a alguns minutos, conforme as rodadas de pesquisa e o limite do NIM. Os textos da interface são em inglês.

Demonstração só pelo terminal, sem API nem interface: [`agents/orchestration/README.md`](agents/orchestration/README.md).

## API

A API (FastAPI) fica em `http://127.0.0.1:8000/api/v1` e cria, continua, lista, renomeia e apaga incidentes. Rotas, respostas e exemplos: [`api/README.md`](api/README.md). Com a API no ar, o Swagger fica em http://localhost:8000/docs.

## Testes

| O quê | Como | Observação |
|---|---|---|
| **Regressão offline** (sem modelo, sem rede) | `python agents/run_offline_tests.py` | 40 suítes. Sem `.env`, defina `DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy` (fictícia, nunca conectada) |
| **API** com o grafo real e agentes falsos | `python -m api.tests.test_api` | precisa do Docker ligado; usa o schema `api_test` do banco de `DATABASE_URL` e o apaga no fim |
| Grafo isolado | `python -m agents.orchestration.tests.test_graph` | segundos |
| Suítes com **LLM real** (Triage e Reporting) | em `agents/{triage,reporting}/tests/` (`test_llm`, `test_agent_loop`, `test_scenarios`) | fora da regressão; usam o NIM e exigem `.env` |
| Frontend | `cd frontend/react && npm run build` | só o build é verificado; não há testes automatizados do frontend |

## Decisões de design e limitações conhecidas

**Decisões:**
- Roteamento em código, não em LLM.
- Agentes sem diálogo entre si: comunicam-se pelo estado compartilhado.
- *Skills* em vez de prompts monolíticos.
- Só o NVIDIA NIM como provedor de LLM.
- API síncrona: o grafo é reexecutado a cada mensagem, e a conversa salva no banco é a única memória.
- Refatoração protegida por *snapshots* das requisições ao modelo e redação de segredos em erros e logs.

**Limitações:**
- Qualidade semântica não demonstrada em amostra independente; os casos de desenvolvimento são post-mortems do próprio corpus, reescritos (medem a recuperação de um incidente conhecido, não generalização).
- Hipóteses principais muitas vezes parciais frente à cadeia causal; parte das citações-chave nunca é recuperada.
- Variabilidade entre execuções, inclusive no Triage e na primeira rodada de pesquisa.
- Corpus único, em inglês (212 post-mortems); as investigações em aberto do Triage vêm de um arquivo de exemplo.
- Latência de segundos a minutos com o NIM; frontend sem testes automatizados.
- A redação de segredos reconhece só as formas e chaves conhecidas; erros fora da execução do grafo (por exemplo, falha de banco ao salvar) seguem o tratamento padrão do FastAPI.

## Documentação

O índice completo está em [`docs/README.md`](docs/README.md). Os mais usados:

| Tema | Onde |
|---|---|
| Índice da documentação | [docs/README.md](docs/README.md) |
| API e interface | [api/README.md](api/README.md) |
| Ingestão dos dados (fluxo completo) | [datasets/danluu-ingestion/README.md](datasets/danluu-ingestion/README.md) |
| Grafo e orquestração | [agents/orchestration/README.md](agents/orchestration/README.md) |
| Avaliação e refinamentos (E7) | [docs/E7_Evaluation_and_Refinement/](docs/E7_Evaluation_and_Refinement/) |
