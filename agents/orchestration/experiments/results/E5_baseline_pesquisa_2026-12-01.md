# E5 — Baseline do Agente Pesquisa (Fase 0A, 01/12/2026)

Este é o primeiro baseline do plano de Agent Skills
(`docs/E5_Orchestrated_Multi_Agent_System/E5_Agent_Skills_Implementation_Plan.md`, Fase 0A). Ele mede o Pesquisa
como está hoje (**configuração A**, prompts atuais), para servir de comparação quando as skills entrarem (Fase 2).

**As faixas abaixo vêm de 3 execuções. São referências descritivas da variação observada, não demonstrações
estatísticas** (plano, seção 14.2).

Este registro tem **dois experimentos distintos**. Os resultados de um **não** se somam aos do outro como se fossem
uma única amostra:

| | Pesquisa isolada (seções "Configuração" a "Limitações") | Pesquisa → Diagnóstico (seção "Referência funcional integrada") |
|---|---|---|
| Script | `run_research_scenarios.py --inputs concat` | `run_diagnosis_cases.py --loop` |
| Incidentes | 12 | 12 |
| Entradas por incidente | 3 (uma por rodada da Triagem) | 1 (rodada 1 da Triagem) |
| Cenários por execução | 36 | 12 |
| Execuções | 3 | 1 |
| Observações | **108** | **12** (com até 3 rodadas de investigação e refinamento cada) |
| Agentes | Pesquisa | Pesquisa e Diagnóstico (Triagem salva; sem Relatório) |
| O que avalia | recuperação, seleção, uso das ferramentas, tokens e latência | interação entre os agentes e as decisões do Diagnóstico |
| Tokens | sim, por chamada | não |

## Configuração

| Item | Valor |
|---|---|
| Código | branch `skills` (commit `1dfe488`) + a instrumentação da Fase 0A, ainda sem commit (`agents/research/agent.py`, `_call_llm`; `run_research_scenarios.py`) |
| Modelo | `nvidia/nemotron-3.5-super-vl-120b-a12b` (NIM), temperatura 1.0, raciocínio ligado, `max_tokens` 4.096 |
| Limites do agente | `MAX_LLM_CALLS = 4`, `MAX_FIND_SIMILAR = 2`, `AUTO_DEEPEN = 2` (sem alteração) |
| Ritmo | `LLM_RPM = 10`; 3 casos em paralelo (`--parallel 3`, padrão) |
| Entradas | `--inputs concat`: 12 casos reescritos × 3 rodadas da Triagem = 36 rodadas por execução |
| Banco | 212 post-mortems, 2.387 trechos |
| Comando | `NVIDIA_USAGE_TELEMETRY_ENABLED=false multiagent_env/bin/python -I agents/orchestration/experiments/run_research_scenarios.py --inputs concat` |

Arquivos de resultado:
- `research_scenarios_2026-12-01_1452_hybrid_rewrite.json`;
- `research_scenarios_2026-12-01_1510_hybrid_rewrite.json`;
- `research_scenarios_2026-12-01_1518_hybrid_rewrite.json`.

## Resultados

| Métrica | Exec. 1 (14:52) | Exec. 2 (15:10) | Exec. 3 (15:18) | Faixa |
|---|---|---|---|---|
| Erros | 0 | 0 | 0 | 0 |
| Certo encontrado | 34/36 | 34/36 | 31/36 | 31–34 |
| **Certo aprofundado** | **32/36** | **33/36** | **30/36** | **30–33** |
| Aprofundado, entre os encontrados | 32/34 | 33/34 | 30/31 | — |
| Chamadas ao modelo | 73 | 75 | 73 | 73–75 |
| Rodadas com 3 chamadas | 1 | 3 | 1 | 1–3 |
| Lembretes (`DEEPEN_NOW`) | 1 | 3 | 1 | 1–3 |
| Aprofundamento pelo código (`_auto_deepen`) | 0 | 0 | 0 | 0 |
| Argumentos inválidos / consertados | 0 / 0 | 0 / 0 | 0 / 0 | 0 |
| Chamadas sem `usage` do provedor | 0 de 73 | 0 de 75 | 0 de 73 | 0 |
| `finish_reason` | `tool_calls` em 73 | `tool_calls` em 75 | `tool_calls` em 73 | sempre `tool_calls` |

