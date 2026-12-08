# Resumo executivo da E7 — Incident Copilot

**Para:** apresentação à equipe · **Data:** 2026-12-08 · Detalhes, métodos e ressalvas: [Relatório final da E7](E7_Relatorio_Final.md)

O Incident Copilot é uma **ferramenta de apoio à investigação de incidentes**: busca post-mortems parecidos, propõe hipóteses com fontes e diz quando não sabe. Não é diagnóstico infalível nem remediação autônoma.

## O que foi feito
- **Refatoração do núcleo** (etapas 0–9) sem mudar comportamento, travada por snapshots das requisições ao modelo.
- **Avaliação experimental:** **16 casos distintos** (12 de desenvolvimento e 4 reservados, congelados antes de rodar) e **25 investigações** com o modelo real (baseline 12; validação dos refinamentos 5; reserva 8), com métricas determinísticas e LLM-as-a-Judge **exploratório**.
- **Dois refinamentos pequenos** (revisita de candidatos no Research; partilha do orçamento de contexto no Diagnosis), mantidos por justificativa técnica e regressão automatizada.
- **Integração final** com a `main` da Mari (API com tratamento de erros e Triage refatorado) e uma **correção de segurança**: o erro 500 da API não expõe mais o texto da exceção, e o log mascara credenciais.

## Resultados principais (avaliação experimental; commits `e67edfa` e `423c867`)
| Medida | Resultado |
|---|---|
| Sucesso técnico / ponta a ponta (25 investigações) | 100%, 0 falhas técnicas, 0 fallbacks |
| Baseline, 12 casos: incidente certo achado | 11/12 |
| Baseline: hipótese principal aceitável | 10/12 |
| Baseline: evidências-chave apresentadas ao Diagnosis | 51,4% (43% das citações de referência nunca são recuperadas) |
| Baseline: tempo por investigação | ~98 s em média (44–202 s) |
| Reserva: abstenção e incidente relacionado | corretos nas duas versões |
| Reserva: esclarecimento (RSV-02) | **a candidata regrediu** (não perguntou; não achou o incidente esperado) |

## Versão integrada (`integration/e7-final`): validação funcional
| Verificação | Resultado |
|---|---|
| Regressão offline | 40/40 suítes, 912 verificações; 137 snapshots sem atualizar golden |
| Testes da API com PostgreSQL (banco descartável) | 38/38; banco real idêntico antes e depois |
| Smoke com o NIM pela API (3 investigações) | incidente relacionado, esclarecimento com retomada e diagnóstico DAN-104: todos funcionaram |
| Build do frontend | ok |

Estas verificações mostram que o sistema integrado **funciona**; elas **não** repetem a avaliação experimental e não medem qualidade.

## O que dizemos e o que não dizemos
- **Dizemos:** roda de ponta a ponta de forma estável; acha o incidente certo na maioria dos casos conhecidos; sabe se abster e reconhecer incidente repetido; os refinamentos corrigem defeitos reais do código e têm testes.
- **Não dizemos:** que a versão final é melhor que o baseline. Houve melhoras e uma regressão, **nenhuma atribuível às correções** (n=1, a rodada 1 varia sozinha, inclusive o Triage). Também não dizemos que a versão integrada passou pela avaliação experimental.
- **Não é validação humana:** as notas semânticas são de um LLM-juiz, uma passada; concordância entre LLMs não é verdade independente. "Sem apoio" é indício, não alucinação confirmada.
- **Não é amostra independente:** 12 casos de desenvolvimento (só "diagnosticar") e 4 de reserva escolhidos de propósito.

## Limitações a citar na apresentação
Qualidade semântica não demonstrada; hipótese principal muitas vezes parcial; a recuperação limita a cobertura; variabilidade entre execuções; latência de minutos; API síncrona; frontend sem testes automatizados; erros fora da execução do grafo não passam pela redação de segredos.

## Estado e próximos passos
Branch `integration/e7-final` publicada para revisão; **sem merge na `main`**. Pendente: Pull Request e revisão da Mari, em particular do commit que restaura a chave `service_filter` no Triage.
