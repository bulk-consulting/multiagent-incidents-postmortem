# E5 — Avaliação integrada do RAG: resultados e decisão do baseline

**Data:** 02/12/2026 · **Status:** concluída; **decisão: adotar D como baseline de desenvolvimento**.
**Protocolo:** `E5_RAG_Integrated_Evaluation_Protocol.md` · **Encerramento da investigação:** `E5_RAG_Investigation_Closure.md`
**Fonte dos números:** `agents/orchestration/experiments/results/integrated_rag_eval_final_summary.json` (revisão externa do ChatGPT sobre os arquivos do run
`integrated_rag_eval_2026-12-02`). **Notas cegas congeladas:** `agents/orchestration/experiments/results/integrated_blind_scores_frozen.json`
(SHA-256 `2e75b379…`, o mesmo do resumo). Os dois arquivos foram movidos da raiz para `results/` em 02/12/2026, sem
alteração do conteúdo. Reprodução em clone limpo: `E5_Reproduction_Clean_Clone.md`.

**Marcação:**
- **[V]** verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão.

> **Alcance.** É uma decisão de **baseline de desenvolvimento**, não uma validação independente. A amostra são os 8
> incidentes já usados nos níveis anteriores, com 2 repetições, e uma avaliação cega feita por um único juiz de IA.
> Não há afirmação de generalização nem de significância estatística.

## 1. Decisão [D]

| Item | Valor |
|---|---|
| **Baseline de desenvolvimento** | **D**: `EXTRA_FROM_LLM = 10` (consolidação 10 + 10) e `FINDINGS_BUDGET = "dynamic"` |
| **Controle histórico** | **A**: `EXTRA_FROM_LLM = 5` e `FINDINGS_BUDGET = "legacy"`; continua selecionável |
| Não priorizadas | B (só 10 + 10) e C (só orçamento dinâmico) |
| Novos experimentos de RAG | **nenhum**. A investigação do RAG está encerrada |

Os defaults do código passaram a ser os de D (seção 5). Os riscos da seção 4 seguem acompanhados na avaliação das
skills.

## 2. Execução [V]

- 64 execuções: 8 incidentes × 4 configurações (A, B, C, D) × 2 repetições; Pesquisa com laço de refinamento, depois
  Diagnóstico.
- Mantidos iguais em todas: prompt `legacy` da Pesquisa (sem skills), modelos, temperaturas, limites e regras de
  refinamento.
- Integridade conferida na revisão: CRC do pacote, hashes do manifesto (jobs e settings), 64 de 64 execuções
  pareadas com as respostas e os tamanhos de contexto da avaliação cega.
- **Não reauditados** na revisão: os arquivos de trace completos (as métricas de cobertura vieram do runner; os
  comprimentos finais foram conferidos contra o pacote cego).

## 3. Resultados [A]

Somas das 16 execuções de cada configuração; médias da avaliação cega por execução (nota principal e do conjunto).

| | A (controle) | B (10 + 10) | C (dinâmico) | **D (baseline)** |
|---|---|---|---|---|
| **Cega: nota da hipótese principal** | 6,75 | 6,63 | 6,56 | **7,44** |
| **Cega: nota do conjunto** | 5,75 | 5,56 | 5,44 | **6,00** |
| Compatível com a causa histórica (principal = 2) | 3 | 3 | 3 | **6** |
| Fundamentação nas evidências (principal = 2) | 4 | 4 | 2 | **6** |
| Conjunto com afirmações sem sustentação no nível 2 (maior é pior) | 12 | 11 | 14 | 11 |
| Esperado apresentado / aprofundado (Pesquisa) | 14 / 14 | 15 / 15 | 15 / 14 | 15 / 14 |
| Candidatos na 1ª busca | 240 | 303 | 240 | 302 |
| Elementos causais completos (última rodada) | 36 | 39 | 61 | **69** |
| Elementos essenciais / `required` completos | 15 / 11 | 14 / 11 | 21 / 17 | **26 / 22** |
| Citações entregues inteiras | 87 | 93 | 148 | **152** |
| Caracteres médios do contexto final | 17.650 | 19.293 | 25.215 | 23.317 |
| Chamadas ao modelo (Pesquisa) | 42 | 47 | 45 | 51 |
| **Tokens do Pesquisa** | **122.483** | 156.513 | 139.175 | **180.237** |
| Tokens do Pesquisa sem DAN-018 e DAN-197 | 71.774 | 99.011 | 82.014 | 71.397 |
| Estabilidade do `next_step` entre repetições (de 8) | 8 | 7 | 7 | 7 |