A faixa de 30–33 é a mesma observada nas execuções de 30/11 (`research_scenarios_2026-11-30_*`, de 30 a 33 de 36).

### Tokens (contagem do provedor)

| Métrica | Exec. 1 | Exec. 2 | Exec. 3 |
|---|---|---|---|
| Total da execução (36 rodadas) | 191.929 | 198.867 | 194.068 |
| Entrada / saída da execução | 148.118 / 43.811 | 155.716 / 43.151 | 148.941 / 45.127 |
| Por rodada, mediana (mín–máx) | 5.164 (4.403–10.436) | 5.148 (4.603–10.345) | 5.142 (4.531–10.877) |
| Rodada com 2 chamadas, mediana | 5.163 | 5.117 | 5.121 |
| Rodada com 3 chamadas | 10.436 | 9.670 (9.168–10.345) | 10.877 |

Por chamada (mediana, nas 3 execuções):

| Chamada | Entrada | Saída | Texto das mensagens (caracteres) | O que foi enviado |
|---|---|---|---|---|
| 1ª | 1.204 (igual nas 3: soma de 43.618) | 246–262 | ~930 | prompt de sistema (1.968 caracteres) + esquema das ferramentas + descrição e sintomas |
| 2ª | 2.765–2.822 | 775–920 | ~6.400–6.500 | + resultado de `find_similar_incidents` (até 15 incidentes com título e resumo) |
| 3ª (quando houve) | 3.693–3.910 | 700–1.792 | ~11.000–12.000 | + 2ª busca e lembrete |

### Tempo

| Métrica (mediana) | Exec. 1 | Exec. 2 | Exec. 3 |
|---|---|---|---|
| Chamada ao modelo (`model_seconds`) | 4,0 s | 5,4 s | 4,9 s |
| Chamada com as esperas do ritmo (`seconds`) | 7,6 s | 11,9 s | 13,1 s |
| Rodada inteira | 47 s | 40,5 s | 41 s |

## Leitura

1. **A 1ª chamada tem entrada determinística.** A soma foi de 43.618 tokens nas 3 execuções: mesmo prompt e mesmas
   entradas dão a mesma contagem. A partir da 2ª chamada a entrada varia, porque depende das consultas que o modelo
   escreveu.
2. **O maior bloco de entrada é o resultado da busca, não as instruções.** Da 1ª para a 2ª chamada, o texto enviado
   sobe ~5.500 caracteres e a entrada sobe ~1.600 tokens.
   - Na 1ª chamada, o prompt de sistema e o esquema das ferramentas (~3.400 caracteres) são a maior parte da
     entrada.
   - Na 2ª chamada, são cerca de um terço.
   - Isso é estimado por caracteres (~3,6 caracteres por token nesta medição). Reforça o que o plano diz: a
     economia possível com skills está na 1ª chamada e é pequena em valor absoluto.
3. **Uma chamada a mais dobra o custo da rodada.** Rodadas com busca repetida (3 chamadas) custam ~10 mil tokens,
   contra ~5,1 mil das rodadas normais. Elas aparecem sobretudo no DAN-197 (3 das 5 rodadas com 3 chamadas) e no
   DAN-125 (2).
4. **A saída cresce na 2ª chamada** (775–920 contra ~250 tokens). A hipótese é o raciocínio do modelo, que está
   ligado e entra na contagem de saída. Não foi verificado.
5. **Dois terços do tempo das chamadas são espera do ritmo.** A diferença entre `seconds` e `model_seconds` é a
   fila do limite de 10 chamadas por minuto, com 3 casos em paralelo. Para comparar latência, usar
   `model_seconds`. Mesmo esse tempo variou entre as execuções (mediana de 4,0 a 5,4 s), então comparações de tempo
   precisam de mais repetições que as de qualidade.

### Onde o agente falha

Aprofundamentos do post-mortem certo, por caso, em 9 rodadas (3 rodadas × 3 execuções):

| Caso | Aprofundado | Tipo de falha |
|---|---|---|
| DAN-004, 017, 104, 116, 121, 145, 154, 164, 211 | 9/9 | — |
| DAN-197 | 6/9 | **seleção:** na rodada 2, o certo foi **encontrado e não aprofundado nas 3 execuções**, mesmo com o lembrete numa delas |
| DAN-018 | 5/9 | **busca:** na maior parte das falhas o certo não apareceu entre os encontrados; numa (exec. 1, rodada 2) apareceu e não foi aprofundado |
| DAN-125 | 3/9 | **busca:** o certo não aparece (limitação conhecida, `agents/research/README.md`) |

