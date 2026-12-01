# E5 — Benchmark isolado do RAG: níveis 1 e 2

**Data:** 01/12/2026 · **Origem:** `E5_RAG_Diagnostic_Audit.md`, seção 8 · **Status:** implementado e testado
offline. Foi feito um smoke test, e o benchmark completo **ainda não foi executado**.

**Objetivo:** medir separadamente a qualidade das **consultas**, do **ranking** (nível 1) e da **consolidação dos
candidatos** (nível 2) do RAG atual, sem mudar o comportamento dos agentes.

O benchmark:
- só lê o banco;
- não chama o LLM;
- não altera `rag/busca.py`, `agents/research/tools.py`, prompts, skills, o corpus nem os embeddings;
- mantém as estratégias alternativas **só dentro dele**.

## 1. Arquivos

| Arquivo | Papel |
|---|---|
| `agents/orchestration/experiments/rag_benchmark_lib.py` | funções puras (sem banco nem modelo): ordenação, top-k com exclusão, junção por maior similaridade, as regras atuais da 1ª busca e das buscas seguintes, o replay da rodada, os motivos de exclusão, as estratégias contrafactuais (incluindo RRF) e as métricas (Recall@K, MRR, mediana, média por incidente) |
| `agents/orchestration/experiments/run_rag_retrieval_benchmark.py` | o runner: carrega as entradas dos registros, calcula os rankings com a própria busca do RAG, executa os níveis 1 e 2, registra a reprodutibilidade e grava o JSON |
| `agents/orchestration/tests/test_rag_benchmark.py` | 42 verificações offline com dados sintéticos, incluindo a comparação com a ferramenta real |

## 2. Entradas (só registros existentes, nada gerado)

| Fonte | Observações | Origem |
|---|---|---|
| `description` | 36 (12 incidentes × 3 variações; iguais em A, C e D, avaliadas uma vez) | o campo `text` dos 9 JSONs isolados |
| `llm_executed` | 678 (A 226, C 222, D 230) | as consultas de cada `find_similar_incidents`, até as 2 que a ferramenta usa |
| `llm_dropped` | 87 (A 56, C 31, D 0) | as consultas além da 2ª, descartadas pela ferramenta e avaliadas de forma **contrafactual** |
| `e4_question` | 290 (de 295; 5 não têm esperado) | `datasets/danluu-ingestion/evaluation/questions.json`, a suíte da E2 usada na E4 |

No total são **1.048 textos únicos**. Para o nível 2, são **324 rodadas** (3 configurações × 3 execuções × 36).

Cada observação registra:
- a fonte, a configuração, a execução, o caso e a variação (rodada da Triagem);
- o número da chamada ao LLM, o número da chamada de busca na rodada e a posição da consulta dentro da chamada;
- o esperado.

O texto é guardado uma vez por chave (sha256), na seção `texts`.

**As perguntas da E4 entram só no nível 1** (qualidade do ranking para perguntas isoladas). Elas **não** validam
a generalização das estratégias de consolidação do nível 2, porque não têm a estrutura descrição + consultas do
LLM de uma rodada do agente.

**As perguntas da E4 não são independentes da E5.** 50 das 290 apontam para os 12 post-mortems da E5. Os
resultados aparecem separados (`e4|target_in_e5` e `e4|target_not_in_e5`) e por tipo (sintoma, causa, geral). As
perguntas de causa descrevem o que aconteceu e tendem a ser mais fáceis do que um sintoma.

**Experimento integrado:** as consultas de lá estão cortadas em 150 caracteres nos registros (`searches[].query`).
Por isso, **não** são usadas como consultas originais.

## 3. Reprodutibilidade (gravada em `metadata`)

- **Código:**
  - o commit e se há mudanças não commitadas nos arquivos rastreados;
  - o **SHA-256** dos três arquivos do benchmark (`rag_benchmark_lib.py`, `run_rag_retrieval_benchmark.py`,
    `test_rag_benchmark.py`) e dos arquivos de referência (`rag/busca.py`, `agents/research/tools.py`,
    `agents/research/prompts.py`);
  - o estado git de cada um (`??` não rastreado, ` M` modificado, `clean`) e a lista dos não rastreados
    (`untracked_relevant_files`). Antes do commit, os três arquivos do benchmark aparecem como não rastreados, e
    o SHA-256 é o que identifica a versão usada.
- **Embeddings:**
  - o modelo (`Qwen/Qwen3-Embedding-0.6B`) e a revisão do cache do Hugging Face (`refs/main`);
  - o prefixo das consultas, a normalização e `max_seq_length = 1024`;
  - o dispositivo e o tipo numérico (GPU com o tipo padrão do modelo, ou CPU em float32, como em `busca._vetorizar`);
  - as versões de `torch` e `sentence-transformers`.
