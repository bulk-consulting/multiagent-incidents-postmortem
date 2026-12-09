# E5 — Comparação A × C × D do Agente Pesquisa (01/12/2026)

Este documento encerra a etapa experimental das skills do Agente Pesquisa. Ele compara:

| Config. | Modo | O que muda |
|---|---|---|
| **A** | `legacy` | o prompt de sistema legado (1.968 caracteres), igual em todas as chamadas |
| **C** | `conditional` | as skills extraídas do legado, escolhidas pelo código a cada chamada |
| **D** | `conditional_procedural` | a mesma seleção de C, com skills procedurais (como usar as ferramentas) |

Documentos anteriores:
- `E5_baseline_pesquisa_2026-12-01.md`: baseline A;
- `E5_comparacao_pesquisa_A_C_2026-12-01.md`: A × C;
- `E5_alteracoes_pesquisa.md`: diferenças textuais de cada configuração.

A investigação do RAG que este resultado motivou está em `docs/E5_Orchestrated_Multi_Agent_System/E5_RAG_Diagnostic_Audit.md`.

**Todas as métricas foram recalculadas a partir dos 12 JSONs originais.** Os números de A e de C coincidem com os
documentos anteriores, e foi corrigida uma classificação qualitativa (DAN-211, seção 7).

**Como ler.** Separamos três tipos de informação:
- **métricas determinísticas:** contagens tiradas dos registros;
- **indicadores heurísticos:** contagens por palavras-chave, que são aproximações;
- **avaliações qualitativas:** leitura manual de uma pessoa, sem a ficha padronizada.

Nenhuma diferença abaixo é estatisticamente demonstrada. As 108 observações por configuração são 12 incidentes × 3
variações de entrada × 3 repetições, não 108 incidentes independentes. Há **uma única** execução integrada por
configuração.

## 1. Arquivos e validação das entradas

| Config. | Pesquisa isolada (3 execuções × 36 rodadas) | Pesquisa → Diagnóstico (1 execução × 12 casos) |
|---|---|---|
| A | `research_scenarios_2026-12-01_{1452,1510,1518}_hybrid_rewrite.json` | `diagnosis_cases_2026-12-01_1532_loop.json` |
| C | `…_{1614,1622,1631}_hybrid_rewrite_conditional.json` | `…_1646_loop_conditional.json` |
| D | `…_{1720,1729,1737}_hybrid_rewrite_conditional_procedural.json` | `…_1751_loop_conditional_procedural.json` |

O que foi validado nos arquivos:
- **Mesmas entradas:** os 36 textos e os `messages_chars` da 1ª chamada são idênticos nas 9 execuções isoladas.
  Nas 3 integradas, a descrição, a triagem e a rodada da Triagem (1) também são iguais, sem incidente escondido.
- **Modos:** A não registra modo, porque rodou antes da Fase 2. C registra `conditional` nas 219 chamadas e D,
  `conditional_procedural` nas 223.
- **Skills, tamanhos e hashes** (iguais aos recalculados a partir do código atual, commit `2984c15`):

  | Config. | 1ª chamada | Chamadas seguintes |
  |---|---|---|
  | A | 1.968 caracteres (hash não registrado) | 1.968 |
  | C | `incident-search`, 1.576, `58cef631…` | `incident-search` + `incident-selection`, 1.931, `db18b463…` |
  | D | `incident-search`, 3.069, `f8f4bf82…` | `incident-search` + `incident-selection`, 4.961, `b6ec1954…` |

  Os hashes de D correspondem às skills **depois** dos ajustes da revisão externa: as execuções de D começaram às
  17:20, e os ajustes foram feitos às 17:17.
- **Contabilidade de tokens:** em todas as 663 chamadas, entrada + saída = total. O `usage_total` de cada rodada é
  a soma das suas chamadas. Nenhuma chamada ficou sem `usage`.
- **1ª chamada:** a entrada é a mesma nas 3 execuções de cada configuração, para cada uma das 36 entradas.
  Diferenças exatas, iguais nas 36: **A − C = 94 tokens; D − C = +317 tokens; D − A = +223 tokens.**

