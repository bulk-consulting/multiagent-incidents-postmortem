# E5 — Resultados do benchmark do RAG, níveis 1 e 2 (01/12/2026)

**Arquivo de resultado:** `agents/orchestration/experiments/results/rag_retrieval_benchmark_2026-12-01_1854.json`
(10.945.998 bytes, SHA-256 `b3ec05f29bfa6439123e2e7369116d2780add8a412062eb1a7733532b355db8f`).
O que é versionado é a versão comprimida `….json.gz` e o manifesto `….manifest.json`. O JSON descompactado é
ignorado pelo git (seção 10).

Metodologia: `E5_RAG_Retrieval_Benchmark.md`. Origem: `E5_RAG_Diagnostic_Audit.md`.

**Todas as métricas abaixo foram recalculadas a partir dos registros e dos rankings completos salvos no JSON**, sem
usar o `summary` do próprio arquivo. Os números informados para revisão conferem.

**Como ler:**
- as taxas são **descritivas**, sem testes estatísticos;
- as 108 observações por configuração são 12 incidentes × 3 variações × 3 repetições, correlacionadas;
- as 36 descrições correspondem a só **17 textos únicos**, porque várias variações da Triagem terminaram na mesma
  conversa;
- "presente" quer dizer que o esperado está na lista apresentada ao modelo. Não quer dizer que foi selecionado nem
  que o diagnóstico ficou correto.

## 1. Validação dos dados

| Item | Resultado |
|---|---|
| Código | commit `abb7221`, sem mudanças rastreadas, sem arquivos relevantes não rastreados. SHA-256 de `rag_benchmark_lib.py` (`50a11340…`), `run_rag_retrieval_benchmark.py` (`d7333b06…`) e `test_rag_benchmark.py` (`f092776a…`) iguais aos arquivos atuais |
| Referência | SHA-256 de `rag/busca.py` (`fed3efb8…`), `agents/research/tools.py` (`9feffc83…`) e `agents/research/prompts.py` (`5dbd9043…`) iguais aos atuais |
| Entradas | os 10 arquivos (9 JSONs isolados e `questions.json`) têm o SHA-256 igual ao dos arquivos atuais |
| Embeddings | `Qwen/Qwen3-Embedding-0.6B`, revisão `97b0c614…`, em GPU com o tipo padrão do modelo; `sentence-transformers` 6.2.0; `torch` 2.15.0 |
| Corpus | 212 post-mortems, 2.175 chunks `text` e 212 `summary`. Fingerprints: corpus `ffc2dd99…`, post-mortems `589f4365…`, embeddings `84935dbb…`, **iguais aos dos smoke tests** |
| Execução | 01/12/2026 18:54, 70 s; 1.048 textos únicos; 1.091 observações no nível 1; 324 rodadas no nível 2 |
| Recálculo do nível 1 | os 1.091 ranks recalculados a partir dos rankings salvos são iguais aos registrados |
| Recálculo do nível 2 | as listas das 7 estratégias, recalculadas a partir dos rankings salvos, são **idênticas** às gravadas nas 324 rodadas |
| **Concordância com o histórico** | **324/324** em presença e em posição acumulada; o esperado foi encontrado em 295 rodadas no registro e no replay; 3 só foram encontradas numa 2ª busca |

A concordância de 324/324 é evidência de consistência entre o índice atual e o dos experimentos para as listas
apresentadas. Ela não prova que o índice ficou idêntico em todos os aspectos.

## 2. Nível 1: qualidade do ranking por consulta

| Fonte | n | Textos únicos | R@1 | R@5 | R@10 | R@15 | R@20 | R@30 | MRR | Posição mediana | R@10 por incidente (macro) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Descrição | 36 | 17 | 0,139 | 0,611 | **0,833** | 0,833 | 0,833 | 0,917 | 0,388 | 2 | 0,833 |
| Consultas executadas do LLM | 678 | 654 | 0,257 | 0,509 | **0,687** | 0,804 | 0,858 | 0,916 | 0,388 | 5 | 0,689 |
| — A | 226 | 222 | 0,239 | 0,527 | 0,708 | 0,801 | 0,854 | 0,912 | 0,387 | 5 | 0,716 |
| — C | 222 | 216 | 0,257 | 0,468 | 0,676 | 0,806 | 0,856 | 0,923 | 0,380 | 6 | 0,673 |
| — D | 230 | 228 | 0,274 | 0,530 | 0,678 | 0,804 | 0,865 | 0,913 | 0,396 | 5 | 0,677 |
| 3ªs consultas descartadas (contrafactual) | 87 | 87 | 0,276 | 0,494 | 0,609 | 0,724 | 0,805 | 0,874 | 0,384 | 6 | 0,545 |

