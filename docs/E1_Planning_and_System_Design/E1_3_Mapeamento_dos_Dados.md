# E1.3 — Mapeamento dos Dados

## 1. Identificação dos datasets

Foram analisados dois datasets:

| Dataset | O que é | Papel no projeto |
|---|---|---|
| `danluu-ingestion` | Post-mortems públicos coletados a partir de um catálogo de 240 links, com base na lista [danluu/post-mortems](https://github.com/danluu/post-mortems) | **Base do RAG** |
| [`incident-postmortem-assistant`](https://github.com/kai2055/incident-postmortem-assistant) | 20 incidentes públicos em Markdown, organizados em resumo, linha do tempo, causa raiz, resolução e prevenção | Avaliado e não usado no RAG |

A **danluu** foi escolhida porque reúne incidentes reais de tecnologia, descreve o que causou cada falha e como ela foi resolvida, e permite indicar a fonte original, o que é necessário para as citações do Incident Copilot.

O `incident-postmortem-assistant` não é usado porque:

- os documentos são reescritas feitas por um LLM, e não os textos originais;
- 13 dos 20 incidentes já estão na danluu;
- 5 dos 20 documentos não têm link para a fonte.

## 2. Análise exploratória inicial

Os números desta seção são dos documentos como foram coletados, antes da limpeza. O corpus usado pelo RAG está na seção 3.

### 2.1 Volume e formato

| Métrica | `danluu-ingestion` |
|---|---|
| Documentos | 224 extraídos de 240 links |
| Empresas | 104 no catálogo |
| Total de palavras | 415.198 |
| Palavras por documento (mediana) | 1.304 |
| Palavras por documento (mín.–máx.) | 2–37.704 |
| Formato | JSON |

### 2.2 Campos disponíveis

| Dataset | Preenchidos em 100% dos documentos | Parcialmente preenchidos | Ausentes |
|---|---|---|---|
| `danluu-ingestion` | `catalog_id`, `company`, `source_url`, `final_url`, `category`, `fetched_at`, `content_hash` | `title` (99,6%), `extracted_text` (95,1%) | Data do incidente |

Os documentos de `danluu-ingestion` não seguem uma estrutura fixa porque a lista da danluu reúne apenas links para textos publicados em sites diferentes. Cada empresa escreve o post-mortem do seu jeito, em blogs, páginas de status, PDFs ou listas de e-mail, por isso os títulos, as seções e o tamanho mudam de um documento para outro.

### 2.3 Qualidade

Foram analisados 224 documentos de `danluu-ingestion`.

A tabela abaixo mostra os problemas que reduzem a qualidade do dataset e o percentual afetado: quanto menor, melhor. Um documento pode ter mais de um problema.

| Problema | Documentos | Percentual |
|---|---|---|
| Link não coletado: a página não foi baixada | 16 | 6,7% |
| Documento sem texto: a página foi baixada, mas nenhum texto foi extraído | 11 | 4,9% |
| Texto curto: menos de 300 palavras | 9 | 4,0% |
| Conteúdo duplicado: documentos com texto idêntico | 9 | 4,0% |
| Marcado para revisão | 73 | 32,6% |

O percentual de links não coletados é calculado sobre os 240 links do catálogo; os demais, sobre os 224 documentos.

## 3. Definição dos dados que alimentam o RAG

O RAG usa somente os post-mortems da `danluu-ingestion`.

### 3.1 Limpeza

Antes de entrar no RAG, os documentos passam por uma limpeza:

- saem os documentos sem conteúdo útil (sem texto, muito curtos ou que não são um post-mortem);
- as páginas em que a extração pegou menus, rodapés ou o texto errado são extraídas de novo;
- saem traduções, comentários de leitores e parágrafos repetidos do site.

Só saem trechos inteiros: nenhuma frase é alterada.

### 3.2 Corpus do RAG

| Métrica | Valor |
|---|---|
| Documentos | 212 |
| Trechos (chunks) | 2.387 (212 resumos e 2.175 trechos de texto) |
| Empresas | 91 |
| Total de palavras | 374.086 |
| Palavras por documento (mediana) | 1.347 |
| Palavras por documento (mín.–máx.) | 226–17.501 |
| Formato | JSONL, carregado no PostgreSQL com pgvector |

### 3.3 Campos

| Campo no RAG | Origem na `danluu-ingestion` | Uso |
|---|---|---|
| Identificador | `catalog_id` | Liga cada trecho ao seu post-mortem |
| Título | `title` | Identificar a fonte na resposta |
| Empresa | `company` | Identificar a fonte |
| Categoria | `category` | Classificar o incidente |
| Link da fonte | `source_url` | Citar o post-mortem original |
| Resumo | `summary` (resumo do catálogo) | Primeiro trecho de cada documento |
| Texto | `extracted_text` | Demais trechos |

A data do incidente existe como campo no banco, mas fica vazia: a danluu não tem um campo de data.

## 4. Conclusão

A base do RAG é a `danluu-ingestion`, com 212 post-mortems limpos, em inglês, todos com link para a fonte original. **No futuro, novos datasets poderão ser adicionados caso seja necessário ampliar a base de conhecimento.**
