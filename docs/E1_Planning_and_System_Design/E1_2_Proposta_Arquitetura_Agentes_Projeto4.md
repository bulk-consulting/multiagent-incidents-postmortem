# E1.2 — Proposta de Arquitetura de Agentes

## 1. Visão geral

O sistema é um workflow condicional multi-agente: o código define os caminhos possíveis do fluxo, os agentes fazem a interpretação com o LLM e o código decide, a cada passo, qual caminho seguir com base no que os agentes encontraram. A investigação de cada incidente é identificada por um `incident_id`, o que permite retomá-la quando o analista envia novas informações ou refina a busca.

O desenho prioriza **orquestração definida (defined orchestration)**: os caminhos de execução são estabelecidos pela aplicação; o uso de LLM ajuda na interpretação e na seleção entre caminhos permitidos, sem controlar livremente toda a execução.


## 2. Diagrama de referência

Arquitetura do Incident Copilot

![Arquitetura do Incident Copilot](desenhoV2.png)

Diagrama detalhado, com as tarefas internas de cada agente e as etapas em código Python:

![Diagrama detalhado do Incident Copilot](diagrama_detalhado.png)

## 3. Quantos agentes o sistema terá

O sistema terá **4 agentes**:

- **Agente Triagem:** lê a mensagem do usuário, extrai os sintomas e o serviço afetado e decide se as informações bastam. Se faltam informações, prepara as perguntas para o usuário. Se bastam, confere se o mesmo problema já está em investigação, comparando com as conversas salvas.
- **Agente Pesquisa RAG:** encontra, na base de post-mortems, os incidentes passados mais parecidos com o incidente atual.
- **Agente Diagnóstico:** analisa o que o Agente Pesquisa RAG encontrou, ranqueia as causas mais prováveis e avalia se a evidência é suficiente.
- **Agente Relatório:** redige a resposta final para o analista, que pode ser um diagnóstico ou um relatório inconclusivo.

Os quatro são agentes porque usam o LLM para tomar decisões sobre o próprio trabalho: o Agente Triagem decide se as informações bastam e se o problema já está em investigação, o Agente Pesquisa RAG decide como buscar, o Agente Diagnóstico decide o que as evidências indicam e se elas bastam, e o Agente Relatório decide como apresentar o resultado. As regras do fluxo (limite de tentativas, roteamento e as respostas que não precisam do LLM) ficam em código Python. O detalhe de cada agente está na seção 4.


## 4. Responsabilidade de cada agente

**Quatro agentes especializados**, todos no workflow condicional:

| Agente | Responsabilidade | Recebe | Entrega |
|---|---|---|---|
| **Agente Triagem** | Extrair os sintomas e o serviço afetado, decidir se as informações bastam, preparar as perguntas quando faltam e identificar se o problema já está em investigação | Mensagens do usuário e as conversas salvas mais recentes (até 20) | Sintomas, serviço, perguntas e, se houver, o incidente parecido, em JSON validado com Pydantic |
| **Agente Pesquisa RAG** | Definir os termos e filtros da busca, gerar o embedding da consulta e consultar o pgvector | Sintomas, termos e filtros da investigação | Chunks, post-mortems e fontes encontrados |
| **Agente Diagnóstico** | Ranquear as hipóteses de causa com base nas evidências, avaliar se a evidência é suficiente e indicar as lacunas e o próximo passo (refinar a busca ou perguntar ao usuário) | Contexto do incidente atual e evidências do Agente Pesquisa RAG | Hipóteses ranqueadas e avaliação estruturada em JSON validado com Pydantic |
| **Agente Relatório** | Redigir a resposta final, validar os próprios campos, fontes e links e corrigir quando a validação falha (até 3 tentativas) | Hipóteses, avaliação e evidências | Diagnóstico fundamentado ou relatório inconclusivo |

O relatório traz, para cada causa provável: causa raiz histórica, passos de remediação, código ou configuração alterados, checklist de prevenção, link para o post-mortem original e nível de confiança.

Algumas respostas não passam pelo Agente Relatório e são montadas em código, sem LLM:

- **Perguntas ao usuário:** quando a Triagem ou o Diagnóstico precisam de mais dados, a API monta a resposta com as perguntas e a investigação fica pausada até o usuário responder.
- **Aviso de investigação existente:** quando a Triagem encontra o mesmo problema em outra conversa salva, a resposta indica essa investigação e a interface mostra o botão "Open investigation".

As demais etapas que não usam LLM também ficam em código Python: a camada de API, o salvamento da conversa e o roteamento entre os agentes.

## 5. Como os agentes se comunicam

A troca de informações acontece pelo **estado compartilhado da investigação** e pelas **transições do workflow**, e não por uma conversa livre entre os agentes.

1. A API recebe a mensagem do usuário, que pode ser um novo incidente ou a continuação de uma investigação (identificada pelo `incident_id`), e valida a estrutura com Pydantic. Em uma continuação, junta as mensagens anteriores do usuário com a nova. Depois lê as conversas salvas mais recentes (até 20) para a Triagem comparar.
2. O Agente Triagem extrai os sintomas e decide se as informações bastam, e a saída é validada com Pydantic. Há três caminhos:
    - **Faltam informações:** o fluxo pausa e o usuário recebe as perguntas. A resposta dele entra no texto da investigação e o fluxo volta à Triagem.
    - **O problema já está em investigação:** o usuário recebe o aviso com o botão para abrir a investigação existente e o fluxo termina. A mensagem seguinte dessa conversa é tratada como uma investigação nova.
    - **Problema novo:** o fluxo segue para o Agente Pesquisa RAG.