- **Corpus:**
  - o número de post-mortems e de chunks por tipo;
  - fingerprints md5 determinísticos do conteúdo dos chunks (`chunk_id`, `post_mortem_id`, tipo e md5 do conteúdo,
    em ordem) e dos post-mortems;
  - opcionalmente, dos embeddings (md5 de cada vetor como texto, em ordem). `--no-embedding-fingerprint` desliga
    esse cálculo.
- **Entradas:** o sha256 de cada arquivo usado.
- **Parâmetros:** os limites atuais (10, 5 e 2), o `k` do RRF e a descrição das estratégias.
- **Execução:** a data e a duração.

**Rankings salvos:** em `texts[chave]`, o `ranking` traz **todos** os 212 post-mortems, com o score como a
busca devolveu, sem arredondar (o JSON preserva o float). O `top30`, arredondado em 4 casas, continua para
inspeção rápida. Com o `ranking`, qualquer estratégia pode ser recalculada offline, sem vetorizar de novo e sem
acessar o banco (`rag_benchmark_lib.rankings_from_results`). O arquivo é gravado em JSON compacto, porque os
rankings completos o deixam grande: ~0,4 MB para 36 textos no smoke test, e algo da ordem de 10 MB estimados para
o benchmark completo.

**Cache:** consultas com texto idêntico (depois do `strip`, como faz a ferramenta) são vetorizadas e buscadas uma
vez só. Cada observação continua com o seu próprio registro.

**Empates:** a ordem é a de produção. As linhas da `ETAPA1` vêm ordenadas por `post_mortem_id`, e a ordenação
estável pela similaridade mantém essa ordem nos empates. Na junção das consultas, mantém-se a ordem em que o
incidente apareceu pela primeira vez (como no `dict` de `tools._search_with_queries`). No RRF, o desempate é pela
maior similaridade e depois pelo `post_mortem_id`.

## 4. Nível 1: ranking e qualidade das consultas

Para cada texto, o ranking completo dos 212 post-mortems vem da **mesma busca do RAG**: `busca.vetorizar` e o SQL
`busca.ETAPA1` (o melhor chunk de cada post-mortem, por similaridade de cosseno), sem exclusões.

Registrado por observação:
- a posição do esperado. Com mais de um ID esperado (algumas perguntas da E4), vale o **melhor** deles: a
  métrica mede o sucesso em encontrar **pelo menos um**, não a proporção dos relevantes recuperados;
- a similaridade do esperado, do 1º e do 10º, e a diferença para cada um;
- os 30 primeiros IDs com os scores (em `texts`);
- o tempo de vetorização e de SQL, medidos separadamente na primeira vez que o texto é calculado, depois do
  aquecimento do modelo. **O tempo de SQL é só o da `ETAPA1`.** Não inclui a segunda etapa do `busca.buscar` de
  produção (`ETAPA2`, os trechos de cada incidente), então a latência real de uma busca do agente é maior.

Métricas por grupo:
- Recall@1, 5, 10, 15, 20 e 30;
- MRR;
- posição mediana, com o esperado ausente contado como 213;
- os mesmos valores **por incidente** e a **média por incidente** (macro), em que cada incidente pesa igual,
  quantas repetições tiver.

Grupos: a fonte, a fonte × configuração, a variação (rodada da Triagem), o incidente e os subgrupos da E4.

**Repetições e consultas do mesmo incidente não são observações independentes.** As taxas são descritivas, sem
intervalos de confiança.

## 5. Nível 2: consolidação

Para cada uma das 324 rodadas, a ferramenta é **reproduzida exatamente** com os rankings do nível 1:
- **1ª busca:** top 10 da descrição (garantidos); top 10 de cada uma das 2 primeiras consultas válidas; junção por
  maior similaridade; remoção dos garantidos; **5 extras**;
- **buscas seguintes:** só as consultas, excluindo tudo o que já foi apresentado; top 10.

A cópia das regras (`rag_benchmark_lib.first_call`, `later_call`) é verificada contra a ferramenta real
(`tools.find_similar_incidents`) em 40 + 40 casos sintéticos com empates.

Registrado por rodada, na 1ª busca:
1. o top 10 da descrição e de cada consulta (os IDs);
2. o tamanho da união;
3. a lista consolidada de extras, antes do corte;
4. a lista apresentada;
5. o motivo da ausência do esperado: `presented`, `cut by the extras limit (posição p de n)` ou `not in the top-k
   of the description nor of any query`;
