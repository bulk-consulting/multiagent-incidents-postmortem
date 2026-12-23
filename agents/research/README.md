# Agente Pesquisa RAG

O Agente Pesquisa recebe a descrição de um incidente em andamento e encontra, na base de post-mortems públicos,
os incidentes passados mais parecidos, junto com os trechos que explicam a causa e a correção de cada um. Esses
achados são a evidência do Agente Diagnóstico. O código está nesta pasta, `agents/research/`.

**A ideia central:** o modelo escolhe o que buscar e em quais incidentes olhar dentro, e o código garante o
resto. O modelo escreve as próprias buscas, compara os resumos encontrados com o incidente atual e decide quais
aprofundar. O código busca sempre também com o texto do analista, impõe os limites e garante que o Diagnóstico
receba trechos, mesmo quando o modelo não aprofunda nada. O relatório da entrega da E4, com os testes da época,
está em `experiments/E4_relatorio.md`.

## Papel

**Faz:**
- encontra os incidentes passados mais parecidos com o atual;
- escolhe quais aprofundar e busca, dentro de cada um, os trechos de causa e de correção;
- numa nova rodada pedida pelo Diagnóstico, busca o que ele pediu, deixando de fora os incidentes já vistos;
- registra todas as buscas feitas (rastreabilidade).

**Não faz:**
- não responde ao analista;
- não avalia se a evidência basta: isso é do Agente Diagnóstico;
- não conta as rodadas do laço de refinamento: isso é do roteamento do grafo (`agents/orchestration/graph.py`).

## O fluxo

![Fluxo interno do Agente Pesquisa](research_agent_flow.svg)

```
1ª rodada:    START → agent ⇄ tools → build_findings → END
refinamento:  START → refinement_search → agent ⇄ tools → build_findings → END
```

| Nó | O que faz | LLM? |
|---|---|---|
| `refinement_search` | só no refinamento: busca com o pedido do Diagnóstico e com a descrição, sem os incidentes já vistos, e fica com os 10 mais parecidos | não |
| `agent` | o modelo decide se chama uma ferramenta, e qual | sim |
| `tools` | `ToolNode` do LangGraph: executa a ferramenta chamada | não |
| `build_findings` | junta os incidentes encontrados e os trechos do aprofundamento; ordena, limita e registra | não |

**Roteamento (código):**
- do `START`: no refinamento, vai à `refinement_search`; senão, direto ao `agent`;
- do `agent`: se chamou ferramenta, vai às `tools`; senão, a `build_findings`;
- das `tools`: volta ao `agent` só se a ferramenta foi `find_similar_incidents` (há incidentes novos para olhar)
  e o modelo foi chamado menos de 4 vezes; senão, vai a `build_findings`.

## Quem decide o quê

**O modelo** (instruções em `prompts.py`):
1. escreve buscas de vários ângulos: o sintoma visível, o componente afetado e a causa provável;
2. compara o incidente atual com o resumo de cada incidente encontrado: mesmo tipo de falha, mesmo componente,
   mesmo gatilho (palavras em comum não bastam);
3. aprofunda os que mais se parecem (até 3), com uma consulta e uma frase dizendo por que escolheu cada um (`why`);
4. se nenhum se parece, busca de novo com outras palavras;
5. se houver pedido do Diagnóstico, segue o pedido.

**O código** (`agent.py` e `tools.py`):

| Regra | Onde |
|---|---|
| a primeira busca do modelo também busca com o texto do analista: os 10 incidentes dela entram sempre, e as consultas do modelo somam até 5 novos | `tools.find_similar_incidents` |
| depois de 2 buscas sem aprofundar nada, o código manda o modelo aprofundar agora (lembrete `DEEPEN_NOW`) | `agent.agent` |
| se a rodada terminar sem nenhum aprofundamento, o código aprofunda os 2 incidentes mais parecidos | `agent._auto_deepen` |
| para cada incidente aprofundado: até 2 trechos pela consulta do modelo, 1 pela consulta fixa de causa e 2 pela consulta fixa de correção, com preferência por seções de correção (*Remediation*, *Action Items*…) | `tools.passages_for_post_mortem` |
| limites: até 3 incidentes por aprofundamento, 2 consultas por busca, 4 chamadas ao modelo, 8 incidentes e 7 trechos por incidente na saída | constantes no topo de `agent.py` (chamadas, incidentes) e de `tools.py` (buscas, trechos) |
| só aceita IDs de incidentes já encontrados (`dan-012` e `DAN-012` são o mesmo, `tools.normalize_id`); trechos repetidos ou com menos de 200 caracteres ficam de fora | `tools.py` |
| ordem da saída: os aprofundados agora (na ordem do modelo), os aprofundados em rodadas anteriores, depois os outros por similaridade | `agent._order_findings` |
| formato das chamadas: lista enviada como texto é convertida e `why` esquecido é preenchido; resposta malformada ou vazia ganha uma nova tentativa | `agent.fill_missing_arguments`, `agent.agent` |