3. O Agente Pesquisa RAG recebe os sintomas, termos e filtros e devolve as referências recuperadas: IDs dos documentos e trechos, o conteúdo dos trechos, links das fontes, metadados e o score de relevância.
4. O Agente Diagnóstico recebe o contexto do incidente atual e as evidências históricas, elabora hipóteses ranqueadas, avalia a suficiência das evidências e indica as lacunas e o próximo passo. A saída é validada com Pydantic.
5. O roteamento, em código, lê essa avaliação e adota um dos seguintes encaminhamentos:
    - **Evidências suficientes:** o Agente Relatório redige o diagnóstico fundamentado.
    - **Evidências insuficientes, com possibilidade de aprofundamento da busca:** novos termos e filtros são encaminhados ao Agente Pesquisa RAG para uma nova pesquisa (loop de refinamento), e o contador de rodadas aumenta.
    - **Faltam dados do incidente atual:** o usuário recebe perguntas, e a resposta dele faz o fluxo recomeçar pela Triagem, com uma nova pesquisa.
    - **Limite de rodadas ou de perguntas atingido:** o Agente Relatório redige um relatório inconclusivo, explicando as lacunas.
6. O Agente Relatório redige a resposta e valida os próprios campos, fontes e links. Se a validação falha, ele corrige e tenta de novo, até 3 vezes. Se as tentativas acabam, o sistema monta em código um relatório inconclusivo simples.
7. Se um agente falha, o fluxo segue para um relatório inconclusivo, então toda investigação termina com uma resposta.
8. A API salva a conversa (mensagens, relatório, fontes e o registro do que cada agente fez, incluindo as falhas) e devolve a resposta ao usuário. Quando o usuário responde ou quer refinar a busca, a nova mensagem entra como continuação da mesma investigação (mesmo `incident_id`) e o processo volta ao passo 1.


## 6. Fluxo de orquestração

### 6.1 Entrada e preparação (sequencial)

**Interface web → API FastAPI → validação com Pydantic → leitura das conversas salvas → Agente Triagem**

O sistema de alertas aparece no diagrama como uma futura fonte de entrada. Hoje a entrada é pela interface web.

### 6.2 Decisão da Triagem (condicional)

Depois da Triagem, o código escolhe um entre três caminhos:

- **Faltam informações:** pergunta ao usuário e, com a resposta, volta à Triagem.
- **O problema já está em investigação:** avisa o usuário, com o botão para abrir a investigação existente, e termina.
- **Problema novo:** segue para o Agente Pesquisa RAG.

### 6.3 Investigação multiagente (sequencial e condicional)

O caminho principal é **Agente Pesquisa RAG → Agente Diagnóstico → decisão de suficiência → Agente Relatório**.

- Se há evidências suficientes, o Agente Relatório prepara um diagnóstico **fundamentado e com ressalvas**.
- Se não há evidências suficientes e os limites foram alcançados, o Agente Relatório prepara um relatório **inconclusivo**, explicitando lacunas.
- Se falta aprofundamento e ainda há rodadas, o roteamento escolhe, com base no próximo passo indicado pelo Agente Diagnóstico, entre **refinar a busca histórica** ou **perguntar ao usuário** por evidências atuais.

### 6.4 Loops controlados

- **Refinamento da busca:** o ciclo **Agente Pesquisa RAG → Agente Diagnóstico → roteamento → Agente Pesquisa RAG** só ocorre quando a busca histórica pode agregar informação e ainda há rodadas. Cada nova busca soma 1 ao contador. O limite é de **3 rodadas** por pesquisa: a primeira e até 2 refinamentos.
- **Perguntas ao usuário:** quando faltam informações, a Triagem ou o Diagnóstico pausam o fluxo com perguntas. A resposta entra no texto da investigação, o fluxo volta à Triagem e a pesquisa recomeça do zero. O limite é de **3 respostas** por investigação; depois disso o relatório sai inconclusivo.
- **Correção do relatório:** o Agente Relatório valida o próprio relatório e o corrige, até **3 tentativas**.
- **Continuação pelo usuário:** depois de uma resposta, o usuário pode responder ou refinar a busca com o mesmo `incident_id`, e a investigação recomeça pela entrada.

### 6.5 Paralelismo

**Não há execução paralela de agentes prevista no MVP.** Cada agente depende da saída do anterior: a triagem precede a pesquisa, a pesquisa precede o diagnóstico, e o diagnóstico precede o relatório. Recuperações paralelas de fontes distintas poderiam ser avaliadas futuramente, caso existam novas fontes curadas; isso **não está incluído nesta proposta inicial**.

---

**Conclusão:** a arquitetura proposta possui **quatro agentes com responsabilidades complementares** (Triagem, Pesquisa RAG, Diagnóstico e Relatório), integrados por um **workflow definido, predominantemente sequencial, com decisões condicionais em código, refinamento limitado e pausa/retomada por incidente**. O desenho prevê geração de diagnóstico com fontes ou saída inconclusiva quando necessário.
