# Agente Diagnóstico

O Agente Diagnóstico lê os achados do Agente Pesquisa e diz quais são as causas mais prováveis do incidente atual,
cada uma apoiada em post-mortems passados. Ele também diz se a evidência basta para o relatório e, se não basta, o
que fazer: uma nova busca ou perguntas ao analista. O código está nesta pasta, `agents/diagnosis/`.

**A ideia central:** o modelo compara, e o código decide. Na primeira versão o modelo decidia tudo e respondeu
"a evidência basta" em 24 de 24 respostas, mesmo quando o próprio campo `differs` dizia que o caso passado era
outro tipo de falha. Ponto a ponto, porém, ele comparava bem. Por isso o modelo responde três perguntas simples
por hipótese, e as regras ficam em código (`rules.py`). Detalhes em
`agents/orchestration/experiments/results/E5_testes_diagnostico_2026-11-24.md`.

## Papel

**Faz:**
- escreve até 3 hipóteses de causa, da mais à menos provável, cada uma com os post-mortems em que se apoia;
- compara cada hipótese com o incidente atual: mesmo tipo de gatilho? de componente? mesmo mecanismo?;
- diz o que falta saber (`gaps`), o que buscar numa nova rodada e o que perguntar ao analista.

**Não faz:**
- não busca nada (não tem ferramentas): quando a evidência não basta, pede ao grafo uma nova busca do Pesquisa;
- não escreve o relatório final: isso é do Agente Relatório;
- não conta as rodadas do laço de refinamento: isso é do roteamento do grafo (`agents/orchestration/graph.py`).

## O fluxo

![Fluxo interno do Agente Diagnóstico](diagnosis_agent_flow.svg)

```
achados do Pesquisa + Triagem + texto do analista
  → prompts.py monta a mensagem
  → modelo responde um JSON (DiagnosisDraft)
  → schema.py confere o formato · rules.check_based_on confere os IDs
  → rules.decide aplica as regras → DiagnosisResult
  → (só na 1ª resposta) rules.repeats recusa um pedido de busca já feito
```

Se a resposta não for válida (sem JSON, campo errado, incidente inventado, pedido repetido), o erro volta ao
modelo e ele tenta de novo, até 3 vezes (`MAX_TURNS`). Depois disso o agente falha com `RuntimeError`.

## Quem decide o quê

**O modelo** (instruções em `prompts.py`) escreve, para cada hipótese:
- a causa provável do incidente atual, em 1 ou 2 frases, e os IDs em que se apoia (`based_on`);
- o que bate (`matches`) e o que difere (`differs`);
- três comparações: `same_trigger` (sim / não / desconhecido), `same_component` (sim / não) e
  `same_mechanism` (sim / não);
- uma confiança (high / medium / low).

E, para a investigação: `gaps`, `search_request` (sempre escrito, em palavras-chave em inglês) e até 3
`questions_for_analyst`, no idioma do analista.

**O código** (`rules.py`):

| Regra | Função |
|---|---|
| teto da confiança: `high` só com gatilho, componente **e** mecanismo do mesmo tipo; `low` se gatilho e componente diferem; `medium` nos outros casos | `confidence_limit` |
| a evidência basta se alguma hipótese é high/medium, tem o mesmo componente e o mesmo mecanismo, se apoia em pelo menos um incidente **aprofundado** e tem o mesmo gatilho (gatilho desconhecido só é aceito a partir da 2ª rodada) | `supports_report` |
| próximo passo: basta → `report`; não basta → `refine_search` enquanto houver rodadas; senão `ask_analyst` se houver perguntas; senão relatório inconclusivo | `decide` |
| toda hipótese se apoia só em incidentes dos achados (o modelo não pode inventar um ID) | `check_based_on` |
| um pedido de busca igual (80% das palavras) a um já feito volta uma vez ao modelo | `repeats` |

## Entrada e saída

**Entrada** de `run_agent(description, triage, findings, research_round, max_rounds, previous_requests)`:

| Campo | O que é |
|---|---|
| `description` | o que o analista escreveu (todas as mensagens) |
| `triage` | resumo da Triagem: serviço afetado, gatilhos (`triggers`), sintomas, categoria |
| `findings` | os achados do Pesquisa (até 8 incidentes; os aprofundados vêm com trechos de causa e correção) |
| `research_round`, `max_rounds` | a rodada atual do laço e o máximo (3 no grafo) |
| `previous_requests` | os pedidos de busca já feitos nesta investigação |

**Saída:** `(DiagnosisResult, mensagens)`. O `DiagnosisResult` (`schema.py`) tem `hypotheses`,
`evidence_sufficient`, `gaps`, `next_step` (`report`, `refine_search` ou `ask_analyst`), `search_request` (só com
`refine_search`) e `questions_for_analyst` (só com `ask_analyst`).

## Configuração do modelo

Mesmo modelo do sistema (`LLM_MODEL` no `.env`), chamado por `agents/shared/llm_client.py` (só NVIDIA NIM; a DeepInfra dos
experimentos da E5 foi removida na refatoração da E7, e `LLM_PROVIDER=deepinfra` dá erro, sem fallback), com **raciocínio desligado e
temperatura 0**. Foi a configuração escolhida num teste de 7 configurações × 6 casos × 3 repetições sobre os mesmos
achados (`experiments/results/diagnosis_config_2026-11-24_1824.json`): a mais rápida (29 s por chamada), sem
resposta inválida, e a única que não aceitou a causa errada no DAN-018. Com o raciocínio ligado, os 4.096 tokens às
vezes acabavam antes da resposta.

## Arquivos

