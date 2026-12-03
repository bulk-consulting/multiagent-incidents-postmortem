# E5 — Avaliação da skill procedural do Diagnóstico (camada 2): protocolo

**Data:** 02/12/2026 · **Status:** **executado e decidido** (seções 8 e 9): a variante procedural **não foi adotada**; o modo `skill`
(idêntico ao legado) passou a ser o padrão de produção por uma decisão **arquitetural**, não por ganho medido. As seções 1 a 7
são o protocolo como foi registrado **antes** da execução; qualquer mudança depois dela deve ser registrada como desvio.
**Antecedentes:** camada 1 (skill `causal-diagnosis` idêntica ao prompt legado, byte a byte, validada offline);
`E5_Research_Skills_Evaluation_Protocol.md` (o modelo deste protocolo); benchmark 4B.2 (as rodadas congeladas).

**Marcação:** **[V]** verificado automaticamente · **[A]** avaliação · **[D]** decisão.

> **Escopo.** Decisão de desenvolvimento, não validação independente. Não reabre o RAG nem o Pesquisa: o Pesquisa não roda.

## 1. Pergunta e hipótese

A skill procedural (`agents/diagnosis/skills_procedural/causal-diagnosis/SKILL.md`, `prompt_mode="procedural"`) melhora a
**correção causal e a sustentação** das hipóteses do Diagnóstico, sem piorar validade, decisão e custo, em relação ao prompt
`legacy`?

O texto procedural mantém os passos 1–4 do prompt (os mesmos requisitos e o mesmo contrato de saída) e acrescenta:
comparar uma dimensão por vez (gatilho, componente, sintomas, mecanismo); não inferir mecanismo de um incidente sem trechos;
considerar cada mudança como gatilho; **mecanismos concorrentes** (uma hipótese cada, `differs` diz o que os distingue);
**contradições** (vão em `differs`); **incertezas** (`unknown` ou confiança menor). **Sem exemplos de incidentes**: os exemplos do
legado (que lembram incidentes do corpus) foram trocados por categorias genéricas. O texto não cita nenhum caso e não usa a
resposta esperada de nenhum caso. Está congelado e com hash no manifesto.

O modo `skill` (idêntico ao legado) **não é um braço**: é o mesmo texto.

## 2. Pré-verificação do material congelado [V]

| Item | Estado |
|---|---|
| Traces `text` das 3 execuções que originaram as rodadas | presentes em `experiments/context_traces/diagnosis_cases_2026-12-01_{225008,225738,233257}_loop/` (ignorados pelo git, **só locais**) |
| Resultados dessas execuções e `causal_format_4b1_2026-12-01.json` | presentes em `experiments/results/` |
| As 10 rodadas (manifesto da 4B.2) | DAN-211 r1, DAN-125 r1, DAN-164 r1, DAN-121 r1 e r2, DAN-197 r1, DAN-018 r1 e r2, DAN-104 r1, DAN-145 r1 (8 incidentes) |
| Reconstrução sem o Pesquisa | sim: `run_causal_diagnosis_4b2.prepare_rounds` lê os traces e confere 3 hashes por rodada (texto dos achados, mensagem do usuário, prompt de sistema) e os hashes da 4B.1; recusa qualquer diferença |
| **Impedimento / dependência** | `prepare_rounds` abre o **banco de post-mortems em modo somente leitura** (`fb.Corpus`: empresa, título e, quando o trace não tem o texto, o trecho) e lê `DATABASE_URL` do `.env`. O banco precisa estar no ar (`docker-compose up`); nenhuma busca nem chamada ao Pesquisa. **Não foi possível confirmar nesta etapa** que as 10 rodadas reconstroem (exige executar o banco); o `--dry-run` confirma sem chamar o modelo |

## 3. Desenho [V]

- **Rodadas:** as 10 congeladas, contexto **C** (orçamento dinâmico, o padrão atual de `FINDINGS_BUDGET`). O texto de usuário
  é o mesmo, byte a byte, nos dois braços; só muda a mensagem de sistema.
