# E5 — Comparação A × C do Agente Pesquisa (01/12/2026)

Esta é a comparação entre o prompt legado (**configuração A**) e o carregamento condicional das skills
(**configuração C**) no Agente Pesquisa, conforme o plano
`docs/E5_Orchestrated_Multi_Agent_System/E5_Agent_Skills_Implementation_Plan.md` (Fase 2). Todas as métricas
abaixo foram **recalculadas a partir dos JSONs originais**. Os valores do registro do baseline
(`E5_baseline_pesquisa_2026-12-01.md`) foram conferidos e coincidem.

**Leitura obrigatória.** As faixas e diferenças abaixo descrevem o que foi observado em poucas execuções, com o
modelo a temperatura 1.0. **Não são testes estatísticos.** Nada aqui demonstra equivalência nem melhoria de
qualidade.

## 1. Objetivo e metodologia

**Pergunta:** carregar só as skills da etapa atual muda o comportamento ou o custo do Pesquisa, sem mudar o texto
de nenhuma instrução?

| | Pesquisa isolada | Pesquisa → Diagnóstico |
|---|---|---|
| Script | `run_research_scenarios.py --inputs concat [--prompt-mode conditional]` | `run_diagnosis_cases.py --loop [--prompt-mode conditional]` |
| Incidentes | 12 | 12 |
| Entradas por incidente | 3 (uma por rodada da Triagem) | 1 (rodada 1 da Triagem) |
| Execuções por configuração | 3 | 1 |
| Observações por configuração | 108 = 12 incidentes × 3 entradas × 3 repetições | 12, com até 3 rodadas de investigação cada |
| Agentes | Pesquisa | Pesquisa e Diagnóstico (Triagem salva, sem Relatório) |
| Registro de tokens e skills por chamada | sim | **não** |
| Etapas do Pesquisa exercitadas | só 1ª rodada | 1ª rodada e refinamento |

**As 108 observações não são 108 incidentes independentes.** São 12 incidentes, cada um com 3 variações de
entrada, repetidos 3 vezes. Os resultados de um experimento não se somam aos do outro.

Arquivos de resultado (`agents/orchestration/experiments/results/`):

| Config. | Pesquisa isolada | Pesquisa → Diagnóstico |
|---|---|---|
| A | `research_scenarios_2026-12-01_1452_hybrid_rewrite.json`, `…_1510_…`, `…_1518_…` | `diagnosis_cases_2026-12-01_1532_loop.json` |
| C | `research_scenarios_2026-12-01_1614_hybrid_rewrite_conditional.json`, `…_1622_…`, `…_1631_…` | `diagnosis_cases_2026-12-01_1646_loop_conditional.json` |

Itens mantidos iguais nas duas configurações:
- **Modelo:** `nvidia/nemotron-3.5-super-vl-120b-a12b`, temperatura 1.0, raciocínio ligado, 4.096 tokens.
- **Execução:** `LLM_RPM = 10`, 3 casos em paralelo.
- **Base:** o mesmo banco (212 post-mortems, 2.387 trechos).
- **Código:** as mesmas ferramentas, limites e roteamento.

A rodou com o código do commit `d67bd1f` (antes dos modos de prompt) e C com o do `c13ff4b`. Em ambos, o caminho
`legacy` envia o mesmo `SYSTEM_PROMPT` de 1.968 caracteres.

## 2. As configurações

| Config. | Prompt de sistema | Rodada |
|---|---|---|
| **A** (`legacy`) | `SYSTEM_PROMPT` (1.968 caracteres), igual em todas as chamadas | sim |
| **B** (`modular_all`) | `BASE_HEAD` + as três skills + `BASE_TAIL` | não precisa (seção 3) |
| **C** (`conditional`) | `BASE_HEAD` + as skills escolhidas pelo código antes de cada chamada + `BASE_TAIL` | sim |

Na Pesquisa isolada, todas as rodadas são de 1ª rodada. Por isso, em C:
- **1ª chamada** (nenhum incidente encontrado ainda): só `incident-search`, o passo 1. São 1.576 caracteres, 392 a
  menos que A.
- **Chamadas seguintes** (já há incidentes para avaliar): `incident-search` + `incident-selection`, os passos 1–4.
  São 1.931 caracteres; só falta o passo 5, de 37 caracteres.