Só 4 das 36 combinações de rodada e caso mudaram entre as execuções, todas no DAN-018 e no DAN-125. A exec. 3 teve
30/36 porque a busca não trouxe o certo em mais rodadas desses dois casos (31 encontrados contra 34), não por erro
de seleção.

**Para a Fase 2:**
- a rodada 2 do DAN-197 é o caso estável de erro de **seleção**, o alvo de `incident-selection`;
- DAN-018 e DAN-125 dependem das consultas e da busca, o alvo de `incident-search`, com limite na própria base.

## Limitações

- **Só 3 execuções.** As faixas descrevem a variação observada e não provam equivalência nem diferença.
- **Nenhuma chamada terminou em texto ou foi cortada** (`finish_reason` sempre `tool_calls`). Os registros desses
  dois casos não puderam ser observados.
- **Zeros possivelmente falsos:** o `ChatNVIDIA` preenche com 0 um subcampo que falte no `usage`. Não houve zeros
  nesta medição.
- **`messages_chars` não conta tudo:** ficam de fora os argumentos das tool calls e o esquema das ferramentas.
- **Chamadas que falham com exceção** (repetidas pelo `RetryPolicy`) não entram no `llm_calls`. Não houve nenhuma
  nesta medição.
- **Mede só o Pesquisa.** A interação com o Diagnóstico está na seção seguinte, num experimento separado.

## Referência funcional integrada — Pesquisa → Diagnóstico

Este é um experimento separado da Pesquisa isolada (ver a tabela no início): 12 incidentes, uma entrada por
incidente (a conversa da rodada 1 da Triagem, salva em `triage_scenarios_2026-11-23_2116_ask-trigger_rewrite.json`),
**uma execução**. Cada caso tem até 3 rodadas de investigação: enquanto o Diagnóstico pede `refine_search`, o
Pesquisa roda de novo com o pedido.

- **Comando:**
  `NVIDIA_USAGE_TELEMETRY_ENABLED=false multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_cases.py --loop`
- **Resultado:** `diagnosis_cases_2026-12-01_1532_loop.json`
- **Comparação:** `diagnosis_cases_2026-11-30_1428_loop.json`, o mesmo script e os mesmos casos, com o código de
  30/11 antes da instrumentação. A instrumentação não muda o comportamento do agente.

| Métrica | 30/11 (`1428_loop`) | 01/12 (`1532_loop`) |
|---|---|---|
| Erros | 0 | 0 |
| Tempo total | 6,2 min | 7,6 min |
| Certo aprofundado em alguma rodada | 11/12 | 11/12 |
| Hipótese principal cita o post-mortem esperado | 10/12 | 8/12 |
| Evidência suficiente → relatório | 11 | 10 |
| Perguntas ao analista (`ask_analyst`) | 1 (DAN-154) | 2 (DAN-154, DAN-018) |
| Casos com 1 / 2 / 3 rodadas de busca | 8 / 3 / 1 | 8 / 2 / 2 |
| Chamadas do Pesquisa / turnos do Diagnóstico | 31 / 17 | 36 / 19 |

### Citar o post-mortem esperado não é o mesmo que acertar a causa

A métrica "hipótese principal cita o post-mortem esperado" olha só os IDs em `based_on`. Ela não diz se a
hipótese é **semanticamente compatível com a causa real** (`discovered_later` em `DAN-xxx_rewrite.json`). Os dois
critérios divergem nos dois sentidos:

- uma hipótese pode citar outros post-mortems e ainda descrever uma causa parecida com a real (DAN-125, abaixo);
- uma hipótese pode citar o post-mortem esperado e não capturar a causa documentada (DAN-164, abaixo).

A compatibilidade semântica só é avaliada lendo à mão. Nas próximas fases, ela entra na ficha padronizada do
plano (seção 14.4).

### Casos observados em 01/12

