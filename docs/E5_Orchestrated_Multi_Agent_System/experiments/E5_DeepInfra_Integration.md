# E5 — Integração opcional da DeepInfra (etapa 1: Agente Pesquisa; etapa 2: cliente HTTP compartilhado e Diagnóstico)

**Data:** 02/12/2026 · **Status:** **etapas 1 e 2 implementadas e validadas (concluídas)**; a etapa 2 está descrita na seção 11.
**Versionamento pendente:** a etapa 2 ainda não foi para staging nem commit (a etapa 1 está no commit 3c1da57).
**Marcação:** **[V]** verificado · **[D]** decisão.

## 1. Validações já feitas [V]

- **Compatibilidade do ChatNVIDIA 1.5.0 com a DeepInfra, offline:** 42/42 verificações contra um servidor falso em
  loopback (`test_chatnvidia_compat_fake_deepinfra.py`).
- **Validação real com dados sintéticos:** um ciclo completo de tool calling em duas chamadas, com captura de tokens e de
  `estimated_cost`. Nenhum dado do corpus foi enviado.
- **Primeira versão dos testes da etapa** (`test_llm_config` 49/49 e `test_deepinfra_provider` 27/27) e a **regressão offline
  completa: 46/46 suítes aprovadas, com as cinco suítes de LLM real excluídas** (protegidas pelo `offline_guard`).
- **Validação final, depois das correções da revisão final (seção 7)**, tudo offline e sob o `offline_guard`:

  | Suíte | Resultado |
  |---|---|
  | `test_llm_config` | **77/77** |
  | `test_deepinfra_provider` | **42/42** |
  | `test_chatnvidia_compat_fake_deepinfra` | **42/42** |
  | `test_metadata_no_text` | **24/24** |
  | **Regressão offline completa** | **46/46 suítes** (cinco suítes de LLM real excluídas) |

  Não houve nova chamada ao LLM nesta validação final; a validação real com dados sintéticos é a da lista acima.

## 2. Escopo [D]

- **NIM continua o padrão** e seu comportamento não muda. A DeepInfra só entra com `LLM_PROVIDER=deepinfra`.
- **Sem fallback automático:** provedor desconhecido ou chave ausente é erro, nunca troca de provedor.
- **Só o Agente Pesquisa** na etapa 1. `agents/triage/llm.py` (Triagem, Diagnóstico, Relatório) e a E3 não foram alterados e
  continuavam no NIM; uma execução com `LLM_PROVIDER=deepinfra` era **mista** e a avaliação integrada a **recusava** (seção 5).
  **Superado pela etapa 2** (seção 11): o cliente compartilhado também usa o `llm_config`, e o bloqueio só vale quando os
  dois clientes estão em provedores diferentes. A E3 segue no NIM.
- Sem mudança em prompts, skills, RAG, `LLM_RPM`, retries nem parâmetros de inferência (temperatura 1,0, 4096 tokens,
  raciocínio no padrão do modelo).

## 3. Configuração (`agents/shared/llm_config.py`) [V]

| | NIM (padrão) | DeepInfra (`LLM_PROVIDER=deepinfra`) |
|---|---|---|
| Chave | `NVIDIA_API_KEY` (só o `.env`, como antes) | `DEEPINFRA_API_KEY` (obrigatória) |
| Endpoint | `NVIDIA_BASE_URL` (padrão `https://integrate.api.nvidia.com/v1`) | `DEEPINFRA_BASE_URL` (padrão `https://api.deepinfra.com/v1/openai`) |
| Modelo | `LLM_MODEL` (padrão `nvidia/nemotron-3.5-super-vl-120b-a12b`) | `DEEPINFRA_MODEL` (padrão `nvidia/NVIDIA-Nemotron-3.5-Super-VL`) |
| Precedência | só o `.env` | **ambiente do processo**, depois `.env`, depois o padrão |

