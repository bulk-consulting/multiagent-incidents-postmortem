# E5 — Encerramento da investigação do RAG

**Data:** 02/12/2026 · **Status:** **encerrada** [D]. Este documento consolida as decisões dos níveis 1 a 5 e
registra as duas candidatas implementadas. **A avaliação integrada decidiu adotar D (as duas candidatas) como baseline
de desenvolvimento**; resultados em `E5_RAG_Integrated_Evaluation_Results.md`, protocolo em
`E5_RAG_Integrated_Evaluation_Protocol.md`. As seções 1 a 4 abaixo descrevem o estado antes dessa decisão.

**Marcação:**
- **[V]** verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão.

> **Estado antes da avaliação integrada: as duas mudanças eram candidatas, não melhorias validadas.** Cada uma foi medida isoladamente,
> offline ou em replay, com amostras pequenas e referência causal preliminar. Nenhuma tinha sido avaliada no sistema
> completo; isso foi feito na avaliação integrada (seção 5). **Atualização (02/12): os defaults passaram a ser os de D**
> (`EXTRA_FROM_LLM = 10`, `FINDINGS_BUDGET = "dynamic"`); os históricos (A) são o controle e se selecionam
> explicitamente.

## 1. Decisões por nível

| Nível | O que mediu | Documento | Decisão |
|---|---|---|---|
| 1–2 | Recuperação e consolidação dos candidatos da 1ª busca | `E5_RAG_Retrieval_Benchmark_Results_2026-12-01.md` | **10 + 10 candidata**: a consolidação 10 + 5 perde 13 de 305 recuperados |
| — | Instrumentação do contexto entregue aos agentes | `E5_RAG_Context_Smoke_Test_Results_2026-12-01.md` | Encerrada; base dos níveis seguintes |
| 4A | Cobertura das evidências causais (8 incidentes, 10 rodadas) | `E5_RAG_Causal_Evidence_Benchmark_4A.md` | Diagnóstico do problema: 33 citações cortadas inteiras pelo limite de 900 |
| 4B.1 | Formatação: A (atual), B (2.000 por trecho), C (sobra até 30.000) | `E5_RAG_Context_Formatting_Benchmark_4B1.md` | **C candidata**; **B não adotada** (exclui findings, regressões) |
| 4B.2 | A × C no Diagnóstico real (60 avaliações cegas) | `E5_RAG_Context_Formatting_Diagnosis_4B2.md` | Ganho de C **exploratório**, sem melhoria robusta da acurácia |
| 4B.3 | Seleção D (MMR) contra C | `E5_RAG_Evidence_Selection_Benchmark_4B3.md` | **D não adotada** |
| 3 / 3a | Representação dos candidatos (300 caracteres do melhor chunk) | `E5_RAG_Candidate_Representation_Level3a_Results.md` | **Não adotada**: +68% a +101% de lista, 2 citações visíveis; 3b não executado |
| 5 | Instrução geral de comparação na decisão de aprofundar | `E5_RAG_Selection_Replay_Level5_Results.md` | **Não adotada**: 7 → 6 esperados selecionados, +7,1% de tokens |

**Candidatas implementadas, com os defaults históricos mantidos** (seção 2):
- consolidação **10 + 10** na 1ª chamada de `find_similar_incidents`;
- **orçamento dinâmico** do texto dos findings no Diagnóstico (variante C do 4B.1).

**Não adotadas** (não implementadas):
- limite fixo de 2.000 caracteres por trecho (4B.1 B);
- seleção MMR, como testada (4B.3 D e D_fill);
- enriquecimento dos candidatos com 300 caracteres (nível 3 B);
- instrução de comparação do nível 5 (B).

**Problemas que continuam abertos** [A]:
- **DAN-125:** não recuperado.
- **DAN-211:** o chunk 016 é descartado antes da formatação.
- **DAN-197 na rodada 2 da Triagem:** falha de seleção em 2 de 3 capturas. Nenhuma variante testada a corrige.

Esses três casos ficam fora desta etapa.

## 2. Candidatas implementadas [V]

