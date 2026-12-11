# E5 — Nível 4B.3: viabilidade da variante D (seleção orientada à evidência)

**Data:** 02/12/2026 · **Status:** investigação de viabilidade feita offline (traces congelados e banco em leitura,
sem chamadas ao LLM e sem buscas). A variante D **não foi implementada**.

**Marcação:**
- **[V]** fato verificado automaticamente;
- **[D]** decisão ou proposta;
- **[H]** hipótese.

## 1. Pergunta

Escolher, entre os chunks já recuperados (antes dos descartes), outros trechos para o mesmo orçamento de C traz mais
evidência útil? A comparação planejada é **C × D**, com o orçamento efetivamente renderizado equivalente (±2%,
definido antes).

A mudança é **só de seleção**. O orçamento e a formatação ficam os de C.

## 2. O que os traces congelados oferecem [V]

O levantamento cobriu os incidentes **aprofundados e apresentados** de cada uma das 10 rodadas (32 pares incidente ×
rodada; DAN-121 e DAN-018 repetem incidentes na rodada 2).

**Conjunto de candidatos:** todo chunk do incidente recuperado na rodada ou nas rodadas anteriores do mesmo run:
- buscas internas `llm`, `cause` e `fix`, com posição e destino (`taken`, `limit_n`, `duplicate_*`);
- passagens similares;
- "best chunk".

| Item | Resultado |
|---|---|
| Candidatos (somados) | 363 chunks; 168 estavam nos findings, os demais foram descartados |
| Cobertura do incidente | a busca de correção traz o incidente inteiro: em quase todos os casos o conjunto cobre **todos** os chunks de texto (ex.: DAN-211, 25 de 25) |
| Proveniência | `chunk_id` em todos os registros, com o motivo do descarte (`limit_n`, duplicado) e a posição em cada busca |
| Texto no trace | **363 de 363** com o texto normalizado (modo `text`) |
| Texto conferido com o corpus | **363 de 363**: o SHA-256 do texto do trace bate com o chunk no banco; a reconstrução é integral |
| Chunk de resumo (`-000`) | aparece como "best chunk" em 171 registros; fica **fora** dos candidatos de D, porque já é o "Summary" do finding |
| Similaridade com a consulta | presente em todos os registros das buscas internas e das passagens similares; **ausente** nos 320 registros de "best chunk" |
| Seções | os findings usam poucas seções do que há no conjunto (ex.: DAN-211, 5 de 21; DAN-164, 3 de 19; DAN-169, 5 de 22) |
| Redundância (cosseno entre os embeddings guardados) | média por incidente de 0,58 a 0,89; 12 pares quase duplicados (≥ 0,95) em todo o levantamento (DAN-169: 6; DAN-036: 4) |

**Limite superior, só de avaliação** (com a referência causal, nunca usado para selecionar):
- na última rodada de cada caso, **todas** as citações anotadas que ficaram fora dos findings estão no conjunto de
  candidatos (nenhuma fora dele);
- DAN-211: 15; DAN-164: 9; DAN-197: 4; DAN-018: 6; DAN-145: 3. São as 31 descartadas na seleção mais as 6 `unknown`
  do 4A;
- no DAN-125 não há conjunto, porque o post-mortem não foi recuperado.

Uma seleção perfeita poderia, em princípio, recuperar essas evidências sem nenhuma busca nova. Uma regra sem rótulos
não tem garantia de chegar perto disso [H].

## 3. O que falta para uma relevância uniforme

As similaridades capturadas são em relação a **consultas diferentes**: a descrição, as consultas do modelo e as
consultas fixas de causa e de correção. Elas não são diretamente comparáveis entre chunks recuperados por buscas
diferentes, e os "best chunks" não têm similaridade registrada.

**Opções [D]:**

| Opção | O que faz | Custo | Recomendação |
|---|---|---|---|
| R1 | relevância = maior similaridade capturada do chunk nas buscas da rodada | nenhuma computação nova | aceitável como opção mínima; mistura consultas |
| R2 | relevância = cosseno entre o embedding guardado do chunk e o embedding da **descrição do incidente** | uma vetorização local da descrição por rodada (o modelo de embedding do RAG, Qwen3-Embedding-0.6B; não é o LLM nem uma busca) | **recomendada**: uniforme para todos os candidatos; precisa de autorização explícita por ser computação nova |

A novidade usa só os embeddings já guardados no banco (cosseno entre chunks), sem computação nova.

## 4. Proposta mínima da variante D (não implementada) [D]

**Ficam iguais a C:**
- os findings apresentados, a ordem, os resumos e o `why`;
- a formatação (trechos inteiros, os mesmos rótulos e separadores);
- o orçamento **por incidente** (os caracteres que C deu aos trechos daquele incidente);
- o total renderizado, que precisa ficar a ±2% do de C.

**Muda só a escolha dos chunks** de cada incidente aprofundado:

1. **Candidatos:** os chunks de texto recuperados para o incidente na rodada ou nas anteriores (do trace), sem o chunk
   de resumo. O texto vem do trace e é conferido pelo hash do corpus.
2. **Relevância:** R2 (ou R1, se R2 não for autorizada), normalizada para 0..1 dentro do incidente.
3. **Novidade (MMR):**
   - pontuação = `λ · relevância − (1 − λ) · maior cosseno com os chunks já escolhidos`, com `λ = 0,7` fixado
     antes;
   - empate decidido pelo `chunk_id`;
   - um chunk com cosseno ≥ 0,95 em relação a um já escolhido nunca é escolhido.
4. **Preenchimento:**
   - os chunks são escolhidos na ordem do MMR, inteiros, enquanto couberem no orçamento do incidente;
   - o último pode ser cortado com o mesmo `_cut` para aproximar o orçamento;
   - os escolhidos são apresentados na ordem do MMR;
   - o rótulo mantém o `query_source` original do chunk quando ele veio de uma busca interna, e "similar" nos outros
     casos.
5. **Tolerância:** o total renderizado de D precisa ficar a ±2% do de C, em cada rodada. Uma rodada fora da
   tolerância é registrada e não entra na comparação.
6. **Sem rótulos:** a referência causal só é carregada depois, pelo avaliador do 4A, sem alterações. A mesma
   verificação de isolamento do 4B.1 se aplica.

**Avaliação:**
- **Offline:** a mesma do 4B.1 (cobertura das citações, por elemento, essenciais e `required`; ganhos e regressões
  em relação a C; caracteres).
- **Diagnóstico real:** só se D mostrar ganho de cobertura, com o protocolo do 4B.2 (C × D, 3 repetições, revisão
  cega).

## 5. O que cada comparação isola

| Comparação | Seleção de chunks | Orçamento | Formatação |
|---|---|---|---|
| A × C (4B.1, 4B.2) | igual | maior (sobra até 30.000) | corte por trecho → trechos inteiros |
| C × D (4B.3) | **muda** | igual (por incidente; total ±2%) | igual |

## 6. Riscos e limitações

- O MMR com relevância à descrição pode preferir trechos de contexto ("o que aconteceu") a trechos de mecanismo. Não
  há garantia de cobertura causal [H].
- Trocar chunks escolhidos pelo agente por chunks de outra regra muda o que o Diagnóstico vê de um jeito que o
  agente de produção não faz. O resultado não se aplica diretamente à produção sem uma etapa própria.
- Nas rodadas 2, os findings mantidos da rodada 1 usam candidatos de rodadas anteriores. Isso continua sendo replay
  sobre o histórico congelado.
- O DAN-125 continua fora do alcance de D, porque o post-mortem não foi recuperado.
- A amostra é a mesma, pequena, e a referência continua preliminar.
