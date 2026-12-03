# E5 — Avaliação das skills do Pesquisa sob o baseline D: resultados e decisão

**Data:** 02/12/2026 · **Status:** concluída; **nenhum modo de skills adotado como ganho de qualidade** (a decisão experimental, seção 1).
Depois, por uma decisão **arquitetural** separada (seção 1.1), `modular_all` (idêntico ao `legacy`) passou a ser o padrão de produção.
**Protocolo:** `E5_Research_Skills_Evaluation_Protocol.md` · **Baseline do RAG:** `E5_RAG_Integrated_Evaluation_Results.md`
**Fonte dos números:** `agents/orchestration/experiments/results/research_skills_eval_final_summary.json` (revisão externa do ChatGPT sobre o run
`integrated_rag_eval_skills_2026-12-02`, o controle `legacy` e as notas cegas congeladas). **Notas cegas congeladas:**
`agents/orchestration/experiments/results/research_skills_blind_scores_frozen.json` (SHA-256 `290f9d8d…`, o mesmo do resumo). Os arquivos foram movidos da
raiz para `results/` em 02/12/2026, sem alteração do conteúdo. Reprodução em clone limpo: `E5_Reproduction_Clean_Clone.md`.

**Marcação:** **[V]** verificado · **[A]** avaliação · **[D]** decisão.

> **Alcance.** É uma decisão de desenvolvimento, não uma validação independente. O controle é histórico e **não
> intercalado**; os 8 incidentes já foram usados; há 2 repetições por caso e um único juiz de IA. Não há afirmação de
> generalização nem de significância.

## 1. Decisão [D]

| Item | Decisão |
|---|---|
| Padrão do Pesquisa | **`legacy`** |
| `modular_all` | preservado como **alternativa estrutural equivalente** (idêntico ao legado byte a byte; só validado offline) |
| `conditional` (C) e `conditional_procedural` (D) | preservados como **modos experimentais**; sem adoção |
| RAG | **10 + 10 e `dynamic`**, sem mudança |
| Novos benchmarks do Pesquisa | **nenhum** |

> **Atualização (02/12/2026, depois desta decisão).** A coluna "Padrão do Pesquisa" abaixo é a decisão **experimental** do dia. Veja a
> seção 1.1: o padrão de produção passou a ser `modular_all`, por equivalência e organização, não por ganho medido.

A avaliação das skills do Pesquisa está **encerrada**. Os dois modos foram avaliados de forma independente, como o
protocolo exige; nenhum cumpriu a regra de não regressão (seção 4).

### 1.1 Decisão arquitetural, separada da avaliação [D]

- **Experimental (acima):** `conditional` e `conditional_procedural` não cumpriram a regra de não regressão e não são adotados. Isto
  **não muda**.
- **Arquitetural (02/12/2026):** o Pesquisa passa a montar o prompt de produção com as skills, no modo **`modular_all`** (`BASE_HEAD` + as 3
  skills + `BASE_TAIL`), cujo texto é **idêntico, byte a byte, ao `SYSTEM_PROMPT`** (hash `2f098a6b…`, 1.968 caracteres, testado). O
  comportamento não muda; o procedimento fica em arquivos versionados, com hash registrado em cada chamada, na mesma infraestrutura do Diagnóstico.
  Não se afirma ganho de qualidade.
- **Preservados para reprodução:** `legacy` (o baseline histórico; os runners o passam explicitamente), `conditional` e
  `conditional_procedural`. `DEFAULT_PROMPT_MODE = "modular_all"` em `agents/research/prompts.py`.

## 2. Execução [V]

- 32 jobs novos (8 incidentes × 2 modos × 2 repetições), sem erros de execução e sem problemas de configuração; os
  16 jobs D da avaliação integrada são o controle `legacy`. Os 48 jobs foram pareados na revisão e as métricas do
  controle coincidem com as originais.
- O pacote cego e as notas congelados conferem por hash; a chave só foi consultada depois das notas.
- **Não reauditados:** os traces brutos.

## 3. Resultados quantitativos [A]

Somas dos 16 jobs de cada modo (8 casos × 2 repetições).

