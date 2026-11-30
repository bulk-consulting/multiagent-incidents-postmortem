# Resultados dos testes do Agente Pesquisa RAG

Gerados por `agents/research/experiments/evaluate_research.py`, no banco da ingestão da main. Cada rodada tem
um `.md` (tabela + decisões do LLM + trechos trazidos) e um `.json` (dados completos).

**30/11/2026:** o script e os modos normal e agêntico saíram do código (o agente ficou só com o modo híbrido).
Para rodar de novo estas avaliações, use o commit `481591b`. Os arquivos de perguntas (`questions_*.json`) ficam
como registro das entradas.

**Nomes em português e em inglês (23/11/2026):** o código do agente passou para o inglês, como o do Agente
Triagem. As rodadas até 23/11 (`pesquisa_*.json` e `.md`) são registro histórico da versão em português e
ficam como estão, com os nomes da época: `avaliar_pesquisa.py`, `perguntas_dificeis.json`, opções `--hibrido`,
`--agentico`, `--sem-llm`, campos `achados`, `aprofundado`, `trechos` etc. As rodadas novas se chamam
`research_*`, com campos em inglês (`findings`, `deepened`, `passages`). Os arquivos de perguntas foram
renomeados (`perguntas_dificeis.json` → `questions_hard.json`, `perguntas_sintoma_e2.json` →
`questions_symptom_e2.json`, `perguntas_e2_completa.json` → `questions_e2_full.json`), com o mesmo conteúdo.

Perguntas:
- **12 da E3** (`rag/avaliacao/perguntas.json`): o incidente certo quase sempre vem em 1º na busca.
- **20 difíceis** (`questions_hard.json`): perguntas de sintoma da suíte da E2 em que a busca põe o
  incidente certo abaixo do 3º lugar (8 em 4º–5º, 6 em 6º–10º, 6 além do 10º).

| Rodada | Versão do agente | Perguntas | Resultado principal |
|---|---|---|---|
| `2026-11-16_1429` | v1: o LLM devolve um plano (`planejar_busca`), o código busca; 5 candidatos com trechos | 12 da E3 | certo achado em 11/11 |
| `2026-11-16_1511` | v1 + consulta fixa de causa e correção somada à do LLM | 12 da E3 | a consulta fixa trouxe causa/correção em 5 de 11 que a do LLM não trouxe |
| `2026-11-16_1539_semllm` | sem LLM: aprofunda os 3 primeiros com a consulta fixa | 12 da E3 | base de comparação: empate com o LLM nas perguntas fáceis |
| `2026-11-16_1551_perguntas_dificeis_semllm` | sem LLM | 20 difíceis | certo aprofundado em 0/20 (por construção) |
| `2026-11-16_1650_perguntas_dificeis` | v1 + consulta fixa | 20 difíceis | 4º–5º: 8/8; 6º ou abaixo: 0/12 (nunca fez consulta nova) |
| `2026-11-17_1216` | v2: o LLM chama as ferramentas (`search_inside_incidents`, `find_similar_incidents`); 5 candidatos com trechos | 12 da E3 | certo aprofundado em 9/11; 2 chamadas malformadas |
| `2026-11-17_1222` | v2 + nova tentativa em chamada malformada | q01 e q07 | as duas aprofundadas |
| `2026-11-17_1320_perguntas_dificeis` | v2 | 20 difíceis | 4º–5º: 8/8; 6º ou abaixo: 2/12 (as 2 por consulta nova) |
| `2026-11-17_1432_perguntas_dificeis` | v3: 10 candidatos, o LLM lê só título e resumo; conserto de JSON sem fechar | 12 difíceis (6º ou abaixo) | 6º–10º: 6/6; além do 10º: 0/6 |
| `2026-11-17_1522` | v3 | 12 da E3 | certo aprofundado em 11/11; q12 (fora do corpus) procurou e encerrou sem aprofundar; 0 malformadas |
| `2026-11-17_1719_perguntas_dificeis` | v3 + A (`match` strong/partial/weak) + B (`alternative_query` executada em código) | 6 difíceis (além do 10º) | B achou o certo em 1/6 (q-242); A marcou incidentes errados como `strong` nas 6 |
| `2026-11-17_1741` | v3 + A + B, 3 em paralelo | 12 da E3 | certo aprofundado em 11/11, todos `strong`; B trouxe 2 incidentes por pergunta, quase sempre ruído |
| `conferencia_causa_correcao_2026-11-17.md` | v3 + A + B → v4 | 20 incidentes certos aprofundados | leitura dos trechos inteiros: correção completa em 11/20; com a consulta fixa separada em causa + correção (v4), 17/20 |
| `2026-11-17_1759` | v4: sem `match` e sem `alternative_query` (ganho pequeno demais), com `why`; consultas fixas de causa e de correção | q01, q07, q10 | 3/3 aprofundados, chamadas válidas |
| `2026-11-17_1831` + `2026-11-17_1840_perguntas_dificeis` | **v4 (versão atual), teste completo**, trechos do certo salvos inteiros | 12 da E3 + 20 difíceis | certo aprofundado: 11/11, 8/8 (4º–5º), 6/6 (6º–10º), 0/6 (além do 10º); causa 24/27 e correção 23/27 completas (ver conferência) |