Por variação da Triagem:
- **descrição:** R@10 de 0,833 nas três variações; MRR de 0,391, 0,350 e 0,423;
- **consultas executadas:** R@10 de 0,657, 0,685 e 0,721.

Leitura:
- **Uma consulta do LLM, sozinha, é pior que a descrição** em R@10 (0,69 contra 0,83). O valor dela está em
  complementar a descrição (seção 4).
- **Não se observou diferença relevante na qualidade das consultas entre A, C e D** (resultado observado): ficam
  entre 0,68 e 0,71 de R@10 e entre 0,38 e 0,40 de MRR, coerente com a comparação A × C × D. Com estas
  observações correlacionadas e sem teste estatístico, isso **não demonstra** que os prompts são equivalentes.
- **As 3ªs consultas descartadas não são melhores** que as executadas.

**Por incidente:**

| Incidente | Posição na descrição (3 variações) | Consultas do LLM: n, R@10, MRR, posição mediana |
|---|---|---|
| DAN-145 | 1, 1, 1 | 54; 1,00; 1,000; 1 |
| DAN-164 | 2, 2, 2 | 56; 1,00; 0,787; 1 |
| DAN-104 | 7, 7, 2 | 54; 0,93; 0,601; 1,5 |
| DAN-017 | 2, 2, 2 | 54; 0,85; 0,504; 2 |
| DAN-116 | 2, 2, 2 | 54; 0,81; 0,551; 2 |
| DAN-197 | 1, 2, 1 | 72; 0,72; 0,354; 4 |
| DAN-018 | **38, 38, 38** | 58; 0,72; 0,170; 7 |
| DAN-211 | 7, 7, 7 | 54; 0,59; 0,151; 9,5 |
| DAN-121 | 2, 2, 2 | 54; 0,54; 0,184; 10 |
| DAN-004 | 10, 10, 8 | 54; 0,44; 0,132; 16 |
| DAN-154 | 4, 4, 4 | 54; 0,39; 0,173; 13 |
| DAN-125 | **30, 30, 30** | 60; **0,27**; 0,092; 16,5 |

O DAN-018 e o DAN-125 são os únicos que a descrição nunca põe entre os 10 primeiros. Eles dependem inteiramente
das consultas do LLM.

## 3. Resultados da E4 (só nível 1)

| Grupo | n | Incidentes | R@1 | R@5 | R@10 | R@30 | MRR |
|---|---|---|---|---|---|---|---|
| Todas | 290 | 75 | 0,790 | 0,938 | **0,979** | **1,000** | 0,857 |
| Esperado entre os 12 da E5 | 50 | 12 | 0,420 | 0,660 | 0,880 | 1,000 | 0,533 |
| Esperado fora da E5 | 240 | 63 | 0,867 | 0,996 | 1,000 | 1,000 | 0,924 |
| Sintoma | 137 | 73 | 0,730 | 0,912 | 0,956 | 1,000 | 0,811 |
| Causa | 137 | 73 | 0,832 | 0,956 | 1,000 | 1,000 | 0,891 |
| Geral | 16 | 9 | 0,938 | 1,000 | 1,000 | 1,000 | 0,958 |

Leitura:
- **A E4 não é independente da E5:** 50 das 290 perguntas apontam para os mesmos 12 post-mortems.
- **Os 12 post-mortems da E5 são mais difíceis também na E4** (R@10 de 0,88 contra 1,00). Os casos da E5 foram
  escolhidos entre os mais difíceis, e isso aparece aqui.
- **As perguntas da E4 são frases curtas escritas a partir dos próprios documentos;** as de causa até descrevem o
  que aconteceu. Por isso, o 0,98 da E4 não é comparável ao 0,69–0,83 das conversas reescritas da E5.
- **A E4 mede só o ranking de perguntas isoladas.** Não valida as estratégias de consolidação do nível 2.
- Nenhuma pergunta tem mais de um esperado, então a regra de "pelo menos um" não afetou o resultado.

## 4. Nível 2: contribuição da descrição e das consultas na 1ª busca

| Onde o esperado estava (top 10) | Rodadas | Resultado atual (10 + 5) |
|---|---|---|
| Na descrição e em alguma consulta | 243 | apresentado (garantido pela descrição) |
| **Só nas consultas do LLM** | **35** | 22 apresentados como extras, **13 cortados** pelo limite de 5 extras |
| Só na descrição | 27 | apresentado |
| Em nenhum | 19 | ausente |
| **União bruta (recuperação antes da consolidação)** | **305/324** | **292/324 apresentados** |

