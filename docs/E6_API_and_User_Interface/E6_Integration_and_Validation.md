# E6 — API e Interface do Usuário: integração e validação

**Data:** 02/12/2026 · **Branch:** `integration/e6` (a partir de `skills`, 8d1c295, incorporando `origin/main`, 19b388c) ·
**Status:** integração **validada funcionalmente**; o commit de merge ainda **não foi criado**.
**Documentação técnica da API:** `api/README.md` (rotas, banco, como rodar). Este documento só registra a integração e a validação.

**Marcação:** **[V]** verificado · **[A]** avaliação · **[P]** pendência.

## 1. O que foi integrado

- **Trabalho de API trazido da `main`** (`809c415`, `555b83c`, `19b388c`): API FastAPI em camadas (`api/main.py`, `endpoints/`, `schemas/`, `services/`),
  persistência em PostgreSQL (`api/db/`: tabelas `incidents` e `messages`) e frontend React/Vite em `frontend/react/`, no lugar do
  Streamlit (`frontend/streamlit_app.py` removido).
- **Trabalho da branch `skills`:** as sete Agent Skills dos quatro agentes (modos de produção `modular_all` no Pesquisa e no Relatório,
  `skill` no Diagnóstico e na Triagem; prompts idênticos aos originais) e a instrumentação do Diagnóstico.
- **Merge** (`git merge --no-ff --no-commit origin/main`): um único conflito, no `.gitignore` (a `main` removeu `.streamlit/`; a branch
  `skills` acrescentou o bloco "EXPERIMENT OUTPUTS"). Resolvido mantendo o bloco e removendo só `.streamlit/`. O conteúdo de `api/`,
  `frontend/` e `README.md` é idêntico ao de `origin/main`, e o de `agents/` e `docs/`, ao de `skills`.
- **Dependências:** `requirements.txt` com `pyyaml==6.0.3` (skills) e sem `streamlit` e `requests`. `requests` só é importado
  diretamente por um teste (`agents/shared/tests/test_offline_guard.py`) e segue instalado como dependência de `langchain-nvidia-ai-endpoints`;
  não foi recolocado como dependência explícita.
- **Sem mudança** na lógica dos agentes, da API e do frontend. A API usa os modos de skills por padrão, porque o grafo não escolhe modo.

## 2. Validação [V]

| Item | Resultado |
|---|---|
| Dependências Python | imports aprovados; `pip check` sem problemas |
| Node.js e npm | instalados via NVM |
| `npm ci` | 142 pacotes |
| Build React (`npm run build`) | 196 módulos, 675 ms, sucesso |
| Regressão offline | **52/52 suítes** |
| Tabelas `incidents` e `messages` (`python -m api.db.init_db`) | criadas |
| Testes da API (`python -m api.tests.test_api`) | **34/34** verificações |
| Validação real pela interface React, no NVIDIA NIM | aprovada (cenário abaixo) |

**Cenário ponta a ponta** (incidente fictício `INC-74eb210a`, pela interface, com o NIM):

| Mensagem | O que aconteceu | Tempo da API |
|---|---|---|
| 1ª (vaga) | a Triagem pediu esclarecimentos (relatório `questions`) | 4,63 s |
| 2ª | três rodadas de Pesquisa e Diagnóstico, dois refinamentos e novas perguntas ao analista | 78,35 s |
| 3ª | o analista confirmou a rotação de credenciais (cenário fictício); relatório **diagnóstico**, DAN-015, confiança alta, uma causa, Relatório na 1ª tentativa | 20,07 s |

Histórico, reabertura, renomeação e exclusão de incidentes funcionaram pela interface, conforme os códigos HTTP registrados.
Cada mensagem reexecuta o grafo do início com tudo o que o analista escreveu (o banco é a única memória), como descrito em `api/README.md`.

## 3. Entregáveis da E6 [A]

| Entregável | Estado |
|---|---|
| 6.1 API REST e Swagger | implementado e testado (7 rotas, Swagger em `/docs`; `test_api` 34/34) |
| 6.2 Integração API e multiagentes | implementado; validado com o NIM real, com os modos de skills por padrão |
| 6.3 Frontend funcional | implementado; build aprovado |
| 6.4 Integração frontend e API | validada de ponta a ponta pela interface |
| 6.5 Experiência do usuário | atendida em um cenário: carregamento com contador, Markdown, fontes, histórico, tema; sem progresso por agente |

## 4. Limitações e pendências para a E7 [P]

- **`npm audit`:** duas vulnerabilidades (uma moderada, uma alta) na cadeia `esbuild`/Vite, ligadas ao servidor de desenvolvimento. **Não** foi
  executado `npm audit fix --force`. Decidir uma atualização controlada do Vite.
- **Tempo:** na última mensagem, a soma dos tempos dos agentes foi 23,3 s e a API informou 20,07 s. A **causa não foi investigada**; não
  se assume um motivo. Convém comparar as duas medições antes de usar esses tempos como métrica.
- **Validação funcional, não estatística:** um cenário real e fictício, sem repetição e sem avaliação de qualidade em escala. O resultado
  mostra que o sistema funciona de ponta a ponta, não que as respostas sejam boas em geral.
- **Soluções históricas × recomendações:** o relatório mistura o que o post-mortem passado fez com o que se aplica ao incidente atual; separar
  melhor os dois (ver as melhorias futuras da seção 23.2 do plano de skills).
- **Não reabrir** os experimentos de RAG nem de Agent Skills.
- **Alinhamento pendente:** os arquivos de Triagem e Relatório alterados pelas skills precisam de revisão.

## 5. Arquivos

Registrados na seção 6 abaixo; os quatro `results/research_scenarios_*_hybrid_rewrite.json` intermediários continuam não rastreados e não
entram no commit.

## 6. Como reproduzir

```bash
multiagent_env/bin/python -m api.db.init_db
multiagent_env/bin/python -m api.tests.test_api
multiagent_env/bin/uvicorn api.main:app --reload          # Swagger: http://127.0.0.1:8000/docs
cd frontend/react && npm ci && npm run build && npm run dev   # http://localhost:5173
```