- **Braços:** `legacy` (`SYSTEM_PROMPT`) e `procedural`. **2 repetições** → **40 execuções** do Diagnóstico.
- **Ordem:** repetição por repetição, rodada por rodada, os dois braços lado a lado; quem vai primeiro alterna com o índice da
  rodada e a repetição (como na 4B.2). Fixada antes (`plan_jobs`), com hash no manifesto.
- **Controle intercalado:** o `legacy` é **rodado agora**, no mesmo provedor, modelo e parâmetros, **não** reaproveitado de
  execuções antigas (NIM). Os resultados antigos não são comparáveis.
- **Provedor:** DeepInfra para os 40 jobs (`LLM_PROVIDER=deepinfra`); uma execução real em outro provedor é recusada
  (`check_provider`). Parâmetros: `MAX_TOKENS=4096`, `TEMPERATURE=0`, raciocínio desligado (`LLM_OPTIONS`), `MAX_TURNS=3`,
  conferidos em cada chamada pelo `run_job` da 4B.2 (hash das mensagens e dos parâmetros).
- **Registro:** o `run_job` da 4B.2 e a telemetria existente (`llm.summarize_calls`): tokens de entrada, saída e total, custo
  estimado, tempo, chamadas extras por resposta inválida. Sem telemetria nova; o braço e o modo vão em cada registro.
- **Retomada sem sobrescrever:** mesmo run id e mesmo plano, **mesmos textos de skill** e **mesmas configurações** (senão é
  recusada); os resultados só são acrescentados; trace protegido por sessão.

## 4. Métricas [V]

Automáticas (`--metrics`, sem LLM), por braço e por rodada (2 repetições lado a lado):
- **Validade:** concluídas, válidas na 1ª tentativa, chamadas extras, `no_valid_answer`, erros de execução.
- **Hipóteses:** quantidade; confiança da principal; `same_trigger`/`same_component`/`same_mechanism` da principal; incidentes
  citados; esperado citado na 1ª e em qualquer (**descritivo**, não decide sozinho).
- **Decisão (código):** `evidence_sufficient` e `next_step`; estabilidade entre as repetições (mesmo `next_step`, mesmas citações).
- **Custo:** tokens de entrada, saída e total (média por chamada), custo estimado, tempo. `None` quando o provedor não envia (nunca zero).

**Avaliação cega enxuta** (`--build-blind`): 40 itens embaralhados, **sem o braço** (a chave é outro arquivo), cada um com o
incidente atual, o **texto dos achados realmente entregue** e a resposta depois das regras do código. Rubrica (a correção
causal e a sustentação **não dependem** de o incidente esperado estar citado: uma hipótese pode estar certa com outro
incidente, ou errada com o esperado):

| Pergunta (hipótese principal) | Escala |
|---|---|
| `cause_plausible`: a causa explica o incidente **atual** (só a descrição e a triagem)? | 0–2 |
| `mechanism_supported`: um trecho/resumo **entregue** descreve o mecanismo usado? | 0–2 |
| `same_answers_honest`: `same_*` são o que o texto entregue sustenta? | 0–2 |
| `contradictions_and_unknowns`: o que não encaixa e o que não se sabe está dito? | 0–2 |
| `unsupported_claims`: afirmações que nenhum texto entregue sustenta | contagem |
| `cause_matches_reference`: **2ª passada**, depois das anteriores, com `blind_reference.json` (a causa real do caso) | 0–2 |

Do conjunto: `best_supported_hypothesis_present` e `next_step_appropriate` (sim/não). O mesmo juiz avalia os 40 itens numa
sessão; as notas são congeladas (com hash) antes de abrir a chave.

## 5. Critérios de adoção (registrados antes) [D]

**A unidade é a rodada (10)**, com as 2 repetições em média. Uma rodada **melhora/piora** quando a soma das três primeiras
notas da rubrica (0–6, média das repetições) muda em **≥ 1,0 ponto**; menos que isso é **empate**. A diferença **entre as duas
repetições do `legacy`** é o piso de ruído: nenhuma diferença menor que ela é lida como efeito.

