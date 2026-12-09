# E5 — Avaliação das skills do Pesquisa sob o baseline D do RAG (protocolo)

**Data:** 02/12/2026 · **Status:** **executada e decidida** [D]: `legacy` continua o padrão; `conditional` e
`conditional_procedural` ficam como modos experimentais. Resultados em `E5_Research_Skills_Evaluation_Results.md`. Este
documento descreve o protocolo como foi preparado, com as regras registradas antes da execução.
**Antecedentes:** `E5_RAG_Integrated_Evaluation_Results.md` (D é o baseline), `E5_Agent_Skills_Implementation_Plan.md`
(Fase 2) e `results/E5_comparacao_pesquisa_A_C_D_2026-12-01.md` (A × C × D com o RAG antigo).

**Marcação:** **[V]** verificado automaticamente · **[A]** avaliação · **[D]** decisão.

> **A investigação do RAG não é reaberta.** O RAG fica fixo em D (`EXTRA_FROM_LLM = 10`, `FINDINGS_BUDGET = "dynamic"`)
> em todos os jobs. O único fator que varia é o modo do prompt do Pesquisa.

## 1. Hipóteses (independentes)

| Modo | Hipótese |
|---|---|
| `conditional` | carregar só as skills da etapa (as mesmas skills extraídas do legado) não piora a recuperação, a seleção, o diagnóstico e reduz ou mantém o custo |
| `conditional_procedural` | skills com instruções procedurais de uso das ferramentas melhoram a seleção e o aprofundamento, ao custo de um prompt maior |

As duas são avaliadas **sempre**, uma contra o controle `legacy`. **O resultado de uma não condiciona a execução nem
a avaliação da outra.** A comparação entre elas é só descritiva.

`modular_all` **não entra nos jobs**: é validado só pela equivalência offline (seu texto é idêntico ao legado byte a
byte; o dry-run confere o hash por modo, etapa e presença de candidatos [V]).

## 2. Desenho [V]

- **Jobs novos:** 8 incidentes da referência causal × 2 modos × 2 repetições = **32 jobs** (16 por modo), em um único
  run id `integrated_rag_eval_skills_<data>`.
  - Mesmas entradas dos jobs anteriores: Triagem congelada (rodada 1), `--loop`, captura `text`, prompt de sistema do
    Diagnóstico e demais parâmetros, conferidos no manifesto (os arquivos e limites têm hash).
  - Os dois modos de um caso rodam juntos; o que vai primeiro alterna com o caso e a repetição (cada modo é o
    primeiro em 8 dos 16 pares).
- **Controle:** os **16 jobs D** (`prompt_mode = legacy`) da avaliação integrada `integrated_rag_eval_2026-12-02`,
  **sem repetir**. O driver os lê (somente leitura), com o rótulo `legacy`, nas métricas e no material cego.
  - Conferido no dry-run: as configurações do controle são iguais às novas, exceto o modo do prompt (e os hashes das
    skills).
- **Textos das skills intactos:** `skills/` e `skills_procedural/` entram no manifesto com o hash de cada arquivo. Uma
  mudança recusa a retomada.
- **Retomada sem sobrescrever:** mesmo run id e mesmo plano; resultados só são acrescentados (`.jsonl`); jobs com erro
  de execução rodam de novo como nova tentativa, e cada sessão grava um trace próprio. O run id do controle é recusado
  para escrita.
- **Registro:** o modo vai em cada job, no resultado, no manifesto, no envelope de cada registro de trace e em cada
  chamada capturada do Pesquisa (com as skills usadas). Divergência entre eles é marcada em `config_problems`.

## 3. Métricas (as existentes)

Reaproveitadas sem alteração (`--metrics`, `--build-blind`):
- **Recuperação e seleção:** esperado apresentado, posição na 1ª lista, aprofundado, nos findings; candidatos na 1ª
  busca.
- **Custo:** chamadas, **tokens do Pesquisa** (do provedor), tempo, rodadas de pesquisa.
- **Cobertura causal (4A):** elementos completos, essenciais, `required`, citações inteiras/truncadas/excluídas.
- **Diagnóstico:** esperado citado na 1ª hipótese e em qualquer uma, `evidence_sufficient`, `next_step`, estabilidade
  entre repetições; tokens do Diagnóstico indisponíveis.
- **Avaliação cega (rubrica do 4B.2):** os 32 jobs novos **e os 16 do controle** entram **no mesmo pacote
  embaralhado**, sem o modo, para o mesmo juiz avaliar tudo na mesma sessão. As notas antigas do controle não são
  reaproveitadas.
- A unidade é o **caso** (8), com as repetições em média; os jobs não são observações independentes.

## 4. Regras de decisão (registradas antes da execução) [D]

Cada modo é julgado **sozinho**, contra `legacy`, por contagem de casos (melhora / empata / piora, pela direção da
métrica) e diferença média. Sem testes de significância e sem meta numérica inventada.

1. **Integridade (necessária):** `config_problems` vazio; nenhum job sem resultado; erros de execução tratados com
   nova tentativa; o prompt de cada chamada é o do modo.
