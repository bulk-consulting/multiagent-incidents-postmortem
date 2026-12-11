# E5 — Benchmark nível 3a: representação dos candidatos (A × B, offline)

**Data:** 02/12/2026 · **Base:** auditoria e viabilidade do nível 3 aprovadas
(`E5_RAG_Candidate_Representation_Level3_Feasibility.md`) · **Status:** **nível 3 encerrado** [D]. A variante B não será priorizada, e o 3b não será executado. As três
capturas direcionadas do DAN-197 foram feitas (seção 4.1). O replay da decisão segue no nível 5
(`E5_RAG_Selection_Replay_Level5_Protocol.md`).

Não houve chamadas ao LLM nem buscas, e o banco foi usado só em leitura. Nada mudou nos agentes, prompts, skills,
ferramentas, instrumentação, RAG ou avaliadores.

**Marcação:**
- **[V]** verificado automaticamente;
- **[A]** avaliação;
- **[D]** decisão ou proposta.

## 1. Método

**Arquivos:**

| Papel | Caminho |
|---|---|
| Script | `agents/orchestration/experiments/candidate_representation_3a.py` (pequeno; reutiliza o 4A e o 4B.1) |
| Resultado | `results/candidate_representation_3a_2026-12-02.json` (só números, IDs e hashes) |

**Variantes:**

| Variante | O que é |
|---|---|
| **A** | a representação atual (ID, empresa, título, resumo), reconstruída do corpus e conferida pelo hash da mensagem capturada |
| **B** | A + `Most similar passage:` com os **300 primeiros caracteres** do melhor chunk de texto recuperado de cada candidato (ou da 1ª passagem similar, quando o melhor chunk foi o resumo). É a mesma regra e o mesmo tamanho já usados no refinamento |

Nas duas variantes, os candidatos, a ordem e os resumos são os mesmos.

**Origem do trecho [D]:** vem da versão do candidato que a ferramenta usou:
- na 1ª busca, a da descrição para os candidatos garantidos e a de maior similaridade entre as consultas para os
  extras;
- no refinamento, a de maior similaridade.

**Isolamento da referência:** a referência causal só é lida **depois** de montar os trechos, e só para medir o
incidente esperado.

**Redundância com o resumo [D]:** um trecho conta como redundante quando pelo menos 50% das palavras dele (com 4 letras
ou mais) já estão no resumo. O limiar foi fixado antes de medir.

**Medidas separadas:**
- a cobertura dos **resumos** não é medida (eles não estão anotados);
- a cobertura medida é só a dos **trechos acrescentados**;
- "presente no chunk recuperado" é medido à parte de "visível nos 300 caracteres".

## 2. Resultados [V]

**Listas:** 16, sendo:
- **14 resultados de `find_similar_incidents`**: 11 em traces `text` (10 rodadas integradas; o DAN-121 r2 tem duas
  buscas) e 3 no run isolado (`metadata`);
- **2 mensagens de refinamento**.

**Hash de A reproduzido em 16 de 16.**

| Medida | Valor |
|---|---|
| Caracteres por lista em A (`find_similar`) | 3.192 a 6.637 |
| Acréscimo de B por lista | +3.230 a +4.845 (**+68% a +101%**) |
| Acréscimo acumulado (acréscimo × chamadas que recebem a mensagem) | igual ao acréscimo na 1ª busca (1 chamada); até **+9.690** nas mensagens que acompanham várias chamadas (DAN-121 r2: busca com 2 chamadas e refinamento com 3) |
| Trechos redundantes com o resumo | **8 de 225** candidatos |
| Candidatos sem chunk de texto para o trecho | 0 |

**Incidente esperado, nas 10 listas em que foi apresentado (7 rodadas 1 `text` + 3 `metadata`):**