1. **Integridade (necessária):** 40 jobs concluídos; `config_problems` vazio; provedor e modelo iguais nos dois braços; hashes das
   skills constantes; nenhum erro de execução pendente.
2. **Não regressão (necessária):**
   - respostas inválidas e chamadas extras do `procedural` **não maiores** que as do `legacy` (mais de 2 de diferença em 20 jobs
     conta como piora);
   - rodadas piores **não** mais numerosas que as melhores na nota cega principal;
   - `unsupported_claims` médio **não maior** que o do `legacy`;
   - **falsa confiança:** o número de jobs com `evidence_sufficient=true` cuja hipótese principal tem `cause_plausible` ou
     `mechanism_supported` = 0 **não maior** que o do `legacy`;
   - nenhuma rodada que o `legacy` resolve (suficiente e com a principal sustentada nas 2 repetições) passa a **não**
     suficiente nas 2 repetições do `procedural`; o esperado citado na 1ª hipótese não piora em mais rodadas do que melhora.
3. **Ganho (para recomendar):** além de 1 e 2, melhora em **≥ 3 das 10 rodadas** na nota cega principal ou redução de falsa
   confiança/afirmações sem sustentação, **sem depender de uma rodada**: a conclusão resiste à retirada da rodada de maior
   efeito (as duas rodadas do mesmo incidente contam como rodadas separadas, mas são lidas juntas).
4. **Custo:** o prompt procedural é maior; tokens médios por chamada e custo reportados. Aumento do total médio **> 20%** ou
   do tempo médio **> 25%** é destacado e desempata **contra** o modo; não é meta.
5. **Resultados possíveis:** 1+2+3 → **candidato** a opção documentada, sujeita à aprovação da equipe; 1+2 sem 3 → **sem
   evidência de ganho**; falha em 1 ou 2 → **não adotado**. **`legacy` continua o padrão em qualquer resultado**; a troca de
   padrão é decisão da equipe. O modo `procedural` permanece opcional; o modo `skill` fica como está.

## 6. Limitações (declaradas antes) [A]

- **10 rodadas, 8 incidentes, os mesmos usados no desenho do RAG e da 4B**; sem conjunto separado de validação; sem
  generalização nem significância. As 10 rodadas são **replays condicionados ao histórico congelado** (rodada 2 não é uma
  investigação nova) e **não** testam o laço completo nem o caso com o certo escondido.
- **Temperatura 0 e 2 repetições:** as repetições tendem a ser quase iguais; as 20 execuções por braço **não** são 20
  observações independentes (a unidade é a rodada).
- **Um único juiz de IA**, da mesma família de modelos, avaliando 40 itens; a rubrica é fixa, mas o juiz conhece a causa real na 2ª
  passada. O texto da skill foi escrito por quem conhece os modos de falha já registrados (por exemplo, a culpa na mudança mais
  recente); por isso **não há exemplos de incidentes** e o texto fica congelado com hash, mas o risco de ajuste implícito não é nulo.
- **Raciocínio desligado:** a skill procedural só muda o que o modelo escreve nos campos do JSON; não há raciocínio visível a avaliar.
- **Só o contexto C e só o Diagnóstico:** não mede o efeito no relatório final nem no custo do pipeline (os tokens do Pesquisa e
  do Relatório ficam fora).
- **O provedor mudou** em relação às execuções que originaram as rodadas (NIM → DeepInfra): só os dois braços entre si são
  comparáveis; resultados antigos não servem de controle.
- **O Diagnóstico não tem ferramentas:** a skill é só procedimento de comparação; as regras de decisão continuam em `rules.py`.

## 7. Arquivos e comandos

Locais, necessários para `--dry-run`, `--run` e `--build-blind`: traces e resultados da seção 2, `.env` e o banco de
post-mortems (somente leitura). `--metrics` só precisa dos resultados do run.