- **`research-refinement` nunca entra** neste experimento. O refinamento só existe no experimento integrado.

As diferenças conhecidas de C (lacunas na numeração dos passos, o `BASE_HEAD` igual, a regra de consultas no
`BASE_TAIL`) estão em `E5_alteracoes_pesquisa.md`.

## 3. Equivalência textual entre A e B

A configuração B é idêntica a A byte a byte. Isso foi verificado sem LLM:
- **Texto:** 1.968 caracteres e 1.968 bytes nos dois, SHA-256 `2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87`.
- **Testes:** `agents/research/tests/test_skills.py` e `test_prompt_modes.py`. Este último compara o texto enviado
  ao cliente simulado nos modos `legacy` e `modular_all`.
- **Conferido de novo para este documento:** `modular_system_prompt().text == SYSTEM_PROMPT`.

Como os textos são iguais, **o efeito de B é zero por construção**, e B não foi rodado com o modelo.

## 4. Resultados da Pesquisa isolada

### 4.1 Por execução

| Métrica | A1 (14:52) | A2 (15:10) | A3 (15:18) | C1 (16:14) | C2 (16:22) | C3 (16:31) |
|---|---|---|---|---|---|---|
| Erros | 0 | 0 | 0 | 0 | 0 | 0 |
| Recuperado (`found`) | 34 | 34 | 31 | 33 | 32 | 31 |
| Selecionado para aprofundar (`deepened`) | 32 | 33 | 30 | 32 | 31 | 31 |
| Aprofundado entre os recuperados | 32/34 | 33/34 | 30/31 | 32/33 | 31/32 | 31/31 |
| Presente nos achados finais | 33 | 34 | 31 | 33 | 32 | 31 |
| Em 1º nos achados | 28 | 31 | 29 | 29 | 27 | 29 |
| Chamadas ao modelo | 73 | 75 | 73 | 74 | 73 | 72 |
| Rodadas com 3 chamadas | 1 | 3 | 1 | 2 | 1 | 0 |
| Lembretes (`DEEPEN_NOW`) | 1 | 3 | 1 | 2 | 1 | 0 |
| Aprofundamento pelo código | 0 | 0 | 0 | 0 | 0 | 0 |
| Argumentos inválidos / consertados | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 |
| Chamadas sem `usage` | 0 | 0 | 0 | 0 | 0 | 0 |
| `finish_reason` | sempre `tool_calls` | idem | idem | idem | idem | idem |
| Tokens de entrada | 148.118 | 155.716 | 148.941 | 147.982 | 144.870 | 140.538 |
| Tokens de saída | 43.811 | 43.151 | 45.127 | 40.980 | 40.766 | 40.958 |
| Tokens totais | 191.929 | 198.867 | 194.068 | 188.962 | 185.636 | 181.496 |
| Tokens por rodada (mediana) | 5.164 | 5.148 | 5.142 | 5.024 | 4.945 | 5.016 |
| Tempo do modelo por chamada (mediana) | 4,0 s | 5,4 s | 4,9 s | 6,3 s | 5,1 s | 5,35 s |
| Tempo com espera do ritmo (mediana) | 7,6 s | 11,9 s | 13,1 s | 12,75 s | 10,2 s | 12,35 s |
| Rodada inteira (mediana) | 47 s | 40,5 s | 41 s | 36,5 s | 42,5 s | 34,5 s |

Definições:
- **Recuperado:** o post-mortem esperado apareceu entre os incidentes devolvidos pelas buscas da rodada.
- **Selecionado para aprofundar:** o modelo (ou o código, como rede de segurança) chamou `search_inside_incidents`
  para ele. É a métrica `deepened` desta seção.
- **Presente nos achados:** o post-mortem esperado está entre os até 8 achados entregues ao Diagnóstico,
  aprofundado ou não.

### 4.2 Consolidado (108 observações por configuração)

