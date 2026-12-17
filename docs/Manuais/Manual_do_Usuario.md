# Incident Copilot — Manual do Usuário

Este manual é para quem usa o Incident Copilot durante um incidente, como o analista de plantão. Não é preciso conhecimento técnico sobre o funcionamento interno do sistema.

Para instalar o sistema, veja o [Manual Técnico](Manual_Tecnico.md).

## 1. O que é o Incident Copilot

O Incident Copilot é um assistente que **ajuda a investigar incidentes de produção**. Você descreve o problema que está acontecendo. O sistema procura incidentes parecidos que já aconteceram em outras empresas, sugere as causas mais prováveis e mostra como cada uma foi resolvida, sempre com o link para o relatório original.

Ele é uma **ferramenta de apoio**:
- As causas sugeridas são **hipóteses**, baseadas em incidentes do passado. Quem confirma a causa real é você.
- O sistema **não executa nenhuma ação** na sua infraestrutura. Ele só lê o que você escreve e responde.
- Se não encontrar evidência suficiente, ele diz isso com clareza e indica o que falta.

## 2. Como abrir o sistema

Com o sistema em funcionamento, abra no navegador o endereço **http://localhost:5173**. Se ele não abrir, peça a quem instalou o sistema para conferir se está ligado (veja a seção 8).

Esta é a tela inicial:

![Tela inicial do Incident Copilot, com a lista Incidents à esquerda, a área da conversa no centro e a caixa de texto com o botão Send embaixo](imagens/tela_inicial.png)

A tela tem três áreas:

| Área | Onde fica | Para que serve |
|---|---|---|
| **Incidents** | coluna da esquerda | lista das conversas salvas |
| **Conversa** | centro | as mensagens e as respostas do sistema |
| **Caixa de texto** | embaixo | onde você escreve, e o botão **Send** |

No alto, à direita, há dois botões: **New conversation** (começa uma investigação nova) e **Light / Dark** (troca o tema claro ou escuro; o sistema lembra a sua escolha).

> Os textos da interface estão em inglês, mas você pode escrever o incidente em **português ou inglês**. O sistema responde no idioma em que você escreveu.

## 3. Como descrever um incidente

1. Escreva na caixa de texto o que está acontecendo.
2. Clique em **Send** ou aperte **Enter**. Para pular uma linha sem enviar, use **Shift + Enter**.
3. Aguarde. Uma barra mostra "Investigating the incident..." com um contador de segundos.

Uma investigação leva de **alguns segundos a alguns minutos**. Enquanto espera, não é preciso fazer nada, e a caixa de texto fica bloqueada até a resposta chegar.

### O que escrever

Quanto mais concreta a descrição, melhor a resposta. Vale incluir:
- **o sintoma:** o que falha e como (mensagens de erro, códigos como 401 ou 500);
- **o serviço afetado:** qual sistema ou componente;
- **quando começou** e se algo mudou antes (deploy, configuração, certificado);
- **o alcance:** tudo falha ou só uma parte.

| Descrição | Resultado esperado |
|---|---|
| ❌ "o upload de arquivos está dando erro" | O sistema faz perguntas, porque falta informação |
| ✅ "Desde as 21h40 todos os uploads para o nosso armazenamento de objetos falham: o PUT /objects devolve 401 Unauthorized com invalid_credentials e cerca de um terço das leituras também falha. Não fizemos nenhum deploy hoje." | O sistema segue para a pesquisa e o diagnóstico |

Cada mensagem pode ter até **5.000 caracteres**. Uma mensagem vazia não é enviada.

## 4. Os tipos de resposta

O sistema responde de quatro formas. O rótulo aparece embaixo do título de cada conversa, na lista da esquerda.

### 4.1 Perguntas (*Waiting for answers*)

Quando a descrição não basta, o sistema lista o que precisa saber. **Responda na própria caixa de texto**, na mesma conversa. Você pode responder só ao que sabe: o sistema usa o que você escreveu antes e o que escrever agora.

Ele faz no máximo **3 rodadas de perguntas** por investigação. Depois disso, entrega o melhor relatório possível com o que tem, que pode ser inconclusivo.

### 4.2 Diagnóstico (*Diagnosis*)

É a resposta completa. Para cada causa provável, do mais para o menos provável, ela traz:
- um título curto da causa e a **confiança** (*high*, *medium* ou *low*);
- por que essa causa parece se aplicar ao seu incidente e no que ela difere;
- **como o incidente parecido foi corrigido**;
- uma lista do que fazer para **evitar que se repita**;
- a **fonte**: o post-mortem original, que você pode abrir.

As causas de confiança baixa aparecem como "Outra possibilidade", com uma explicação curta. No final da resposta, a caixa **Sources** reúne os links de todos os post-mortems usados. Os links abrem em outra aba.