| Arquivo | O que tem |
|---|---|
| `agent.py` | `run_agent`: o laço modelo → validação → regras, com até 3 tentativas |
| `prompts.py` | o prompt de sistema (`SYSTEM_PROMPT`, com um exemplo inventado de resposta), a montagem dele com a skill (`system_prompt(mode)`, `DEFAULT_PROMPT_MODE = "skill"`) e o texto dos achados que o modelo lê |
| `skills/causal-diagnosis/SKILL.md` | os passos 1–4 do prompt (como comparar e escrever as hipóteses) como Agent Skill. **O prompt de produção é montado com ela** (`prompt_mode="skill"`, o padrão): `BASE_HEAD` + a skill + `BASE_TAIL`, idêntico byte a byte ao `SYSTEM_PROMPT` |
| `skills_procedural/causal-diagnosis/SKILL.md` | a variante procedural da skill (`prompt_mode="procedural"`). **Avaliada e não adotada** (0 de 10 rodadas melhores; `docs/E5_Orchestrated_Multi_Agent_System/E5_Diagnosis_Skills_Evaluation_Protocol.md`, seções 8 e 9); fica só para reproduzir o experimento |
| `schema.py` | o formato da resposta: `Hypothesis`, `DiagnosisDraft` (o que o modelo escreve) e `DiagnosisResult` (o que o agente devolve) |
| `rules.py` | as regras em código: `decide`, `check_based_on`, `repeats` |
| `tests/` | testes sem o modelo |
| `diagnosis_agent_flow.svg` | o desenho do fluxo |

No grafo, o agente é chamado pelo nó `diagnosis` (`agents/orchestration/graph.py`, função `_run_diagnosis`).

## Skill e modos do prompt

O agente, o grafo principal inclusive, usa `prompt_mode="skill"`. O prompt tem três partes: o papel e as regras (`BASE_HEAD` e
`BASE_TAIL`, cortados do `SYSTEM_PROMPT`) e a skill `causal-diagnosis` no meio (o "como comparar": passos 1–4). Juntas dão o **mesmo
texto** do `SYSTEM_PROMPT`; o Diagnóstico não tem ferramentas, então há uma skill só, sempre carregada. O `legacy` (o próprio `SYSTEM_PROMPT`)
continua disponível, e os experimentos históricos o passam explicitamente. As regras de decisão ficam em `rules.py`, nunca na skill.
Se mudar o texto do prompt ou `MAX_HYPOTHESES`, o teste `test_skills` falha até a skill ser atualizada junto.

## Como rodar os testes

A partir da raiz do repositório:

```bash
# sem o modelo (instantâneos)
multiagent_env/bin/python -m agents.diagnosis.tests.test_schema        # formato e regras de decisão
multiagent_env/bin/python -m agents.diagnosis.tests.test_agent_rules   # o laço, com um modelo falso
multiagent_env/bin/python -m agents.diagnosis.tests.test_skills        # a skill: prompt `skill` idêntico ao `legacy` (e a variante procedural)
multiagent_env/bin/python -m agents.diagnosis.tests.test_findings_budget           # o orçamento dinâmico do texto dos achados
multiagent_env/bin/python -m agents.diagnosis.tests.test_findings_text_reference   # a regra original do texto, byte a byte

# com o modelo: o sistema inteiro nos 12 casos reescritos (avaliação da E7; banco no ar, só com autorização)
multiagent_env/bin/python -I agents/evaluation/run_e7_eval.py
# os experimentos históricos (run_diagnosis_cases.py --loop [--hide-right]) estão na tag e7-pre-refactor:
# ver agents/orchestration/experiments/README.md
```

## Resultados (24/11, configuração final)

- **Post-mortem certo disponível:** hipótese principal certa em 10 de 12 casos (mais 2 em parte).
- **Post-mortem certo escondido** (problema novo, fora do corpus): 6 de 12 terminaram perguntando ao analista sem
  afirmar causa, 5 de 12 deram uma causa aceitável a partir de casos parecidos e 1 de 12 deu uma causa errada (antes
  das regras em código: 4 de 12).

## Limitações

- **Gatilho mais próximo:** o modelo tende a culpar a mudança mais recente citada pelo analista. No DAN-018 a causa
  certa ficou em 2º lugar. O prompt agora manda considerar cada mudança como gatilho possível.
- **Custo da regra do gatilho desconhecido:** quando o gatilho não é conhecido, o agente sempre gasta uma rodada a
  mais antes de aceitar. Em 3 casos (DAN-004, 121, 154), a resposta final foi a mesma da 1ª rodada.
- **Depende dos trechos do Pesquisa:** sem um incidente aprofundado, a evidência nunca basta.

## Melhorias futuras (não implementadas)

Separar as evidências do incidente atual das históricas; calibrar a confiança; priorizar as hipóteses; perguntas discriminantes ao
analista. Detalhes na seção 23.2 de `docs/E5_Orchestrated_Multi_Agent_System/E5_Agent_Skills_Implementation_Plan.md`. Os experimentos de
otimização do Diagnóstico estão encerrados.

## Telemetria e captura de contexto (removidas)

Até a etapa 4 da refatoração da E7, `run_agent` aceitava `trace_config`/`trace_out` (captura experimental do contexto) e
`telemetry_out` (metadados e totais de cada chamada ao modelo), usados pelos experimentos da E5, e `prompts.py` tinha o seletor
`FINDINGS_BUDGET` (`legacy` ou `dynamic`). Saíram os três: o agente devolve só `(DiagnosisResult, mensagens)`, e o texto dos achados
usa sempre o orçamento dinâmico (a regra original continua sendo o seu primeiro passo). A versão anterior está na tag
`e7-pre-refactor`; detalhes em `docs/E5_Orchestrated_Multi_Agent_System/E5_DeepInfra_Integration.md`, seção 11.