## 2. Pesquisa isolada — por execução

| Execução | Recup. | Selec. | Selec. / recup. | Nos achados | Em 1º | Chamadas | Rodadas com 3 | Lembretes | Tokens totais | Mediana por rodada | Modelo (med.) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A1 14:52 | 34 | 32 | 32/34 | 33 | 28 | 73 | 1 | 1 | 191.929 | 5.164 | 4,0 s |
| A2 15:10 | 34 | 33 | 33/34 | 34 | 31 | 75 | 3 | 3 | 198.867 | 5.148 | 5,4 s |
| A3 15:18 | 31 | 30 | 30/31 | 31 | 29 | 73 | 1 | 1 | 194.068 | 5.142 | 4,9 s |
| C1 16:14 | 33 | 32 | 32/33 | 33 | 29 | 74 | 2 | 2 | 188.962 | 5.024 | 6,3 s |
| C2 16:22 | 32 | 31 | 31/32 | 32 | 27 | 73 | 1 | 1 | 185.636 | 4.945 | 5,1 s |
| C3 16:31 | 31 | 31 | 31/31 | 31 | 29 | 72 | 0 | 0 | 181.496 | 5.016 | 5,35 s |
| D1 17:20 | 32 | 31 | 31/32 | 32 | 29 | 74 | 2 | 2 | 235.316 | 6.090 | 6,4 s |
| D2 17:29 | 34 | 33 | 33/34 | 34 | 30 | 75 | 3 | 3 | 248.131 | 6.330 | 5,2 s |
| D3 17:37 | 34 | 31 | 31/34 | 32 | 31 | 74 | 2 | 2 | 241.443 | 6.288 | 5,8 s |

Nas 9 execuções:
- nenhum erro, nenhum argumento inválido e nenhum conserto automático;
- nenhum aprofundamento feito pelo código;
- nenhuma rodada com 4 chamadas;
- `finish_reason` sempre `tool_calls`.

Definições:
- **Recuperado:** o post-mortem esperado chegou à lista apresentada ao modelo.
- **Selecionado:** o modelo chamou `search_inside_incidents` para ele.
- **Nos achados:** está entre os até 8 achados entregues ao Diagnóstico.

## 3. Pesquisa isolada — consolidado (108 observações por configuração)

| Métrica | A | C | D |
|---|---|---|---|
| Recuperado (faixa por execução) | 99 (31–34) | 96 (31–33) | **100** (32–34) |
| Selecionado (faixa) | 95 (30–33) | 94 (31–32) | 95 (31–33) |
| Selecionado entre os recuperados | 95/99 (96%) | 94/96 (98%) | 95/100 (95%) |
| Presente nos achados | 98 | 96 | 98 |
| Chamadas ao modelo | 221 | 219 | 223 |
| Rodadas com 3 chamadas = lembretes | 5 | 3 | 7 |
| Tokens de entrada | 452.775 | 433.390 | **567.177** |
| Tokens de saída | 132.089 | 122.704 | **157.713** |
| Tokens totais | 584.864 | 556.094 | **724.890** (+24% sobre A, +30% sobre C) |
| Tokens por rodada (mediana) | 5.159 | 5.002 | 6.255 |
| Tempo do modelo por chamada (mediana / média) | 4,6 / 6,42 s | 5,4 / 7,17 s | 5,7 / 7,26 s |

Tokens por chamada:

| | 1ª chamada (entrada / saída) | 2ª chamada (entrada / saída) | 3ª chamada (n; entrada / saída) |
|---|---|---|---|
| A | 130.854 / 28.351 | 302.814 / 97.382 | 5; 19.107 / 6.356 |
| C | 120.702 / 28.260 | 301.620 / 91.669 | 3; 11.068 / 2.775 |
| D | 154.938 / **41.312** | 381.796 / 105.325 | 7; 30.443 / 11.076 |

Leitura:
- **Recuperação e seleção ficaram na mesma faixa nas três configurações.** As faixas por execução se sobrepõem.
  D teve a maior recuperação (100) e a mesma seleção de A (95), mas a seleção entre os recuperados não melhorou.