**Extras necessários** para apresentar os 35 que só estavam nas consultas:
- 22 precisavam de até 5 extras;
- 11 precisavam de 6 a 10 (5 com 6, 2 com 7, 1 com 8, 1 com 9, 2 com 10);
- 2 precisavam de 14.

**Leitura:**
- a descrição sozinha garante 270 rodadas (243 + 27);
- as consultas do LLM acrescentam 35;
- a consolidação atual perde 13 desses 35;
- as 19 ausências restantes são do ranking: o esperado não está no top 10 de nenhuma fonte.

## 5. Nível 2: estratégias de consolidação (1ª busca, replay contrafactual)

| Estratégia | Orçamento | Presentes | Taxa | Média por incidente | MRR da lista | Top 3 | Top 5 | Top 10 | Posição mediana (quando presente) | Candidatos (média) | Texto apresentado (caracteres, média) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **baseline 10 + 5** (atual) | 15 | **292** | 90,1% | 0,901 | 0,388 | 0,528 | 0,611 | 0,833 | 2 | 15,0 | 5.583 |
| **10 + 10** | 20 | **303** | 93,5% | 0,935 | 0,390 | 0,528 | 0,611 | 0,833 | 2 | 19,1 | 7.199 (+29%) |
| 10 + 15 | 25 | 305 | 94,1% | 0,941 | 0,391 | 0,528 | 0,611 | 0,833 | 2 | 20,2 | 7.617 (+36%) |
| 5 + 10 | 15 | 274 | 84,6% | 0,846 | 0,381 | 0,528 | 0,611 | 0,741 | 2 | 14,9 | 5.433 |
| union_max_15 | 15 | 279 | 86,1% | 0,861 | 0,400 | 0,543 | 0,630 | 0,821 | 2 | 15,0 | 5.573 |
| rrf_15 (rankings completos) | 15 | 290 | 89,5% | 0,895 | **0,495** | **0,580** | 0,660 | 0,824 | 2 | 15,0 | 5.373 |
| rrf_top10_15 | 15 | 287 | 88,6% | 0,886 | 0,492 | 0,556 | **0,676** | 0,836 | 2 | 15,0 | 5.510 |

Sobre as colunas:
- O MRR é calculado sobre a lista apresentada, com o esperado ausente contando 0.
- Top 3, 5 e 10 são a presença nas primeiras posições da lista. No atual, as 10 primeiras são sempre os 10 da
  descrição, então o top 10 de 10 + 5, 10 + 10 e 10 + 15 é o mesmo (0,833).
- Mesmo com orçamento 20 ou 25, as listas de 10 + 10 e 10 + 15 têm em média 19,1 e 20,2 candidatos, porque as
  consultas só contribuem com o top 10 de cada uma.

**Por configuração** (presentes de 108):

| Estratégia | A | C | D |
|---|---|---|---|
| baseline 10 + 5 | 97 | 96 | 99 |
| 10 + 10 | 101 | 100 | 102 |
| 10 + 15 | 101 | 101 | 103 |
| 5 + 10 | 90 | 89 | 95 |
| union_max_15 | 92 | 91 | 96 |
| rrf_15 | 94 | 97 | 99 |
| rrf_top10_15 | 96 | 91 | 100 |

**Por incidente** (presentes de 27):

| Incidente | baseline | 10 + 10 | 10 + 15 | 5 + 10 | union_max_15 | rrf_15 | rrf_top10_15 |
|---|---|---|---|---|---|---|---|
| DAN-004 | 27 | 27 | 27 | **11** | 26 | **17** | **21** |
| DAN-018 | 18 | 22 | 23 | 21 | **5** | 23 | 21 |
| DAN-104 | 27 | 27 | 27 | 25 | 27 | 27 | 26 |
| DAN-116 | 27 | 27 | 27 | 27 | 27 | 26 | 27 |
| DAN-125 | 4 | 11 | 12 | 10 | 5 | 8 | 5 |
| DAN-211 | 27 | 27 | 27 | **18** | 27 | 27 | 25 |
| DAN-017, 121, 145, 154, 164, 197 | 27 | 27 | 27 | 27 | 27 | 27 | 27 |

**Ganhos e regressões em relação ao atual** (rodadas, por incidente):