- `LLM_PROVIDER` vem do ambiente do processo e, se ausente, do `.env`; ausente, vazio ou só com espaços = `nim`.
- A chave do NIM nunca é usada na DeepInfra, e a da DeepInfra nunca no NIM.
- O endereço da DeepInfra deve ser `https` (http só em loopback, para os testes), com host, sem credenciais, query nem
  fragmento. As mensagens de erro não repetem a chave nem o endereço.
- **Credenciais e reinício:** as credenciais são lidas quando o processo começa (a proteção de segredos do `context_trace` lê
  as chaves uma vez, na primeira redação). **Uma credencial configurada ou alterada depois exige reiniciar o processo.**
- O provedor é fixado na primeira chamada do processo.

## 4. Metadados de configuração: um único caminho seguro [V]

`llm_config.safe_label(tipo, valor)` é a única forma de gravar provedor, modelo e host do endpoint:
- o valor como está, se tiver o formato esperado e a redação de segredos não o alterar;
- caso contrário (texto livre, URL com credenciais, uma chave), **só o hash e o tamanho**, nunca o valor;
- aplicá-la duas vezes dá o mesmo registro.

Ela é usada em: `LLMConfig.public()` (e portanto `public_settings` e `manifest_fields`), no registro de cada chamada do
Pesquisa e nos eventos do trace, e nas settings dos manifestos que gravam o modelo (`run_integrated_rag_eval`,
`run_selection_replay_5`, `run_causal_diagnosis_4b2`). Para um modelo válido (como o `nvidia/nemotron-3.5-super-vl-120b-a12b`
do histórico) o valor não muda, então **as settings e os hashes dos experimentos históricos continuam idênticos**.

- O `repr` de `LLMConfig` mostra provedor, host, modelo (já protegido) e `api_key=<hidden>`; **não mostra a URL completa**
  (a URL do NIM não é validada e poderia ter credenciais).
- Um `LLM_PROVIDER` inválido só é repetido na mensagem de erro se parecer um nome de provedor e não for um segredo conhecido;
  uma chave colada ali por engano não é repetida.
- A mensagem de falha do cliente que o agente imprime passa pela redação de segredos; a **exceção em si não muda**, então os
  retries e o reconhecimento de 429 seguem como antes.

## 5. Provedores misturados na avaliação integrada [V]

Com `LLM_PROVIDER=deepinfra`, as settings da avaliação integrada (e dos manifestos de dry-run) ganham:
- `research` com `provider`, `model` e `endpoint_host` da DeepInfra;
- `diagnosis` com `provider: "nim"` e o `endpoint_host` do NIM, além do modelo;
- `providers`: `{"mixed": true, "research": {...}, "diagnosis": {...}}`.

Com NIM nada disso existe: as settings ficam exatamente como as históricas.

**Enquanto o cliente HTTP não suportar a DeepInfra** (`llm_config.HTTP_CLIENT_PROVIDERS = ("nim",)`), a **execução real e a
retomada** de uma avaliação integrada ou das skills nessa configuração são **recusadas** com uma mensagem clara, antes de
qualquer arquivo ser criado. Continuam funcionando: `--dry-run` (que mostra os provedores e que a execução real está bloqueada),
`--metrics`, `--build-blind` e a leitura de resultados históricos.

## 6. Telemetria, redação e contorno do endereço [V]

- **Cada chamada do Pesquisa** (`state["llm_calls"]`, os eventos do `context_trace` e o `llm_call_details` do
  `run_research_scenarios`) ganha `provider`, `model`, `endpoint_host` e `estimated_cost`. O custo vem de
  `response_metadata["token_usage"]["estimated_cost"]`; `null` quando ausente (o NIM não envia), nunca 0. Registros antigos
  continuam válidos (campo ausente = `null`).
- **Redação:** `DEEPINFRA_API_KEY` entrou na lista de segredos do `context_trace`, e as chaves **exportadas no ambiente do
  processo** (não só as do `.env`) passam a ser removidas dos textos capturados, para todas as chaves da lista.
  **`REDACTION_VERSION` passou de `"1"` para `"2"`**, registrado em cada registro de trace novo. Os traces históricos não
  foram alterados e continuam com `"1"`; nenhum leitor depende desse campo.