As duas garantias (lembrete e aprofundamento por código) vieram de um teste de 30/11: o lembrete foi enviado em 7
de 216 rodadas (6 no DAN-197) e o certo foi aprofundado em 5 delas. Um prompt reescrito com casos de decisão não
teve ganho próprio e foi descartado (`agents/orchestration/experiments/results/research_scenarios_2026-11-30_*_var*.json`).

## Entrada e saída

**Entrada** de `run_agent(description, symptoms, request, previous)`:

| Campo | O que é |
|---|---|
| `description` | o que o analista escreveu (todas as mensagens) |
| `symptoms` | os sintomas listados pela Triagem (opcional) |
| `request` | o que buscar numa nova rodada, escrito pelo Diagnóstico (vazio na 1ª rodada) |
| `previous` | o estado final da rodada anterior (refinamento), com os achados e os incidentes já vistos |

**Saída:** o estado final do subgrafo. O que importa para os outros agentes:

| Campo | O que é |
|---|---|
| `findings` | até 8 incidentes, os aprofundados primeiro. Cada um com `post_mortem_id`, `company`, `title`, `url`, `summary`, `similarity`, `deepened`, `why` e até 7 trechos (`passages`) |
| `seen_ids` | todos os incidentes já vistos (ficam de fora das próximas buscas) |
| `plan` | o que o modelo decidiu: incidentes aprofundados (com `auto: true` quando foi o código), consultas, avisos |
| `search_log` | cada busca feita: etapa, consulta, filtro e IDs encontrados |
| `llm_calls` | uma entrada por resposta do modelo (inclusive a nova tentativa dentro do nó), com o tempo (`seconds`) e as ferramentas pedidas (`tool_calls`); o tamanho da lista é o contador de `MAX_LLM_CALLS` |

Cada trecho traz `section`, `content`, `similarity` e `origin`: `similar` (veio da busca por incidentes) ou
`deep_search` (veio do aprofundamento), com a consulta que o trouxe (`query`) e de onde ela veio (`query_source`:
`llm`, `cause` ou `fix`).

## Ferramentas

| Ferramenta | Argumentos | O que devolve |
|---|---|---|
| `find_similar_incidents` | `queries`: até 2 consultas curtas em inglês | até 10 incidentes novos, com título e resumo |
| `search_inside_incidents` | `searches`: até 3 itens `{post_mortem_id, query, why}` | os trechos de causa e correção de cada incidente |

As duas devolvem um texto curto para o modelo e os dados completos para o `build_findings`
(`response_format="content_and_artifact"`). A busca em si fica em `rag/search.py` (busca em duas etapas no
pgvector, da E3); as duas funções do topo de `tools.py` traduzem o resultado dela para os nomes em inglês.

## Configuração do modelo

Mesmo modelo do sistema (`LLM_MODEL` no `.env`, hoje `nvidia/nemotron-3.5-super-vl-120b-a12b`), via `ChatNVIDIA`
com `tool_choice="auto"`. Usa **temperatura 1.0, com o raciocínio ligado** e até 4.096 tokens (`TEMPERATURE`,
`MAX_TOKENS` no topo de `agent.py`). É diferente do Diagnóstico (temperatura 0, sem raciocínio), e essas escolhas
nunca foram comparadas num teste de configurações, como foi feito no Diagnóstico.

**Provedor.** Só o NVIDIA NIM (`agents/shared/llm_config.py`; a configuração é fixada na primeira chamada do processo).
A DeepInfra, usada em experimentos da E5, foi removida na etapa 3 da refatoração da E7: `LLM_PROVIDER=deepinfra` dá erro
explícito, sem fallback para o NIM (os experimentos estão na tag `e7-pre-refactor`; o histórico, em
`docs/E5_Orchestrated_Multi_Agent_System/experiments/E5_DeepInfra_Integration.md`).

## Arquivos

| Arquivo | O que tem |
|---|---|
| `agent.py` | `run_agent`, o subgrafo (nós e roteamento), as duas garantias e a montagem dos achados |
| `tools.py` | as duas ferramentas, a ponte com `rag/search.py` e os limites de trechos por incidente |
| `prompts.py` | tudo o que o modelo lê: o prompt de sistema, o lembrete, as mensagens da 1ª rodada e do refinamento e o texto que as ferramentas devolvem |
| `tests/` | teste do fluxo sem o modelo e sem o banco |
| `demo.py` | demonstração passo a passo, em inglês (usada na apresentação da E4) |
| `research_agent_flow.svg` | o desenho do fluxo |
| `experiments/` | relatório e testes da E4 (perguntas e resultados) |