- **D custa mais.**
  - Na entrada, o aumento é determinístico (+317 tokens na 1ª chamada; ~+640 de prompt nas seguintes).
  - A saída também cresceu, sobretudo na 1ª chamada (+46% sobre C). Não é efeito mecânico do prompt: com mais
    instruções, o modelo escreve e raciocina mais antes de chamar a ferramenta.
- **A latência variou entre execuções** dentro de cada configuração (A: 4,0–5,4 s; D: 5,2–6,4 s) e não pode ser
  atribuída à configuração.

## 4. Aderência às instruções procedurais (determinística, com indicadores heurísticos)

| Indicador | A | C | D | Instrução de D relacionada |
|---|---|---|---|---|
| Chamadas de busca com exatamente 2 consultas | 57/113 | 80/111 | **115/115** | "Write up to 2 queries" |
| Chamadas de busca com 3 consultas (a 3ª é descartada pelo código) | **56/113** | 31/111 | 0 | — |
| Aprofundamentos com 3 incidentes / com 1 | 61 / 23 de 108 | 62 / 21 | 69 / 13 | "Choose up to 3 incidents in one call" |
| `why` vazio | 0 | 0 | 0 | — |
| `why` que menciona gatilho ou mudança (heurística) | 108/254 (43%) | 98/257 (38%) | 156/272 (57%) | "say what matches (component, trigger, symptoms)" |
| `why` que menciona o que é desconhecido ou diferente (heurística) | 37/254 (15%) | 44/257 (17%) | **114/272 (42%)** | "and what is still unknown or different" |
| Consulta de aprofundamento genérica ("root cause and fix") | 0 | 0 | 0 | "Use your query for the detail you still need" |
| Consultas com termos genéricos (heurística ampla) | 40% | 37% | 40% | "Do not use words that match almost any incident…" |

Leitura:
- **D mudou o comportamento formal do modelo no sentido das instruções:**
  - sempre 2 consultas;
  - mais aprofundamentos com 3 incidentes;
  - `why` mais específico, com o que ainda é desconhecido.
- **Isso não se converteu em mais seleções corretas** (seção 3).
- O indicador de termos genéricos é grosseiro (inclui "failure" e "incident") e não mostra mudança.
- **Achado de implementação (A e C):** o modelo frequentemente pedia 3 consultas. O código usa só as 2 primeiras
  (`agents/research/tools.py:124`, `[:MAX_QUERIES_PER_CALL]`) e descarta a terceira sem avisar o modelo. Na
  reprodução com o índice atual, algumas dessas terceiras consultas colocavam o post-mortem esperado entre os 5
  primeiros (detalhes na auditoria do RAG).

## 5. Por incidente (9 observações por incidente e configuração)

| Incidente | A recup./selec./achados | C | D | Lembretes A/C/D |
|---|---|---|---|---|
| DAN-004, 017, 104, 116, 121, 145, 154, 211 | 9/9/9 | 9/9/9 | 9/9/9 | 0/0/0 |
| DAN-164 | 9/9/9 | 9/9/9 | 9/9/9 | 0/0/1 |
| **DAN-197** | 9/6/9 | 9/7/9 | 9/6/9 | 3/2/4 |
| **DAN-018** | 6/5/5 | 5/5/5 | 7/5/5 | 0/1/1 |
| **DAN-125** | 3/3/3 | 1/1/1 | 3/3/3 | 2/0/1 |

Falhas por rodada (soma das 3 execuções):

| | Recuperado e não selecionado | Não recuperado |
|---|---|---|
| A | DAN-197 r2 ×3; DAN-018 r2 ×1 | DAN-125 ×6; DAN-018 ×3 |
| C | DAN-197 r2 ×2 | DAN-125 ×8; DAN-018 ×4 |
| D | DAN-197 r2 ×3; DAN-018 r1 ×1 e r3 ×1 | DAN-125 ×6; DAN-018 ×2 |