**Leitura [A]:**
- **A avaliação cega favorece D**: A × D, nota principal +0,69 (4 casos melhores, 4 empates, 0 piores); conjunto +0,25
  (4 melhores, 1 empate, 3 piores). B e C isolados não melhoraram em relação a A (B × A e C × A ficam entre −0,3 e
  −0,1).
- **A cobertura causal sobe mais com o orçamento dinâmico** (C e D), como o 4B.1 previa. Em A × D, os elementos
  completos melhoram em 7 dos 8 casos.
- As afirmações sem sustentação (maior é pior) não pioram em D: 11 de 16 no nível 2 do conjunto contra 12 em A; na hipótese
  principal a média é 0,63 contra 0,75.
- **Recuperação e cobertura não bastam para decidir** (regra 1 do protocolo); o peso da decisão está na avaliação
  cega e nas regressões abaixo.
- A diferença entre D e as outras três é grande o bastante para o protocolo (regras 2 e 4) apontar D, mas depende
  muito de um caso (seção 4).

## 4. Custo, regressão e limitações

### 4.1 Aumento de 47,2% dos tokens do Pesquisa [V]

- **D gasta 180.237 tokens contra 122.483 de A: +57.754, ou +47,15%.** O Diagnóstico não registra tokens (o cliente
  compartilhado não devolve o uso), então o custo total do pipeline não é conhecido.
- O aumento está concentrado em **dois casos**:
  - **DAN-018:** 17.653 → 36.251 tokens por execução (média das 2 repetições); chamadas 5,0 → 8,0;
  - **DAN-197:** 7.702 → 18.170;
  - os dois somam +58.131 nas 16 execuções, mais que o aumento total; os outros seis casos somam −377.
- Sem esses dois casos, D e A ficam praticamente iguais: 71.397 contra 71.774.
- A 1ª busca de D traz 302 candidatos contra 240 de A (+26%), o que aumenta o texto lido pelo modelo na rodada em que
  ele escolhe o que aprofundar.
- Só o custo em tokens do Pesquisa foi medido. O tempo tem a confusão das esperas por HTTP 429, sem tempo ajustado
  pelas tentativas.

### 4.2 Regressão no DAN-018 [V]

- Com A, B e C, o caso aprofunda o esperado nas 2 repetições. **Com D, só em 1 de 2** (`expected_deepened` 0,5).
- Nos elementos causais completos da última rodada, o DAN-018 soma **4 em A e 0 em D** (nas 2 repetições):
  - na 1ª repetição de D, a seleção não escolheu o esperado;
  - na 2ª, o finding esperado foi **excluído pelo limite global** de 30.000 caracteres.
- Em D, o `next_step` do caso deixa de ser estável entre as repetições, e o esperado não é citado na 1ª hipótese.
- A nota cega do caso não piora (principal 6,0 em A, 6,5 em D), porque a avaliação cega mede a resposta, não a
  presença do esperado: **o diagnóstico melhor nesse caso não vem de ter achado a causa histórica.**
- É uma regressão real do mecanismo, não ruído de nota. A candidata foi aceita **apesar dela**, e o risco fica
  registrado.

### 4.3 Concentração do ganho no DAN-121 [A]

- O DAN-121 responde por **63,6% do ganho da nota principal** de D sobre A (+3,5 de +5,5 pontos somados nos 8 casos).
- Sem o DAN-121, o ganho de D sobre A cai para **+0,29 na nota principal e 0,0 na do conjunto**.
- O resultado é, portanto, **menos robusto do que a diferença média sugere**: o efeito amplo aparece na cobertura
  causal, não na nota.

### 4.4 Limitações da avaliação