| Caso | O que aconteceu | Leitura |
|---|---|---|
| **DAN-125** | A busca não trouxe o post-mortem esperado. O Diagnóstico aceitou, com confiança `high` e evidência suficiente, uma hipótese baseada em DAN-096 e DAN-101: reduzir o plano do Postgres gerenciado e concentrar o pool de conexões num único host deixou o banco sem capacidade no pico, **esgotando as conexões**. | A hipótese **identifica corretamente a insuficiência de capacidade do banco**, mas atribui o mecanismo ao **esgotamento de conexões**. Isso não corresponde integralmente à causa documentada: CPU saturada numa instância menor, seguida da cascata de health checks e de autoscaling. O post-mortem diz que a configuração centralizada do pgbouncer foi revertida, mas não a estabelece como causa. Em 30/11, com o post-mortem esperado aprofundado, a hipótese citava o DAN-125 e falava em memória e CPU, mais o pgbouncer como gargalo. Pela métrica de IDs, conta como erro; pela leitura, é **parcialmente compatível**. |
| **DAN-121** | O post-mortem esperado é a **2ª hipótese** (`medium`). A 1ª, também `medium`, cita o DAN-109 (queda de rede derrubando nós de cache). O agente gerou o relatório. | O próprio post-mortem diz que a causa definitiva não foi estabelecida (dois problemas quase simultâneos). É um caso ambíguo: a ordem entre as duas hipóteses `medium` não é um erro claro. |
| **DAN-154** | Igual a 30/11. O post-mortem esperado é a 2ª hipótese, com `same_mechanism = no`. Depois de 3 rodadas, o agente pergunta ao analista. | Nenhum relatório errado. O Diagnóstico não aceitou a evidência como suficiente, que é o comportamento que as regras de `rules.decide` pedem. |
| **DAN-018** | O post-mortem esperado **foi aprofundado**, mas o Diagnóstico não o usou em nenhuma hipótese: a principal cita DAN-015 e DAN-009 (`medium`, mecanismo diferente). Depois de 3 rodadas, pergunta ao analista. | A falha mudou de lugar. Em 30/11, a busca não trouxe o esperado e o Diagnóstico aceitou, com confiança `high`, uma causa errada (DAN-098). Em 01/12, a busca trouxe o esperado e **o Diagnóstico não o reconheceu**, mas também não gerou relatório errado. |
| **DAN-164** | A hipótese principal cita o post-mortem esperado, com confiança `high`, já na 1ª rodada (em 30/11 precisou de 2). A 3ª hipótese cita o mesmo DAN-164 de novo. | A hipótese fala em reconstrução manual da réplica e quebra da replicação sob pico de carga. A causa documentada é a **remoção acidental do diretório de dados no primário** durante essa reconstrução, agravada por backups que não funcionavam. **Cita o esperado, mas não captura a causa central.** As lacunas listadas pelo próprio agente perguntam exatamente se arquivos foram apagados no primário. Pela métrica de IDs, conta como acerto; pela leitura, é **parcialmente compatível**. |

### Leitura

- O laço funcionou nos 12 casos, sem erros, e o post-mortem esperado foi aprofundado em 11 de 12, igual a 30/11.
- A queda de 10 para 8 na métrica de IDs vem de três casos:
  - um em que a causa é parcialmente compatível, mas baseada em outros post-mortems (DAN-125);
  - um caso ambíguo (DAN-121);
  - uma troca de modo de falha (DAN-018).
- No sentido oposto, o DAN-164 conta como acerto pela métrica, mas a hipótese não captura a causa central.
- **A variação entre 30/11 e 01/12 não demonstra, por si só, uma regressão.** É uma execução de cada lado, com o
  Pesquisa a temperatura 1.0. Em 25/11, a mesma métrica já havia oscilado entre 9 e 11 de 12
  (`E5_testes_diagnostico_2026-11-24.md`, seção 18).
- Para as fases seguintes, este experimento serve de referência funcional: se as skills do Pesquisa mudarem o que
  chega ao Diagnóstico, a mudança deve aparecer aqui.

### Limitações deste experimento

- **Não captura tokens nem o detalhe das chamadas.** A instrumentação da Fase 0A só grava esses dados no
  `run_research_scenarios.py`.
- **Não executa o agente Relatório nem a Triagem.** A Triagem vem salva. O grafo completo com o Relatório
  (`run_trigger_policy.py --policy B --real-report`) não foi executado nesta etapa e será avaliado mais tarde, na
  integração das skills dos demais agentes (plano, Fases 0B, 3 e 4).
- **Uma execução só.** Não descreve a variação entre execuções.
- **A métrica de IDs não mede a compatibilidade semântica.** A leitura acima é de uma pessoa, sem a ficha
  padronizada.
