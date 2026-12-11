# E5 — Avaliação integrada das melhorias do RAG (protocolo)

**Data:** 02/12/2026 · **Status:** **executada e decidida** [D]: D é o novo baseline de desenvolvimento. Resultados em
`E5_RAG_Integrated_Evaluation_Results.md`. Este documento descreve o protocolo como foi preparado.
**Antecedentes:** `E5_RAG_Investigation_Closure.md` (decisões dos níveis 1 a 5 e as duas candidatas).

**Marcação:**
- **[V]** verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão.

## 1. Objetivo

Medir as duas candidatas no pipeline completo (Pesquisa com loop de refinamento → Diagnóstico), sozinhas e
combinadas, antes de definir o novo baseline:
- consolidação **10 + 10** na 1ª busca;
- **orçamento dinâmico** do texto dos findings no Diagnóstico.

Esta é a última etapa da investigação do RAG. Depois dela, o trabalho volta às Agent Skills.

## 2. Configurações

| Config. | `--extras` | `--findings-budget` | O que isola |
|---|---|---|---|
| A | 5 | `legacy` | Configuração histórica (o padrão de produção) |
| B | 10 | `legacy` | Só a consolidação |
| C | 5 | `dynamic` | Só a formatação |
| D | 10 | `dynamic` | As duas |

**Padrão de produção durante a avaliação:** os defaults eram históricos (`tools.EXTRA_FROM_LLM = 5`,
`prompts.FINDINGS_BUDGET = "legacy"`); B, C e D foram selecionadas explicitamente, pelas flags de
`run_diagnosis_cases.py` ou pelo driver. **Depois da decisão (02/12), os defaults passaram a ser os de D** (10 e
`"dynamic"`); A é o controle e se seleciona explicitamente.

**Mantido igual em todas** (gravado no manifesto e conferido a cada retomada):
- prompt `legacy` da Pesquisa, sem skills novas;
- modelos, temperaturas (Pesquisa 1,0; Diagnóstico 0) e `max_tokens`;
- tentativas, limites de chamadas, de consultas, de aprofundamento e de findings;
- regras de refinamento (até 3 rodadas);
- limites de 900 e 30.000 caracteres (ponto de partida do orçamento dinâmico);
- arquivo da Triagem congelada e referência causal (hash SHA-256 de cada um).

## 3. Amostra e execução

**Entrada:** a mesma das capturas do 4A.
- `run_diagnosis_cases.py --loop --context-trace text`;
- rodada 1 da Triagem congelada (`triage_scenarios_2026-11-23_2116_ask-trigger_rewrite.json`), sem `--live-triage`;
- os 8 incidentes da referência causal: DAN-211, DAN-164, DAN-121, DAN-197, DAN-018, DAN-125, DAN-104 e DAN-145.

**Plano:** 8 incidentes × 4 configurações × 2 repetições = **64 execuções integradas**.
- **Ordem:** repetição a repetição, caso a caso; as 4 configurações de um caso rodam juntas.
  - A ordem dentro do grupo segue uma linha de um quadrado latino balanceado (Williams): A-B-D-C, B-C-A-D, C-D-B-A,
    D-A-C-B.
  - A linha é (índice do caso + 2 × (repetição − 1)) mod 4. Cada configuração ocupa cada posição 4 vezes.
- **Isolamento:**
  - cada job aplica sua configuração (`apply_rag_config`), confere o valor efetivo lido dos módulos e restaura a
    anterior num `finally`;
  - o valor efetivo é gravado no resultado e em cada registro do trace.
- **Retomada:**
  - por `run id`, sem repetir jobs concluídos;
  - jobs com erro de execução rodam de novo como nova tentativa (`variation` com `a<n>`);
  - um plano ou settings diferentes recusam a retomada;
  - cada sessão grava um trace próprio (`<run id>_s<n>.jsonl`).

**Arquivos:**
- `results/integrated_rag_eval_<data>.manifest.json` e `.jsonl` (versionáveis, como os resultados anteriores);
- `context_traces/integrated_rag_eval_<data>/` (protegido, não versionado).

O prefixo `integrated_rag_eval_` é obrigatório: os scripts do 4B leem `diagnosis_cases_*`.

### Comandos

```bash
# 1. dry-run (sem LLM, sem busca): plano, settings e manifesto de dry-run
multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --dry-run

# 2. execução (CHAMA O LLM; só com autorização). Retomar = repetir o mesmo comando com o mesmo --run-id
multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --run --run-id integrated_rag_eval_<data>

# 3. métricas automáticas (sem LLM)
multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --metrics --run-id integrated_rag_eval_<data>

# 4. material da avaliação cega (sem LLM; no diretório protegido)
multiagent_env/bin/python -I agents/orchestration/experiments/run_integrated_rag_eval.py --build-blind --run-id integrated_rag_eval_<data>
```

`--limit N` executa no máximo N jobs por sessão, para rodar em lotes.

## 4. Métricas

Todas reaproveitam os mecanismos existentes: as capturas do `context_trace`, o avaliador do 4A e o formato cego do
4B.2.

