# Incident Copilot

Assistente multiagente de **apoio à investigação de incidentes de produção**. O incidente chega de duas formas: o analista de plantão **descreve o problema pelo chat** ou uma **ferramenta de monitoramento envia um alerta estruturado** (nesta versão, simulado). Em ambos os casos o sistema busca post-mortems públicos parecidos, propõe hipóteses de causa **com as fontes** e entrega um relatório, ou diz com clareza que não sabe e pergunta o que falta.

> **Natureza do sistema.** É uma ferramenta de apoio: as hipóteses são fundamentadas em incidentes passados e devem ser verificadas pelo analista. Não é um diagnóstico infalível e não executa nenhuma ação na infraestrutura. A qualidade semântica **não foi demonstrada em amostra independente** (ver [Decisões de design e limitações](#decisões-de-design-e-limitações-conhecidas)).

## Sumário
1. [Visão geral](#visão-geral) · 2. [Arquitetura](#arquitetura) · 3. [Pré-requisitos e configuração](#pré-requisitos-e-configuração) · 4. [Como rodar](#como-rodar) · 5. [API](#api) · 6. [Sistema de alertas (demonstração)](#sistema-de-alertas-demonstração) · 7. [Testes](#testes) · 8. [Decisões de design e limitações](#decisões-de-design-e-limitações-conhecidas) · 9. [Documentação](#documentação)

## Visão geral
- **Problema:** em um incidente, o conhecimento útil está espalhado em post-mortems públicos e na memória das pessoas, achar o caso parecido leva tempo.
- **Entradas:** (1) **texto livre** digitado pelo analista no chat; (2) **alerta estruturado** (título, severidade, serviço, origem), recebido por `POST /incidents/alert`. O alerta vira uma mensagem de texto e segue o mesmo fluxo; os agentes não mudam.
- **O que faz:** triagem da mensagem (pergunta o que falta, reconhece incidente já em investigação), busca semântica em **212 post-mortems** (2.387 trechos, em inglês), diagnóstico com hipóteses ordenadas e relatório em português ou inglês, com links para as fontes.
- **O que não faz:** não age sobre a infraestrutura, não substitui o julgamento do analista, não garante que a causa proposta seja a real.

## Arquitetura

```mermaid
flowchart LR
  U[Analista] --> FE["Frontend React + Vite<br/>:5173"]
  AL["Sistema de alertas<br/>(simulação) :8100"] -- "POST /incidents/alert" --> API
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
  S([Mensagem do analista<br/>ou alerta em texto]) --> T[Triage]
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
- **Alertas:** a API responde `202` na hora, salva o incidente com o status `investigating` e roda o grafo em segundo plano. Quando termina, o incidente passa a `diagnosis`, `inconclusive`, `questions` ou `related_incident` (ou `failed`, se a investigação quebrar). O frontend atualiza a lista sozinho a cada 5 s. Alertas parecidos (mesma origem e serviço, título semelhante, em até 5 minutos) são agrupados no mesmo incidente, sem nova investigação. Detalhes em [Sistema de alertas](#sistema-de-alertas-demonstração) e em [`api/README.md`](api/README.md).

### Os quatro agentes

| Agente | Responsabilidade | Entrega |
|---|---|---|
| **Triage** (`agents/triage`) | extrai sintomas e serviço afetado; decide se falta informação; consulta as investigações em aberto para reconhecer um incidente já em andamento | perguntas ao analista, "incidente relacionado" ou a descrição pronta para a pesquisa |
| **Research** (`agents/research`) | busca no RAG, escolhe quais post-mortems aprofundar e refina a busca quando o Diagnosis pede (até 3 rodadas) | até 8 achados com passagens de evidência |
| **Diagnosis** (`agents/diagnosis`) | formula hipóteses de causa (o que bate e o que difere do caso passado, confiança); decide se a evidência basta, se precisa de nova busca ou de dados do analista | hipóteses com confiança, ou próximo passo |
| **Reporting** (`agents/reporting`) | escreve o relatório final e **valida o próprio texto** (fontes reais, links, causas = hipóteses), com até 3 tentativas; se não consegue, monta um relatório inconclusivo em código | relatório `diagnosis` ou `inconclusive` |

As instruções (*skills*) e as ferramentas de cada agente estão explicadas no README de cada um: [Triage](agents/triage/README.md), [Research](agents/research/README.md), [Diagnosis](agents/diagnosis/README.md) e [Reporting](agents/reporting/README.md).

### Pipeline RAG
- **Dados:** 212 post-mortems públicos, já coletados, extraídos, divididos em trechos (chunks) e transformados em vetores. Tudo fica versionado em `datasets/danluu-ingestion/data/`.
- **Embeddings:** `Qwen/Qwen3-Embedding-0.6B`, local, 1.024 dimensões. O modelo é baixado do Hugging Face na primeira busca e fica no cache local.
- **Banco:** PostgreSQL 17 com pgvector (`docker-compose.yml`). Tabelas do RAG: `post_mortems` e `chunk`; da API: `incidents` e `messages`.
- **Busca em duas etapas** (`rag/search.py`): primeiro os incidentes mais parecidos; depois as passagens mais parecidas dentro de cada um.

### Tecnologias e estrutura

Python · LangGraph · NVIDIA NIM (modelo `nvidia/nemotron-3.5-super-vl-120b-a12b`) · Pydantic · FastAPI e Uvicorn · PostgreSQL + pgvector (psycopg 3) · sentence-transformers e torch · React 18 + Vite · Docker Compose. Versões em [`requirements.txt`](requirements.txt) e [`frontend/react/package.json`](frontend/react/package.json).

```
.
├── agents/        # triage, research, diagnosis, reporting (um por pasta), orchestration (grafo) e shared
├── api/           # FastAPI: endpoints, schemas, services, db, tests
├── alert_system/  # simulação de uma ferramenta de monitoramento que envia alertas à API
├── frontend/react/# interface de chat (React + Vite)
├── rag/           # busca no pgvector e limitador de chamadas ao NIM
├── datasets/      # ingestão dos post-mortems (danluu-ingestion/) e esquema do banco (db/)
├── docs/          # documentação por etapa (E1 a E8)
└── docker-compose.yml  requirements.txt  .env.example
```

## Pré-requisitos e configuração

**Em qualquer sistema:**
- **Git** e **Python 3.11 ou 3.12**.
- **Docker** com o Docker Compose v2 (comando `docker compose`), em execução, e a **porta 5432 livre**: se você já tem um PostgreSQL local nessa porta, pare-o antes.
- **Node.js 18+** e npm (frontend).
- Uma **chave do NVIDIA NIM** (gerada em build.nvidia.com).
- Espaço em disco para o `torch` e para o modelo de embeddings, que é baixado do Hugging Face na primeira busca.

**Por sistema operacional:**

| | Windows 10/11 | macOS | Linux |
|---|---|---|---|
| **Docker** | Docker Desktop (aberto antes de começar) | Docker Desktop | Docker Engine + plugin Compose; para rodar sem `sudo`, adicione seu usuário ao grupo `docker` |
| **Python** | python.org; o comando é `python` (ou `py`) | `brew install python@3.12`; o comando é `python3` | pelo gerenciador de pacotes (`python3`, `python3-venv`); o comando é `python3` |
| **Terminal** | PowerShell ou Git Bash | Terminal (zsh) | qualquer shell |
| **Extra** | o `torch` exige o Microsoft Visual C++ Redistributable atualizado (ver `requirements.txt`) | nada extra | nada extra |

**Baixe o repositório** e entre na pasta (igual em todos os sistemas):

```bash
git clone https://github.com/bulk-consulting/multiagent-incidents-postmortem.git
cd multiagent-incidents-postmortem
```

**Crie o ambiente virtual**, ative-o e instale as dependências. Os comandos mudam conforme o terminal.

> **Antes de instalar, só para Linux sem placa de vídeo NVIDIA (opcional):** o `pip install -r requirements.txt` baixa no Linux a versão do `torch` para placa NVIDIA, que é muito maior. Para baixar a versão menor, crie e ative o ambiente virtual (duas primeiras linhas do bloco abaixo), rode o comando a seguir e **depois** continue com o `pip install -r requirements.txt`. No Windows e no macOS, ignore este aviso.
>
> ```bash
> pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
> ```

**Linux e macOS** (bash ou zsh):

```bash
python3 -m venv multiagent_env
source multiagent_env/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**Windows, Git Bash:**

```bash
python -m venv multiagent_env
source multiagent_env/Scripts/activate
pip install -r requirements.txt
cp .env.example .env
```

**Windows, PowerShell:**

```powershell
python -m venv multiagent_env
.\multiagent_env\Scripts\Activate.ps1      # se bloquear: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
Copy-Item .env.example .env
```

Os comandos dos próximos passos servem para Windows, macOS e Linux, sempre com o ambiente virtual ativado. No PowerShell, só muda a forma de definir variáveis de ambiente (há um exemplo em [Testes](#testes)).

Depois, abra o **`.env`** e troque a senha e a chave. O `.env` **nunca** vai para o Git.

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

O sistema tem **três programas ligados ao mesmo tempo**, cada um em seu próprio terminal. Primeiro faça a preparação (uma vez só); depois abra os terminais, na ordem da tabela:

| Quando | Terminal | O que roda | Fica em | Endereço |
|---|---|---|---|---|
| Uma vez | qualquer | banco de dados, carga dos dados e tabelas | raiz do repositório | — |
| Sempre | **Terminal 1** | **API** (FastAPI) | raiz do repositório, ambiente virtual ativado | http://localhost:8000/docs |
| Sempre | **Terminal 2** | **Interface** (React + Vite) | pasta `frontend/react` (não precisa do ambiente virtual) | http://localhost:5173 |
| Opcional | **Terminal 3** | **Sistema de alertas** (demonstração) | raiz do repositório, ambiente virtual ativado | http://localhost:8100 |

Não feche os terminais enquanto usa o sistema. Para desligar um programa, aperte **Ctrl + C** no terminal dele.

### Preparação (uma vez)

Em qualquer terminal, na raiz do repositório, com o ambiente virtual ativado. Os dados já estão no repositório, então **não é preciso coletar nem extrair nada**: só carregar no banco. Eles ficam no próprio repositório para facilitar o trabalho em equipe; em uma versão de produção ficariam em um armazenamento de objetos (por exemplo, S3).

```bash
docker compose up -d                                      # liga o banco PostgreSQL + pgvector (o Docker precisa estar aberto)
python datasets/danluu-ingestion/scripts/embed.py         # carrega os 212 post-mortems e os vetores
python -m api.db.init_db                                  # cria as tabelas das conversas (seguro repetir)
```

> `embed.py` **apaga e recria** as tabelas `post_mortems` e `chunk`. As conversas da API (`incidents` e `messages`) não são tocadas.

Para repetir a ingestão inteira (coleta, extração, limpeza, chunks e vetores), siga o guia [`datasets/danluu-ingestion/README.md`](datasets/danluu-ingestion/README.md).

### Terminal 1: a API

Na raiz do repositório, com o ambiente virtual ativado:

```bash
uvicorn api.main:app --reload
```

Deixe esse terminal aberto. Quando aparecer `Application startup complete`, a API está no ar: abra http://localhost:8000/docs para ver a documentação (Swagger).

### Terminal 2: a interface

Abra um **novo terminal** (o Terminal 1 continua ligado):

```bash
cd frontend/react
npm install        # só na primeira vez
npm run dev
```

Quando aparecer o endereço `http://localhost:5173`, abra-o no navegador: é o chat.

Uma investigação leva de alguns segundos (incidente já em andamento ou pergunta ao analista) a alguns minutos, conforme as rodadas de pesquisa e o limite do NIM. Os textos da interface são em inglês.

### Terminal 3: o sistema de alertas (opcional)

Para ver a entrada por alerta, abra um **terceiro terminal**, na raiz do repositório, com o ambiente virtual ativado. A API (Terminal 1) precisa estar ligada:

```bash
python -m uvicorn alert_system.app:app --port 8100
```

Abra **http://localhost:8100**, dispare um alerta e acompanhe o incidente no chat (http://localhost:5173): ele aparece como "Investigating..." e a resposta chega sozinha.

## API

A API (FastAPI) fica em `http://127.0.0.1:8000/api/v1` e cria, continua, lista, renomeia e apaga incidentes, além de receber alertas estruturados (`POST /incidents/alert`). Rotas, respostas e exemplos: [`api/README.md`](api/README.md). Com a API no ar, o Swagger fica em http://localhost:8000/docs.

## Sistema de alertas (demonstração)

O problema proposto prevê dois modos de entrada: texto livre e **alerta estruturado**. O segundo é coberto pela pasta [`alert_system/`](alert_system/README.md): uma aplicação separada (porta 8100) que imita uma ferramenta de monitoramento, com alertas de exemplo (TLS, DNS, dbt, Databricks e Airflow) e um botão para dispará-los.

```mermaid
flowchart LR
  M["Sistema de alertas<br/>:8100"] -- "POST /incidents/alert" --> A["API<br/>202 + incidente 'investigating'"]
  A -- "segundo plano" --> G["Grafo<br/>(Triage → … → Reporting)"]
  G --> S[("incidente salvo<br/>com o resultado")]
  FE["Chat :5173<br/>atualiza a cada 5 s"] -- "lista e abre" --> S
```

- **É uma simulação:** não há conexão com o PagerDuty nem com outra ferramenta real. Os alertas estão em `alert_system/alerts.py` e o endereço da API pode ser trocado com `COPILOT_URL`.
- **Campos do alerta:** só `title` é obrigatório; `severity` (P1 a P4), `service`, `source`, `started_at` e `description` são opcionais. Veja a tabela completa em [`api/README.md`](api/README.md#alerta-estruturado).
- **Alertas repetidos:** mesma origem e mesmo serviço, título parecido e menos de 5 minutos entre eles voltam o mesmo `incident_id` (`grouped: true`), sem nova investigação. Disparar o mesmo alerta de novo logo em seguida, portanto, abre o mesmo incidente. Para repetir a demonstração, apague o incidente ou espere 5 minutos.
- **Limites:** os grupos e o estado dos envios ficam em memória (apagados ao reiniciar); se a API reiniciar durante uma investigação, o incidente fica em `investigating` e deve ser apagado; o alerta não traz logs, métricas nem traces; não há autenticação nem limite de taxa por origem.

## Testes

| O quê | Como | Observação |
|---|---|---|
| **Regressão offline** (sem modelo, sem rede) | `python agents/run_offline_tests.py` | 39 suítes. Sem `.env`, defina `DATABASE_URL=postgresql://offline:offline@127.0.0.1:9/offline_dummy` (fictícia, nunca conectada). No PowerShell: `$env:DATABASE_URL="postgresql://offline:offline@127.0.0.1:9/offline_dummy"` |
| **API** com o grafo real e agentes falsos | `python -m api.tests.test_api` | 78 verificações, incluindo alertas e agrupamento; precisa do Docker ligado; usa o schema `api_test` do banco de `DATABASE_URL` e o apaga no fim |
| Grafo isolado | `python -m agents.orchestration.tests.test_graph` | segundos |
| Suítes com **LLM real** (Triage e Reporting) | em `agents/{triage,reporting}/tests/` (`test_llm`, `test_agent_loop`, `test_scenarios`) | fora da regressão; usam o NIM e exigem `.env` |
| Frontend | `cd frontend/react && npm run build` | só o build é verificado; não há testes automatizados do frontend |

## Decisões de design e limitações conhecidas

**Decisões:**
- Roteamento em código, não em LLM.
- Agentes sem diálogo entre si: comunicam-se pelo estado compartilhado.
- *Skills* em vez de prompts monolíticos.
- Só o NVIDIA NIM como provedor de LLM.
- Mensagens do chat são síncronas: o grafo é reexecutado a cada mensagem, e a conversa salva no banco é a única memória.
- Alertas são assíncronos (`202` e investigação em segundo plano), porque uma investigação leva minutos e quem envia o alerta não deve esperar. O alerta é convertido em texto e reaproveita o mesmo grafo.
- Alertas parecidos são agrupados antes de chegar aos agentes (regra simples, em memória), para não disparar uma investigação por alerta repetido.
- Refatoração protegida por *snapshots* das requisições ao modelo e redação de segredos em erros e logs.

**Limitações:**
- Qualidade semântica não demonstrada em amostra independente; os casos de desenvolvimento são post-mortems do próprio corpus, reescritos (medem a recuperação de um incidente conhecido, não generalização).
- Hipóteses principais muitas vezes parciais frente à cadeia causal; parte das citações-chave nunca é recuperada.
- Variabilidade entre execuções, inclusive no Triage e na primeira rodada de pesquisa.
- Corpus único, em inglês (212 post-mortems).
- Latência de segundos a minutos com o NIM; frontend sem testes automatizados.
- Alertas: o sistema de alertas é uma simulação, sem integração com ferramentas reais, sem autenticação nem limite de taxa por origem, e o alerta não traz logs, métricas ou traces. Em uma enxurrada de alertas distintos, cada um dispara uma investigação (não há fila nem limite de concorrência).
- A redação de segredos reconhece só as formas e chaves conhecidas; erros fora da execução do grafo (por exemplo, falha de banco ao salvar) seguem o tratamento padrão do FastAPI.

## Documentação

O índice completo está em [`docs/README.md`](docs/README.md). Os mais usados:

| Tema | Onde |
|---|---|
| **Manual do Usuário** (PDF) | [docs/Manuais/Manual_do_Usuario.pdf](docs/Manuais/Manual_do_Usuario.pdf) |
| **Manual Técnico** (PDF) | [docs/Manuais/Manual_Tecnico.pdf](docs/Manuais/Manual_Tecnico.pdf) |
| Índice da documentação | [docs/README.md](docs/README.md) |
| API e interface | [api/README.md](api/README.md) |
| Sistema de alertas (demonstração) | [alert_system/README.md](alert_system/README.md) |
| Ingestão dos dados (fluxo completo) | [datasets/danluu-ingestion/README.md](datasets/danluu-ingestion/README.md) |
| Grafo e orquestração | [agents/orchestration/README.md](agents/orchestration/README.md) |
| Avaliação e refinamentos (E7) | [docs/E7_Evaluation_and_Refinement/](docs/E7_Evaluation_and_Refinement/) |
| Apresentação final (E8) | [docs/E8_Apresentaçao_final/](docs/E8_Apresenta%C3%A7ao_final/) |
