# E5 — Benchmark nível 5: replay da decisão de aprofundamento (resultados)

**Data:** 02/12/2026 · **Protocolo:** `E5_RAG_Selection_Replay_Level5_Protocol.md` · **Status:** **encerrado** [D],
com a revisão externa aprovada. É o último benchmark diagnóstico da investigação do RAG.

**Marcação:**
- **[V]** verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão.

## 1. Execução e integridade [V]

**Arquivos:**
- `results/selection_replay_5_2026-12-02.jsonl` e `.manifest.json`;
- o registro protegido em `context_traces/selection_replay_5_2026-12-02/` (não versionado).

**Plano e chamadas:**
- hash do plano `2586e2ae…` e `frozen_sha256` `f14f2911…`, iguais aos do dry-run;
- 36 avaliações, todas concluídas, com **36 chamadas ao cliente**;
- **nenhum** retry, nenhum argumento inválido, nenhum ID rejeitado ou excedente.

**Revisão externa:** confirmou a integridade dos cinco arquivos, a associação dos 36 jobs e os hashes das **71
justificativas e consultas internas**. A reprodução local confere esses números e o SHA-256 do registro protegido.

## 2. Resultados A × B [V]

| | A (legacy) | B (legacy + instrução de comparação) |
|---|---|---|
| Avaliações | 18 | 18 |
| Esperado selecionado | **7** | **6** |
| Contextos difíceis (DAN-197, rodada 2 da Triagem) | 0/9 | 0/9 |
| Controles positivos | 7/9 | 6/9 |
| Pedidos de nova busca | 5 | 7 |
| Tokens de entrada | 50.751 | 52.533 |
| Tokens de saída | 17.326 | 20.386 |
| Tokens totais | 68.077 | 72.919 (**+7,1%**) |
| Tempo acumulado | 171,0 s | 169,3 s |

**Por contexto** (incidentes escolhidos em cada uma das 3 repetições; `—` = pediu nova busca, sem seleção):

| Contexto | A | B |
|---|---|---|
| DAN-197 t2 083817 | 115/106/184 · 106/115/184 · — | — · 115/134/106 · — |
| DAN-197 t2 083849 | 115/114/134 · 114/134/035 · 115/134/075 | 114/115/075 · 115/114/106 · 115/114/075 |
| DAN-197 t2 083927 | 115/184/106 · — · — | — · — · 115/106/184 |
| DAN-197 t1 (controle) | **197**/134/075 · — · — | — · — · — |
| DAN-018 t1 (controle) | **018**/098/029 · **018**/098/029 · 098/**018**/029 | 098/**018**/029 (×3) |
| DAN-211 t1 (controle) | **211**/020 · **211**/020/109 · **211**/020/219 | **211**/020/096 · **211**/020/109 (×2) |

**Observações:**
- **Contextos difíceis:** o DAN-115 foi selecionado **5 vezes em cada variante**, e o DAN-197 nunca.
- **DAN-018:** selecionado nas 3 repetições de cada variante; em B, o DAN-098 ficou sempre em 1º.
- **DAN-211:** selecionado nas 3 repetições de cada variante.
- **Controle DAN-197 t1:** selecionado 1 vez em A. As outras escolhas de A e as 3 de B foram pedidos de nova busca.
- **Pedidos de nova busca:** são decisões do modelo de buscar mais antes de aprofundar, não falhas definitivas da
  investigação. Na execução real, a busca seguinte poderia levar a outra seleção. O replay não a executa.

## 3. Conclusão [D]

- **B não melhorou a seleção** (7 contra 6 esperados selecionados; 0/9 nos difíceis nas duas variantes) e
  **aumentou o consumo total de tokens em 7,1%**.
- **A instrução B não será adotada**, e não haverá outro ciclo de otimização do prompt nesta etapa.
- **Hipótese não confirmada [A]:** a hipótese de preferência geográfica e terminológica não foi confirmada nem
  descartada. A instrução geral não mudou a escolha nos contextos difíceis.

## 4. Limitações

- **Amostra pequena:** 6 contextos e 3 repetições. Os três contextos difíceis são do **mesmo incidente**, e nem
  contextos nem repetições contam como observações independentes.
- **Uma única instrução B**, com temperatura 1,0 no Pesquisa.
- **Replay:** a decisão é avaliada com o histórico congelado. Os pedidos de nova busca não são seguidos.
- **Justificativas:** a qualidade não foi avaliada formalmente; os textos estão no registro protegido.