**Pesquisa** (resultado e trace):
- incidente esperado recuperado (4A, acumulado entre rodadas), apresentado (lista do `find_similar_incidents`) e
  aprofundado;
- posição na 1ª lista;
- quantidade de candidatos na 1ª busca;
- chamadas ao modelo, tokens e tempo.

**Contexto** (4A na última rodada e na rodada 1):
- elementos causais completos e parciais; essenciais completos e `required` completos;
- citações entregues inteiras, truncadas e excluídas pelo limite global;
- trechos truncados e findings excluídos pelo limite global;
- caracteres apresentados;
- o orçamento registrado no trace (deve ser o do job).

**Diagnóstico:**
- **Automáticas:**
  - hipóteses, confiança final e do modelo;
  - esperado citado na 1ª hipótese e em qualquer hipótese;
  - `evidence_sufficient`, `next_step` e número de rodadas;
  - tempo.
  - **Tokens:** não disponíveis. O cliente compartilhado devolve só a mensagem, e nada é estimado.
- **Avaliação cega** (formato e rubrica do 4B.2, sem alterar as avaliações anteriores):
  - compatibilidade com a causa histórica;
  - fundamentação nas evidências entregues;
  - compatibilidade com o incidente atual;
  - reconhecimento da incerteza;
  - afirmações sem sustentação.
  - Cada dimensão é avaliada para a hipótese principal e para o conjunto.
  - Um item por execução, em ordem embaralhada fixada pelo `run id`, sem a configuração; a chave fica em arquivo
    separado.

**Agregação:**
- as repetições são combinadas por caso × configuração: médias, com booleanos como frações;
- estabilidade: se as 2 repetições concordam em `next_step`, aprofundamento do esperado e citação na 1ª hipótese;
- as 64 execuções **não** são observações independentes: a unidade é o caso (8).

## 5. Comparações e critérios de decisão [D]

| Par | Efeito |
|---|---|
| A × B | consolidação |
| A × C | formatação |
| B × D | formatação com a nova consolidação |
| C × D | consolidação com a nova formatação |
| A × D | combinado |

**Leitura por métrica:** em quantos dos 8 casos melhora, empata ou piora (pela direção da métrica), e a diferença
média. Métricas descritivas (caracteres, candidatos, rodadas) não têm direção.

**Regras:**
1. **Recuperação ou cobertura maiores não provam diagnóstico melhor.** A decisão se apoia na avaliação cega e nas
   métricas do Diagnóstico; recuperação e cobertura explicam o mecanismo.
2. **Uma candidata só é mantida** se não piorar a avaliação cega na maioria dos casos e o ganho aparecer em vários
   casos, não em um só (como o DAN-121 r1 no 4B.2).
3. **Regressões, custo e estabilidade contam.** São regressões: perder o esperado, citar com confiança alta algo sem
   sustentação, `next_step` pior. O custo é medido em tokens e tempo da Pesquisa, caracteres e rodadas.
4. **Se B e C forem sustentadas isoladamente, D precisa confirmar** que a combinação não anula nenhuma delas
   (B × D, C × D).
5. **O novo baseline só é decidido depois da análise.** Uma candidata não sustentada é revertida voltando a
   constante (já é o default).

## 6. Proteção contra chamadas não autorizadas [V]

**Regressão offline:** `agents/run_offline_tests.py` roda cada suíte num processo próprio, sob
`agents/shared/offline_guard.py`.
- A proteção bloqueia qualquer conexão de rede fora da máquina, independentemente do `.env`, antes de sair qualquer
  byte.
- A suíte falha (código 3) mesmo que o teste capture a exceção.
- **Ficam fora da regressão offline:** as cinco suítes de integração real (`triage.tests.test_llm`,
  `triage.tests.test_agent_loop`, `triage.tests.test_scenarios`, `reporting.tests.test_agent_loop`,
  `reporting.tests.test_scenarios`).
- O dry-run e todos os testes desta etapa rodaram sob a proteção. Resultado da regressão: 42 de 42 suítes, sem
  nenhuma tentativa de conexão externa.

## 7. Testes e dry-run [V]

**Testes:**
- `test_integrated_rag_eval.py` (34): as flags; as 4 configurações; o plano dos 64 jobs e o balanceamento; o
  isolamento (os agentes falsos registram o valor em vigor a cada chamada); o registro em resultados e traces; a
  retomada com erro e nova tentativa; as recusas; agregação e comparações; métricas e material cego sobre uma
  captura real do 4A.
- `test_findings_budget_4b1_reproduction.py` (10): `legacy` = A e `dynamic` = C nas 10 rodadas; benchmarks
  históricos com seus parâmetros.
- `test_offline_guard.py` (14).
- `test_consolidation_10_10.py` (13) e `test_findings_budget.py` (19).

**Dry-run:** `results/integrated_rag_eval_dryrun_manifest_2026-12-02.json`.
- 64 jobs, cada configuração 4 vezes em cada posição;
- configurações aplicadas e restauradas (default 5 / `legacy`);
- `jobs_sha256` `0ff4724a…` e `settings_sha256` `eab7afbd…`.
