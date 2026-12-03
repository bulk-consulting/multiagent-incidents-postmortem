# E5 — Benchmark nível 4B.2: formatação do contexto e qualidade do Diagnóstico (protocolo)

**Data:** 02/12/2026 · **Base:** nível 4B.1 aprovado (`E5_RAG_Context_Formatting_Benchmark_4B1.md`) · **Status:**
**consolidado** [D]: 60 avaliações reais, avaliação cega concluída e variantes reveladas (seções 6.1 a 6.6). Nenhuma alteração de produção foi aprovada.

Nada mudou nos agentes, prompts, skills, ferramentas, instrumentação, RAG ou avaliadores anteriores.

## 1. Pergunta

O aumento de cobertura causal da variante C (4B.1) muda as hipóteses do Diagnóstico? A comparação é **A × C**; B fica
de fora desta primeira comparação.

Recuperar o ID esperado não é sinônimo de diagnóstico correto. Uma hipótese útil baseada em análogos é válida.

## 2. Desenho

| Item | Valor |
|---|---|
| Rodadas | as 10 rodadas congeladas dos 8 incidentes (DAN-121 e DAN-018 com duas) |
| Variantes | A (formatação atual) e C (orçamento dinâmico do 4B.1) |
| Repetições | 3 por variante e rodada |
| Total | **60 avaliações** do Diagnóstico, sem contar as tentativas de validação |
| Ordem | fixada antes; ver abaixo |
| Configurações | modelo `nvidia/nemotron-3.5-super-vl-120b-a12b`, temperatura 0, `max_tokens` 4.096, reasoning desligado (`enable_thinking: false`), `MAX_TURNS` 3 |

**Ordem dos jobs:**
- repetição por repetição, rodada por rodada;
- A e C de cada rodada ficam lado a lado;
- quem vem primeiro alterna com a rodada e a repetição;
- assim, nunca roda uma variante inteira antes da outra.

**Configurações:** são as atuais do Diagnóstico, conferidas com as gravadas nos traces capturados.

**Única variável:** o texto formatado dos findings. Ficam iguais:
- o modelo, o prompt de sistema, a descrição, a triagem, os findings e chunks (na mesma ordem), a rodada e os pedidos
  anteriores;
- as configurações, a validação (`parse_diagnosis_answer`, `check_based_on`), as regras de confiança e roteamento
  (`decide`), a recusa de pedidos repetidos (`repeats`), as mensagens de correção, `MAX_TURNS`, o cliente atual e o
  rate limiter.

**As rodadas 2 são replays** condicionados ao histórico congelado da execução capturada, não investigações novas. Se
o Diagnóstico pedir `refine_search`, a decisão é registrada e nada mais roda: nem busca nem Pesquisa.

## 3. Replay e verificação (antes de qualquer chamada)

**Arquivos:**

| Papel | Caminho |
|---|---|
| Runner | `agents/orchestration/experiments/run_causal_diagnosis_4b2.py` (reutiliza `causal_format_4b1.py`) |
| Testes | `agents/orchestration/tests/test_causal_diagnosis_4b2.py` |

**Verificações feitas antes de qualquer chamada:**
1. Integridade dos traces (`.summary.json`, esquema 2) e reconstrução dos findings, com os três hashes capturados
   reproduzidos.
2. Os textos dos findings de A e de C precisam ter os mesmos SHA-256 do resultado do 4B.1.
3. A mensagem do usuário de A precisa ter o SHA-256 capturado. A de C é **o mesmo prefixo** seguido do texto de C.
4. As configurações atuais precisam ser iguais às gravadas em cada trace.

**Como o texto de C entra, sem alterar arquivos dos agentes:**
- O `agents.diagnosis.agent.run_agent` de produção roda como está. Só durante uma avaliação, e só neste processo:
  - a `user_message` usada por ele é trocada por uma função que confere se os argumentos são os congelados e devolve
    o prefixo capturado mais o texto da variante;
  - o `chat` é envolvido para calcular o hash das mensagens **efetivamente passadas ao cliente** (sistema, usuário,
    configurações), e a chamada vai para o cliente original.