- **Contorno do endereço, só para a DeepInfra:** o ChatNVIDIA 1.5.0 acrescenta `/v1` a uma base que não termina em `/v1`.
  `use_exact_endpoint` define `_client.infer_path` como `<base>/chat/completions` e **confere** que a biblioteca o usa; se não
  usar, levanta erro em vez de chamar o endereço errado. O NIM é construído sem o contorno.
  - **Limite do suporte validado:** o cliente **síncrono**, `invoke()`, que é o que o Pesquisa usa. O cliente assíncrono
    (`ainvoke`) não é ajustado.
  - O atributo é privado da versão **fixada** (`langchain-nvidia-ai-endpoints==1.5.0`); um teste de caracterização avisa se a
    biblioteca passar a corrigir o `/v1` por conta própria.

## 7. Correções da revisão final (implementadas e validadas) [V]

M1 (`safe_label` centralizado e usado nos manifestos), M2 (identificação dos provedores e bloqueio da execução mista),
L1 (`REDACTION_VERSION = "2"`), L2 (documentação do cache), L3 (`repr` e erros), L4 e L5 (documentação). Os testes
correspondentes (seção 9) passaram com os resultados da seção 1.

## 8. Limitações conhecidas (mantidas)

- *(Etapa 1; resolvido na etapa 2)* o Diagnóstico, a Triagem e o Relatório não usavam a DeepInfra, os tokens do Diagnóstico eram
  indisponíveis e o `run_diagnosis_cases.py` isolado não identificava o provedor. Ver a seção 11.
- A biblioteca devolve ao provedor o `reasoning_content` recebido; o ciclo real validado mostrou que a DeepInfra aceita.
- O limite `LLM_RPM` (padrão 10) e as esperas de 429 continuam os do NIM.
- Os baselines do RAG e das skills são específicos do NIM: resultados com a DeepInfra não se misturam com eles.
- O contorno do endereço usa um atributo privado (`_client.infer_path`) da versão fixada 1.5.0, e o suporte validado é o do
  cliente síncrono (`invoke()`).
- O cache dos segredos é lido uma vez por processo: mudar uma credencial exige reiniciar o processo.

## 9. Testes e comandos

Testes (sem rede além de loopback, sem chave real, sem corpus):
- `agents/shared/tests/test_llm_config.py`: configuração, precedência, erros, `safe_label`, `repr`, redação, versão `"2"`,
  contorno do endereço e o bloqueio de provedores mistos;
- `agents/research/tests/test_deepinfra_provider.py`: o agente real contra um servidor falso em loopback, telemetria,
  `estimated_cost`, manifestos com valores hostis, identificação dos provedores, bloqueio da execução mista, dry-runs e
  mensagem de erro redigida;
- `agents/research/tests/test_metadata_no_text.py`, `test_agent_flow.py`, `test_runner_capture.py`.

```bash
# da raiz do repositório
multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_llm_config
multiagent_env/bin/python -m agents.shared.offline_guard agents.research.tests.test_deepinfra_provider
multiagent_env/bin/python -m agents.shared.offline_guard agents.research.tests.test_metadata_no_text
multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_integrated_rag_eval
multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_skills_eval
multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_selection_replay_5
multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_causal_diagnosis_4b2
# regressão completa
multiagent_env/bin/python agents/run_offline_tests.py
```

## 10. Próximas etapas

1. *(Concluídas na etapa 2, seção 11)* integração do cliente HTTP compartilhado e instrumentação do Diagnóstico.
2. **Baseline e implementação da skill do Diagnóstico** (Fase 4), com `legacy` como padrão, RAG D como baseline e a medida de
   retenção no contexto final. A avaliação da DeepInfra com dados reais do corpus exige autorização.

## 11. Etapa 2: cliente HTTP compartilhado e instrumentação do Diagnóstico (02/12/2026) [V]

A DeepInfra é uma **alternativa temporária para acelerar testes e experimentos**; o **NIM continua o provedor padrão**.