**Defaults na época:** depois da aprovação preliminar, os defaults eram os históricos (`EXTRA_FROM_LLM = 5`,
`FINDINGS_BUDGET = "legacy"`) e as candidatas eram selecionadas explicitamente. **Hoje o default é D e o controle A é
que se seleciona explicitamente** (seção 5.1). Forma de selecionar a configuração:
- `run_diagnosis_cases.py --extras 10 --findings-budget dynamic`;
- ou as duas constantes, ou `budget="dynamic"` nas funções.

Na primeira versão desta etapa, os defaults tinham sido trocados para 10 e `dynamic`; isso foi revertido.

### 2.1 Consolidação 10 + 10

**Arquivo:** `agents/research/tools.py`, constante `EXTRA_FROM_LLM` (default 10 desde a decisão de 02/12; o controle histórico A é 5).
- Com 10, a 1ª chamada passa de 10 + 5 para 10 + 10: os 10 candidatos da descrição e até 10 novos das consultas do
  LLM.
- **Não mudam:**
  - os 10 da descrição e a ordem deles;
  - `MAX_QUERIES_PER_CALL` (2) e `N_DOCS_PER_QUERY` (10);
  - deduplicação, scores e ordenação dos extras;
  - as chamadas seguintes, o refinamento (`N_REFINEMENT_CANDIDATES`, 10) e os limites de aprofundamento (3 por
    chamada, 8 findings).
- **Configuração histórica (controle A):** `tools.EXTRA_FROM_LLM = 5`, selecionada explicitamente.
- A biblioteca do benchmark (`rag_benchmark_lib.py`) mantém o 5 histórico, para os resultados dos níveis 1 e 2
  continuarem reprodutíveis.

### 2.2 Orçamento dinâmico do Diagnosis

**Arquivo:** `agents/diagnosis/prompts.py`, `FINDINGS_BUDGET` (default `"dynamic"` desde a decisão de 02/12; o controle histórico A é `"legacy"`).
- O código de produção não depende dos scripts do benchmark.
- `findings_text(findings, budget=None)` e `findings_text_trace(..., budget=None)` aceitam `"dynamic"` ou
  `"legacy"`; outro valor gera `ValueError`.

**Como funciona:**
1. Monta a representação legacy: os mesmos findings, na mesma ordem, com os cortes de 900 caracteres.
2. A sobra até 30.000 caracteres **renderizados** (com separadores e nota) é distribuída entre os trechos cortados.
   - A distribuição é determinística: passadas iguais na ordem de renderização.
   - Se o corte na fronteira de palavra ultrapassar o total, a concessão é reduzida à metade.
   - Um trecho que não cabe nem com 1 caractere fica congelado.

**Não mudam:**
- findings apresentados e a ordem deles;
- chunks escolhidos;
- limites do resumo (600) e do `why` (300);
- trechos que já cabiam em 900 caracteres.

**Caso de fronteira (documentado no código):**
- A regra legacy soma só os blocos, sem os separadores e a nota. O texto legacy pode, portanto, passar de 30.000 por
  alguns caracteres.
- No modo dinâmico, o limite prevalece: os últimos findings apresentados passam para a nota até o texto caber.
- Isso **não ocorreu** nas 10 rodadas congeladas do 4B.1 (o maior texto legacy tinha 25.625 caracteres).
- O teste constrói o caso de propósito: blocos com 29.998 caracteres e texto legacy acima de 30.000.

**Controle experimental:**
- `legacy` reproduz o texto histórico byte a byte (o controle A; era o default na época).
- Os runners dos benchmarks 4B.1, 4B.2 e 4B.3 fixam `legacy` (em `causal_format_4b1.py`), porque as capturas foram
  feitas com ele.

### 2.3 Reprodução offline da variante C [V]

O texto de produção foi comparado aos textos A e C do 4B.1 nas 10 rodadas congeladas. A verificação está versionada em
`agents/orchestration/tests/test_findings_budget_4b1_reproduction.py`; usa os traces `text` locais e o banco só para
leitura, e pula sem eles. Resultado:
- **dynamic = C** nas 10 rodadas (SHA-256 idêntico);
- **legacy = A** nas 10 rodadas;
- a captura do Diagnosis registra o mesmo texto.

