# E5 — Reprodução em um clone limpo da branch `skills`

**Data:** 02/12/2026 · **Escopo:** o que um clone novo reproduz, o que não reproduz e por quê. Cobre as avaliações do
RAG (níveis 1 a 5, avaliação integrada) e das skills do Pesquisa.

**Marcação:** **[V]** verificado na leitura do código e dos arquivos; **[A]** avaliação.

## 1. O que vem no clone [V]

- Código, testes e documentação.
- **Resultados sem texto de corpus protegido**, em `agents/orchestration/experiments/results/`: manifestos, métricas,
  comparações, os `.jsonl` de execução e as **notas cegas congeladas**.
  - Avaliação integrada: `integrated_rag_eval_2026-12-02.{manifest.json,jsonl,metrics.json}`,
    `integrated_rag_eval_final_summary.json`, `integrated_blind_scores_frozen.json`.
  - Avaliação das skills: `integrated_rag_eval_skills_2026-12-02.{manifest.json,jsonl,metrics.json}`,
    `research_skills_eval_final_summary.json`, `research_skills_blind_scores_frozen.json`.
  - 4B.2, 4B.3, 3a, nível 5 e os `diagnosis_cases_*` do 4A: ver a lista no commit.
- A Triagem congelada, os post-mortems reescritos e a referência causal (`datasets/causal_evidence_reference.json`).
- Os hashes dos resumos finais conferem com os arquivos versionados (`source_hashes`; os arquivos foram movidos da raiz
  para `results/` sem alteração).

## 2. O que **não** vem (somente local) [V]

| Arquivo ou pasta | Motivo |
|---|---|
| `agents/orchestration/experiments/context_traces/` | traces `text` com os prompts e os textos entregues aos agentes; protegidos de propósito (ignorados pelo git) |
| pacotes e chaves cegas (`blind_packet*.json`, `blind_key*.json`, em `context_traces/<run>/blind/`) | a chave revela a configuração de cada item |
| os 4 `research_scenarios_*` intermediários de 01 e 02/12 (`…224209…`, `…083817…`, `…083849…`, `…083927…`) | só pareiam traces locais; nenhum código ou teste os abre |
| `.env`, banco de post-mortems (pgvector) e o modelo de embeddings no cache local | credenciais e dados fora do repositório |

## 3. Testes que pulam sem os traces [V]

Na regressão offline (`agents/run_offline_tests.py`) as suítes abaixo **passam**, mas **pulam as checagens com captura
real** e imprimem um aviso. Passar nelas num clone limpo **não** significa que essas checagens rodaram.

| Suíte | O que é pulado |
|---|---|
| `orchestration.tests.test_causal_coverage` | referência real do DAN-211 (trace `diagnosis_cases_2026-12-01_225008_loop`) |
| `orchestration.tests.test_findings_budget_4b1_reproduction` | `legacy` = A e `dynamic` = C nas 10 rodadas (traces 4A e banco) |
| `orchestration.tests.test_causal_format_4b1` | integração do 4B.1 (traces e banco) |
| `orchestration.tests.test_causal_diagnosis_4b2` | integração do 4B.2 (traces e banco) |
| `orchestration.tests.test_causal_selection_4b3` | integração do 4B.3 (traces e banco; embeddings locais) |
| `orchestration.tests.test_selection_replay_5` | os 6 contextos do replay do nível 5 |
| `orchestration.tests.test_integrated_rag_eval` | métricas e material cego sobre a captura real do 4A (run `…233257`) |

As demais suítes usam clientes e dados sintéticos e rodam completas.

## 4. Scripts e dependências dinâmicas [V]

- **Controle da avaliação das skills:** o driver monta os caminhos de `integrated_rag_eval_2026-12-02` por nome fixo
  (`CONTROL_RUN`). Os arquivos de resultado agora estão no clone; os **traces desse run, não**.
  - `--dry-run --skills` funciona (confere o manifesto do controle).
  - `--metrics` e `--build-blind` de um run de skills **precisam dos traces do controle** e param com erro claro sem
    eles.
- **Pareamento por nome de pasta:** os scripts 4B.1, 4B.3, 3a e 4B.2 listam `context_traces/diagnosis_cases_*` e leem o
  `results/diagnosis_cases_<run>.json` de mesmo nome; sem os traces, não há o que parear. Os `diagnosis_cases_*`
  versionados são úteis só com os traces.
- **Execuções reais (`--run`)** precisam de `.env`, do banco e de autorização das chamadas ao LLM.

## 5. O que se reproduz e o que não [A]

| Pergunta | Em um clone limpo |
|---|---|
| Os números dos resumos e das notas cegas conferem com os hashes? | **Sim** (hashes dos arquivos versionados) |
| Refazer as métricas automáticas (`--metrics`) e o 4A? | **Não**: precisam dos traces `text` locais |
| Refazer a avaliação cega? | **Não**: precisa do pacote e da chave; as **notas** estão versionadas |
| Rodar a regressão offline? | **Sim**, com os avisos da seção 3 |
| Repetir uma execução? | **Só** com `.env`, banco e autorização |

Para refazer tudo é preciso levar os traces e o controle por outro canal (arquivo comprimido com manifesto de SHA-256,
fora do git).

## 6. Observações sobre o conteúdo versionado

- Alguns `.jsonl` e `diagnosis_cases_*` guardam o **caminho absoluto** da pasta de traces do autor
  (`/home/andre/.../context_traces`) no campo `context_trace.file`. Foram mantidos como estão para preservar os hashes
  registrados nos resumos.
- As notas cegas congeladas têm texto livre do juiz (paráfrase, sem trechos citados).
