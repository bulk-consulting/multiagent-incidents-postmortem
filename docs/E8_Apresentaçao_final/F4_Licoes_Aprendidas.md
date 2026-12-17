# F.4 — Lições aprendidas

**Projeto 4 — Incident Copilot: Assistente Inteligente de Incidentes com Post-Mortem**  
**Dell AI Agents Training**  
**Equipe:** André e Marianela

## 1. Contexto

Ao longo da capacitação, desenvolvemos um sistema multiagente voltado ao apoio ao diagnóstico de incidentes, utilizando informações de post-mortems históricos. O projeto nos permitiu aplicar conceitos de agentes de IA, recuperação de conhecimento, orquestração e engenharia de software em uma solução integrada, com uma interface para interação com o analista.

Esta retrospectiva reúne os principais aprendizados técnicos e profissionais adquiridos durante o desenvolvimento, as dificuldades encontradas e as práticas que pretendemos levar para projetos futuros.

## 2. Aprendizados técnicos

### 2.1. Construção de agentes, prompts, ferramentas e skills

Aprendemos a decompor um problema em responsabilidades distintas e a definir agentes especializados, em vez de concentrar toda a investigação em uma única interação com o modelo. No Incident Copilot, essa abordagem resultou em quatro agentes: Triage, Research, Diagnosis e Reporting.

Também aprendemos a distinguir três componentes fundamentais de um agente:

- **Prompts:** definem o papel do agente, seus objetivos, restrições e formato de resposta.
- **Ferramentas (tools):** permitem consultar dados e realizar operações necessárias à tarefa, como recuperar informações da base de conhecimento.
- **Agent Skills:** organizam instruções e procedimentos especializados que orientam a execução de determinadas tarefas.

A implementação desses componentes mostrou a importância da clareza das instruções, da definição dos contratos entre agentes e da organização do conhecimento utilizado pelo modelo.

### 2.2. Orquestração e controle do fluxo

Com o LangGraph, aprendemos a modelar uma investigação como um grafo com estado compartilhado, rotas condicionais e ciclos de refinamento. Em vez de um fluxo exclusivamente linear, o sistema pode ampliar a pesquisa ou solicitar esclarecimentos ao analista conforme as informações disponíveis.

Um aprendizado importante foi distinguir decisões que se beneficiam da interpretação do modelo de linguagem daquelas que devem ser controladas por regras em código. Limites de execução, validações e regras de confiança ajudam a reduzir a imprevisibilidade do fluxo.

Também aprendemos que a interação com o analista é parte relevante de uma solução de apoio ao diagnóstico: quando a evidência é insuficiente, pedir informações adicionais ou apresentar um resultado inconclusivo pode ser mais adequado do que oferecer uma resposta aparentemente convincente.

### 2.3. RAG e tratamento dos dados

A construção do RAG permitiu aplicar, na prática, conceitos de seleção e tratamento de documentos, chunking, embeddings, armazenamento vetorial e busca semântica.

Entendemos que a qualidade da base de conhecimento influencia diretamente as respostas. Nem todo dataset disponível é adequado ao problema, e a construção do RAG merece uma atenção tão grande quanto a construção dos próprios agentes. A seleção das fontes, a limpeza e a preparação dos dados, a remoção de conteúdo irrelevante e duplicidades, a organização dos metadados e a definição de estratégias de chunking podem afetar significativamente a qualidade da recuperação.

Um dos aprendizados mais importantes foi perceber que recuperar o post-mortem correto não significa necessariamente recuperar os trechos que contêm as evidências necessárias para fundamentar uma hipótese. Embora tenhamos realizado testes de recuperação e avaliações de evidências, identificamos como limitação do projeto a necessidade de uma avaliação mais abrangente e sistemática da recuperação, tanto no nível dos documentos quanto no nível dos trechos. Em particular, é importante verificar se as evidências relevantes sobre sintomas, causas, remediação e prevenção chegam efetivamente ao agente de diagnóstico.

Em retrospectiva, gostaríamos de ter dedicado mais tempo à preparação do corpus e à experimentação de diferentes estratégias de recuperação. Comparar tamanhos e formas de segmentação dos documentos, modelos de embeddings, busca híbrida e técnicas de reranking (reordenação dos resultados recuperados por relevância) seria uma forma de investigar possíveis melhorias. Essas alternativas deveriam ser avaliadas com cenários representativos e evidências de referência, considerando não apenas a qualidade da recuperação, mas também o custo, a latência e o volume de contexto encaminhado aos agentes.

Além disso, aprendemos a importância de preservar os vínculos com as fontes originais, permitindo ao analista verificar as informações apresentadas pelo sistema.

### 2.4. Integração de uma solução completa

O projeto também envolveu a integração dos agentes com o banco de dados, a API e o frontend. Isso nos permitiu compreender aspectos que vão além da construção isolada de um agente, como persistência de informações, comunicação entre componentes, tratamento de erros e interação com o usuário.

A entrada por alertas estruturados e seu processamento em segundo plano apresentaram outra forma de iniciar uma investigação, reutilizando a arquitetura de agentes já existente. O simulador de alertas permitiu demonstrar esse fluxo sem depender de uma integração real com ferramentas de monitoramento.

## 3. Desafios e limitações dos modelos de linguagem

Durante o desenvolvimento, aprendemos que trabalhar com LLMs exige considerar tanto as limitações do modelo quanto as do serviço utilizado para acessá-lo.