| Caso | Rodada | Legacy (caracteres) | Dynamic |
|---|---|---|---|
| DAN-211 | 1 | 17.873 | 24.696 |
| DAN-125 | 1 | 14.640 | 15.940 |
| DAN-164 | 1 | 17.914 | 27.174 |
| DAN-121 | 1 | 16.359 | 25.524 |
| DAN-121 | 2 | 25.301 | 30.000 |
| DAN-197 | 1 | 8.147 | 9.354 |
| DAN-018 | 1 | 17.256 | 22.891 |
| DAN-018 | 2 | 25.625 | 29.997 |
| DAN-104 | 1 | 18.838 | 27.381 |
| DAN-145 | 1 | 17.302 | 22.543 |

**Divergências:** nenhuma no texto. A única diferença de comportamento em relação ao script do benchmark é o caso de
fronteira (2.2), que o benchmark não tratava e que não ocorre nessas rodadas.

## 3. Testes [V]

| Teste | O que comprova |
|---|---|
| `agents/research/tests/test_consolidation_10_10.py` (13) | Default 10 + 5; com 10: 20 candidatos, os 10 da descrição primeiro, a configuração histórica = os 15 primeiros da nova, deduplicação com a maior similaridade, ordenação, 3ª consulta descartada, scores, corte registrado com limite 10; chamadas seguintes e refinamento iguais com 5 ou 10; limites de aprofundamento |
| `agents/diagnosis/tests/test_findings_budget.py` (19) | Default `legacy`; com `dynamic`: mesmos findings, ordem, resumos e `why`, cada trecho começa com o texto legacy, ≤ 30.000 renderizados, determinismo, captura coerente, passadas iguais, caso de fronteira; legacy inalterado; orçamento desconhecido |
| `agents/orchestration/tests/test_findings_budget_4b1_reproduction.py` (10) | `legacy` = A e `dynamic` = C nas 10 rodadas; os benchmarks históricos mantêm seus parâmetros (4B.1/4B.2/4B.3 fixam `legacy`; a cópia do benchmark de recuperação mantém 10 + 5) |
| `agents/orchestration/tests/test_rag_benchmark.py` | Biblioteca do benchmark = ferramenta com 5 (default) e com 10 |
| Testes originais do Pesquisa e do Diagnosis | Na época testavam os defaults históricos. Em 02/12 (decisão de D) os que dependem do texto histórico passaram a fixar o controle A explicitamente (ver `E5_RAG_Integrated_Evaluation_Results.md`, seção 5) |

## 4. Chamadas não autorizadas ao LLM na regressão de 02/12 [V]

**O que aconteceu:**
- Na primeira regressão desta etapa, três suítes de **integração real** rodaram junto com as offline. Cada uma rodou
  **2 vezes**: na regressão em lote e numa conferência logo depois.
  - `agents.triage.tests.test_llm`: 1 chamada por execução (uma pergunta fixa sobre o que é um incidente).
  - `agents.triage.tests.test_agent_loop`: o agente da Triagem com uma mensagem fixa de exemplo (login com erro 500
    depois de um deploy); pela docstring, 2 a 3 chamadas por execução.
  - `agents.reporting.tests.test_agent_loop`: o agente de Relatório com a fixture padrão; a execução observada
    registrou 1 tentativa.
- **Duas suítes descobertas depois, pela própria proteção:** `agents.triage.tests.test_scenarios` (6 cenários) e
  `agents.reporting.tests.test_scenarios` (5 cenários).
  - Também chamam o modelo real; não têm cliente falso.
  - Na primeira regressão, rodaram **1 vez cada** e "passaram" (12/12 e 28/28), o que só é possível com chamadas
    reais.
  - A segunda regressão, sob a proteção, bloqueou as tentativas (5 e 6 conexões ao endpoint, nenhuma completada).
- **Dados enviados:** só as entradas **sintéticas** fixas dessas suítes (mensagens de exemplo e fixtures). Nenhum dado de incidente real do corpus ou
  dos experimentos.
- **Quantidade efetiva:** a quantidade exata de chamadas e os tokens **não estão disponíveis**. O cliente compartilhado
  não devolve o uso de tokens, e as suítes não registram as chamadas. Os números acima vêm das docstrings e da
  saída observada; não são uma medição.

**Essas execuções não contam como testes offline.**