- As duas funções são restauradas num `finally`. As avaliações nunca são concorrentes.
- `finding_ids` e `deepened_ids` são os dos findings congelados, como no agente atual.
- Citações a incidentes que estavam nos findings recebidos, mas não foram apresentados no prompt (excluídos pelo
  limite global), ficam registradas à parte (`cited_not_presented`). A validação não muda.

## 4. Saídas

| Arquivo | Conteúdo | Versionável |
|---|---|---|
| `results/<run id>.manifest.json` | os 60 jobs: ids, hashes, tamanhos, configurações, IDs dos findings | sim (sem texto) |
| `results/<run id>.jsonl` | uma linha por avaliação, sem prompts nem texto do modelo (detalhe abaixo); é a base da retomada | sim (sem texto) |
| `context_traces/<run id>/` | registros textuais protegidos (respostas, mensagens de correção, texto do erro), via `TraceWriter` (`0600`, ignorado pelo git) | não |
| `context_traces/<run id>/blind/` | material da revisão cega | não |

**Cada linha do `.jsonl` registra:**
- status (`completed`, `no_valid_answer` ou `execution_error`), tempo, chamadas ao cliente, erros de validação e
  mensagens verificadas;
- caracteres da mensagem e hashes do contexto;
- por hipótese: `based_on`, confiança antes e depois das regras, `same_trigger`, `same_component`,
  `same_mechanism` e o hash da causa;
- IDs citados e `cited_not_presented`;
- `evidence_sufficient`, `next_step`, pedido de refinamento, perguntas ao analista e número de lacunas;
- tokens `null` (o cliente não devolve `usage` e nada é estimado).

**Falhas:**
- `execution_error` (rede, HTTP) é registrado à parte, com o tipo do erro, e **repetido na retomada**. Nunca vira
  pontuação.
- `no_valid_answer` (3 respostas inválidas) é um resultado do experimento, contado separadamente.

**Retomada:** usar o mesmo `--run-id`.
- Jobs `completed` e `no_valid_answer` não são repetidos.
- Um manifesto diferente (outro plano) é recusado.

## 5. Avaliação qualitativa cega (preparada, não executada)

`--build-blind --run-id <id>` gera o material no diretório protegido:
- **`blind_packet.json`:** um item por avaliação, em ordem embaralhada fixada pelo run id, **sem a variante**. Cada
  item tem o incidente atual (descrição, triagem, pedidos anteriores), o **texto dos findings realmente entregue
  naquele job** e a resposta do Diagnóstico.
- **Formulário vazio**, com as cinco dimensões da rubrica do 4A, para a hipótese principal e para o conjunto:
  1. compatibilidade com a causa histórica;
  2. fundamentação nas evidências entregues;
  3. compatibilidade com o incidente atual;
  4. reconhecimento da incerteza;
  5. afirmações sem sustentação.
- **`blind_key.json`:** a chave (item → job e variante), num arquivo separado.

**Regras da revisão:**
- O avaliador não deve abrir a chave antes de terminar.
- O modelo nunca recebe a causa histórica, os rótulos causais nem avaliações anteriores (verificado em teste).
- Detalhes históricos cuja aplicabilidade ao incidente atual não esteja sustentada não são penalizados
  automaticamente.

**Limitação da cegueira:** o tamanho do contexto entregue (C é mais longo) pode sugerir a variante. Isso deve
constar na análise.

Não há LLM-as-a-Judge nesta etapa.

## 6. Testes e dry-run [V]

**Testes:** `test_causal_diagnosis_4b2` passou 28 de 28 verificações. Usa o `run_agent` real com um cliente falso.

