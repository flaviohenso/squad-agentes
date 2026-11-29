# Squad Multi-Agente para APIs Java 21 + Spring Boot 4 (`squad`)

Sistema multi-agente de engenharia de software em Python (`>= 3.11`) que simula uma **Squad Ágil completa** (**Product Owner**, **Tech Lead**, **Engenheiros de Software Java 21 / Spring Boot 4** e **QAs**) para implementar e evoluir múltiplos repositórios de APIs REST Maven/Spring Boot.

---

## Principais Recursos

- **Pipeline Completo com *Definition of Ready*, *DoD* e Gates Humanos (`[a]provar / [e]ditar / [r]ejeitar`):**
  - `po` (Refinamento Gherkin + `01_PO_REFINEMENT_REPORT.md`) → `tech-lead` (Arquitetura, validação determinística no RAG e `02_TECH_DESIGN_REPORT.md`) → `[devs (worktrees paralelas) ‖ qa-explorer]` → `tech-lead-review` (Code Review arquitetural OWASP/JPA/Loom + `03_TECH_REVIEW_REPORT.md`) → `qa-tester` (Auditoria e loop de bugfix) → `po-acceptor` (Homologação + Release Notes) → PR (sem merge automático) + Curadoria RAG (`KNOWLEDGE_BASE.md`).
- **Ingestão Universal & Fast-Track para Demandas do Jira:**
  - Aceita arquivos **`.json`** (Jira REST v2/v3 ADF ou simplificado), **`.xml`** (Export XML do Jira), **`.txt`** e **`.md`** (inclusive via `squad parse-demand` e `--parse-text`), com detecção automática de anexos/Confluence.
  - Suporta **`--skip-po`** (0 tokens de PO), **`--tech-spec`** (`--tech-lead-mode align` respeitando decisões de Tech Lead humano) e **`--tech-design`** (`--tech-lead-mode skip`).
- **Edição Cirúrgica por Patch / Search-Replace (`TextEdit`):**
  - Devs e QA Tester aplicam modificações localizadas (`edits` / diff unificado tolerante) preservando CRLF/LF, com validação atômica em memória, build obrigatório `mvn -B test` e rollback automático via snapshot em caso de falha.
- **Dashboard Live no Terminal (`rich.Live`) & Canal Remoto Telegram (Opcional / Fail-Safe):**
  - Acompanhamento em tempo real do progresso por etapa, onda e tarefa Dev na CLI, com espelhamento opcional via **Telegram Bot API** (100% gratuito, long-polling outbound sem túnel nem Meta Business, com aprovação de gates pelo celular e fallback automático para o terminal se a rede corporativa bloquear).
- **Suporte Multi-LLM (`agy` e `claude`):**
  - `--provider auto | agy | claude` (ou `SQUAD_PROVIDER`), rodando sem tools em runtime para economizar tokens e manter determinismo.
- **RAG Local Determinístico (`tree-sitter-java` + SQLite FTS5 BM25) & Roteamento Multi-Repo (`squad workspace`):**
  - Indexa AST Java, grafo de impacto transitivo e endpoints REST com `0` tokens, identificando automaticamente quais APIs do catálogo são afetadas sem precisar informar `--repo`.
- **Relatório Completo de Entrega (`RELATORIO_ENTREGA.md`):**
  - Resumo executivo, diff **Antes vs. Depois**, diagramas Mermaid, gráficos `xychart-beta`, métricas de tokens/tempo e diagnóstico acionável de retomada.

---

## Documentação Completa

- 📘 **[Documentação Técnica, Arquitetura e Referência Completa da CLI (`docs/DOCUMENTACAO_SQUAD.md`)](docs/DOCUMENTACAO_SQUAD.md)**
- 📊 **[Apresentação Técnica para Devs e Tech Leads (`docs/APRESENTACAO_SQUAD.md`)](docs/APRESENTACAO_SQUAD.md)** · ([versão interativa offline `.html`](docs/apresentacao-squad.html))
- 🪟 **[Guia de Implantação e Execução no Windows Sem Admin (`docs/GUIA_EXECUCAO_WINDOWS.md`)](docs/GUIA_EXECUCAO_WINDOWS.md)**

---

## Quickstart

```bash
# 1. Sincronizar ambiente Python via uv
uv sync

# 2. Rodar a suíte de testes automatizados (128 testes)
uv run pytest -q

# 3. Registrar ou escanear seus repositórios de APIs Java (fora da pasta Agentes)
uv run squad workspace add /caminho/para/clientes-api

# 4. Executar uma demanda ponta a ponta (JSON, .txt, .md ou .xml do Jira)
uv run squad run-workflow examples/demands/CLI-26-contagem-clientes.json --provider auto

# 5. (Opcional) Fluxo rápido quando PO e Tech Lead humanos já definiram a demanda
uv run squad run-workflow PROJ-123.txt --skip-po --tech-spec notas-techlead.md

# 6. Acompanhar em outro terminal durante a execução e consultar o relatório final
uv run squad watch CLI-26
uv run squad report CLI-26

# 7. (Opcional) Configurar acompanhamento e aprovação remota via Telegram
uv run squad telegram chat-id --token <SEU_BOT_TOKEN> --save
uv run squad run-workflow examples/demands/CLI-26-contagem-clientes.json --telegram --effort medium

# 8. (Opcional) Executar bateria de AI Evals (pass@1, tokens, tempo e regressões)
uv run squad eval list
uv run squad eval run --repo /caminho/para/clientes-api --tag smoke --effort low
```