- **DAN-197 r2** não é selecionado em 8 de 9 observações, nas três configurações. É recuperado sempre, em 2º
  lugar. Os registros mostram que o texto dessa variação não traz o sintoma que distingue o caso (fato
  histórico; ver a auditoria do RAG).
- **DAN-125 e DAN-018** falham sobretudo na recuperação. O código tem um limite de incidentes extras na 1ª busca.
  Uma **reprodução com o índice atual**, que concorda com os registros em 54 de 54 rodadas, indica que esse limite
  cortou o esperado em 13 das 32 ausências na 1ª busca. É uma reprodução, não um registro histórico do que o modelo
  recebeu.
- Combinações de rodada e caso que mudaram de resultado entre execuções: A 4, C 3, D 5.

## 6. Pesquisa → Diagnóstico (1 execução por configuração)

| Métrica (determinística) | A | C | D |
|---|---|---|---|
| Erros | 0 | 0 | 0 |
| Tempo total | 7,6 min | 7,3 min | 9,4 min |
| Recuperado em alguma busca, incluindo o refinamento | 11/12 | 12/12 | 11/12 |
| Selecionado em alguma rodada | 11/12 | 11/12 | 11/12 |
| Nos achados finais | 11/12 | 11/12 | 11/12 |
| Hipótese principal cita o post-mortem esperado | 8/12 | 8/12 | **10/12** |
| Alguma hipótese cita o post-mortem esperado | 10/12 | 8/12 | 10/12 |
| Hipótese principal com confiança `high` | 8 | 9 | 9 |
| Evidência suficiente → relatório | 10 | 11 | **12** |
| Pergunta ao analista | 2 | 1 | 0 |
| Rodadas de busca (total) / de refinamento | 18 / 6 | 18 / 6 | 18 / 6 |
| Refinamentos que aprofundaram direto, sem `find_similar_incidents` | 3/6 | 5/6 | 5/6 |
| Chamadas do Pesquisa / turnos do Diagnóstico | 36 / 19 | 33 / 18 | 34 / 18 |

O experimento integrado **não registra** tokens, skills ativas por chamada nem o conteúdo entregue ao Diagnóstico.

Rodadas de refinamento:
- **DAN-125:**
  - em C, a `refinement_search` trouxe o post-mortem esperado em 5º de 10 candidatos, mas ele não foi selecionado
    nem entrou nos achados;
  - em D, ele não apareceu em nenhuma busca;
  - em A, não houve refinamento.
- **DAN-197:** D fez 2 rodadas (A e C, 1). No refinamento, D chamou `find_similar_incidents`, que também refaz a
  busca pela descrição (ver a auditoria).
- **DAN-154:** a rodada 2 de D usou 2 chamadas. Em A e C, foi 1.
- **Os demais refinamentos** aprofundaram direto os candidatos da `refinement_search`, o comportamento que a skill
  de D descreve. A e C já faziam isso na maioria dos casos.

## 7. Hipóteses finais (avaliação qualitativa manual)

**Citar o post-mortem esperado não é o mesmo que acertar a causa, e ir para relatório não é o mesmo que acertar o
diagnóstico.**

| Incidente | A | C | D |
|---|---|---|---|
| DAN-004, 017, 104, 145, 197 | compatível | compatível | compatível |
| DAN-116 | compatível | compatível, menos específica | compatível, menos específica |
| DAN-211 | **compatível, incompleta** | compatível, incompleta | compatível, incompleta |
| DAN-164 | parcial | **compatível** | parcial |
| DAN-125 | parcial (sem citar o esperado) | parcial (idem) | parcial (idem) |
| DAN-154 | pergunta ao analista | pergunta ao analista | **compatível, com relatório** (`medium`) |
| DAN-018 | pergunta ao analista | **incorreta** (`high`, sem citar o esperado) | **incorreta, citando o esperado** (`high`) |
| DAN-121 | ambígua | ambígua; esperado em nenhuma hipótese | ambígua; esperado em nenhuma hipótese |

