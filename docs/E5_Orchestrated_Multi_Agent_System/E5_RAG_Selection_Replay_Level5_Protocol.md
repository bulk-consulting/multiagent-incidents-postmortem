# E5 — Benchmark nível 5: replay da decisão de aprofundamento (protocolo)

**Data:** 02/12/2026 · **Base:** nível 3 encerrado (`E5_RAG_Candidate_Representation_Level3a_Results.md`) · **Status:**
runner e testes **prontos**; o dry-run dos 36 jobs passou. **A execução real não foi feita** e aguarda autorização.

É o **último benchmark planejado** da investigação do RAG [D]: a amostra não será ampliada nem receberá novas
variantes.

Nada mudou nos agentes, prompts, skills, RAG, instrumentação ou avaliadores. Não houve buscas nem chamadas ao LLM.

**Marcação:**
- **[V]** verificado automaticamente;
- **[D]** decisão;
- **[H]** hipótese.

## 1. Pergunta

Com os **mesmos** candidatos, a mesma ordem, a mesma representação e o mesmo histórico, uma instrução geral de
comparação entre os candidatos muda a escolha de quais incidentes aprofundar?

**Hipótese a testar [H]:** o modelo privilegia semelhanças geográficas e terminológicas (região, fornecedor, palavras
isoladas) em vez das características que distinguem a falha.

## 2. Contextos (6)

Em cada contexto, a decisão avaliada é a chamada ao modelo que **efetivamente** pediu `search_inside_incidents`.

| Contexto | Grupo | Trace | Chamada avaliada | Escolha capturada |
|---|---|---|---|---|
| DAN-197_t2_083817 | difícil | `research_scenarios_2026-12-02_083817_hybrid_rewrite` | 2ª (4 mensagens) | DAN-106, DAN-115, DAN-184 |
| DAN-197_t2_083849 | difícil | `research_scenarios_2026-12-02_083849_hybrid_rewrite` | **3ª (7 mensagens: duas buscas e o lembrete do sistema)** | DAN-115, DAN-114, DAN-075 |
| DAN-197_t2_083927 | difícil | `research_scenarios_2026-12-02_083927_hybrid_rewrite` | 2ª | DAN-115, DAN-106, DAN-197 |
| DAN-197_t1_233257 | controle | `diagnosis_cases_2026-12-01_233257_loop` (rodada 1 do Pesquisa) | 2ª | DAN-197 |
| DAN-018_t1_233257 | controle | idem | 2ª | DAN-098, DAN-018, DAN-029 |
| DAN-211_t1_225008 | controle | `diagnosis_cases_2026-12-01_225008_loop` | 2ª | DAN-211, DAN-020, DAN-148 |

- **"t2"** é a rodada **2 da Triagem** (entrada `concat`), não uma rodada de refinamento do Pesquisa. Todos os
  contextos são da **rodada 1 do Pesquisa**.
- O contexto 083849 é uma decisão **condicionada ao histórico congelado** (as duas buscas e o lembrete).
- Os três contextos difíceis são do **mesmo incidente** e não contam como incidentes independentes.

## 3. Variantes [D]

**A:** o histórico capturado, como está (prompt de sistema legacy).

**B:** o mesmo histórico. **Só** a mensagem de sistema da chamada avaliada recebe a instrução abaixo, fixada antes de
qualquer execução (SHA-256 `19f579cb…`):

> BEFORE CHOOSING WHAT TO DEEPEN: compare each candidate with the current incident on the operation that failed and
> on the nature of the failure (what was rejected, slow, lost or unavailable, and how). Keep apart what the analyst
> reported from causes you infer. The same region, provider or isolated words are not enough evidence of
> similarity. Weigh relevant differences in the failure mechanism. Then choose up to 3 incidents whose passages
> would give useful evidence to the diagnosis agent.

A instrução não menciona casos, fornecedores, produtos nem IDs, e não pede outro formato de resposta.

**Controle determinístico (offline, só referência):** os três primeiros IDs distintos na ordem acumulada em que foram
apresentados. Nos três casos difíceis, o resultado é DAN-106, DAN-197, DAN-184.

## 4. Replay [V]

**Reconstrução:** as mensagens LangChain da chamada avaliada (sistema, usuário, tool calls anteriores, resultados das
ferramentas, lembrete) são montadas a partir do trace `text`. **Cada mensagem e cada argumento de tool call precisa
ter o hash capturado**; senão o contexto é recusado. A chamada avaliada também tem de ser a do prompt legacy de
produção.

**Chamada:** pelo caminho do próprio agente:
- `agent._call_with_retry`, com o cliente `agent.llm_with_tools` de produção, as mesmas ferramentas, temperatura 1,0
  (a do Pesquisa), `max_completion_tokens` 4.096, `tool_choice` `auto` e o retry em resposta vazia ou malformada;
- depois, `agent.fill_missing_arguments`.

**Nada do que o modelo pede é executado:** nem busca, nem `search_inside_incidents`, nem `build_findings`. O resultado
posterior da seleção nunca é reapresentado.

