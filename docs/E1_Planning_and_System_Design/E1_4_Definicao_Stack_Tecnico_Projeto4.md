# E1.4 — Definição do Stack Técnico 

## 1. Contexto

Este documento define o stack do MVP do Incident Copilot. A base de conhecimento do RAG é formada pelos post-mortems públicos do catálogo da danluu: **212 documentos**, divididos em **2.387 chunks**.

## 2. Resumo das decisões

| Área | Decisão |
|---|---|
| Linguagem | **Python** no backend e **JavaScript** na interface |
| Orquestração | **LangGraph**, com 4 agentes: Triagem, Pesquisa RAG, Diagnóstico e Relatório |
| LLM | **`nvidia/nemotron-3.5-super-vl-120b-a12b`**, pelo serviço **NVIDIA NIM** |
| Chunking | Por **parágrafos e títulos**, com no máximo 450 tokens por chunk |
| Embeddings | **`Qwen3-Embedding-0.6B`**, 1024 dimensões, executado localmente |
| Armazenamento | **PostgreSQL + pgvector**, para a base de conhecimento e para as conversas |
| Recuperação | Busca semântica em duas etapas: primeiro os incidentes parecidos, depois os trechos dentro deles |
| API | **FastAPI + Pydantic** |
| Interface | **React + Vite**, em formato de chat |
| Ambiente | Banco de dados em **Docker**; API e interface executadas na própria máquina |

## 3. Orquestração: LangGraph versus CrewAI

**Decisão:** adotar **LangGraph**, principalmente pela **clareza para representar o processo de investigação**. No Incident Copilot, o caminho depende do que cada agente encontra: a Triagem pode pedir informações ao usuário, avisar que o problema já está em investigação ou seguir para a Pesquisa RAG; o Diagnóstico pode pedir uma nova busca, fazer perguntas ou seguir para o Relatório. No LangGraph, cada etapa é desenhada como um nó e cada decisão como um caminho entre os nós, o que corresponde diretamente a esse fluxo.

O CrewAI também atenderia a esses requisitos, mas é mais centrado em equipes de agentes e tarefas. **Como nosso fluxo tem caminhos bem definidos, o LangGraph é a opção mais adequada.**

| Critério | LangGraph |
|---|---|
| Fluxos definidos | Grafos de nós e arestas, inclusive condicionais |
| Repetição controlada | Loop explícito no grafo, com limite de rodadas |
| Agentes especializados | Cada agente é encapsulado em um nó |
| Adequação à arquitetura | Correspondência direta com o fluxo |

Para evitar ciclos sem fim, há no máximo **3 rodadas de pesquisa** e **3 respostas do usuário** por investigação.

**Memória da conversa:** o grafo não guarda nada entre uma mensagem e outra. A conversa fica salva no PostgreSQL e, a cada nova mensagem, o grafo é executado desde o início com tudo o que o usuário já escreveu.

## 4. Estratégia de chunking

Os post-mortems vêm de sites diferentes e não seguem uma estrutura fixa. Por isso, o chunking usa o que todos têm em comum, os parágrafos, e aproveita os títulos quando existem:

- O **primeiro chunk** de cada documento é o resumo do catálogo da danluu, que ajuda a busca a encontrar o documento certo.
- Parágrafos seguidos são juntados até no máximo **450 tokens**, para não cortar uma ideia no meio.
- Um **título** inicia um novo chunk. Se a seção não couber em um só, o título é repetido nos seguintes.
- Cada chunk de texto começa com um **cabeçalho** com a empresa, o título e a categoria, para carregar o contexto de onde veio.
- Só quando um parágrafo sozinho não cabe, ele é dividido no fim de uma frase, com **overlap de até 60 tokens**.

## 5. Estratégia de embedding

O modelo escolhido é o **`Qwen/Qwen3-Embedding-0.6B`**, pelos seguintes motivos:

- Nos testes de busca, foi o que mais encontrou o incidente certo, inclusive com perguntas em português sobre documentos em inglês.
- É executado localmente, sem custo por uso e sem chave de API.

Ele gera vetores de **1024 dimensões**. O mesmo modelo é usado nos documentos e nas consultas; as consultas recebem ainda uma instrução curta que descreve a tarefa de busca.

## 6. Modelo de dados

Um único banco PostgreSQL guarda a base de conhecimento e as conversas.

### 6.1 Base de conhecimento (pgvector)

```text
post_mortems (1) ─── (N) chunk
```

**`post_mortems`**: uma linha por documento.

| Campo | Tipo | Descrição |
|---|---|---|
| `post_mortem_id` | TEXT, PK | Identificador, como `DAN-011` |
| `dataset` | TEXT | Origem do documento |
| `company` | TEXT | Empresa |
| `title` | TEXT | Título |
| `source_url` | TEXT | Link da fonte |
| `category` | TEXT | Categoria no catálogo |
| `incident_date` | DATE, opcional | Data do incidente (vazia, porque a danluu não traz esse campo) |

**`chunk`**: uma linha por trecho de texto.

| Campo | Tipo | Descrição |
|---|---|---|
| `chunk_id` | TEXT, PK | Identificador, como `DAN-011-001` |
| `post_mortem_id` | TEXT, FK | Documento de origem |
| `chunk_type` | TEXT | `summary` (resumo) ou `text` (trecho) |
| `content` | TEXT | Texto do trecho |
| `embedding` | VECTOR(1024) | Vetor do trecho |

A busca compara a consulta com todos os vetores. Com 2.387 chunks, não é necessário um índice vetorial.

### 6.2 Conversas