| Métrica | A | C | Diferença |
|---|---|---|---|
| Recuperado | 99 (faixa por execução: 31–34) | 96 (31–33) | −3 |
| Selecionado para aprofundar | 95 (30–33) | 94 (31–32) | −1 |
| Aprofundado entre os recuperados | 95/99 | 94/96 | — |
| Presente nos achados | 98 | 96 | −2 |
| Chamadas ao modelo | 221 | 219 | −2 |
| Rodadas com 3 chamadas / lembretes | 5 / 5 | 3 / 3 | −2 |
| Tokens de entrada | 452.775 | 433.390 | −19.385 (−4,3%) |
| Tokens de saída | 132.089 | 122.704 | −9.385 (−7,1%) |
| Tokens totais | 584.864 | 556.094 | −28.770 (−4,9%) |
| Tokens por rodada (mediana) | 5.159 | 5.002 | −157 |
| Tokens por rodada de 2 chamadas (mediana) | 5.135 | 4.987 | −148 |
| Tempo do modelo por chamada (mediana / média) | 4,6 s / 6,42 s | 5,4 s / 7,17 s | +0,8 s / +0,75 s |

## 5. Comparação por dimensão

- **Recuperação:** C recuperou 3 vezes menos (96 contra 99). A diferença está toda no DAN-125 (3 → 1) e no DAN-018
  (6 → 5); os outros 10 incidentes foram recuperados em 9/9 nas duas configurações (seção 8). As faixas por
  execução se sobrepõem (A 31–34, C 31–33).
- **Seleção para aprofundamento:** 95 contra 94. Entre os recuperados, A aprofundou 95/99 e C 94/96. Os erros de
  seleção (recuperado e não aprofundado) foram 4 em A e 2 em C, quase todos no DAN-197 (seção 8).
- **Posição nos achados:** quando presente, o post-mortem esperado ficou em 1º lugar na grande maioria dos casos
  (mediana 1 nas seis execuções).
- **Tokens:**
  - **Entrada (−19.385):**
    - −10.152 são **determinísticos**: 94 tokens a menos na 1ª chamada × 108 (seção 7);
    - −8.039 vêm de **2 terceiras chamadas a menos** (5 em A, 3 em C);
    - −1.194 vêm da 2ª chamada.
  - **Saída (−9.385):** −5.713 na 2ª chamada (−5,9%) e −3.581 nas terceiras chamadas. A saída da 1ª chamada ficou
    praticamente igual (28.351 contra 28.260).
  - **Leitura:** só a redução da 1ª chamada é explicada pelo prompt. A parte das terceiras chamadas depende de
    quantas rodadas repetiram a busca, o que já variou de 1 a 3 entre as execuções de A. A queda de saída na 2ª
    chamada não tem mecanismo claro, porque o prompt da 2ª chamada difere de A só pelo passo 5. **Não deve ser
    atribuída à configuração C sem mais repetições.**
- **Chamadas ao modelo:** 221 contra 219. A diferença é o número de rodadas com 3 chamadas.
- **Latência:** o tempo do modelo foi um pouco maior em C (mediana 5,4 s contra 4,6 s). O prompt menor não explica
  isso. Em A, a mediana por execução já variou de 4,0 a 5,4 s, então a diferença é compatível com a variação do
  NIM.
- **Lembretes:** 5 contra 3, sempre ligados às rodadas com 3 chamadas.
- **Erros:** nenhum nas duas configurações. Também não houve argumentos inválidos, consertos automáticos,
  aprofundamento pelo código nem chamadas sem contagem de tokens.

## 6. Validação das skills ativas, dos hashes e dos tamanhos

Validação feita nas 219 chamadas de C:

| Chamada | Skills registradas | Caracteres do prompt | SHA-256 do prompt | Chamadas |
|---|---|---|---|---|
| 1ª | `incident-search` | 1.576 | `58cef6315caf10210f1672d0767c4b54e93a0776cdb3364e66bb74b112a9b67c` | 108 |
| 2ª e 3ª | `incident-search`, `incident-selection` | 1.931 | `db18b4632d3a09bae126587087faf99ea47d4ee6267be6987a4e5021df3d1b6c` | 111 |

- Todas as chamadas de C registram `prompt_mode = conditional`.
- **Nenhuma chamada** teve skills diferentes da matriz esperada para a 1ª rodada.
- Só existem esses dois hashes. Recalculados a partir do código atual (`prompts.system_prompt`), eles coincidem com
  os registrados.