| Medida | Valor |
|---|---|
| Citações anotadas **inteiramente visíveis** no trecho acrescentado | **2** (DAN-121 r1 e DAN-197 r1) |
| Citações **parcialmente** visíveis | 2 (DAN-197 r1 e DAN-145 r1) |
| Citações presentes nos chunks recuperados nessa fase e **não visíveis** no trecho | **75** (inclui perdas pelo corte de 300 caracteres **e** evidências que estão em **outros** chunks recuperados, diferentes do escolhido para o trecho) |
| Total de citações dos esperados nessas listas | 187 |
| Elementos essenciais representados pelo trecho | 2 parciais, 30 ausentes |
| Elementos `required` representados pelo trecho | 2 parciais, 27 ausentes |
| Trecho do esperado redundante com o resumo | 1 (DAN-145) |

**Por caso:**

| Lista | Posição do esperado | Citações visíveis (inteiras / parciais) | Fora do corte | Acréscimo |
|---|---|---|---|---|
| DAN-211 r1 (`text`) | 7º | 0 / 0 | 11 | +4.845 |
| DAN-164 r1 | 2º | 0 / 0 | 6 | +4.845 |
| DAN-121 r1 | 2º | 1 / 0 | 11 | +4.845 |
| DAN-197 r1 | 1º | 1 / 1 | 5 | +4.324 |
| DAN-018 r1 | 11º | 0 / 0 | 5 | +4.845 |
| DAN-104 r1 | 7º | 0 / 0 | 8 | +4.757 |
| DAN-145 r1 | 1º | 0 / 1 | 5 | +4.845 |
| DAN-104 r1 (`metadata`, `complete`) | 5º | 0 / 0 | 10 | +4.845 |
| DAN-125 r1 (`metadata`, `complete`) | 8º | 0 / 0 | 4 | +4.753 |
| DAN-211 r1 (`metadata`, `complete`) | 5º | 0 / 0 | 10 | +4.845 |

**Casos sem o esperado na lista:**
- DAN-125 `concat`: **não recuperado**;
- DAN-121 r2 e DAN-018 r2: **excluído por já ter sido visto**.

Nesses casos a representação não se aplica.

## 3. Leitura [A]

- **O trecho de 300 caracteres quase não acrescenta evidência causal do esperado.** O começo do melhor chunk costuma
  ser o título da seção e a contextualização. As citações anotadas ficam mais adiante no chunk (75 delas recuperadas
  e invisíveis no corte).
- **O trecho traz informação nova** (só 8 de 225 são redundantes com o resumo), mas raramente informação causal
  anotada. Ao mesmo tempo, **quase dobra** a lista de candidatos.
- **A informação está nos chunks recuperados, não nos 300 primeiros caracteres.** É o mesmo padrão do nível 4: corte
  pelo começo do texto.
- **B não se justifica como melhoria** com base na informação medida. Um trecho mais útil exigiria escolher a parte
  do chunk, e não o começo. Isso não foi testado e ficaria fora do escopo reduzido.
- **Sobre a decisão:** como os traces atuais não têm falha de seleção, o 3a mede só informação disponível. Ele não diz
  nada sobre a qualidade da decisão.

## 4. Captura direcionada do DAN-197 (preparada, não executada)

**Entrada histórica [V]:** DAN-197, **rodada 2 da Triagem** (não é a rodada 2 de refinamento do Pesquisa), entrada
`concat`.

| Campo | Valor |
|---|---|
| Texto | "Our automated checks are failing sporadically. Analyst answer: We monitor a hosted database offering, and the failing step is the probe that provisions a new container. Our provisioning logic and request method have been unchanged for months…" (sem a frase do parâmetro rejeitado, que está na rodada 1) |
| Sintomas | `automated checks failing sporadically`, `container provisioning probe rejected` |
| Trigger | nulo |

**Conferência [V]:** o job atual do runner (`select_jobs(..., "concat", "DAN-197", "2")`) tem texto, sintomas, trigger e
tipo de entrada **idênticos** aos dos 9 resultados históricos:

| Configuração | Recuperado | Aprofundado |
|---|---|---|
| legacy | 3/3 | 0/3 |
| conditional | 3/3 | 1/3 |
| procedural | 3/3 | 0/3 |

**O runner já permite selecionar exatamente essa entrada; não precisa de adaptação.**

**Comando (três execuções isoladas do Pesquisa, legacy, captura `text`, sem Diagnóstico):**