```text
incidents (1) ─── (N) messages
```

**`incidents`**: uma linha por conversa.

| Campo | Tipo | Descrição |
|---|---|---|
| `incident_id` | TEXT, PK | Identificador, como `INC-1a2b3c4d` |
| `title` | TEXT | Título mostrado na lista |
| `status` | TEXT | Tipo da última resposta: `diagnosis`, `inconclusive`, `questions` ou `related_incident`; nos alertas, também `investigating` e `failed` |
| `affected_service` | TEXT, opcional | Serviço afetado, identificado pela Triagem |
| `created_at`, `updated_at` | TIMESTAMPTZ | Datas de criação e atualização |

**`messages`**: uma linha por mensagem.

| Campo | Tipo | Descrição |
|---|---|---|
| `message_id` | BIGINT, PK | Identificador, que também dá a ordem da conversa |
| `incident_id` | TEXT, FK | Conversa a que pertence |
| `role` | TEXT | `user` ou `assistant` |
| `content` | TEXT | Texto da mensagem |
| `report` | JSONB | Relatório estruturado da resposta |
| `seconds` | DOUBLE PRECISION | Tempo da resposta |
| `agent_log` | JSONB | O que cada agente fez e o que falhou |

Os três últimos campos são preenchidos só nas respostas do sistema.

## 7. Estrutura da API

### 7.1 Papel da API e organização em camadas

A API, em **FastAPI + Pydantic**, é a porta de entrada do sistema: recebe as mensagens, valida a entrada, executa o grafo dos agentes e salva a conversa. **A API não tem lógica de investigação**: as chamadas ao LLM, a busca no pgvector e as decisões do fluxo ficam nos agentes.

Os endpoints só tratam da entrada e da saída HTTP e chamam o serviço, que por sua vez chama os agentes e o banco:

```text
endpoints → services → agents / db
```

### 7.2 Estrutura de pastas

```text
api/
  main.py          # cria a aplicação FastAPI e libera o acesso da interface
  errors.py        # erros da API e a resposta HTTP de cada um
  endpoints/       # rotas (somente entrada e saída HTTP)
  schemas/         # classes Pydantic de entrada e saída
  services/        # o que a API faz com cada mensagem
  db/              # tabelas e acesso às conversas
agents/            # grafo LangGraph e os 4 agentes
rag/               # busca no pgvector
datasets/          # coleta, limpeza, chunking e carga dos dados
frontend/react/    # interface
alert_system/      # simulação de uma ferramenta de monitoramento que envia alertas
```

### 7.3 Endpoints

Todos sob o prefixo `/api/v1`.

| Método | Rota | Função | Resposta |
|---|---|---|---|
| `POST` | `/incidents` | Cria uma investigação com a primeira mensagem | `201` |
| `POST` | `/incidents/alert` | Recebe um alerta estruturado e o investiga em segundo plano | `202` |
| `POST` | `/incidents/{incident_id}` | Envia uma nova mensagem na mesma conversa | `200` / `404` |
| `GET` | `/incidents` | Lista as conversas salvas | `200` |
| `GET` | `/incidents/{incident_id}` | Mostra uma conversa completa | `200` / `404` |
| `PATCH` | `/incidents/{incident_id}` | Renomeia uma conversa | `204` / `404` |
| `DELETE` | `/incidents/{incident_id}` | Exclui uma conversa | `204` / `404` |
| `GET` | `/health` | Verifica se a API está no ar | `200` |

Os `POST` de mensagem respondem quando a investigação termina, com o relatório, as perguntas ou o aviso de investigação já existente. O `POST` de alerta responde na hora com `202` e o `incident_id`; o incidente fica com o status `investigating` e passa a `diagnosis`, `inconclusive`, `questions` ou `related_incident` (ou `failed`) quando a investigação termina em segundo plano. A interface atualiza a lista a cada 5 segundos.

### 7.4 Validações

- **Entrada:** a mensagem tem de 1 a 5.000 caracteres e o título, de 1 a 100. Os espaços no começo e no fim são removidos. Entradas inválidas retornam `422`.
- **Falhas:** se a investigação falhar, a API retorna `500` com uma mensagem genérica; o detalhe fica no log do servidor.
- **Alertas repetidos:** alertas com a mesma origem e o mesmo serviço, título parecido e menos de 5 minutos de diferença são agrupados no mesmo incidente, sem nova investigação.
- **Problema já em investigação:** quem faz essa comparação é o Agente de Triagem, com as 20 conversas salvas mais recentes. Quando reconhece o mesmo problema, o sistema avisa o usuário e mostra um botão para abrir essa investigação.

### 7.5 Observabilidade e segurança (MVP)

- **Observabilidade:** o log do servidor mostra, com o `incident_id`, o que cada agente fez, o tempo gasto e as falhas. O mesmo registro é salvo no banco, no campo `agent_log`.
- **Segurança:** as chaves ficam no arquivo `.env`, que não vai para o Git; chaves e senhas conhecidas são ocultadas nos logs; o banco aceita conexões apenas da própria máquina; a API libera o acesso pelo navegador apenas à interface local.
- **Limites do MVP:** não há autenticação de usuários, e o texto dos incidentes é enviado ao LLM no serviço da NVIDIA.

## 8. Conclusão

O stack do MVP usa LangGraph na orquestração de 4 agentes, um LLM no NVIDIA NIM, chunking por parágrafos e títulos, embeddings do `Qwen3-Embedding-0.6B`, PostgreSQL + pgvector no armazenamento, FastAPI na API e React na interface.