6. quantos extras seriam necessários para incluí-lo;
7. o tamanho do texto que o modelo receberia (`prompts.found_incidents_text` com os resumos do banco);
8. a latência estimada (vetorização e `ETAPA1` da descrição e das consultas, sem a `ETAPA2`).

Também ficam registradas, em `replay_calls`, **as listas de cada chamada do replay histórico, inclusive as
posteriores à primeira**. Para cada uma: as chaves dos textos das consultas usadas e descartadas; o top 10 de cada
consulta; a junção; e a lista apresentada, com IDs e scores (`score_type: cosine`). Na 1ª chamada, também os
garantidos e os extras. A lista acumulada da rodada fica em `replay_accumulated`. Isso permite, no futuro, a
avaliação com listas congeladas (nível 5).

**Validação contra os registros históricos:**
- o `found` e o `found_position` registrados são comparados com a **lista acumulada** reproduzida
  (`replay_accumulated_position`);
- a posição na 1ª busca (`replay_first_position`) fica separada;
- as divergências são listadas em `validation.disagreements`, sem correção;
- `found_only_after_first_search` conta as rodadas em que o esperado só apareceu numa busca seguinte.

`found_position` é a posição na lista acumulada da rodada, **não** o ranking de uma consulta.

## 6. Estratégias contrafactuais (só na 1ª busca)

| Estratégia | Candidatos | Mesmo orçamento do atual? |
|---|---|---|
| `baseline_10+5` (atual) | 10 da descrição + 5 extras | 15 |
| `10+10` | 10 + 10 | não (20) |
| `10+15` | 10 + 15 | não (25) |
| `5+10` | 5 + 10 | **15** |
| `union_max_15` | descrição e consultas juntas pela maior similaridade, 15 | **15** |
| `rrf_15` | Reciprocal Rank Fusion dos rankings **completos** (descrição e consultas), pesos iguais, `k = 60` sem ajuste, 15 | **15** |
| `rrf_top10_15` | o mesmo RRF, mas só com o **top 10** de cada fonte (mesmo `k`, mesmos pesos), 15 | **15** |
| 3ª consulta (análise separada) | regra atual (10 + 5) com até 3 consultas, nas rodadas que tinham uma 3ª descartada | 15 |

**Profundidade lida em cada fonte:**
- as estratégias "descrição + extras" leem o top 10 de cada consulta, como a ferramenta;
- `union_max_15` lê o top 15 de cada fonte, o que dá o mesmo resultado que os rankings completos para um
  orçamento de 15 (um incidente entre os 15 primeiros pela maior similaridade está entre os 15 primeiros da fonte
  que lhe dá essa similaridade);
- `rrf_15` lê os rankings completos (212);
- `rrf_top10_15` lê o top 10.

A comparação entre `rrf_15` e `rrf_top10_15` separa o efeito da **fusão** do efeito da **profundidade**. O `k = 60`
é o valor usual da literatura e **não** foi ajustado nos casos.

**Listas salvas:** para cada estratégia e rodada, `strategies[nome].candidates` traz a lista ordenada completa
(IDs e scores), e `score_type` diz o tipo do score: `cosine` (similaridade de cosseno do melhor chunk; numa junção,
a maior entre as fontes) ou `rrf` (score de fusão, que **não** é comparável a uma similaridade). O mesmo vale para
a análise da 3ª consulta (`third_query.candidates`).

As estratégias **não** são combinadas: cada uma muda uma coisa em relação ao atual. As de orçamento 15 são a
comparação justa; `10+10` e `10+15` mostram o efeito de mais candidatos e o custo em texto.

Métricas por estratégia:
- a presença do esperado na lista apresentada (sobre as rodadas e em média por incidente);
- a posição mediana, **condicionada à presença** do esperado (`median_position_when_present`: só as rodadas em que
  ele está na lista);
- a média de candidatos e de caracteres do texto apresentado;
- os ganhos e as perdas em relação ao atual, **por incidente e em todos os incidentes**;
- o recall bruto (o esperado em algum top 10, antes da consolidação);
- a distribuição de "extras necessários";
- a latência medida por consulta (sem a `ETAPA2`).

**Limite do replay:** as consultas das buscas seguintes foram escritas pelo LLM em resposta às listas históricas.
Se uma estratégia muda a 1ª lista, o agente poderia escrever outras consultas, ou não fazer outra busca. Por isso,
as estratégias são avaliadas **só na 1ª busca**, como **replay contrafactual limitado, não como previsão** de uma
execução real. A escolha de parâmetros **não** deve ser feita olhando só os casos problemáticos (DAN-018 e DAN-125).