| Estratégia | Ganhos | Regressões |
|---|---|---|
| 10 + 10 | DAN-125 +7, DAN-018 +4 | **nenhuma** |
| 10 + 15 | DAN-125 +8, DAN-018 +5 | **nenhuma** |
| 5 + 10 | DAN-125 +6, DAN-018 +3 | DAN-004 −16, DAN-211 −9, DAN-104 −2 |
| union_max_15 | DAN-125 +1 | DAN-018 −13, DAN-004 −1 |
| rrf_15 | DAN-125 +7, DAN-018 +5 | DAN-004 −10, DAN-125 −3, DAN-116 −1 |
| rrf_top10_15 | DAN-018 +3, DAN-125 +1 | DAN-004 −6, DAN-211 −2, DAN-104 −1 |

**Leitura:**
1. **Com o mesmo orçamento de 15 candidatos, nenhuma alternativa superou a presença do atual** (292). As que
   tiram lugares da descrição (5 + 10) ou não os reservam (junção por similaridade, RRF) perdem incidentes que a
   descrição garantia, sobretudo o DAN-004 (8º a 10º na descrição) e o DAN-211 (7º).
2. **Mais extras sem tirar a descrição (10 + 10, 10 + 15) só ganham:** recuperam 11 e 13 das 13 perdas na
   consolidação, sem nenhuma regressão de presença. 10 + 10 fica com 11 dos 13 ganhos possíveis, com cerca de 4
   candidatos e 1.600 caracteres a mais por lista.
3. **O RRF ordena melhor, mas não recupera mais:** o MRR da lista sobe de 0,388 para 0,495 e o top 3 de 0,53 para
   0,58, mas a presença cai (290). `rrf_top10_15` fica parecido com `rrf_15` (MRR 0,492; presença 287). A
   diferença entre os dois mostra que limitar a profundidade a 10 não muda a ordenação de forma importante, mas
   tira presença do DAN-125 (8 → 5) e devolve parte da do DAN-004 (17 → 21).
4. **O efeito prático da ordem na seleção do modelo não foi medido.** O modelo lê a lista inteira, e a vantagem do
   RRF em MRR só vale se a posição influenciar a escolha (nível 5).

## 6. Efeito da 3ª consulta

- **Rodadas aplicáveis:** 84 primeiras buscas tinham uma 3ª consulta descartada (A 54, C 30; D nenhuma).
- **Presença:** com a regra atual (10 + 5), o esperado estava apresentado em **76 das 84** rodadas, tanto sem
  quanto com a 3ª consulta. Nenhuma rodada ganhou nem perdeu o esperado, e as 8 ausentes continuaram ausentes.
- **Redundância:** em 53 dessas rodadas a 3ª consulta tinha o esperado no seu top 10, mas em todas ele já estava
  apresentado pelas outras fontes.
- **Posição:** mudou em 3 rodadas, pela entrada de outros candidatos na disputa pelos 5 extras.

**Leitura:** o descarte silencioso da 3ª consulta (R2 da auditoria) **não explica perdas de presença** neste
conjunto. Continua sendo uma questão de transparência para o modelo, não de recall.

## 7. Custo de contexto

O formatador atual (`prompts.found_incidents_text`) com os resumos do banco dá estas médias de caracteres por
lista apresentada:

| Estratégia | Média | Diferença |
|---|---|---|
| 10 + 5 | 5.583 | — |
| 10 + 10 | 7.199 | +1.616 (+29%) |
| 10 + 15 | 7.617 | +2.034 (+36%) |
| estratégias de orçamento 15 | 5.373–5.573 | — |

A ~4,2 caracteres por token (a razão medida na comparação A × C), 10 + 10 acrescentaria **~385 tokens de entrada**
em cada chamada do modelo que lê a lista. É uma estimativa, a medir num experimento com o LLM. A 2ª chamada da
rodada, a que lê a lista, tinha entrada mediana de ~2,8 mil tokens no baseline A, o que dá ~+14%.

## 8. Candidata para um experimento futuro

**10 + 10** é a candidata prioritária:
- recupera 11 das 13 perdas na consolidação;
- não tem nenhuma regressão de presença em nenhum incidente;
- muda a ferramenta numa só constante (`EXTRA_FROM_LLM`);
- custa menos texto que 10 + 15, que só acrescenta mais 2 rodadas.

**Não é uma alteração aprovada para produção.** Antes de qualquer decisão, falta um experimento com o agente
completo que meça:
- se o modelo seleciona o esperado quando ele aparece como 16º a 20º candidato;
- se os candidatos a mais atrapalham a seleção dos outros casos;
- o custo real em tokens;
- o efeito no Diagnóstico.