| | `legacy` (controle) | `conditional` | `conditional_procedural` |
|---|---|---|---|
| Esperado apresentado | 15 | 16 | 14 |
| **Esperado aprofundado (acumulado)** | 14 | 16 | 15 |
| **Esperado nos findings da última rodada** | 14 | 15 | 15 |
| **Esperado mostrado ao Diagnóstico no contexto final** | 13 | 14 | 15 |
| Esperado citado na 1ª hipótese (e em qualquer) | 13 | 14 | 15 |
| `next_step`: `report` / `ask_analyst` | 15 / 1 | 14 / 2 | 16 / 0 |
| `evidence_sufficient` | 15 | 14 | 16 |
| Candidatos na 1ª busca | 302 | 309 | 311 |
| Chamadas ao modelo (Pesquisa) | 51 | 46 | 41 |
| Rodadas de pesquisa do Diagnóstico | 23 | 22 | 21 |
| Tempo do Pesquisa (s)* | 1.194 | 1.173 | 1.120 |

\* Confundido por HTTP 429 e pelo controle não intercalado; não é medida confiável.

**Leitura por caso (contagem de casos, sem significância):**
- `conditional` × `legacy`: aprofundado melhor em 2 de 8 (DAN-018, DAN-125), igual em 6; citado na 1ª hipótese melhor
  em 1 (DAN-125); chamadas ao modelo menores em 3, iguais em 5.
- `conditional_procedural` × `legacy`: aprofundado melhor em 1 (DAN-018), igual em 7; citado na 1ª hipótese melhor em
  1 (DAN-018); chamadas menores em 2, iguais em 4, maiores em 2.
- Os ganhos de recuperação e seleção são pequenos e concentrados em **DAN-018 e DAN-125**, os dois casos em que o
  controle já falhava.

### 3.1 Aprofundamento acumulado × retenção no contexto final [A]

São medidas diferentes e a diferença importa:
- **Aprofundamento acumulado** (`expected_deepened`): o esperado foi aprofundado **em qualquer rodada** do laço. Não
  diz se ele chegou ao Diagnóstico na última rodada.
- **Retenção no contexto final** (findings da última rodada, esperado mostrado ao Diagnóstico, elementos causais
  completos da última rodada): o esperado ainda está no texto que o Diagnóstico lê quando decide.

O laço de refinamento pode **perder** o que já tinha aprofundado: a lista de findings tem limite (8) e o texto, o limite
global de 30.000 caracteres.

| | `legacy` | `conditional` | `conditional_procedural` |
|---|---|---|---|
| Elementos causais completos, rodada 1 | 78 | **92** | 81 |
| Elementos causais completos, última rodada | 69 | 74 | 78 |
| **Perda da rodada 1 à última** | −9 | **−18** | −3 |
| Essenciais completos (rodada 1 → última) | 29 → 26 | 32 → 27 | 29 → 27 |
| `required` completos (rodada 1 → última) | 25 → 22 | 28 → 23 | 25 → 23 |
| Citações entregues inteiras (rodada 1 → última) | 168 → 152 | 197 → 162 | 169 → 170 |
| **Findings excluídos pelo limite global (última rodada)** | 9 | **12** | 3 |

- Em `conditional`, o aprofundamento acumulado é o melhor (16 de 16), mas é o modo que **mais perde** do que tinha na
  rodada 1: o ganho de recuperação não chega ao Diagnóstico.
- O **DAN-018** ilustra: em `conditional` o esperado é aprofundado nas 2 repetições, mas **retido nos findings finais
  em 1** e **mostrado ao Diagnóstico em 0** (6 findings excluídos pelo limite global somados nas 2 repetições, 0 elementos causais completos).
  Em `conditional_procedural` o mesmo caso é aprofundado, retido e mostrado nas 2 repetições (14 elementos completos,
  0 excluídos); no `legacy`, aprofundado em 1 e mostrado em 0.
- Por isso as métricas acumuladas de recuperação **não bastam** para decidir (regra 1 do protocolo do RAG, mantida).

## 4. Avaliação cega [A]