No grafo, o agente é chamado pelo nó `research` (`agents/orchestration/graph.py`, função `_run_research`).

## Skills e prompt

O prompt de sistema é montado com as 3 skills de `skills/` (`incident-search`, `incident-selection`, `research-refinement`):
`BASE_HEAD` + as skills + `BASE_TAIL` (`prompts.system_prompt()`), sempre as três, nessa ordem. Há um só caminho, o do grafo principal e
o da demo (`demo.py`). O texto é o mesmo do baseline da E7 (53b4c2d), byte a byte (`test_skills` confere tamanho e SHA-256). Os modos
`legacy`, `modular_all`, `conditional` e `conditional_procedural`, a seleção de skills por etapa e a pasta `skills_procedural/` saíram na
etapa 7 da refatoração da E7 (avaliados e não adotados; ver `docs/E5_Orchestrated_Multi_Agent_System/experiments/E5_Research_Skills_Evaluation_Results.md`);
o baseline e os experimentos estão na tag `e7-pre-refactor`.

**Quando o prompt é montado.** Uma vez por execução do nó `agent` (as skills são lidas de novo a cada vez, sem cache).
A retentativa do grafo (`RetryPolicy`, em erro da chamada) executa o nó de novo e, portanto, monta o prompt de novo. A
segunda tentativa por resposta vazia ou malformada acontece dentro do mesmo nó e reutiliza o prompt já montado. A demo lê as três skills
da mesma forma (até a etapa 7 ela usava o prompt `legacy` e não lia nenhuma).

## Como rodar os testes

A partir da raiz do repositório:

```bash
# sem o modelo e sem o banco (~1 s): 1ª rodada, lembrete, aprofundamento por código, limite de chamadas,
# refinamento, validação dos IDs, conserto das chamadas, nova tentativa, o registro de cada chamada e o que é
# enviado ao provedor (43 verificações)
multiagent_env/bin/python -m agents.research.tests.test_agent_flow

# com o modelo: o sistema inteiro nos 12 casos reescritos (avaliação da E7; banco no ar, só com autorização)
multiagent_env/bin/python -I agents/evaluation/run_e7_eval.py
# o experimento histórico (run_research_scenarios.py) está na tag e7-pre-refactor:
# ver agents/orchestration/experiments/README.md

# demonstração passo a passo
multiagent_env/bin/python -I agents/research/demo.py [--example mars] [--pause 3]
```

## Telemetria e captura de contexto (removidas)

Até a etapa 5 da refatoração da E7, `run_agent` aceitava `trace_config` (captura experimental do contexto, com o registro
em `state["context_trace"]`), `tools.HIDDEN_IDS` escondia incidentes do corpus nos experimentos, e cada entrada de `llm_calls`
trazia tokens, `finish_reason`, custo, provedor, modelo, host, tamanhos, modo, skills e hash do prompt. Saiu tudo isso, e também
`timings`. Ficaram o algoritmo, os limites, as mensagens, os achados e a entrada mínima de `llm_calls` (`seconds`, `tool_calls`).
A versão anterior está na tag `e7-pre-refactor`.

## Resultados

- **12 casos reescritos, a partir das conversas da Triagem (30/11, 4 execuções de 36 rodadas):** o post-mortem
  certo foi aprofundado em 30 a 32 das 36 rodadas, sem erros e sem nenhuma rodada sem aprofundamento. 9 dos 12
  casos acertam nas 3 rodadas em todas as execuções.
- **E4 (17–23/11), perguntas isoladas:** nas 12 perguntas da E3 e nas 20 difíceis da suíte da E2, o certo foi
  aprofundado em 30 de 31 na rodada de 23/11 (o modo atual, então chamado "híbrido"). Detalhes em `experiments/E4_relatorio.md`.

## Limitações

- **A busca não encontra o certo em 2 casos.** No DAN-125, o texto da conversa inteira dilui o gatilho, e o certo
  cai para 30º (sozinho, o gatilho o põe em 2º). No DAN-018, a descrição que levaria ao certo nunca entra na
  conversa, porque a Triagem não pergunta sobre ela.
- **Temperatura 1.0:** o resultado varia entre execuções. Diferenças de 1 ou 2 casos são variação, não prova.
- **Dependência do provedor:** o modelo usado até 17/11 saiu do NIM sem aviso; o mesmo pode acontecer com o atual.
