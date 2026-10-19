# Squad Multi-Agente para APIs Java 21 + Spring Boot 4 (`squad`)

Sistema multi-agente de engenharia de software em Python que simula uma **Squad Ágil completa** (**Product Owner**, **Tech Lead**, **Engenheiros de Software Java 21 / Spring Boot 4** e **QAs**) para desenvolver, alterar e manter múltiplos repositórios de APIs REST a partir de demandas do Jira ou JSON.

---

## Principais Recursos

- **Papéis Independentes com *Definition of Ready* e Gate Humano (`[a]provar / [e]ditar / [r]ejeitar`):**
  - `po` (Refinamento Gherkin) → `tech-lead` (Arquitetura, Contrato REST, ADRs e Tarefas) → `[devs ‖ qa-explorer]` → `qa-tester` (Auditoria e Loop de Bugfix com Devs) → `po-acceptor` (Homologação e Release Notes) → `rag-curator` (Aprendizado Contínuo).
- **Suporte Multi-LLM (Antigravity CLI `agy` e Claude Code `claude`):**
  - Detecção automática (`--provider auto`, `--provider agy` ou `--provider claude`).
- **RAG Local Determinístico (`tree-sitter-java` + SQLite FTS5 BM25) e Grafo de Impacto:**
  - Extrai endpoints HTTP, classes, records, entidades JPA e dependências sem gastar tokens de LLM.
- **Catálogo Híbrido de Projetos e Roteador Automático (`squad workspace`):**
  - Identifica automaticamente qual(is) repositório(s) de API são afetados por uma demanda sem precisar informar `--repo`.
- **Relatório Completo de Entrega (`RELATORIO_ENTREGA.md`):**
  - Comparativo **Antes vs. Depois** (Diff unificado + código completo), diagramas Mermaid, gráficos `xychart-beta` e análise de performance.

---

## Documentação Completa

- 📘 **[Documentação Oficial e Arquitetura da Squad (`docs/DOCUMENTACAO_SQUAD.md`)](docs/DOCUMENTACAO_SQUAD.md)**
- 🪟 **[Guia de Implantação e Execução no Windows com Claude Code e Sem Admin (`docs/GUIA_EXECUCAO_WINDOWS.md`)](docs/GUIA_EXECUCAO_WINDOWS.md)**
- 📊 **[Exemplo Real de Relatório de Entrega (`CLI-25`)](examples/clientes-api/.squad/demands/CLI-25/RELATORIO_ENTREGA.md)**

---

## Quickstart

```bash
# 1. Sincronizar ambiente Python 3.12+ via uv
uv sync

# 2. Rodar a suíte de testes automatizados
uv run pytest -q

# 3. Escanear seus repositórios de APIs Java 21 / Spring Boot 4
uv run squad workspace scan examples

# 4. Executar uma demanda ponta a ponta (com Antigravity ou Claude Code)
uv run squad run-workflow examples/demands/CLI-25-reativar-e-filtrar-ativo.json --provider auto

# 5. Visualizar o relatório detalhado da entrega
uv run squad report CLI-25
```