```bash
for i in 1 2 3; do
  multiagent_env/bin/python -I agents/orchestration/experiments/run_research_scenarios.py \
      --inputs concat --cases DAN-197 --rounds 2 --parallel 1 --context-trace text
done
```

- Cada execução gera um arquivo de resultados e um diretório de traces próprios (nome com segundos, criação
  exclusiva).
- Faz chamadas reais ao modelo do Pesquisa e buscas reais no RAG (é uma execução do agente). Precisa de autorização.
- **Se as três capturas não reproduzirem a falha** (o DAN-197 apresentado e não aprofundado), a limitação é
  documentada e **não** se procuram outros casos [D].

### 4.1 Capturas realizadas (02/12/2026; revisão externa concluída) [V]

**Integridade:** os 9 arquivos estão íntegros, os 3 traces estão completos, e os 1.758 campos textuais têm hashes e
tamanhos corretos, sem redação.

| Execução | Posição do DAN-197 | Aprofundado? | Escolhidos | Tokens | Observação |
|---|---|---|---|---|---|
| 083817 | 2º | **não** | DAN-106, DAN-115, DAN-184 | 5.225 | — |
| 083849 | 2º | **não** | DAN-115, DAN-114, DAN-075 | 10.888 | 2ª busca e lembrete (`DEEPEN_NOW`) antes da seleção |
| 083927 | 2º | sim | DAN-115, DAN-106, DAN-197 | 6.027 | — |

**O que é igual e o que varia:**
- Os prompts de sistema, as mensagens iniciais e os 10 candidatos da busca pela descrição são idênticos nas três
  execuções.
- Os candidatos extras (das consultas do modelo) variam.
- **A falha histórica foi reproduzida** em 2 de 3 execuções (histórico: 1 de 9 aprofundados).

**Hipótese (não testada) [H]:** o modelo privilegia semelhanças geográficas e terminológicas em vez das
características que distinguem a falha. É testada no nível 5.

## 5. Replay da decisão de aprofundamento (proposta única para os níveis 3b e 5; não implementada) [D]

**Mecanismo:**
1. **Ponto de decisão:** a chamada do modelo do Pesquisa que respondeu com `search_inside_incidents`. O histórico dela
   está nos traces `text` (`llm_calls[k].messages`: sistema, usuário, a tool call de `find_similar_incidents` e o
   resultado), com o hash de cada mensagem.
2. **Reconstrução:** as mensagens LangChain são montadas a partir do trace, incluindo as tool calls e os seus
   argumentos (texto no modo `text`). Antes de qualquer chamada, os hashes do baseline precisam conferir.
3. **Chamada:** o histórico vai para o mesmo cliente do agente (`agent.llm_with_tools()`, as mesmas ferramentas e
   configurações), **uma única chamada**.
4. **Registro:** a resposta é registrada (IDs pedidos, ordem, `query` e `why`), e **nada é executado depois**: sem
   busca e sem `build_findings`.

**Comparações:**

| Comparação | Muda | Fica igual |
|---|---|---|
| **3b** | só o conteúdo do resultado de `find_similar_incidents`: A × B (ou outra representação aprovada) | entrada, candidatos, ordem, consultas, histórico e regras |
| **5 (depois)** | só as regras de decisão (por exemplo, o prompt de sistema ou o modo de skills) | a mesma representação e os mesmos candidatos |

**Casos:**
- **controles positivos:** os traces atuais, em que o esperado foi aprofundado sempre que apresentado. Medem
  estabilidade e efeitos colaterais;
- **casos difíceis:** as capturas do DAN-197, se reproduzirem a falha;
- **repetições:** 3 por variante e por caso, com resultados descritivos.

**Métrica:** o esperado está entre os aprofundados? Mais a posição e a mudança nas escolhas. É qualidade da
**decisão**, separada da cobertura de informação do 3a.

**Pré-condição:** autorização para chamadas reais ao modelo do Pesquisa.

## 6. Limitações

- A medida usa a referência causal preliminar e só considera o incidente esperado.
- O 3a não mede a qualidade da decisão, e os traces atuais não têm falha de seleção.
- O trecho é sempre o começo do melhor chunk. A parte relevante costuma estar depois.
- A redundância é medida por sobreposição de palavras, que é uma aproximação simples.