**Causa:**
- A regressão usava `NVIDIA_API_KEY=offline-test` no ambiente.
- Os clientes, porém, leem a chave e o endpoint direto do `.env` (`dotenv_values` na Triagem e no Pesquisa), então a
  variável não tinha efeito.

**Proteção adotada:**
- **`agents/shared/offline_guard.py`:** bloqueia no nível de socket qualquer conexão fora da máquina, o que inclui DNS
  e o endpoint do LLM, independentemente do `.env`.
  - A exceção não é um `OSError`: os loops de retry dos clientes não a capturam, e o teste para na primeira
    tentativa.
  - Toda tentativa fica registrada. A suíte falha (código 3) mesmo que o teste capture a exceção, inclusive quando
    importa a proteção.
  - Loopback e Unix sockets continuam permitidos, para o banco local.
- **`agents/run_offline_tests.py`:** a regressão offline. Roda cada suíte num processo próprio sob a proteção e
  exclui as cinco suítes de integração real.
- **`agents/shared/tests/test_offline_guard.py`:** usa só endereços de documentação não roteáveis, para que uma
  falha da proteção nunca chegue ao LLM. Cobre httpx, requests, o cliente compartilhado e o ChatNVIDIA.
- **Clientes falsos:** os testes do Pesquisa, do Diagnosis e da orquestração já os usam.
- **Triagem e Relatório:** os testes desses agentes não foram alterados. As cinco suítes reais seguem como estão e rodam
  só de propósito, com autorização.
- **Hugging Face offline:** a proteção liga `HF_HUB_OFFLINE` e `TRANSFORMERS_OFFLINE`. O modelo de embeddings está no
  cache local; sem isso, o teste do 4B.3 tentava verificar a versão em `huggingface.co`. Era uma consulta ao hub,
  não ao LLM.
- **Resultado:** regressão offline protegida com 42 de 42 suítes aprovadas, sem tentativas de conexão externa.
- **Limitação:** bibliotecas em C que abrem sockets próprios (libpq) não passam pela proteção; elas só alcançam o
  banco local configurado.

## 5. Avaliação integrada [D]

Executada em 02/12/2026 e revisada externamente: 64 execuções (8 casos × 4 configurações × 2 repetições). Detalhes,
números e limitações em `E5_RAG_Integrated_Evaluation_Results.md`.

**Decisão: adotar D como baseline de desenvolvimento**, e **encerrar a investigação do RAG sem novos experimentos**.
- **D** = `EXTRA_FROM_LLM = 10` + `FINDINGS_BUDGET = "dynamic"`. **A** (5 + `legacy`) fica como controle experimental;
  B e C não são priorizadas.
- **Avaliação cega:** nota principal 7,44 em D contra 6,75 em A; conjunto 6,00 contra 5,75. B (6,63) e C (6,56) não
  superam A.
- **Custo:** o Pesquisa de D gasta **+47,2% de tokens** (180.237 contra 122.483), concentrado em DAN-018 e DAN-197. Sem
  esses dois casos, os custos são iguais.
- **Regressão no DAN-018:** o esperado deixa de ser aprofundado em 1 das 2 repetições e, na outra, é excluído pelo
  limite global de 30.000 caracteres (elementos causais completos: 4 em A, 0 em D).
- **Limitações:** 8 incidentes já usados, 2 repetições, um juiz de IA, sem generalização; 63,6% do ganho da nota
  principal vem do DAN-121; sem tokens do Diagnóstico; latência confundida por HTTP 429.
- **Fora desta etapa:** DAN-125, DAN-211 e DAN-197 na rodada 2 da Triagem.

### 5.1 Defaults e reprodutibilidade [V]

- `agents/research/tools.py`: `EXTRA_FROM_LLM = 10`. `agents/diagnosis/prompts.py`: `FINDINGS_BUDGET = "dynamic"`.
- O controle A continua selecionável (`--extras 5 --findings-budget legacy`, as constantes, ou `budget="legacy"`).
- Os benchmarks históricos continuam reproduzíveis: 4B.1, 4B.2 e 4B.3 fixam `legacy` (em `causal_format_4b1.py`) e a
  biblioteca do benchmark de recuperação mantém o 5.
- As Agent Skills voltam a ser a próxima etapa; elas usam D como controle (plano principal, seção 12).