Cuidados ao ler: cada versão rodou uma vez, e o modelo varia entre rodadas (temperatura 1,0). As
diferenças de 1 ou 2 perguntas são tendência, não prova.

## Troca de modelo (2026-11-18: o `openai/gpt-oss-20b` saiu do NIM)

Branch `e5-troca-modelo`, opção `--modelo` (o `.env` não muda). Mesmo agente, só o modelo trocado.

| Rodada | Modelo | Perguntas | Resultado principal |
|---|---|---|---|
| `2026-11-18_1200` + `1202_perguntas_dificeis` e `1221` + `1222_perguntas_dificeis` | nemotron-3.5-super-vl-120b-a12b, 2 rodadas | 12 da E3 + 20 difíceis | igual ao GPT-OSS nas duas: 11/11, 8/8, 6/6, 0/6; 0 problemas de chamada; ~12 s por pergunta |
| `2026-11-18_1208` + `1210_perguntas_dificeis` e `1221` + `1223_perguntas_dificeis` | nemotron-3.5-lightning-30b-a3b, 2 rodadas | 12 da E3 + 20 difíceis | 10/11 e 11/11 na E3 (1 vez respondeu ao analista em vez de buscar); 8/8, 6/6, 0/6; respostas vazias ocasionais |
| `2026-11-18_1206` | mistral-large-4-1t-a52b | 12 da E3 | 11/11, ~10 vezes mais lento (as difíceis foram canceladas) |
| `2026-11-18_1157` + `1158_perguntas_dificeis` | nemotron-3.5-super-vl, antes das correções | 12 + 20 | 2 respostas vazias → limite de tokens 4096 e nova tentativa em resposta vazia |
| `2026-11-18_1314` e `2026-11-18_1334` | nemotron-3.5-super-vl, 2 rodadas | **137 de sintoma da suíte da E2** (`perguntas_sintoma_e2.json`) | até o 10º lugar: 130/131 e 131/131; além do 10º: 0/6 nas duas; a única falha (q-006, rodada 1) foi a lista de argumentos mandada como texto, agora convertida em código |
| `2026-11-18_1405_perguntas_sintoma_e2_..._20cand` | nemotron-3.5-super-vl, **20 candidatos** (`--candidatos 20`) | 137 de sintoma | 135/137: resolveu as 4 com o certo entre o 11º e o 20º, sem perder nenhuma das 131 até o 10º. O padrão continua em 10 (decisão do André: poucos casos se beneficiam) |
| `2026-11-18_1424_perguntas_e2_completa_...` | nemotron-3.5-super-vl, 10 candidatos | **suíte inteira da E2: 295** (`perguntas_e2_completa.json`) | certo aprofundado em 284/284 até o 10º lugar (sintoma 131/131, causa 137/137, geral 16/16); 0/6 além do 10º; das 5 fora do corpus, 3 procuraram outros incidentes e encerraram sem aprofundar e 2 aprofundaram incidentes parecidos, com o `why` dizendo o que não bate; 298 chamadas, 0 problemas; 13 min 26 s |

Uma rodada de 295 com 4 em paralelo falhou inteira no embedding (`float != BFloat16`, várias threads na GPU ao mesmo
tempo). Corrigido com uma trava em `rag/busca.py` (`vetorizar`); a rodada que falhou foi apagada.

## Limitador de chamadas: comparação (2026-11-19)

Mesmo agente (modo atual, Nemotron 3.5 super-vl), as mesmas 32 perguntas (12 da E3 + 20 difíceis), 3 em paralelo:

| Rodadas | Versão | Certo aprofundado (31) | Perdidas por 429 | Avisos de 429 | Tempo |
|---|---|---|---|---|---|
| `2026-11-19_0642_sem-limitador` + `0646_perguntas_dificeis_sem-limitador` | sem `rag/limite_llm.py` (só 3 tentativas curtas do LangGraph) | 22 | 3 (q10, q-171, q-218) | ~40 | ~6 min |
| `2026-11-19_0654_com-limitador` + `0659_perguntas_dificeis_com-limitador` | com `rag/limite_llm.py` (`LLM_RPM=10`, espera de 30/60/120 s) | 25 | 0 | 20 | ~7,5 min |

O limitador eliminou as perdas e reduziu os 429 pela metade, com ~1,5 min a mais nas 32 perguntas.

## Os três modos de busca: atual, agêntico puro e híbrido (2026-11-18)

Os três ficam no código (`pesquisa.py`): o atual é o padrão; `--agentico` e `--hibrido` ligam os outros dois.