Como ler a confiança:

| Confiança | Como tratar |
|---|---|
| **high** | boa correspondência com o caso do passado; verifique primeiro |
| **medium** | plausível, mas com diferenças; confirme antes de agir |
| **low** | possibilidade a considerar, não a primeira aposta |

### 4.3 Inconclusivo (*Inconclusive*)

O sistema **não encontrou evidência suficiente** ou houve uma falha durante a investigação. A resposta explica o que faltou e traz verificações que você pode fazer agora. Para tentar de novo, envie uma mensagem com mais detalhes na mesma conversa.

### 4.4 Já em investigação (*Already investigating*)

Antes de investigar, o sistema compara o seu problema com as **20 conversas salvas mais recentes**. Se parece o mesmo problema, ele avisa e mostra:
- qual investigação já existe;
- por que parece o mesmo problema;
- o botão **Open investigation**, que abre essa conversa.

Se **não for** o mesmo problema, responda dizendo o que é diferente. Uma investigação nova será iniciada, e o sistema considera só o que você escrever a partir daí.

## 5. Alertas automáticos

Além do chat, uma ferramenta de monitoramento pode enviar um alerta ao sistema. O alerta aparece na lista **Incidents** com o rótulo **Investigating...**, e as mensagens começam com 🚨. Não é preciso fazer nada: a lista se atualiza sozinha e, quando a investigação termina, a resposta aparece ao abrir a conversa. Você pode continuar a conversa normalmente.

Se chegarem alertas parecidos em poucos minutos (mesma origem e serviço), eles são agrupados no mesmo incidente.

Nesta versão, os alertas são **simulados** por um sistema de demonstração.

## 6. Gerenciar as conversas

Cada investigação fica salva e aparece na lista **Incidents**, da mais recente para a mais antiga.

| Quero... | Como fazer |
|---|---|
| **Abrir** uma conversa | clicar no título dela na lista |
| **Continuar** uma conversa | abri-la e escrever na caixa de texto |
| **Começar uma nova** | clicar em **New conversation** |
| **Renomear** | clicar em **⋯** ao lado da conversa, depois em **Rename**, digitar o novo título (até 100 caracteres) e apertar **Enter**. **Esc** cancela |
| **Excluir** | clicar em **⋯**, depois em **Delete** e confirmar. **Não é possível desfazer** |

O título da conversa é criado a partir da sua primeira mensagem. Se você apagar uma conversa, apaga também todas as mensagens dela.

## 7. Boas práticas e limites

**Boas práticas**
- Dê um **título claro** às conversas importantes, para achá-las depois.
- Responda às perguntas com o que souber, mesmo que incompleto, e diga quando não souber.
- **Confira as fontes.** Abra o post-mortem original antes de decidir a ação.
- Use uma conversa para cada incidente. Para outro problema, clique em **New conversation**.

**Limites que você precisa conhecer**
- O sistema **sugere hipóteses, não confirma causas**. A decisão é sua.
- A base de conhecimento tem **212 post-mortems públicos, em inglês**, de outras empresas. Não inclui os documentos nem o histórico da sua empresa.
- O sistema só conhece o que você escreve. **Não lê** logs, métricas nem traces.
- Diferentes tentativas com o mesmo texto podem dar respostas um pouco diferentes.
- Não há login: quem abre o sistema vê todas as conversas salvas.
- **Não escreva senhas, chaves ou dados pessoais** nas mensagens. O texto é enviado a um serviço externo de inteligência artificial (NVIDIA) para gerar a resposta.

## 8. Problemas comuns

| O que aconteceu | O que fazer |
|---|---|
| A página não abre | O sistema pode estar desligado. Avise quem o instalou (veja o [Manual Técnico](Manual_Tecnico.md), seção 3) |
| Aparece "Something went wrong" em vermelho | A mensagem não foi salva. Escreva-a de novo e envie. Se persistir, avise quem mantém o sistema |
| A resposta demora vários minutos | O tempo depende das rodadas de pesquisa e do limite do serviço de IA. Aguarde mais um pouco. Se aparecer um erro, tente de novo |
| A resposta é **Inconclusive** | Adicione detalhes (sintomas, serviço, horário, o que mudou) e envie na mesma conversa |
| O sistema pergunta o que você já disse | Responda de forma curta e direta; ele usa tudo o que você escreveu na conversa |
| Um alerta ficou em *Investigating...* por muito tempo | Se o sistema foi reiniciado durante a investigação, o alerta fica preso. Exclua essa conversa |
| Não encontro uma conversa antiga | Ela pode ter sido excluída, e uma conversa excluída não pode ser recuperada |