- As chamadas de A registram `system_prompt_chars = 1.968` em todas as 221 chamadas. Não registram modo, skills
  nem hash, porque foram executadas antes da Fase 2 (esses campos ficam `None`).

## 7. Tokens de entrada da 1ª chamada, para entradas correspondentes

A 1ª chamada recebe a mesma descrição e os mesmos sintomas nas duas configurações. O `messages_chars` da 1ª
chamada é idêntico em A e C para as 36 entradas. O que muda é só o prompt de sistema.

- Para cada uma das 36 entradas, o número de tokens de entrada foi **o mesmo nas 3 execuções**, dentro de cada
  configuração.
- **A − C = 94 tokens em todas as 36 entradas**, sem exceção (A soma 43.618 por execução; C soma 40.234).
- Os 392 caracteres removidos (passos 2–5) correspondem a 94 tokens, ~4,2 caracteres por token.

É a única diferença de tokens que pode ser atribuída diretamente à configuração C. Ela é pequena: ~7,8% da entrada
da 1ª chamada e ~1,8% dos tokens de uma rodada típica.

## 8. Análise por incidente (Pesquisa isolada, 9 observações por incidente)

| Incidente | A: recuperado / aprofundado / nos achados | C: recuperado / aprofundado / nos achados | Lembretes A / C | Leitura |
|---|---|---|---|---|
| DAN-004, 017, 104, 116, 121, 145, 154, 164, 211 | 9 / 9 / 9 | 9 / 9 / 9 | 0 / 0 | estáveis nas duas configurações |
| **DAN-197** | 9 / 6 / 9 | 9 / 7 / 9 | 3 / 2 | **dificuldade de seleção**: sempre recuperado e presente nos achados, mas nem sempre aprofundado |
| **DAN-018** | 6 / 5 / 5 | 5 / 5 / 5 | 0 / 1 | **dificuldade de recuperação** |
| **DAN-125** | 3 / 3 / 3 | 1 / 1 / 1 | 2 / 0 | **dificuldade de recuperação** (limitação conhecida da base) |

Detalhes:
- **DAN-197:**
  - em A, a rodada 2 nunca aprofundou o esperado (0/3);
  - em C, aprofundou em 1 das 3 execuções (C1). Nas outras duas, ficou de fora mesmo com o lembrete em C2;
  - a seleção na rodada 2 continua sendo o erro estável. É o alvo da configuração D.
- **DAN-018 e DAN-125:**
  - quando são recuperados, quase sempre são aprofundados;
  - o problema é a busca não trazê-los, o que depende das consultas do modelo e do conteúdo da base;
  - a queda do DAN-125 em C (3 → 1) é pequena demais para ser atribuída à configuração. A 1ª chamada de C só tem o
    passo de busca, então não há mecanismo evidente que piore a recuperação.
- **Variação entre execuções:**
  - em A, 4 combinações de rodada e caso mudaram de resultado entre as execuções (DAN-018 r1 e r2, DAN-125 r1 e
    r3);
  - em C, 3 mudaram (DAN-018 r3, DAN-125 r2, DAN-197 r2).

## 9. Experimento integrado Pesquisa → Diagnóstico

Uma execução por configuração, 12 incidentes, até 3 rodadas. Nesta tabela, "recuperado" inclui a busca de
refinamento.

| Métrica | A (`1532_loop`) | C (`1646_loop_conditional`) |
|---|---|---|
| Erros | 0 | 0 |
| Tempo total | 7,6 min | 7,3 min |
| Recuperado em alguma busca (recuperação bruta) | 11/12 | **12/12** |
| Selecionado para aprofundar em alguma rodada | 11/12 | 11/12 |
| Presente nos achados finais | 11/12 | 11/12 |
| Hipótese principal cita o post-mortem esperado | 8/12 | 8/12 |
| Alguma hipótese cita o post-mortem esperado | 10/12 | 8/12 |
| Evidência suficiente → relatório | 10 | 11 |
| Pergunta ao analista | 2 (DAN-018, DAN-154) | 1 (DAN-154) |
| Rodadas de busca (total) | 18 | 18 |
| Chamadas do Pesquisa / turnos do Diagnóstico | 36 / 19 | 33 / 18 |