| Rodada | Modo | Perguntas | Resultado principal |
|---|---|---|---|
| `2026-11-18_1529_agentico` + `1540_perguntas_dificeis_agentico` | agêntico puro (`--agentico`): o LLM faz a 1ª busca | 12 da E3 + 20 difíceis, 1 por vez | 10/10 (E3), 5/7 (4º–5º), 2/6 (6º–10º), 4/5 além do 10º; 3 perguntas perdidas por 429 (antes do limitador) |
| `2026-11-18_2138_agentico` + `2146_perguntas_dificeis_agentico` | agêntico puro, 2ª rodada, com o limitador | 12 da E3 + 20 difíceis | 11/11, 7/8, 4/6, 2/6 além do 10º (24/31 no total, contra 21/31 na 1ª): o agêntico puro varia de uma rodada para outra; quando erra, o certo não aparece em nenhuma das buscas do LLM |
| `2026-11-18_1557_hibrido` + `1608_perguntas_dificeis_hibrido` | híbrido (`--hibrido`): consultas do LLM + a descrição original na 1ª busca | 12 da E3 + 20 difíceis, 2 em paralelo | 11/11, 8/8, 6/6, 4/6 além do 10º; 2 chamadas por pergunta; nenhuma perdida |
| `2026-11-18_1802_perguntas_sintoma_e2_hibrido` | híbrido, `LLM_RPM=10`, 2 em paralelo | 137 de sintoma | 130/131 até o 10º (a falha, q-227, tem vários casos parecidos de verdade), 4/6 além do 10º (modo atual: 0/6); 172 avisos de 429, todos resolvidos; 75 min, ~60 deles de espera |
| `2026-11-18_1825_..._hibrido_parcial` | híbrido, 1 por vez | 137 de sintoma, **interrompida** em 41 | 41/41; 429 continuou mesmo uma por vez (~1 a cada 1,3 pergunta) |

## O limite de requisições do NIM (testes de 2026-11-18)

O painel da conta mostra "Your API Rate Limit: Up to 40 rpm". A documentação pública não dá número, diz que o
limite varia por modelo e com o número de usuários, e a API não devolve cabeçalhos de limite.

| Teste | 429 |
|---|---|
| 12 chamadas curtas (~20 tokens), super-vl e Lightning alternados, espaçadas de 10 s (19:41) | 0 |
| 10 perguntas do híbrido, 1 por vez (`2016`) | 8 |
| as mesmas, com intervalo mínimo de 6 s entre chamadas (`2104`) | 10 (o espaçamento foi desfeito) |
| as mesmas, sem raciocínio interno, `--sem-raciocinio` (`2114`): saída ~10× menor | 8 |

Conclusão: não é bloqueio da conta (chamadas curtas passam), nem rajada (espaçar não ajudou), nem o tamanho da
saída (sem raciocínio não ajudou). Sobram o tamanho da entrada (~4.500 tokens nas chamadas do agente) ou um limite
real bem abaixo de 40/min e instável. O que ficou no código: `rag/limite_llm.py` (no máximo `LLM_RPM` = 10 por
minuto e espera de 30/60/120 s em 429), que absorveu todos os 429 sem perder perguntas; e a opção
`--sem-raciocinio` (desligada por padrão), que não muda o 429 mas reduz a saída sem perder qualidade nas 10
perguntas testadas (10/10). Para testes em lote, os 429 deixam as rodadas 2 a 3 vezes mais lentas; se isso
atrapalhar o projeto, a saída é um endpoint pago.

## Código em inglês: conferência (2026-11-23)

Depois da tradução do código e dos prompts para o inglês (modo atual, Nemotron 3.5 super-vl, 2 em paralelo):

| Rodada | Perguntas | Certo aprofundado | Chamadas de ferramenta |
|---|---|---|---|
| `research_2026-11-23_1300` + `1302_questions_hard` | 12 da E3 + 20 difíceis | 11/11, 8/8, 6/6, 0/6 (25/31), igual à versão em português | 0 malformadas, 1 campo completado em código; nenhum 429 perdido |

| `research_2026-11-23_1332_hybrid` + `1336_questions_hard_hybrid` | híbrido | 11/11, 8/8, 6/6, 5/6 (30/31); antes 29/31 | 62 chamadas, 0 malformadas, nenhum 429 |
| `research_2026-11-23_1342_agentic` + `1346_questions_hard_agentic` | agêntico puro | 11/11, 7/8, 5/6, 3/6 (26/31); antes 21/31 e 24/31 | 64 chamadas, 0 malformadas, nenhum 429 |

Os prompts em inglês não pioraram nenhum dos três modos. O híbrido continua o melhor (30/31; só a q-243, com o
certo em 12º, ficou de fora). O agêntico puro segue variando e perdendo casos que estão entre os 10 primeiros.
Num teste rápido de 1 pergunta, o híbrido não tinha achado o DAN-197; no `demo.py` e nas 32 achou, então foi
variação das consultas do LLM (`temperature=1.0`).