## 7. Testes offline

```bash
multiagent_env/bin/python -m agents.orchestration.tests.test_rag_benchmark
```

São 42 verificações, sem banco, modelo nem LLM:
- ordenação e empates;
- exclusões e limites;
- consultas descartadas;
- deduplicação e junção por maior similaridade;
- preservação dos garantidos e limite de extras;
- motivos de exclusão e extras necessários;
- diferença entre a 1ª busca e a posição acumulada;
- RRF (scores e desempate) e a estratégia 5 + 10;
- Recall@K, MRR e mediana com esperado ausente;
- média por incidente sem duplicar observações;
- **equivalência com a ferramenta real** em 80 casos aleatórios;
- persistência dos rankings sem perda de precisão;
- persistência das listas alternativas, com os tipos de score;
- RRF limitado ao top 10;
- compatibilidade das métricas existentes;
- reexecução das estratégias e do replay a partir dos rankings serializados, sem banco.

## 8. Comandos

```bash
# smoke test (subconjunto pequeno e determinístico; banco no ar)
multiagent_env/bin/python -I agents/orchestration/experiments/run_rag_retrieval_benchmark.py \
    --cases DAN-197,DAN-104 --configs A --runs 1 --e4 none --out /tmp/rag_smoke.json

# benchmark completo (1.048 textos; grava em agents/orchestration/experiments/results/)
multiagent_env/bin/python -I agents/orchestration/experiments/run_rag_retrieval_benchmark.py
```

Opções: `--configs`, `--cases`, `--runs`, `--e4 all|symptom|none`, `--no-embedding-fingerprint` e `--out`.

## 9. Smoke test (01/12/2026)

Subconjunto: DAN-197 e DAN-104, a execução A1, sem a E4. Foram 22 textos únicos, 23 observações do nível 1 e 6
rodadas do nível 2.

- **Reprodutibilidade:** commit `2f893cb`, sem mudanças nos arquivos rastreados; revisão do modelo `97b0c614…`, em
  GPU; 212 post-mortems, 2.175 chunks `text` e 212 `summary`; fingerprints do corpus `ffc2dd99…`, dos post-mortems
  `589f4365…` e dos embeddings `84935dbb…`.
- **Validação:** a reprodução **concorda com os registros nas 6 rodadas,** em `found` e na posição acumulada.
- **Determinismo:** duas execuções seguidas deram os mesmos top 30 para todos os textos.
- **Latência:** mediana de 0,047 s de vetorização e 0,018 s de SQL por consulta, depois do aquecimento.
- Os números de recall do smoke test **não são resultados**, por causa do subconjunto mínimo.

**Smoke test adicional** (depois dos ajustes de rastreabilidade): DAN-018 e DAN-125, execuções A1 e A2, 12 rodadas.
Ele inclui um corte pelo limite de 5 extras (A1 DAN-125 r1, 8º de 13 extras; A2 DAN-125 r2, 6º de 15), cinco
rodadas com 3ª consulta descartada e duas com uma 2ª chamada de busca (A2 DAN-125 r1 e r3, `found_position` 22).
- **Validação:** a reprodução concorda com os registros nas **12 de 12** rodadas, em `found` e na posição
  acumulada.
- **Persistência:** os rankings completos (212 por texto) e as listas foram salvos. Uma reexecução offline a
  partir do próprio JSON reproduziu as 7 estratégias e o replay acumulado nas 12 rodadas.
- **Determinismo:** os top 30 são idênticos aos da execução anterior.
- Os SHA-256 do código ficaram registrados, e os três arquivos aparecem como não rastreados.

## 10. Limitações

- **Dispositivo:** os rankings dependem do dispositivo e do tipo numérico dos embeddings da consulta (GPU com o
  tipo padrão do modelo ou CPU em float32). Não se sabe em qual dispositivo rodaram os experimentos de 01/12. A
  concordância da validação mede a consistência, e o dispositivo de cada execução do benchmark fica registrado.
- **Fingerprints só a partir de agora:** sem um fingerprint histórico, eles servem para as comparações futuras,
  não para provar o passado.
- **Latência medida uma vez por texto,** com o cache: não é uma distribuição de carga.
- **3ª consulta:** só existe nas execuções de A e C, e só é avaliada na 1ª busca.
- **Os níveis 3 (representação), 4 (trechos) e 5 (seleção do LLM) não estão implementados,** e a instrumentação
  dos agentes também não.
