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
- **Suporte Multi-LLM (`agy` e `claude`), Roteamento por Papel, Cache em 3 Níveis e FinOps em Runtime (`budget.py`):**
  - `--provider auto | agy | claude` (ou `SQUAD_PROVIDER`), rodando sem tools em runtime para economizar tokens e manter determinismo.
  - **Roteamento por Papel e Perfis (`--profile eco | balanced | quality`):** 3 tiers semânticos (`fast`, `balanced`, `reasoning`) configuráveis em `~/.squad/models.yaml` (`squad models show|init`), com escalonamento automático no último retry unificado via *Template Method* (`BaseAgent.post_validate`, ativo por padrão no Dev e disponível em todos os agentes e tarefas auxiliares) e `domain_context` configurável (`agent.yaml` / `SQUAD_DOMAIN_CONTEXT`).
  - **Circuit Breaker FinOps & Custo Estimado (`BudgetGuard`):** verificação thread-safe **antes** de cada chamada LLM evitando *runaway loops* sem gastar retries (padrões: `1.500.000` tokens / `USD 5.00` em `run-workflow` e `300.000` tokens / `USD 1.50` em `run-agent`; configuráveis via `--max-tokens`, `--max-cost-usd`, `SQUAD_MAX_TOKENS`, `SQUAD_MAX_COST_USD` ou `0` para ilimitado), além de estimativa de `cost_usd` fallback quando o provedor não informa o custo real.
  - **Cache Persistente em 3 Níveis:** ordenação estática→dinâmica para *Automatic Prefix Caching*, sessões persistentes de retry com delta (`--conversation`/`--resume`) com fallback stateless, e cache local SQLite (`~/.squad/llm_cache.db`, `--cache/--no-cache`, `squad cache stats|clear`) invalidado automaticamente pelo fingerprint do repositório.
- **RAG Local Determinístico (`tree-sitter-java` + SQLite FTS5 BM25) & Roteamento Multi-Repo (`squad workspace`):**
  - Indexa AST Java, grafo de impacto transitivo e endpoints REST com `0` tokens, identificando automaticamente quais APIs do catálogo são afetadas sem precisar informar `--repo`, e lê a memória evolutiva (`KNOWLEDGE_BASE.md`) por **blocos completos de demanda** (sem truncar snippets ou seções no meio).
- **Segurança Determinística de Execução, SAST Pré-Commit, Anti-Injection e Auditoria (`security.py`):**
  - Bloqueio inviolável de escrita em `.git/`, `.squad/`, `.github/`, `mvnw*`, `.mvn/`, `.env*`, `Dockerfile*`, `*.key/*.pem` e proteção explícita para `pom.xml`/`application*.yml` (exigindo `--allow-build-edits`).
  - Fechamento de path traversal/symlinks (inclusive no `QATesterAgent` em `src/test/`, que também reaproveita o pré-build Maven sem duplicar execuções), sanitização de `demand.key`/`-Dtest=`, limite de `2 MB` no intake e remoção automática de credenciais em URLs de PR.
  - **SAST determinístico pré-commit (0 tokens):** bloqueia antes do `mvn test` padrões de RCE (`Runtime.exec`, `ProcessBuilder`, `ScriptEngineManager`), desserialização insegura (`ObjectInputStream`), SSL trust-all e SQL concatenado, além de alertar sobre CORS `*`, CSRF e novas dependências no `pom.xml`.
  - **Anti-Prompt Injection & Segredos:** isolamento de dados externos com tags `<untrusted_data_<hash>>` + escape de tags de controle em todas as etapas (`check_readiness`, `present`, `execute` e `feedback` do aprovador), redaction de segredos (RAG, `KNOWLEDGE_BASE.md`, Maven, pré-commit), permissões `0700`/`0600`, allowlist de `env` no `BuildRunner`, `--sandbox-docker <imagem>` opcional e trilha append-only **`security_audit.jsonl`** (incluindo eventos `budget_exceeded`) exibida no `RELATORIO_ENTREGA.md`.
- **Relatório Completo de Entrega (`RELATORIO_ENTREGA.md`):**
  - Resumo executivo, diff **Antes vs. Depois**, diagramas Mermaid, gráficos `xychart-beta`, métricas de tokens/tempo/custo estimado (`USD`) e diagnóstico acionável de retomada.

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

# 2. Rodar a suíte de testes automatizados (195 testes)
uv run pytest -q

# 3. Registrar ou escanear seus repositórios de APIs Java (fora da pasta Agentes)
uv run squad workspace add /caminho/para/clientes-api

# 4. Inspecionar/personalizar roteamento de modelos por papel e executar demanda ponta a ponta
uv run squad models show
uv run squad run-workflow examples/demands/CLI-26-contagem-clientes.json --provider auto --profile balanced

# 5. (Opcional) Fluxo rápido quando PO e Tech Lead humanos já definiram a demanda
uv run squad run-workflow PROJ-123.txt --skip-po --tech-spec notas-techlead.md --profile eco

# 6. Acompanhar em outro terminal durante a execução, consultar relatório e estatísticas de cache
uv run squad watch CLI-26
uv run squad report CLI-26
uv run squad cache stats

# 7. (Opcional) Configurar acompanhamento e aprovação remota via Telegram
uv run squad telegram chat-id --token <SEU_BOT_TOKEN> --save
uv run squad run-workflow examples/demands/CLI-26-contagem-clientes.json --telegram --effort medium

# 8. (Opcional) Executar bateria de AI Evals (pass@1, tokens, tempo e regressões; cache desabilitado por padrão)
uv run squad eval list
uv run squad eval run --repo /caminho/para/clientes-api --tag smoke --profile eco
```