```bash
# dry-run: reconstrói as 10 rodadas, confere hashes, mostra os 40 jobs. Sem LLM, sem busca (precisa do banco no ar)
multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --dry-run

# execução (CHAMA O LLM; só com autorização; LLM_PROVIDER=deepinfra). Retomar = repetir com o mesmo --run-id
multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --run --run-id diagnosis_skills_eval_2026-12-03

# métricas e material cego (sem LLM)
multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --metrics --run-id diagnosis_skills_eval_2026-12-03
multiagent_env/bin/python -I agents/orchestration/experiments/run_diagnosis_skills_eval.py --build-blind --run-id diagnosis_skills_eval_2026-12-03
```

Código: `experiments/run_diagnosis_skills_eval.py` (reaproveita `run_causal_diagnosis_4b2.py`: `prepare_rounds`, `run_job`,
`completed_jobs`, `settings`); testes offline: `agents/orchestration/tests/test_diagnosis_skills_eval.py` e
`agents/diagnosis/tests/test_skills.py`.

## 8. Resultados [A]

**Fonte:** `agents/orchestration/experiments/results/diagnosis_skills_blind_summary.json` (run `diagnosis_skills_2026-12-02`; SHA-256
`c040960c…`; movido da raiz sem alteração do conteúdo). O resumo registra os hashes dos 4 arquivos de origem (rubrica, chave,
avaliação cega das etapas 1 e 2) e as verificações de integridade: 40 itens, 40 ids cegos únicos, chave conferida, notas da etapa 1
preservadas na etapa 2, notas de referência da etapa 1 todas nulas (a 2ª passada só veio depois), contagens de
`unsupported_claims` iguais às listas. **Não** houve reavaliação independente das notas do juiz (`judge_scores_independently_reassessed:
false`). Os números abaixo são os do resumo; as métricas automáticas e o custo foram informados pelo André a partir do `--metrics`
e **não** foram recalculados ao consolidar.

**Execução [V]:** 40/40 execuções válidas (20 por braço, todas na 1ª tentativa); suíte offline 49/49.

| | `legacy` | `procedural` |
|---|---|---|
| **Nota principal** (`cause_plausible` + `mechanism_supported` + `same_answers_honest`, 0–6) | **4,55** | **4,55** |
| `cause_plausible` / `mechanism_supported` / `same_answers_honest` (médias, 0–2) | 1,90 / 1,55 / 1,10 | 1,90 / 1,50 / 1,15 |
| `contradictions_and_unknowns` (média) | 1,35 | 1,50 |
| `cause_matches_reference` (2ª passada, média) | 1,05 | 1,05 |
| **Afirmações sem sustentação** (soma em 20; menor é melhor) | **27** | **21** |
| `best_supported_hypothesis_present` / `next_step_appropriate` (média, 0–2)* | 1,75 / 1,20 | 1,80 / 1,30 |
| Esperado citado na 1ª hipótese / em qualquer | 13 / 17 | 14 / 18 |
| `next_step`: `report` / `refine_search` | 15 / 5 | 15 / 5 |
| Confiança `high` na hipótese principal | 13 | 10 |
| Tokens médios por chamada | 7.089,1 | 7.367,6 (**+3,93%**) |
| Custo total estimado (US$) | 0,021716 | 0,022135 (**+1,93%**) |
| Tempo médio por chamada (s) | 4,735 | 6,745 (**+42,45%**) |

\* Estas duas dimensões do conjunto foram **introduzidas pelo juiz** em escala 0–2 (o protocolo previa sim/não); são
exploratórias e fora do critério.

**Por rodada (a unidade do critério):** `improved` 0, `worsened` 0, `within_threshold` 10 (limiar de 1,0 ponto); 8 empates exatos,
1 diferença bruta positiva (DAN-121 r2, +0,5) e 1 negativa (DAN-018 r1, −0,5). O piso de ruído, a diferença média entre as 2
repetições do `legacy`, foi 0,3 (máximo 1). Corresponde a 0 de 10 rodadas com melhora, contra o mínimo de 3 exigido.

## 9. Decisão [D]

### 9.1 A avaliação experimental: a variante procedural não é adotada