1. **8 incidentes já usados** nos níveis anteriores (4A, 4B, 5); sem conjunto separado de validação.
2. **2 repetições** por caso e configuração; as 64 execuções não são observações independentes (a unidade é o caso).
3. **Um único juiz de IA** na avaliação cega; sem acordo entre avaliadores.
4. **Sem generalização nem afirmação de significância.** A decisão é de desenvolvimento.
5. **Tokens do Diagnóstico indisponíveis**; o custo total é parcial.
6. **Latência confundida** por esperas de HTTP 429; sem medida confiável ajustada pelas tentativas.
7. **Traces completos não reauditados** na revisão externa; a cobertura vem do runner e foi conferida só pelos
   comprimentos finais.
8. **Casos abertos fora do alcance:** DAN-125 (não recuperado), DAN-211 (chunk descartado antes da formatação) e
   DAN-197 na rodada 2 da Triagem. D não os resolve.

## 5. O que mudou no código [V]

| Arquivo | Mudança |
|---|---|
| `agents/research/tools.py` | `EXTRA_FROM_LLM = 10` (era 5) |
| `agents/diagnosis/prompts.py` | `FINDINGS_BUDGET = "dynamic"` (era `"legacy"`); a função aceita `budget="legacy"` |
| `agents/orchestration/experiments/run_diagnosis_cases.py` | os defaults de `--extras` e `--findings-budget` seguem os módulos (10 e `dynamic`); a ajuda diz que `5` e `legacy` são o controle A |

**A configuração histórica A continua reproduzível:**
- `run_diagnosis_cases.py --extras 5 --findings-budget legacy`, ou as duas constantes, ou `budget="legacy"` nas
  funções;
- `config_tag(5, "legacy")` continua devolvendo vazio: os nomes dos arquivos históricos não mudaram, e a execução com
  os defaults novos ganha o sufixo `_extras10_dynamic`;
- `causal_format_4b1.py` fixa `legacy` ao ser importado, e o 4B.2 e o 4B.3 o importam: os replays continuam a
  reconstruir o texto A (verificado nas 10 rodadas congeladas);
- `rag_benchmark_lib.py` mantém o `EXTRA_FROM_LLM = 5` histórico: os resultados dos níveis 1 e 2 seguem reproduzíveis;
- o driver da avaliação integrada define as 4 configurações explicitamente (`CONFIGS`), sem depender dos defaults.

**Testes ajustados** (os que fixavam os defaults históricos passaram a fixar o controle de forma explícita):

| Teste | Mudança |
|---|---|
| `test_consolidation_10_10.py` | o default agora é 10; o controle 10 + 5 vem do argumento explícito |
| `test_findings_budget.py` | o default é `dynamic`; `legacy` selecionado explicitamente reproduz o texto histórico |
| `test_findings_budget_4b1_reproduction.py` | defaults de produção = D; a fixação de `legacy` pelo módulo do 4B.1 é verificada |
| `test_rag_benchmark.py` | a biblioteca do benchmark (5) é comparada com a ferramenta com 5 e com 10; o default da ferramenta é 10 |
| `test_integrated_rag_eval.py` | o default restaurado é D; `config_tag` do controle A e de D |
| `test_findings_text_reference.py`, `test_diagnosis_context_trace.py`, `test_context_trace_equivalence.py` | fixam o controle A (`legacy` e 10 + 5) no começo, porque comparam com o texto de referência e o corte de 900 |

## 6. Efeito sobre as Agent Skills [D]

- **As comparações das fases seguintes usam D como controle**, com o prompt `legacy`. A referência descritiva do
  Pesquisa na configuração D são as 16 execuções da avaliação integrada.
- Os números da Fase 0A e das configurações B, C e D de prompt do Pesquisa (01/12) foram medidos **com o RAG
  histórico (A)**. Não são comparáveis diretamente com execuções feitas com os defaults novos; qualquer comparação
  precisa usar a mesma configuração do RAG dos dois lados (`--extras` e `--findings-budget` explícitos).
- Os riscos a acompanhar na avaliação das skills:
  1. o custo em tokens do Pesquisa (+47% no conjunto; concentrado em DAN-018 e DAN-197);
  2. a seleção do esperado no DAN-018 e a exclusão pelo limite global de 30.000 caracteres;
  3. o ganho concentrado no DAN-121 (a nota principal sem ele quase não muda).