**Unitários:**
- só o texto dos findings muda (mesmo prefixo byte a byte, mesmo `SYSTEM_PROMPT`);
- as mensagens passadas ao cliente são verificadas por hash e as configurações são as de produção;
- `finding_ids` e `deepened_ids` são preservados;
- nenhum token é inventado;
- as funções são restauradas depois de sucesso, de erro e de argumentos indevidos;
- as regras de produção valem (`check_based_on` com correção, `no_valid_answer` após 3 tentativas, recusa de pedido
  repetido);
- erro de execução fica registrado sem pontuação;
- `cited_not_presented` funciona;
- a avaliação roda com o Research, as buscas e o arquivo da referência indisponíveis;
- os 60 jobs são intercalados e determinísticos;
- a retomada funciona (7 jobs, depois os 53 restantes, sem repetição) e outro plano é recusado;
- o material cego não tem a variante, tem a chave separada, a ordem embaralhada, o contexto de cada job e as cinco
  dimensões.

**Integração** (traces locais e banco em leitura):
- 10 rodadas e 60 jobs com os hashes do 4B.1;
- prefixos iguais;
- nenhuma mensagem contém a causa histórica do caso;
- plano determinístico.

**Dry-run:** 60 jobs, hash do plano `eb018a417c7a1424…`. O manifesto, sem texto, está em
`results/causal_diagnosis_4b2_dryrun_manifest_2026-12-02.json`.

| Rodada | Mensagem A | Mensagem C |
|---|---|---|
| DAN-211 r1 | 18.995 | 25.818 |
| DAN-125 r1 | 15.771 | 17.071 |
| DAN-164 r1 | 18.950 | 28.210 |
| DAN-121 r1 | 17.398 | 26.563 |
| DAN-121 r2 | 26.476 | 31.175 |
| DAN-197 r1 | 9.205 | 10.412 |
| DAN-018 r1 | 18.240 | 23.875 |
| DAN-018 r2 | 26.752 | 31.124 |
| DAN-104 r1 | 20.215 | 28.758 |
| DAN-145 r1 | 18.809 | 24.050 |

## 6.1 Execução real (feita pelo André em 02/12/2026; dados estruturados verificados) [V]

`results/causal_diagnosis_4b2_2026-12-02.jsonl` e o manifesto do mesmo run:

| Item | Resultado |
|---|---|
| Avaliações | 60, todas `completed` |
| Chamadas ao cliente | 60 |
| Erros de validação | 0 |
| Citações a findings não apresentados | 0 |
| Mensagens enviadas | verificadas por hash em todas as avaliações |

O material cego foi gerado (`--build-blind`).

## 6.2 Avaliação cega e reprodução independente

**Fontes:**
- **Notas:** `agents/orchestration/experiments/results/blind_scores_4b2_frozen.json`, congeladas antes de revelar as variantes e **não alteradas**:
  - avaliação semântica assistida por IA (ChatGPT), com um único revisor e cegueira parcial;
  - escala de 0 a 2 por dimensão, escolhida antes de abrir a chave.
- **Comparação da revisão externa:** `agents/orchestration/experiments/results/causal_diagnosis_4b2_comparison.json`.
- Os dois arquivos ficavam na raiz do repositório e foram movidos para `results/` em 02/12/2026, **sem alterar o conteúdo** (SHA-256 conferido antes e depois).

**Reprodução local (independente):**
- as notas congeladas foram ligadas à chave cega local e aos resultados estruturados;
- as três repetições foram agregadas **dentro** de cada contexto (caso e rodada) antes de comparar as variantes, e os
  10 contextos têm o mesmo peso;
- os SHA-256 das cinco fontes (notas, chave, packet, resultados, 4B.1) conferem com a comparação externa, e os números
  reproduzidos são iguais;
- resultado em `results/causal_diagnosis_4b2_comparison_reproduction_2026-12-02.json` (só médias e contagens, sem
  texto) [V].