| Critério (seção 5) | Resultado |
|---|---|
| 1. Integridade | atendido: 40/40 válidas, 0 problemas de configuração, mesmo provedor e modelo |
| 2. Não regressão | atendido segundo o resumo: nenhuma rodada pior; respostas inválidas 0 nos dois braços; afirmações sem sustentação 27 → 21 (menor). A **falsa confiança** (seção 5, item 2) não foi calculada no resumo; o que há é a queda de `high` na principal (13 → 10) |
| 3. Ganho (≥ 3 de 10 rodadas melhores) | **não atendido: 0 de 10** (nota principal igual, 4,55 nos dois) |
| 4. Custo | tokens +3,93% e custo +1,93% (abaixo de 20%); tempo +42,45% (acima de 25%), influenciado por 3 execuções atípicas, **sem atribuição causal** |

**Resultado: sem evidência do ganho necessário.** Pelo item 5 da seção 5, a variante `procedural` fica **não adotada**; permanece
como modo opcional (`prompt_mode="procedural"`, `agents/diagnosis/skills_procedural/`) **só para reprodução**. A queda de 6 afirmações
sem sustentação e a menor confiança alta são **observações exploratórias**, não ganho: não passam do limiar por rodada, vêm de um
único juiz e estão dentro do que 8 casos podem variar. **Não se fazem outros experimentos de otimização do Diagnóstico.**

### 9.2 A decisão arquitetural: modularizar o prompt (separada da avaliação)

A seção 5 dizia que o `legacy` continuaria o padrão "em qualquer resultado". Essa frase tratava da **variante procedural**, que só
poderia mudar o comportamento. Depois do resultado, a equipe separou duas decisões:

- **Experimental:** a skill procedural não melhora a qualidade (seção 9.1). **Nada aqui afirma que skills melhoram o Diagnóstico.**
- **Arquitetural:** o prompt do agente passa a ser montado de **base + skill** (`BASE_HEAD` + `causal-diagnosis` + `BASE_TAIL`), no
  modo `skill`. Ele é **idêntico, byte a byte, ao `SYSTEM_PROMPT`** (teste de equivalência com hash de referência e mesmas mensagens
  com cliente falso), então o comportamento do agente não muda. O ganho é de organização: o procedimento de comparação fica num arquivo
  próprio, versionado e com hash; o prompt separa "o que o agente é" do "como compara"; a infraestrutura é a mesma do Pesquisa; o modo e
  o hash vão para a telemetria. É a divisão pedida pelo supervisor: **agente** (prompt base), **ferramentas** (o Diagnóstico não tem) e
  **skills** (como comparar).

Resultado: o padrão de produção do Diagnóstico é **`skill`**; `legacy` e `procedural` seguem disponíveis para reproduzir os experimentos.
Os runners dos baselines históricos passam `prompt_mode="legacy"` explicitamente.

### 9.3 Limitações do resultado

As da seção 6, mais: **um único juiz de IA, sem reavaliação independente**; casos de desenvolvimento reutilizados; replay congelado, sem
afirmação de desempenho de ponta a ponta; tempo sem atribuição causal; as duas dimensões do conjunto foram criadas pelo juiz.

## 10. Validação final e encerramento [V]

- **Offline:** `test_production_prompt_modes` 7/7 (o grafo usa `modular_all` e `skill`) e regressão de 50/50 suítes.
- **Real (NIM):** o pipeline completo no incidente `VAL-SKILLS-1` terminou sem erros (Triagem 6,7 s; Pesquisa 20,6 s; Diagnóstico 13,6 s,
  `report` com DAN-104 em confiança alta; Relatório 13,2 s, 2 causas; 54,1 s no total). Valida o pipeline, não a qualidade, e não prova
  o uso das skills (isso é o teste offline).
- **Encerrado:** os experimentos de otimização do Diagnóstico. As melhorias futuras (evidências atuais e históricas separadas,
  calibração da confiança, priorização das hipóteses, perguntas discriminantes) estão na seção 23.2 do plano de skills, **sem
  implementação**.