**DAN-125 em C: recuperação bruta, seleção e presença nos achados são coisas diferentes.**
- Na rodada 1, nenhuma busca trouxe o DAN-125.
- O Diagnóstico pediu um refinamento: *"shared connection pool exhausted after database tier downgrade caused site
  outage"*.
- Na rodada 2, a `refinement_search` trouxe o DAN-125 em **5º de 10 candidatos** (recuperação bruta).
- O modelo, já com `research-refinement` + `incident-selection` + `incident-search`, aprofundou outros três
  (DAN-186, DAN-147, DAN-133). Ou seja, **não o selecionou**.
- O DAN-125 também **não entrou nos achados finais**. O limite de 8 foi ocupado pelos 3 aprofundados agora, pelos
  3 aprofundados na rodada anterior e por 2 outros mais similares (DAN-134, DAN-181).
- O Diagnóstico concluiu com uma hipótese `high` baseada em DAN-147 e DAN-096.
- Em A, o DAN-125 não foi recuperado em nenhuma busca.
- Como as skills ativas por chamada não são registradas neste script, a composição do prompt da rodada 2 é
  inferida da matriz, não medida.

**Encaminhar para relatório não é o mesmo que acertar o diagnóstico.** C encaminhou mais casos para relatório (11
contra 10), mas um deles é o DAN-018 com uma causa errada de confiança `high` (seção 10).

## 10. Análise qualitativa das hipóteses principais

Leitura das hipóteses contra a causa real (`discovered_later` dos casos reescritos). **Citar o post-mortem esperado
não é o mesmo que identificar a causa raiz.** A classificação abaixo é de uma pessoa, sem a ficha padronizada do
plano (seção 14.4).

| Incidente | A | C | Comentário |
|---|---|---|---|
| DAN-004, 017, 104, 145, 197, 211 | compatível | compatível | citam o esperado e descrevem a causa documentada nas duas configurações |
| DAN-116 | compatível (cita double-free) | compatível, menos específica | C fala em "bug latente" sem o mecanismo de memória |
| **DAN-164** | **parcial** | **compatível** | A: quebra de replicação sob carga. C: *"WAL segments were removed from the primary, and the manual replica rebuild then wiped the wrong data directory"*. **Melhora qualitativa observada**, com uma execução só de cada lado |
| DAN-125 | parcial | parcial | as duas acertam a falta de capacidade do banco após a redução do plano, mas atribuem o mecanismo ao esgotamento de conexões, e não à CPU saturada seguida da cascata de health checks. Nenhuma cita o DAN-125 |
| **DAN-018** | sem relatório (pergunta ao analista) | **incorreta, com relatório** | C: o esperado foi aprofundado, mas a hipótese principal (`high`, DAN-221/DAN-098) culpa a revisão do backend. A causa real é um bug no dashboard React (`useEffect`) que gerava requisições em excesso. A 2ª hipótese de C (`low`: a atualização do console mudou o padrão de chamadas) está mais perto da causa real. **Piora em relação a A:** A não gerou relatório; C gerou um relatório com causa errada |
| DAN-121 | ambíguo; esperado na 2ª hipótese | ambíguo; esperado em **nenhuma** hipótese, embora aprofundado | o próprio post-mortem não estabelece a causa definitiva |
| DAN-154 | pergunta ao analista; esperado na 2ª hipótese | pergunta ao analista; esperado em **nenhuma** hipótese, embora aprofundado | nenhum relatório errado nas duas |

Resumo qualitativo:
- **Em C, o Diagnóstico deixou de usar o post-mortem esperado em 3 casos em que ele foi aprofundado** (DAN-018,
  DAN-121, DAN-154; em A, só no DAN-018).
- **C melhorou o DAN-164.**
- Com uma execução de cada lado, nenhuma dessas diferenças pode ser atribuída à configuração C. As skills só mudam
  o prompt do Pesquisa; o Diagnóstico tem temperatura 0, mas recebe achados que variam de uma execução para outra.

## 11. Limitações e conclusões

### Limitações
- **Poucas repetições:** 3 execuções isoladas e 1 integrada por configuração. A temperatura 1.0 do Pesquisa já
  produz faixas de 30–33 e 31–34 em A.
