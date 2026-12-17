# Documentação do Incident Copilot

Índice da documentação. Para instalar e rodar o sistema, comece pelo [README principal](../README.md).

## Manuais

| Manual | Para quem | Onde |
|---|---|---|
| **Manual do Usuário** | quem usa o chat durante um incidente | [PDF](Manuais/Manual_do_Usuario.pdf) · [Markdown](Manuais/Manual_do_Usuario.md) |
| **Manual Técnico** | quem instala, opera e mantém o sistema | [PDF](Manuais/Manual_Tecnico.pdf) · [Markdown](Manuais/Manual_Tecnico.md) |

Os PDFs são gerados a partir dos arquivos Markdown. Depois de alterar um manual, gere-os de novo com `python docs/Manuais/gerar_pdfs.py`.

## Documentação por etapa

| Etapa | O que tem | Onde |
|---|---|---|
| **E1** Planejamento e design | problema, arquitetura de agentes, mapeamento dos dados e stack técnico | [E1_Planning_and_System_Design/](E1_Planning_and_System_Design/) |
| **E2** Infraestrutura e ingestão | ambiente, pipeline de ingestão, chunking, embeddings e validação | [E2_Infrastructure_and_Data_Ingestion/](E2_Infrastructure_and_Data_Ingestion/) |
| **E3** Pipeline RAG | recuperação, integração com o LLM, prompts e testes qualitativos | [E3_Functional_RAG_Pipeline/](E3_Functional_RAG_Pipeline/) |
| **E4** Primeiro agente funcional | os dois primeiros agentes: Triage e Research | [E4_First_Functional_Agent/](E4_First_Functional_Agent/) |
| **E5** Sistema multiagente | visão geral, contrato do estado e registros de experimentos | [E5_Orchestrated_Multi_Agent_System/](E5_Orchestrated_Multi_Agent_System/) |
| **E6** API e interface | integração e validação da API e do frontend | [E6_API_and_User_Interface/](E6_API_and_User_Interface/) |
| **E7** Avaliação e refinamento | relatório final, resumo executivo e refatoração | [E7_Evaluation_and_Refinement/](E7_Evaluation_and_Refinement/) |

## Documentação junto ao código

| Tema | Onde |
|---|---|
| API (camadas, rotas, banco) e como rodar | [api/README.md](../api/README.md) |
| Ingestão dos post-mortems (fluxo completo) | [datasets/danluu-ingestion/README.md](../datasets/danluu-ingestion/README.md) |
| Busca no pgvector e limitador de chamadas | [rag/README.md](../rag/README.md) |
| Grafo e orquestração | [agents/orchestration/README.md](../agents/orchestration/README.md) |
| Agente Triage | [agents/triage/README.md](../agents/triage/README.md) |
| Agente Research | [agents/research/README.md](../agents/research/README.md) |
| Agente Diagnosis | [agents/diagnosis/README.md](../agents/diagnosis/README.md) |
| Agente Reporting | [agents/reporting/README.md](../agents/reporting/README.md) |
| Snapshots e regressão offline | [agents/orchestration/tests/fixtures/README.md](../agents/orchestration/tests/fixtures/README.md) |