O que cada linha quer dizer:
- **DAN-211:** as três hipóteses explicam a lentidão do Consul pelo streaming e pela carga. A causa documentada tem
  dois problemas independentes, e a outra metade (BoltDB) não aparece. Isso corrige a classificação "compatível"
  dada a A e C em `E5_comparacao_pesquisa_A_C_2026-12-01.md`. Na **reprodução com o índice atual** (auditoria do
  RAG), o trecho sobre o BoltDB é recuperado pelas consultas registradas, mas fica depois do corte de 900
  caracteres. O conteúdo efetivamente entregue naquelas execuções não foi registrado.
- **DAN-164:** só C cita a remoção do diretório de dados errado. Na reprodução, a mesma evidência chegou ao
  Diagnóstico nas três configurações (seção 4 da auditoria).
- **DAN-125:** nenhuma das três cita o esperado. Todas acertam a falta de capacidade do banco depois da redução do
  plano, mas atribuem o mecanismo ao esgotamento de conexões.
- **DAN-154:** em D, a hipótese principal cita o esperado ("valid configuration change triggered a latent software
  bug"), compatível com a causa.
- **DAN-018:**
  - em C, a hipótese `high` culpa a revisão do backend e não cita o esperado;
  - em D, a hipótese principal cita o DAN-018 com `high`, mas culpa a revisão do backend, enquanto a causa real é
    um bug no dashboard que gerava requisições em excesso;
  - a 2ª hipótese de D (`medium`, também citando o DAN-018: a atualização do console gerou requisições em excesso)
    está correta. **É o exemplo mais claro de que citar o esperado não é diagnosticar.**
- **DAN-121:** o próprio post-mortem não estabelece a causa.

Resumo:
- hipóteses principais compatíveis: A 7, C 8, D 8;
- incorretas com relatório: A 0, C 1, D 1;
- sem relatório: A 2, C 1, D 0.

Com uma execução de cada lado, as diferenças são de um ou dois casos.

## 8. Conclusões

1. **As três configurações funcionam como especificado.** A seleção seguiu a matriz em 100% das chamadas, e os
   hashes, os tamanhos e a contabilidade de tokens conferem. Não houve erros.
2. **D mudou o comportamento formal do modelo** na direção das instruções: 2 consultas por busca, mais
   aprofundamentos com 3 incidentes e `why` mais específico. **Não mudou** a recuperação nem a seleção do
   incidente esperado além da variação entre execuções.
3. **D custa ~24% mais tokens que A** (e ~30% mais que C), com entrada e saída maiores.
4. **No integrado, D chegou a mais relatórios e a mais hipóteses principais citando o esperado,** mas manteve uma
   hipótese incorreta com confiança `high` (DAN-018). Uma execução não permite atribuir essas diferenças à
   configuração.
5. **Os problemas persistentes não parecem ser só de instrução.** A auditoria do RAG comprova pelo código e pelo
   banco mecanismos de implementação e de representação, independentes do prompt. O peso de cada um nas falhas foi
   estimado por reprodução, não por registro histórico:
   - o limite de 5 incidentes extras na 1ª busca;
   - a 3ª consulta descartada em silêncio;
   - candidatos apresentados só com título e resumo;
   - trechos cortados em 700 e 900 caracteres, quando os chunks têm mediana de ~1.300.

   Esses mecanismos explicam parte das falhas atribuídas à seleção.

**Recomendação:** encerrar a comparação de prompts aqui, sem adotar D como padrão. O próximo passo é o benchmark
isolado do RAG proposto na auditoria, antes de qualquer nova variação de prompt.

## 9. Limitações

- 3 repetições isoladas e **1** execução integrada por configuração.
- O Pesquisa roda com temperatura 1.0.
- As 108 observações são correlacionadas (12 incidentes).
- O experimento integrado não registra tokens, skills nem o contexto entregue ao Diagnóstico.
- A rodou com o commit `d67bd1f`, C com o `c13ff4b` e D com o código do `2984c15`. O caminho `legacy` é o mesmo.
- Indicadores heurísticos de aderência são aproximações por palavras-chave.
- A avaliação qualitativa é de uma pessoa, sem a ficha padronizada.
- A latência depende da fila do NIM gratuito.