O 10 + 15 e o RRF ficam como alternativas secundárias. Os parâmetros atuais do RAG **não foram alterados**.

## 9. Limitações

- **Replay contrafactual limitado:** as estratégias mudam só a 1ª busca. As consultas seguintes foram escritas
  pelo LLM em resposta às listas históricas. Com outra 1ª lista, o agente poderia escrever outras consultas, fazer
  ou não uma 2ª busca e escolher outros incidentes. Os números são de presença na 1ª lista, não uma previsão do
  resultado do agente.
- **Presença não é seleção nem diagnóstico.** A seleção depende do que o modelo lê (só título e resumo; R3 da
  auditoria), e o diagnóstico depende dos trechos e dos cortes (R4, R5).
- **Pouca diversidade de entrada:** 12 incidentes, com só 17 descrições distintas, e observações correlacionadas;
  não há intervalos de confiança.
- **A E4** não é independente da E5 e só entra no nível 1.
- **Dispositivo:** os rankings foram calculados em GPU. A concordância de 324/324 indica consistência com os
  experimentos, mas o dispositivo deles não foi registrado.
- **A latência não inclui a `ETAPA2`** (a busca dos trechos) da produção.
- **O custo em tokens é estimado,** não medido.

## 10. Preservação do JSON completo

**Executado em 01/12/2026, ainda sem commit.** Feito como proposto abaixo:
- `rag_retrieval_benchmark_2026-12-01_1854.json.gz` (3.022.857 bytes, SHA-256 `434cff81…`), gerado com
  `gzip -9 -n`;
- a descompressão é **idêntica byte a byte** ao original (`cmp`), e comprimir de novo dá o mesmo `.gz`;
- `rag_retrieval_benchmark_2026-12-01_1854.manifest.json` traz os hashes, o commit, os fingerprints, as entradas,
  o comando de regeneração e as métricas principais;
- regra no `.gitignore` para os JSONs descompactados, com exceção explícita para os manifestos (conferida com
  `git check-ignore`);
- antes do versionamento, nenhum padrão de segredo nem valor sensível do `.env` foi encontrado no JSON;
- o JSON original continua no disco.

Proposta original:

Fatos verificados:
- o arquivo tem 10,9 MB;
- comprimido, fica com **3,0 MB** em `gzip -9` e 2,3 MB em `xz -9` (teste feito no scratchpad);
- o repositório não usa Git LFS (o comando não existe neste ambiente) e não tem `.gitattributes`;
- já versiona binários de poucos MB (`datasets/danluu-ingestion/data/embeddings/qwen3/vectors.npy`, ~4,8 MB no
  diretório);
- os JSONs de resultado versionados têm no máximo ~400 KB.

**Proposta [para decisão da equipe]:**
1. **Versionar a versão comprimida** como `agents/orchestration/experiments/results/rag_retrieval_benchmark_2026-12-01_1854.json.gz`,
   gerada com `gzip -9 -n`. O `-n` não grava nome nem data, então o arquivo é byte a byte reprodutível a partir do
   JSON. O `gzip` é lido pela biblioteca padrão do Python (`gzip.open`), sem dependência nova, e é mais universal
   que o `xz`. Os ~0,7 MB a mais não justificam o `xz`.
2. **Versionar ao lado um manifesto pequeno** (`rag_retrieval_benchmark_2026-12-01_1854.manifest.json`) com:
   - o SHA-256 do JSON original (`b3ec05f2…`) e do `.gz`, e o tamanho de cada um;
   - o commit do código (`abb7221`), os SHA-256 do código e os fingerprints do corpus e dos embeddings;
   - o comando que regenera o resultado e as métricas principais.

   Assim dá para verificar a integridade sem descomprimir, e o documento de resultados aponta para um arquivo
   estável.
3. **Não versionar o JSON de 10,9 MB descomprimido.** O padrão `agents/orchestration/experiments/results/rag_retrieval_benchmark_*.json`
   pode ir para o `.gitignore`, para evitar commits acidentais. O runner continua gravando o JSON normal.
4. **Regenerável:** com o mesmo commit, o mesmo corpus (fingerprints) e o mesmo dispositivo, o benchmark leva
   ~70 s. O `.gz` versionado é o registro de referência; a regeneração serve para conferência.
5. **Alternativa** se 3 MB no histórico for considerado demais: versionar só o manifesto e um JSON resumido
   (metadados, `summary` e os registros do nível 2 sem as listas completas), e guardar o `.gz` fora do git, por
   exemplo como anexo de uma release. Isso perde a reexecução offline a partir do repositório.