**Nota composta (0 a 10):** soma das quatro dimensões favoráveis + `(2 − unsupported_claims)`, com pesos iguais. É
**só um indicador auxiliar**, não uma métrica validada.

**Rodadas do mesmo incidente não são independentes**, e as 60 avaliações também não são 60 observações
independentes: as repetições de um contexto compartilham a mesma entrada.

### 6.3 Resultados [V]

**Os 10 contextos:**

| | A | C |
|---|---|---|
| Hipótese principal (nota composta) | **6,5667** | **6,9667** |
| Conjunto de hipóteses (nota composta) | **5,7000** | **6,2333** |

| Contextos em que C, comparado a A… | Hipótese principal | Conjunto |
|---|---|---|
| melhorou | 4 | 8 |
| empatou | 3 | 0 |
| piorou | 3 | 2 |

**Dimensões (média dos contextos; escala de 0 a 2):**

| Dimensão | Principal A | Principal C | Conjunto A | Conjunto C |
|---|---|---|---|---|
| Compatibilidade com a causa histórica | 1,20 | 1,23 | 1,37 | 1,53 |
| Fundamentação nas evidências entregues | 1,13 | 1,33 | 1,03 | 1,10 |
| Compatibilidade com o incidente atual | 1,73 | 1,83 | 1,47 | 1,67 |
| Reconhecimento da incerteza | 1,43 | 1,40 | 1,43 | 1,40 |
| Afirmações sem sustentação (**maior é pior**) | 0,93 | 0,83 | 1,60 | 1,47 |

Na hipótese principal, o ganho vem sobretudo da fundamentação (+0,20) e da compatibilidade com o incidente atual
(+0,10), com menos afirmações sem sustentação (−0,10). O reconhecimento da incerteza fica praticamente igual
(−0,03).

**Por contexto (nota composta, média das 3 repetições):**

| Contexto | Principal A | Principal C | Conjunto A | Conjunto C |
|---|---|---|---|---|
| DAN-211 r1 | 6,00 | 5,67 | 4,00 | 5,00 |
| DAN-125 r1 | 6,00 | 6,67 | 4,67 | 5,67 |
| DAN-164 r1 | 6,67 | 6,00 | 6,67 | 5,00 |
| DAN-121 r1 | 6,00 | **10,00** | 5,67 | 7,00 |
| DAN-121 r2 | 5,00 | 5,00 | 4,00 | 4,33 |
| DAN-197 r1 | 8,33 | 8,33 | 7,67 | 8,33 |
| DAN-018 r1 | 7,00 | 6,67 | 7,33 | 7,00 |
| DAN-018 r2 | 6,00 | 6,33 | 6,00 | 6,67 |
| DAN-104 r1 | 9,00 | 9,33 | 7,00 | 7,33 |
| DAN-145 r1 | 5,67 | 5,67 | 4,00 | 6,00 |

**Operacional [V]:**
- 60 avaliações concluídas, 60 chamadas ao cliente;
- zero erros de validação e zero citações a findings não apresentados;
- tempo médio por avaliação: 8,7 s em A e 9,7 s em C;
- caracteres das mensagens: 572.433 em A e 741.168 em C (+29%);
- tokens não medidos.

### 6.4 Sensibilidade (exploratória, fora do protocolo original) [V]

| Recorte | Principal A | Principal C | Conjunto A | Conjunto C |
|---|---|---|---|---|
| Os 10 contextos (protocolo) | 6,5667 | 6,9667 | 5,7000 | 6,2333 |
| Última rodada dos 8 incidentes | 6,5833 | 6,6250 | 5,5000 | 6,0417 |
| Sem o DAN-121 r1 (exploratório) | **6,6296** | **6,6296** | 5,7037 | 6,1481 |

- O ganho médio da hipótese principal depende em grande parte de um contexto (DAN-121 r1).
- O ganho do conjunto se mantém nos três recortes.
- A exclusão do DAN-121 r1 é **exploratória**, para medir a dependência de um caso. Não faz parte do protocolo.