- **108 observações correlacionadas** (12 incidentes × 3 entradas × 3 repetições), não independentes.
- **A Pesquisa isolada não exercita o refinamento** nem a `research-refinement`.
- **O experimento integrado não registra tokens nem skills por chamada.** Ele não roda a Triagem ao vivo nem o
  Relatório.
- **Versões de código diferentes:** A rodou com o commit `d67bd1f` e C com o `c13ff4b`. O caminho `legacy` é o
  mesmo, mas A não registra modo, skills nem hash.
- **Latência sujeita à fila do NIM gratuito** e à concorrência entre os 3 casos paralelos.
- **A avaliação qualitativa é manual**, de uma pessoa, sem a ficha padronizada.

### Conclusões
1. **A implementação de C funciona como especificado:** a seleção seguiu a matriz em 100% das chamadas, os hashes
   e tamanhos são os esperados, não houve erros e a instrumentação da Fase 0A seguiu completa.
2. **O único efeito diretamente atribuível a C é a redução determinística de 94 tokens na 1ª chamada.** O restante
   da diferença de tokens (−4,9% no total) depende principalmente de quantas rodadas repetiram a busca, o que varia
   de uma execução para outra.
3. **Recuperação e seleção ficaram na mesma faixa de A.** As diferenças (−3 recuperados, −1 aprofundado em 108)
   estão concentradas em DAN-125 e DAN-018 e são compatíveis com a variação entre execuções. **Não há evidência de
   ganho nem de perda de qualidade** atribuível a C.
4. **Os problemas conhecidos continuam:**
   - a recuperação do DAN-018 e do DAN-125;
   - a seleção do DAN-197 na rodada 2;
   - no integrado, a seleção do DAN-125 depois de recuperado no refinamento.

   Mudar só a composição das instruções, sem mudar o conteúdo, não resolveu nenhum deles. Isso é coerente com o
   resultado de 30/11 (variante B): melhorar o texto do prompt não teve efeito próprio.
5. **No integrado, C encaminhou mais casos para relatório, sem que isso signifique diagnósticos mais corretos.** O
   DAN-018 passou de "pergunta ao analista" para relatório com causa errada, e o DAN-164 melhorou.

## 12. Oportunidades para a configuração D (não implementadas)

Hipóteses a testar, cada uma ligada a um problema observado:

1. **Seleção (DAN-197 r2; DAN-125 no refinamento):** tornar a `incident-selection` mais procedural, por exemplo um
   checklist explícito: comparar tipo de falha, componente, gatilho e mecanismo de cada candidato antes de escolher,
   e justificar no `why` por que os não escolhidos ficaram de fora. É o alvo principal, porque é o problema estável
   e o que a skill pretende orientar.
2. **Refinamento:** a `research-refinement` tem uma linha só ("follow it"). Pode dizer como usar o pedido do
   Diagnóstico para priorizar os candidatos novos: comparar cada candidato com o que o pedido descreve, não só com
   a descrição original.
3. **Busca (DAN-018, DAN-125):** a `incident-search` pode orientar a escrever uma consulta pelo **gatilho** e outra
   pelo **mecanismo**. Antes de atribuir qualquer ganho a ela, porém, é preciso separar o que é limite da base.
   Segundo `agents/research/README.md` (Limitações), no DAN-125 o texto da conversa inteira dilui o gatilho, e o
   certo cai para 30º; buscado só pelo gatilho, ele sobe para 2º.
4. **Lacunas de numeração e referências a partes ausentes:** renumerar os passos e ajustar o `BASE_HEAD` (que
   menciona o REQUEST mesmo sem a skill de refinamento). É uma alteração experimental, a registrar em
   `E5_alteracoes_pesquisa.md`.
5. **Mover a regra "Queries in search style…" do `BASE_TAIL` para a `incident-search`.**
6. **Medição:** para avaliar D no refinamento, vale registrar as skills e os tokens por chamada também no
   experimento integrado. Isso amplia a instrumentação do script do Diagnóstico e precisa de decisão da equipe.
7. **Avaliação:** repetir o experimento integrado (2 ou mais execuções) e usar a ficha padronizada, porque as
   mudanças de D devem aparecer sobretudo na seleção e nas decisões do Diagnóstico.

A configuração D deve manter a seleção condicional de C e mudar só o conteúdo das skills. Assim, o efeito do
conteúdo fica separado do efeito da seleção.