Os 48 jobs (32 novos e os 16 do controle) foram embaralhados num único pacote, sem o modo, e avaliados pelo mesmo
juiz de IA na mesma sessão. Rubrica do 4B.2, nota composta de 0 a 10 (em `unsupported_claims` maior é pior).

| | `legacy` | `conditional` | `conditional_procedural` |
|---|---|---|---|
| **Nota principal** | **7,63** | 6,56 | 6,44 |
| **Nota do conjunto** | **6,06** | 5,69 | 5,44 |
| Causa histórica (principal) | 1,44 | 1,31 | 1,25 |
| Fundamentação nas evidências (principal) | 1,44 | 1,19 | 1,19 |
| Compatível com o incidente atual (principal) | 2,00 | 1,88 | 1,81 |
| Reconhecimento da incerteza (principal) | 1,44 | 1,31 | 1,19 |
| **Afirmações sem sustentação (principal, maior é pior)** | **0,69** | 1,13 | 1,00 |
| Afirmações sem sustentação (conjunto, maior é pior) | 1,69 | 1,75 | 1,88 |

**Contrastes contra `legacy` (por caso):**

| | Principal: média | Vitórias / empates / derrotas | Sem o melhor caso | Conjunto: média | V / E / D |
|---|---|---|---|---|---|
| `conditional` | **−1,06** | 1 / 3 / 4 | −1,29 | −0,38 | 1 / 4 / 3 |
| `conditional_procedural` | **−1,19** | 0 / 3 / 5 | −1,36 | −0,63 | 0 / 3 / 5 |

- A queda **não depende de um caso**: tirar o melhor caso a aumenta.
- As maiores quedas na nota principal: **DAN-121** (−3,0 em `conditional`; −5,0 em `conditional_procedural`),
  **DAN-211** (−2,5 em `conditional`), **DAN-197** (−2,0 nos dois) e **DAN-164** (−1,5 nos dois). A única melhora
  relevante do `conditional` é o DAN-018 (+0,5).
- A **nota do `legacy` sobe de 7,44 para 7,63** em relação à avaliação integrada do RAG, porque os 16 jobs foram
  reavaliados junto com os novos, na mesma sessão. As duas notas não são intercambiáveis entre sessões.

## 5. Regressões de qualidade [A]

1. **Pior nota cega nos dois modos**, em 4 a 5 dos 8 casos (seção 4), inclusive onde a recuperação não mudou: em
   DAN-121, DAN-164 e DAN-211 o esperado é aprofundado e citado igual ao controle, e a nota cega cai (a queda vem do
   texto do diagnóstico, não da recuperação).
2. **Mais afirmações sem sustentação** (principal: 0,69 → 1,13 e 1,00), a dimensão em que o controle é melhor.
3. **`conditional` retém menos:** −18 elementos causais da rodada 1 à última (contra −9 do controle) e 12 findings
   excluídos pelo limite global (contra 9). DAN-018: esperado aprofundado e depois excluído.
4. **`conditional_procedural` no DAN-121:** a nota cega principal cai de 10 para 5; os elementos completos da última
   rodada caem de 14 para 9 e o custo sobe (seção 6).
5. **`conditional`**: `ask_analyst` em 2 dos 16 jobs (1 no controle).
6. Os problemas conhecidos não se resolvem: o `conditional_procedural` e o controle continuam sem mostrar o esperado
   do **DAN-125** em 1 das 2 repetições (o `conditional` o mostra nas 2).

Pela regra 2 do protocolo (a nota cega não pode piorar na maioria dos casos), **nenhum modo passa**, e a regra 3 (ganho)
nem é avaliada.

## 6. Tokens do Pesquisa [V]

O Diagnóstico não registra tokens, então o custo do pipeline é parcial.

| | `legacy` | `conditional` | `conditional_procedural` |
|---|---|---|---|
| **Total** | 180.237 | 156.346 (**−13,3%**) | 160.452 (**−11,0%**) |
| **Sem DAN-018 e DAN-197** (6 casos) | 71.397 | 70.690 (**−1,0%**) | **121.950 (+70,8%)** |
| Só DAN-018 + DAN-197 | 108.840 | 85.656 | **38.502** |