### 6.5 Descobertas qualitativas (justificativas congeladas, leitura depois da revelação) [A]

| Caso | O que se observou |
|---|---|
| **DAN-121 r1** | ganho consistente nas 3 repetições de C: a hipótese principal representa **os dois acontecimentos** (sobrecarga de metadados e falha quase simultânea do cache, com clientes antigos usando metadados diretamente) **sem estabelecer uma direção causal indevida**. Em A, a hipótese principal impõe a direção cache → banco, que o post-mortem não estabelece |
| **DAN-164** | **nenhuma variante** propôs a remoção acidental do diretório no primário como hipótese. Ela aparece só em `differs` ou nas lacunas. C encerrou as **três** avaliações com confiança alta; A, com mais refinamento e confiança média |
| **DAN-211** | C incorporou a **freelist** do BoltDB (antes cortada), mas a tratou como mecanismo da contenção do streaming, **confundindo os dois mecanismos históricos**, que o post-mortem descreve como principalmente independentes. Nenhuma variante propôs o BoltDB como hipótese separada |
| **DAN-018** | a hipótese compatível com o histórico (chamadas excessivas do console / dependency array) aparece com frequência **no conjunto** (H2 ou H3), mas **não é priorizada**: a principal fica na revisão do backend, ancorada no DAN-169 na rodada 2 |
| **DAN-145** | melhora no conjunto (4,00 → 6,00: OOM e propagação aparecem como alternativa), **sem melhora na nota média da hipótese principal** (5,67 nas duas) |

### 6.6 Conclusão [D]

- C **aumenta substancialmente a cobertura causal** (4B.1) e mostra um **benefício qualitativo exploratório**, mais
  consistente no **conjunto de hipóteses** (melhora em 8 de 10 contextos) do que na **hipótese principal** (4
  melhoram, 3 empatam, 3 pioram; o ganho médio depende do DAN-121 r1).
- **Não** se declara melhoria robusta da acurácia do diagnóstico, e **nenhuma** alteração de produção é aprovada.
- Mais contexto também trouxe efeitos indesejados em alguns casos: confiança alta no DAN-164 e fusão de mecanismos no
  DAN-211.

**Limitações da avaliação:**
- assistida por IA, com **um único revisor**, sem um segundo avaliador independente;
- referência causal **preliminar**;
- **cegueira parcial**: o tamanho e o conteúdo do contexto podem sugerir a variante;
- **escala ordinal** de 0 a 2 tratada por médias (a nota composta é só um indicador auxiliar);
- **amostra pequena** (8 incidentes, 10 contextos, 3 repetições), com rodadas e repetições não independentes;
- as rodadas 2 são replays sobre o histórico congelado.

## 7. Comando da execução real

```bash
multiagent_env/bin/python -I agents/orchestration/experiments/run_causal_diagnosis_4b2.py --run --run-id causal_diagnosis_4b2_2026-12-02
# retomada após interrupção: o mesmo comando
# depois: multiagent_env/bin/python -I agents/orchestration/experiments/run_causal_diagnosis_4b2.py --build-blind --run-id causal_diagnosis_4b2_2026-12-02
```

São 60 chamadas reais ou mais (as tentativas de validação contam à parte), uma de cada vez, pelo rate limiter atual.
Em execuções anteriores, uma resposta levou cerca de 25 a 35 segundos, o que dá algo como 30 a 40 minutos no total.

## 8. Limitações conhecidas

- Uma rodada 2 é avaliada com o histórico congelado; o laço real de refinamento não é reproduzido.
- Três repetições com temperatura 0 medem a variação residual, não a variabilidade ampla. Os resultados serão
  descritivos.
- A cegueira é parcial, porque o tamanho do contexto pode revelar a variante.
- Os tokens do Diagnóstico continuam `null`.
- A referência causal e a rubrica ainda são preliminares.