2. **Não regressão (necessária para considerar o modo):**
   - o esperado aprofundado e o esperado citado na 1ª hipótese não pioram em mais casos do que melhoram;
   - a nota cega principal e a do conjunto não pioram na maioria dos casos;
   - nenhum caso passa de "esperado aprofundado nas duas repetições do controle" para "em nenhuma";
   - a regressão do DAN-018 do controle (esperado aprofundado em 1 de 2) não aumenta; DAN-197 e DAN-121 são lidos à
     parte.
3. **Ganho (para recomendar o modo):** além de 1 e 2, melhora em **pelo menos 3 de 8 casos** em seleção/aprofundamento
   ou em nota cega, **sem depender de um único caso**: a conclusão deve resistir à retirada do caso de maior efeito.
4. **Custo:** tokens por rodada e totais relatados com e sem DAN-018 e DAN-197. Um aumento fora do intervalo entre as
   2 repetições do controle é **destacado**, e vira critério de desempate contra o modo, não meta.
5. **Resultados possíveis:**
   - 1 e 2 e 3 → **candidato** a padrão, ainda sujeito à aprovação da equipe [D]; o `legacy` segue como padrão até lá;
   - 1 e 2 sem 3 → **sem evidência de ganho**; o modo fica disponível, `legacy` continua o padrão;
   - falha em 1 ou 2 → **não adotado**.
6. O `legacy` **continua o padrão** em qualquer resultado desta avaliação; a mudança de padrão é decisão da equipe.
7. A comparação `conditional` × `conditional_procedural` não decide nada; descreve a diferença de texto e de custo.

## 5. Limitações (declaradas antes) [A]

- **O controle não é intercalado** com os jobs novos: foi executado no dia 02/12 em outro momento. A latência, as
  esperas de HTTP 429, a variação do provedor e a deriva do modelo entre as sessões podem diferir. Tempo e tokens
  absolutos são, portanto, **menos comparáveis** que os de jobs intercalados; a qualidade e as contagens por caso sofrem
  menos, mas não estão isentas. Mitigação: os dois modos novos são intercalados **entre si**, e as configurações do
  controle foram conferidas.
- **Temperatura 1,0 do Pesquisa:** a variação entre repetições é grande; 2 repetições por caso.
- **8 incidentes já usados**, também no desenho do RAG; sem conjunto separado de validação; **sem generalização nem
  significância**.
- **Um único juiz de IA**, agora avaliando 48 itens de uma vez.
- **Tokens do Diagnóstico indisponíveis:** o custo total do pipeline não é conhecido.
- Os problemas conhecidos (DAN-125 não recuperado, DAN-211 descartado antes da formatação, DAN-197 na rodada 2, o
  DAN-018 do controle) continuam fora do alcance.
- **Reprodução:** os arquivos brutos do controle são locais (seção 6).

## 6. Arquivos locais necessários [V]

Não versionados, necessários para `--metrics` e `--build-blind` desta avaliação:
- `results/integrated_rag_eval_2026-12-02.jsonl` e `.manifest.json` (o controle);
- `context_traces/integrated_rag_eval_2026-12-02/` (traces `text` do controle);
- `.env` e o banco de post-mortems (só para `--run`).

Versionados: a Triagem congelada, os post-mortems, a referência causal, o código e este protocolo.

## 7. Testes e dry-run [V]

- **Testes offline** (`agents/orchestration/tests/test_skills_eval.py`, 27, e `test_integrated_rag_eval.py`, 34):
  o plano, a tabela de prompts (`modular_all` = legacy; as seleções de `conditional` e `conditional_procedural`
  iguais, os textos diferentes), o manifesto e a retomada (plano, run id do controle e hash das skills recusados),
  o modo chegando ao agente, o controle somente leitura e as comparações.
- **Dry-run:** `results/integrated_rag_eval_skills_dryrun_manifest_2026-12-02.json` (32 jobs; jobs `4b536be7…`;
  settings `9a55e60e…`; `modular_all` = legacy; controle disponível com 16 jobs e settings iguais).

## 8. Comandos

```bash
# dry-run (sem LLM, sem busca)
multiagent_env/bin/python agents/orchestration/experiments/run_integrated_rag_eval.py --dry-run --skills

# execução (CHAMA O LLM; só com autorização). Retomar = repetir o mesmo comando com o mesmo --run-id
multiagent_env/bin/python agents/orchestration/experiments/run_integrated_rag_eval.py --run --skills --run-id integrated_rag_eval_skills_2026-12-03
#   --limit N: no máximo N jobs por sessão;  --prompt-modes conditional  (ou conditional_procedural): um modo só, com outro run id

# métricas e material cego (sem LLM; precisam dos arquivos locais do controle)
multiagent_env/bin/python agents/orchestration/experiments/run_integrated_rag_eval.py --metrics --run-id integrated_rag_eval_skills_2026-12-03
multiagent_env/bin/python agents/orchestration/experiments/run_integrated_rag_eval.py --build-blind --run-id integrated_rag_eval_skills_2026-12-03
```