- **Cliente** (`agents/triage/llm.py`, usado por Triagem, Diagnóstico e Relatório): usa `llm_config` (NIM padrão; DeepInfra só com
  `LLM_PROVIDER=deepinfra`; sem fallback). O provedor é fixado na importação do módulo. Em NIM, a requisição é idêntica à
  anterior byte a byte (testado contra uma cópia do código antigo); constantes, interface, timeouts e retries são os mesmos. Na
  DeepInfra, `chat_template_kwargs.enable_thinking=False` vira `reasoning_effort="none"` (um `reasoning_effort` explícito vence;
  qualquer outra chave de `chat_template_kwargs` é erro). `HTTP_CLIENT_PROVIDERS = ("nim", "deepinfra")`. Erros HTTP e de rede
  passam pela redação.
- **`Reply(dict)`:** a resposta continua sendo o dict da mensagem; os metadados ficam no atributo `.meta` (nunca em chaves, então
  o histórico e o JSON não mudam): tokens de entrada, saída e total, `reasoning_tokens`, `estimated_cost`, `finish_reason`,
  `seconds` (requisição), `total_seconds`, `attempts`, provider/model/endpoint_host (por `safe_label`). Valor não informado é
  `null`, nunca zero. `summarize_calls` dá, por campo, `total` (só se todas as chamadas têm o valor), `known` (soma do conhecido)
  e `calls_unknown`.
- **Diagnóstico:** `run_agent(..., telemetry_out=dict)` registra os metadados de cada chamada (incluindo as extras por resposta
  inválida e a rodada que falha); o context_trace reaproveita `usage`/`finish_reason` por turno e ganha `usage_total`. Clientes
  falsos que devolvem dict simples continuam funcionando (metadados `null`). Sem mudança funcional.
- **Runners e manifestos:** `run_diagnosis_cases.py` grava `diagnosis_llm` (provedor), `diagnosis_llm_call_details` e
  `diagnosis_usage_total` por rodada e o total da execução em `diagnosis_usage_total`. Os manifestos identificam o provedor de cada
  agente (`providers`, com `mixed`); em NIM puro nada é acrescentado, e os hashes e a leitura dos artefatos históricos não mudam.
  O bloqueio de execução mista só vale quando a Pesquisa e o cliente compartilhado estão em provedores diferentes.
- **Validação offline:** `test_llm_client_providers` 67/67 (novo), `test_llm_config` 77/77, regressão completa 47/47 suítes.
- **Chamada real sintética** (cliente compartilhado, parâmetros do Diagnóstico, sem dados do projeto): provider `deepinfra`, model
  `nvidia/NVIDIA-Nemotron-3.5-Super-VL`, host `api.deepinfra.com`, 35 tokens de entrada, 18 de saída, 53 no total, 0 de
  reasoning, `estimated_cost` US$ 0,00001425, `finish_reason` `stop`, 0,637 s, 1 tentativa, `max_tokens` 4096, temperatura 0,
  `reasoning_effort` `none`, `Reply` verdadeiro.
- **Limitações:** a chamada sintética valida o contrato do cliente; **não é um benchmark de desempenho nem uma execução completa
  dos agentes**, e não se compara com os baselines do NIM. O grafo principal descarta a telemetria (`_run_diagnosis` devolve só o
  resultado): os totais existem nos runners experimentais. Triagem e Relatório recebem `Reply`, mas não foram instrumentados. Só
  chamadas bem-sucedidas têm metadados. `LLM_RPM` e as esperas de 429 seguem os do NIM. Mudar o provedor exige reiniciar o
  processo. A medição do Diagnóstico com DeepInfra com dados reais do corpus exige autorização.
- **Testes novos/ajustados:** `agents/triage/tests/test_llm_client_providers.py`, `test_llm_config.py`, `test_integrated_rag_eval.py`.

```bash
multiagent_env/bin/python -m agents.shared.offline_guard agents.triage.tests.test_llm_client_providers
multiagent_env/bin/python agents/run_offline_tests.py
```

**Versionamento pendente:** staging e commit da etapa 2 ainda não foram feitos.