**Validação, com a mesma semântica de produção** (corrigida depois da revisão externa; ver 4.1):
- **schema:** cada chamada a `search_inside_incidents` é conferida contra o schema da ferramenta (`tool_call_schema`),
  como faz o `ToolNode`. Uma chamada inválida é rejeitada inteira e registrada (`invalid_argument_calls`), sem
  interromper o benchmark;
- **limite primeiro:** em cada chamada, valem os **3 primeiros pedidos como enviados**
  (`searches[:MAX_POST_MORTEMS_PER_CALL]`). Só depois cada ID é normalizado (`normalize_id`) e aceito se já foi
  apresentado no histórico;
- **posições consumidas:** IDs desconhecidos e repetidos ocupam posições dentro do limite, e pedidos posteriores
  **nunca** sobem para ocupá-las (vão para `ids_excess`);
- **chamadas múltiplas:** cada chamada de `search_inside_incidents` tem o próprio limite;
- **métricas:** os IDs aceitos são deduplicados só para as métricas por incidente (`ids_valid`); os aceitos brutos,
  os rejeitados e os excedentes ficam registrados.

Um novo pedido de `find_similar_incidents` é registrado como pedido de busca, **não** como seleção.

### 4.1 Correção depois da revisão externa

A revisão externa confirmou os 6 históricos, os 27 hashes de mensagens, os 7 hashes de argumentos e os hashes dos 36
jobs. Ela encontrou uma divergência: o runner removia IDs inválidos e duplicados **antes** de aplicar o limite de 3,
enquanto a produção aplica o limite primeiro.

Só o runner experimental foi corrigido; nenhum código de produção mudou.

**A retomada também passou a recusar** mudanças nas configurações do modelo e nos argumentos congelados, não só nos
hashes do conteúdo das mensagens. O manifesto ganhou `frozen_sha256`, que cobre configurações, schemas das
ferramentas, instrução e, por contexto, cada mensagem (papel, hash, tool calls com nome, ID e hash dos argumentos,
`tool_call_id`).

A instrução B, os 6 contextos, as 3 repetições e a ordem dos 36 jobs não mudaram (hash do plano `2586e2ae…`).

## 5. Protocolo

**Jobs:** 6 contextos × 2 variantes × 3 repetições = **36 avaliações**, uma de cada vez, com A e B lado a lado e a
ordem alternada.

**Registro por avaliação:**
- ferramenta pedida;
- IDs pedidos, válidos, inválidos e excedentes;
- se o esperado foi escolhido, e a posição dele;
- quantidade escolhida;
- posição de cada escolhido na lista apresentada;
- hashes das justificativas e consultas (texto só no diretório protegido);
- pedido de nova busca, erro, tentativas, tokens (o cliente do Pesquisa devolve `usage`) e tempo.

**Retomada:** pelo mesmo `--run-id`; outro plano é recusado.

**Análise:**
- os difíceis e os controles são analisados **separadamente**;
- a estabilidade é medida entre repetições;
- a qualidade das justificativas é avaliada por leitura;
- escolher o ID esperado **não** é sinônimo de qualidade absoluta;
- nem contextos nem repetições contam como observações independentes.

## 6. Testes e dry-run [V]

`test_selection_replay_5` passou 25 de 25 verificações (eram 16 antes da correção), cobrindo:
- instrução sem rótulos;
- os 6 históricos reconstruídos com os hashes conferidos;
- o contexto 083849 com as duas buscas e o lembrete;
- histórico parando antes da seleção;
- controle determinístico;
- A e B diferindo só na mensagem de sistema;
- o cliente recebendo exatamente o histórico de B pelo caminho de produção;
- validação dos IDs com a semântica de produção: um ID inválido antes do limite consome a posição sem promover o
  seguinte; duplicados; o esperado depois do limite fica excedente; múltiplas chamadas; schema inválido rejeita só
  aquela chamada; argumentos inválidos não interrompem o benchmark; a ferramenta de produção continua aplicando o
  limite antes da verificação;
- tokens e ausência de texto no registro estruturado;
- novo pedido de busca registrado à parte;
- retry de resposta vazia;
- erro de execução;
- nenhuma ferramenta ou busca executada;
- 36 jobs intercalados e determinísticos;
- retomada (5 e depois 31, sem repetição), com plano diferente, configuração alterada (temperatura) e argumentos
  congelados alterados recusados;
- manifesto sem texto.

**Dry-run:**
- hash do plano `2586e2ae…` (o mesmo de antes da correção); `frozen_sha256` `f14f2911…`;
- manifesto em `results/selection_replay_5_dryrun_manifest_2026-12-02.json` (sem texto; a maior string tem 64
  caracteres).

## 7. Comando da execução real (não executado)

```bash
multiagent_env/bin/python -I agents/orchestration/experiments/run_selection_replay_5.py --run --run-id selection_replay_5_2026-12-02
# retomada após interrupção: o mesmo comando
```

São 36 chamadas reais ao modelo do Pesquisa (mais os retries, se houver), sem buscas.

## 8. Limitações

- Um único caso difícil (DAN-197), em três contextos do mesmo incidente.
- Uma única instrução B.
- Resultados descritivos.
- A temperatura 1,0 do Pesquisa gera variação entre repetições, que é medida, não eliminada.
- O payload final enviado ao provedor não é capturado; o replay usa as mensagens passadas ao cliente.