- **A redução total é quase toda dos dois casos mais caros do controle.** Sem eles, `conditional` fica igual ao
  `legacy` (−1,0%).
- **`conditional_procedural` custa +70,8% nos outros seis casos.** A redução total de 11% vem de DAN-018 e DAN-197
  (−70.300 tokens) e esconde um aumento de +50.600 nos demais. Por caso (por execução): DAN-121 +12.052, DAN-125 +8.687,
  e cerca de +1.000 em cada um de DAN-164, DAN-104, DAN-145 e DAN-211.
- No `conditional`, as maiores variações são DAN-018 (−8.591 por execução) e DAN-197 (−3.002); nos outros casos a
  diferença vai de centenas a cerca de 1.600 tokens por execução.
- DAN-018 e DAN-197 pesam pouco nas conclusões de qualidade e muito nas de custo: são os dois casos em que o controle
  D mais gastava, e a redução de tokens das skills vem deles **sem** melhora da nota cega.
- O tempo não é confiável (HTTP 429, controle não intercalado).

## 7. Limitações metodológicas

1. **Controle histórico não intercalado:** a sessão, a latência, os 429 e a deriva do provedor diferem; tokens e
   tempo absolutos são menos comparáveis (mitigação: os dois modos novos são intercalados entre si e as configurações
   do controle foram conferidas).
2. **Cegamento parcial:** conteúdo, tamanho e número de rodadas das respostas podem sugerir o modo; o juiz tinha
   conhecimento prévio do projeto.
3. **Um único juiz de IA**, avaliando 48 itens de uma vez; possível diferença de calibração entre sessões (o
   `legacy` mudou de 7,44 para 7,63).
4. **Referência causal preliminar**, sem validação humana independente.
5. **Verificação de fundamentação por inspeção direcionada**, não conferência literal de todos os trechos; os IDs
   citados foram conferidos por presença no texto entregue.
6. **O pacote cego só tem a resposta final e os findings finais:** não mede toda a recuperação, o uso de ferramentas,
   o custo, a latência nem a qualidade do Relatório.
7. **8 incidentes já usados**, 6 diagnósticos por caso (3 modos × 2 repetições; 2 por modo), sem conjunto separado de
   validação e sem independência entre repetições. **Sem generalização nem significância.**
8. **Aprofundamento acumulado ≠ retenção no contexto final** (seção 3.1): melhores métricas de recuperação não
   estabelecem que o defeito esteja só no Diagnóstico.
9. **Traces brutos não reauditados** na revisão externa.
10. **Tokens do Diagnóstico indisponíveis**; **HTTP 429** confunde o tempo.

## 8. Próximas etapas [D]

> **Atualização (02/12/2026):** os itens 1 a 3 abaixo foram feitos (DeepInfra, instrumentação e skills do Diagnóstico; ver
> `E5_Diagnosis_Skills_Evaluation_Protocol.md`, seções 8 e 9). Os experimentos de otimização do Pesquisa e do Diagnóstico estão
> **encerrados**. As próximas prioridades são o alinhamento com a Mari, a avaliação LLM-as-a-Judge e o estudo do código central.
> Texto original:

1. **Avaliar a integração opcional da DeepInfra**, **mediante autorização** (envolve chamadas externas a outro provedor; nada
   é feito antes da autorização).
2. **Instrumentação do Diagnóstico** (Fase 0B do Diagnóstico): tokens, `finish_reason`, tentativas e problemas por
   chamada, e a investigação do laço com o esperado escondido; o cliente compartilhado hoje descarta o uso.
3. **Implementação das skills do Diagnóstico** (Fase 4), depois da instrumentação, com o `legacy` como padrão, `B`
   idêntico ao legado byte a byte, o RAG D como baseline e as lições desta avaliação: medir **retenção no contexto
   final**, e não só aprofundamento acumulado; reportar o custo com e sem os casos mais caros; avaliar cada hipótese
   de forma independente.
Sem novos benchmarks do Pesquisa e sem novas mudanças no RAG.