Entre os principais aprendizados, destacamos:

- **Disponibilidade e latência:** oscilações no tempo de resposta e falhas de comunicação com o provedor podem interromper ou atrasar uma investigação. É importante prever tratamento de erros, tentativas controladas e alternativas de contingência.
- **Dependência do provedor e do modelo:** mudanças na disponibilidade de modelos evidenciaram a importância de separar a lógica do sistema da forma de acesso ao LLM.
- **Janela de contexto:** enviar mais informações não garante melhores respostas. É necessário selecionar evidências relevantes, organizar as instruções e controlar o volume de contexto utilizado.
- **Respostas estruturadas e ferramentas:** o modelo nem sempre respeita o formato ou os argumentos esperados. Validações em código são importantes para detectar e tratar essas situações.
- **Comportamento não determinístico:** uma mesma entrada pode produzir resultados diferentes. Por isso, uma execução bem-sucedida não é suficiente para avaliar a confiabilidade do sistema.
- **Fundamentação:** uma resposta plausível, mesmo acompanhada de um nível alto de confiança, precisa ser confrontada com as evidências recuperadas. A confiança atribuída a uma hipótese não equivale à confirmação da causa raiz.

Esses desafios reforçaram a necessidade de combinar a capacidade de interpretação dos modelos com mecanismos de controle e validação no software.

## 4. Engenharia de software e avaliação

O desenvolvimento incremental mostrou a importância da modularização, da separação de responsabilidades e da definição de interfaces entre componentes. A refatoração também nos permitiu praticar a evolução de uma solução funcional sem perder os comportamentos já implementados.

Aprendemos a utilizar testes automatizados para validar a lógica do sistema sem depender de chamadas reais ao modelo. Os testes de regressão auxiliaram na identificação de impactos decorrentes de mudanças no código, enquanto os experimentos com o LLM permitiram observar características que não podem ser verificadas exclusivamente por testes determinísticos.

Na avaliação experimental, desenvolvemos uma compreensão mais clara sobre a diferença entre:

- concluir uma investigação sem falha técnica;
- recuperar os documentos relevantes para o incidente;
- recuperar os trechos que contêm as evidências necessárias e garantir que essas informações cheguem ao agente de diagnóstico;
- produzir hipóteses adequadas ao incidente;
- fundamentar essas hipóteses nas fontes disponíveis.

Também experimentamos o uso de outro modelo de linguagem como avaliador (LLM-as-a-Judge), reconhecendo que esse método possui limitações e não substitui a validação humana especializada.

A experiência evidenciou a importância de registrar os cenários, resultados e condições de execução, permitindo comparar alternativas e interpretar resultados sem extrapolar o alcance da avaliação.

## 5. Trabalho em equipe e desenvolvimento profissional

Além dos conhecimentos técnicos, a capacitação proporcionou experiências relacionadas à organização, à comunicação e ao desenvolvimento colaborativo.

A divisão do projeto em etapas e responsabilidades permitiu trabalhar em diferentes componentes da solução. A integração desses componentes exigiu alinhamento sobre decisões técnicas, dependências e interfaces. O uso de controle de versão e ambientes de trabalho separados contribuiu para organizar as contribuições e preservar o trabalho em andamento.

As apresentações semanais foram uma oportunidade de exercitar a comunicação técnica: sintetizar o que foi desenvolvido, justificar decisões, apresentar dificuldades e discutir os próximos passos. Os retornos recebidos ao longo da capacitação também orientaram revisões e ajustes na solução.

Na preparação da apresentação final, realizamos ensaios, observamos a variação de tempo das investigações e preparamos gravações de contingência. Essa experiência reforçou a importância do planejamento, da gestão de riscos e da adaptação diante de dependências externas.

## 6. O que faríamos diferente em um próximo projeto

A partir dos desafios observados, identificamos algumas práticas que poderiam ser adotadas mais cedo em projetos futuros:

- Definir desde o planejamento critérios de avaliação e cenários representativos, incluindo casos sem evidência suficiente.
- Dedicar mais tempo à curadoria, limpeza e preparação dos dados do RAG, além de testar sistematicamente a recuperação de documentos e de trechos de evidência. Comparar estratégias de chunking, embeddings, busca híbrida e reranking antes de consolidar o pipeline de recuperação.
- Construir a camada de acesso ao modelo de forma desacoplada desde o início.
- Estabelecer contratos claros entre agentes e componentes antes de avançar na implementação.
- Introduzir testes de regressão e instrumentação de execução nas primeiras etapas.
- Realizar integrações incrementais e manter a documentação alinhada às mudanças.
- Reservar tempo explícito para avaliação independente, validação humana e preparação de demonstrações.

Essas práticas podem contribuir para reduzir retrabalho, facilitar a integração e aumentar a capacidade de avaliar a evolução de um sistema baseado em agentes.

## 7. Considerações finais

O desenvolvimento do Incident Copilot permitiu reunir conhecimentos de inteligência artificial aplicada, engenharia de dados e engenharia de software em um mesmo projeto. Aprendemos não apenas a construir e orquestrar agentes, mas também a avaliar seu comportamento, lidar com suas limitações e integrar esses componentes a uma aplicação utilizável.

A experiência reforçou que desenvolver soluções com IA exige experimentação, pensamento crítico, colaboração e atenção à qualidade das informações. Esses são aprendizados que poderão ser aplicados em outros projetos, independentemente do modelo, da ferramenta de orquestração ou do domínio de negócio adotado.
