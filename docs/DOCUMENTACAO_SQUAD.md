# Documentação Técnica e Arquitetura — Squad Multi-Agente (`squad`)

> **Público-alvo:** Engenheiros de Software, Tech Leads e Arquitetos que desejam compreender a arquitetura interna, operar o sistema no dia a dia (Linux ou Windows sem Admin), integrar fluxos do Jira ou expandir papéis, regras e skills.

---

## Sumário

1. [Visão Geral e Filosofia de Design](#1-visão-geral-e-filosofia-de-design)
2. [Arquitetura do Sistema e Módulos (`src/squad/`)](#2-arquitetura-do-sistema-e-módulos-squad)
3. [Ferramentas, Dependências e Provedores de LLM](#3-ferramentas-dependências-e-provedores-de-llm)
4. [Workflow Completo Ponta a Ponta e Modos de Entrada](#4-workflow-completo-ponta-a-ponta-e-modos-de-entrada)
5. [Ciclo de Vida Interno (`BaseAgent`) e Contratos dos Agentes](#5-ciclo-de-vida-interno-baseagent-e-contratos-dos-agentes)
6. [Edição Cirúrgica (`TextEdit` / Patch) vs. Arquivo Completo](#6-edição-cirúrgica-textedit--patch-vs-arquivo-completo)
7. [Ingestão Universal de Demandas (`.txt`, `.md`, `.xml`, `.json`) e Modo Human-Spec (`--skip-po`)](#7-ingestão-universal-de-demandas-txt-md-xml-json-e-modo-human-spec---skip-po)
8. [Motor RAG Local (`tree-sitter-java` + SQLite FTS5) e Roteamento Multi-Repo](#8-motor-rag-local-tree-sitter-java--sqlite-fts5-e-roteamento-multi-repo)
9. [Dashboard Live no Terminal, `live_status.json` e Relatórios](#9-dashboard-live-no-terminal-live_statusjson-e-relatórios)
10. [Governança Git: Git Flow, Trunk-Based, Worktrees e Pull Request](#10-governança-git-git-flow-trunk-based-worktrees-e-pull-request)
11. [Referência Completa da CLI (`squad`) — Todos os Comandos e Opções](#11-referência-completa-da-cli-squad--todos-os-comandos-e-opções)
12. [Biblioteca de Skills (`skills/`), Regras e Extensibilidade](#12-biblioteca-de-skills-skills-regras-e-extensibilidade)
13. [Artefatos Gerados por Demanda, Variáveis de Ambiente e Suíte de Testes](#13-artefatos-gerados-por-demanda-variáveis-de-ambiente-e-suíte-de-testes)

---

## 1. Visão Geral e Filosofia de Design

O **`squad`** é um orquestrador multi-agente em Python (`>= 3.11`) voltado para evolução e manutenção de **APIs Java 21 / Spring Boot 4 (Spring Framework 7)** usando **Maven** (ou `mvnw`/`mvnw.cmd`).

Em vez de concentrar todas as decisões em um único prompt longo, o sistema modela uma **Squad Ágil completa** (**PO**, **Tech Lead**, **Engenheiros de Software**, **QA Explorer**, **QA Tester** e **PO Acceptor**) guiada por cinco princípios arquiteturais:

1. **Contratos tipados ponta a ponta (Pydantic v2):** toda comunicação entre papéis usa schemas estritos definidos em [`src/squad/models.py`](../src/squad/models.py).
2. **Provedores LLM sem ferramentas em runtime (*single-turn*):** tanto `AntigravityProvider` (`agy --mode plan`) quanto `ClaudeCodeProvider` (`claude --tools ""`) rodam isolados sem invocar ferramentas externas; todo contexto necessário é montado deterministicamente antes pela camada Python (economizando tokens e evitando loops descontrolados).
3. **Economia de tokens com RAG estático AST + SQLite:** `tree-sitter-java`, grafo de dependências reverso e busca FTS5 BM25 rodam localmente com **0 tokens de LLM**.
4. **Segurança operacional via Sandbox Maven + Git Worktrees:** nenhuma alteração de Dev ou QA permanece no repositório se falhar no `mvn -B test`; entregas paralelas rodam em `git worktree` isoladas, com commits atômicos e abertura apenas de **Pull Request** (sem merge automático).
5. **Governança Humana & Observabilidade:** gates configuráveis (`[a]provar / [e]ditar / [r]ejeitar`), retomada automática por checkpoints e **Dashboard Live** no terminal (`rich.Live`) espelhado em `live_status.json` (`squad watch`).

---

## 2. Arquitetura do Sistema e Módulos (`src/squad/`)

```mermaid
flowchart TB
    subgraph Entrada["Ingestão & Governança Humana"]
        IN["Arquivo da Demanda (.txt, .md, .xml, .json)"]
        INTAKE["intake.py (Parser Universal + --skip-po + --tech-spec)"]
        HUMAN["Engenheiro / Aprovador (CLIApprover Gates)"]
        DASH["TerminalDashboard (rich.Live) & squad watch (live_status.json)"]
    end

    subgraph Core["Núcleo (squad.core)"]
        BASE["BaseAgent (Template Method: Readiness -> Aprovação -> Execução -> post_validate)"]
        CFG["Config & Skill Loader (always | trigger | index + domain_context)"]
        BUDGET["BudgetGuard (FinOps Circuit Breaker + Pricing Fallback)"]
        ROUTE["ModelRouter & LLMCache (3 Tiers + SQLite Local)"]
        SEC["Security (Anti-Injection, SAST, Redaction, Audit Trail)"]
        EVT["ProgressTracker (Barramento Thread-Safe)"]
        LLM["LLMProvider (AntigravityProvider 'agy' | ClaudeCodeProvider 'claude')"]
        SANDBOX["Sandbox & Patch Engine (TextEdit/Patch + Snapshot + mvn test + Rollback)"]
        GIT["GitFlowManager (Git Flow / Trunk-Based / Worktrees / PR)"]
    end

    subgraph Agentes["Papéis da Squad (squad.agents)"]
        PO_REF["PO Refiner (po-refiner)"]
        TL["Tech Lead (tech-lead & code review)"]
        DEV["Devs (dev-task-1..N / bugfix / archfix)"]
        QAE["QA Explorer (qa-explorer)"]
        QAT["QA Tester (qa-tester)"]
        PO_ACC["PO Acceptor (po-acceptor)"]
    end

    subgraph RAG["Motor RAG & Roteamento (squad.rag)"]
        PARSER["java_parser.py (AST tree-sitter-java)"]
        INDEXER["indexer.py (Hash SHA-1 Incremental)"]
        STORE["store.py (SQLite FTS5 BM25 + Grafo)"]
        REPOMAP["repomap.py (Repo Map L0 & PROJECT_PROFILE)"]
        WS["workspace.py (Catálogo Multi-Repo & Roteador)"]
        CURATOR["curator.py (KNOWLEDGE_BASE.md - L2/L4/L5)"]
    end

    subgraph TargetRepo["Repositório da API Alvo (Java 21 / Spring Boot 4)"]
        CODE["Código-Fonte & Testes (src/main, src/test, pom.xml)"]
        SQUAD_DIR[".squad/ (index.db, demands/, worktrees/, KNOWLEDGE_BASE.md)"]
    end

    IN --> INTAKE --> PO_REF & TL
    HUMAN <--> DASH
    HUMAN <--> BASE
    BASE --> CFG & BUDGET & ROUTE & SEC & LLM & EVT
    EVT --> DASH

    PO_REF & TL & DEV & QAE & QAT & PO_ACC -. "herdam" .-> BASE
    DEV & QAT --> SANDBOX --> CODE
    DEV --> GIT --> CODE

    CODE --> PARSER --> INDEXER --> STORE
    STORE --> REPOMAP & WS
    REPOMAP & STORE --> PO_REF & TL & DEV & QAE & QAT
    PO_ACC --> CURATOR --> SQUAD_DIR
    CURATOR --> STORE
```

### Estrutura de Diretórios do Projeto

```text
Agentes/
├── pyproject.toml                          # Metadados do pacote, script CLI `squad` e dependências
├── uv.lock                                 # Lockfile gerenciado pelo `uv`
├── README.md                               # Visão resumida e quickstart
├── docs/
│   ├── DOCUMENTACAO_SQUAD.md               # Esta documentação técnica completa
│   ├── APRESENTACAO_SQUAD.md               # Apresentação técnica (Marp/Markdown)
│   ├── apresentacao-squad.html             # Apresentação interativa offline (15 slides)
│   └── GUIA_EXECUCAO_WINDOWS.md            # Guia zero-admin para Windows 10/11 + Claude Code
├── examples/
│   └── demands/                            # Demandas de referência (CLI-25 .. CLI-34)
├── evals/
│   └── suite.yaml                          # Suíte de AI Evals (golden demands, budgets e checkpoints de regressão)
├── skills/                                 # Biblioteca compartilhada de 16 skills (SKILL.md)
├── src/squad/
│   ├── models.py                           # Contratos Pydantic (Demand, HumanTechSpec, TextEdit, etc.)
│   ├── core/
│   │   ├── agent.py                        # BaseAgent (Template Method: readiness -> aprovação -> execute -> post_validate)
│   │   ├── approval.py                     # CLIApprover (pausa dashboard) e AutoApprover (testes)
│   │   ├── budget.py                       # BudgetGuard thread-safe (FinOps Circuit Breaker) e tabela de pricing fallback
│   │   ├── cache.py                        # LLMCache SQLite persistente invalidado por repo_fingerprint
│   │   ├── config.py                       # Loader de agent.yaml (domain_context), rules.md e skills (always/trigger/index)
│   │   ├── events.py                       # ProgressTracker thread-safe + persistência live_status.json
│   │   ├── gitflow.py                      # Git Flow, Trunk-Based, worktrees, commits e abertura de PR
│   │   ├── llm.py                          # AntigravityProvider (agy), ClaudeCodeProvider (claude) e call_llm
│   │   ├── remote.py                       # TelegramBridge, DualApprover e formato live sem vazar código
│   │   ├── routing.py                      # ModelRouter declarativo (fast/balanced/reasoning + eco/balanced/quality)
│   │   ├── sandbox.py                      # Patch/Search-Replace atômico, snapshot/rollback, Docker e mvn test
│   │   └── security.py                     # Política de arquivos, redaction, SAST pré-commit, anti-injection e audit trail
│   ├── rag/
│   │   ├── java_parser.py                  # Parser AST tree-sitter-java (tipos, endpoints, referências)
│   │   ├── store.py                        # SQLite (símbolos, arestas, endpoints, chunks FTS5 BM25)
│   │   ├── indexer.py                      # Indexador incremental por SHA-1
│   │   ├── repomap.py                      # Gerador de Repo Map (L0) e PROJECT_PROFILE.md (L2)
│   │   ├── context.py                      # Montagem de contexto RAG em 2 estágios dentro de orçamento
│   │   ├── curator.py                      # Curadoria pós-entrega em KNOWLEDGE_BASE.md (corte semântico por blocos) e FTS5 memory
│   │   └── workspace.py                    # Catálogo híbrido multi-repo/monorepo e roteador 0-tokens
│   ├── agents/                             # Definições individuais (agent.py, agent.yaml, rules.md)
│   │   ├── po/                             # po-refiner
│   │   ├── techlead/                       # tech-lead (design, align, validate_tech_design, review_code)
│   │   ├── dev/                            # eng. software Java 21 / Spring Boot 4
│   │   ├── qa_explorer/                    # exploração paralela sem viés de código
│   │   ├── qa_tester/                      # execução/auditoria Maven (pré-build único) e testes adicionais em src/test/
│   │   ├── po_acceptor/                    # homologação final e release notes
│   │   └── hello/                          # agente simples de exemplo
│   ├── workflow/
│   │   ├── intake.py                       # Parser universal (.txt/.md/.xml/.json) + --skip-po + --tech-spec
│   │   ├── refinement.py                   # Orquestrador parcial Demanda -> PO -> Tech Lead
│   │   ├── development.py                  # Execução topológica de Devs em ondas, worktrees paralelas e regressão final
│   │   ├── qa_flow.py                      # Orquestrador QA Explorer -> QA Tester -> PO Acceptor
│   │   ├── orchestrator.py                 # Grafo completo ponta a ponta c/ loops, review, FinOps e checkpoints
│   │   └── report.py                       # Relatórios individuais Markdown, RELATORIO_ENTREGA.md e resumo CLI
│   ├── evals/
│   │   └── runner.py                       # Motor de AI Evals em cópia isolada + comparativo de regressões
│   └── cli/
│       ├── main.py                         # Comandos principais `squad ...`
│       ├── cache.py                        # Subcomandos `squad cache ...`
│       ├── dashboard.py                    # TerminalDashboard (rich.Live), PlainProgressReporter e `watch`
│       ├── evals.py                        # Subcomandos `squad eval ...`
│       ├── models.py                       # Subcomandos `squad models ...`
│       ├── skills.py                       # Subcomandos `squad skills ...`
│       ├── telegram.py                     # Subcomandos `squad telegram ...`
│       └── workspace.py                    # Subcomandos `squad workspace ...`
└── tests/                                  # 25 arquivos com 195 testes automatizados (pytest)
```

---

## 3. Ferramentas, Dependências e Provedores de LLM

### 3.1 Dependências Python ([`pyproject.toml`](../pyproject.toml))

| Biblioteca | Papel no `squad` |
| :--- | :--- |
| **`pydantic>=2.7`** | Validação estrita de contratos JSON de entrada/saída de todos os agentes e estado live. |
| **`typer>=0.12`** | Interface CLI (`squad`), parsing de argumentos, subcomandos e prompts interativos. |
| **`rich>=13.0`** | Renderização do Dashboard Live no terminal (`rich.Live`, `Panel`, `Table`) e `squad watch`. |
| **`pyyaml>=6.0`** | Leitura de `agent.yaml` e frontmatter YAML das skills `SKILL.md`. |
| **`tree-sitter>=0.26.0` + `tree-sitter-java>=0.23.5`** | Parsing sintático real (AST) do código Java 21 para extrair classes, records, endpoints e grafo de impacto. |
| **`sqlite3` + `xml.etree` + `html.parser` + `difflib` (stdlib)** | Banco RAG FTS5 BM25, parser de XML exportado do Jira, cálculo de diffs e aplicação de patches. |

### 3.2 Ferramentas Externas do Ambiente

| Ferramenta | Obrigatória? | Para que o `squad` a utiliza |
| :--- | :---: | :--- |
| **`uv` + Python `>= 3.11`** | Sim | Gerenciamento do ambiente virtual `.venv` e execução via `uv run squad`. |
| **`agy` (Antigravity CLI) ou `claude` (Claude Code CLI)** | Sim (ao menos 1) | Execução headless dos prompts estruturados de cada agente. |
| **JDK 21 + Maven (`mvn` / `mvnw` / `mvnw.cmd`)** | Sim (para build) | Compilação e execução real da suíte de testes (`mvn -B test`, timeout padrão `300s`). |
| **`git`** | Sim (para Git Flow/worktrees) | Branches de demanda, `git worktree` por tarefa paralela, merges e commits atômicos. |
| **`gh` (GitHub CLI)** | Opcional | Criação automática de PR remoto após `git push`; sem ele, gera `PULL_REQUEST.md` e a URL de abertura do PR no navegador (GitHub, GitLab, Bitbucket ou Azure DevOps). |

### 3.3 Provedores de LLM (`src/squad/core/llm.py`)

A seleção do provedor segue a ordem em `create_llm_provider`:
1. Flag `--provider <auto|agy|claude>`;
2. Variável de ambiente `SQUAD_PROVIDER` (quando `--provider` é `auto`);
3. Detecção automática no `PATH` (`agy` primeiro; caso ausente, `claude`).

| Aspecto | `AntigravityProvider` (`agy`) | `ClaudeCodeProvider` (`claude`) |
| :--- | :--- | :--- |
| **Invocação CLI** | `agy --output-format json --mode plan --disable-slash-commands --print-timeout=300s -p=<prompt>` | `claude -p --output-format json --permission-mode plan --no-session-persistence --tools ""` |
| **Transporte do Prompt** | Flag de linha de comando (`-p=...`) | **`stdin`** (`input=full`) |
| **Limite de Prompt** | `120_000` bytes (Linux); `30_000` chars no Windows (`CreateProcessW` trunca o miolo preservando início e schema final) | Sem limite de 32 KB no Windows (recomendado para Windows corporativo e tarefas grandes) |
| **Timeout padrão** | `300s` (+ `15s` de tolerância no leitor de stdout) | `300s` (+ `15s` de tolerância no subprocesso) |
| **Execução de Tools** | Desabilitada por instrução + diretório temporário vazio | Desabilitada nativamente via `--tools ""` |
| **Custo (`cost_usd`)** | Estimado automaticamente em `call_llm` via `estimate_cost_usd` ([`budget.py`](../src/squad/core/budget.py)) | Informado nativamente via `total_cost_usd` (com fallback em `estimate_cost_usd` se ausente; `0.0` em cache local) |

---

## 4. Workflow Completo Ponta a Ponta e Modos de Entrada

O orquestrador principal em [`orchestrator.py`](../src/squad/workflow/orchestrator.py) executa **8 estágios macro**, com suporte a **checkpoints e retomada**, **paralelismo real**, **escalonamento de impedimentos**, **Code Review arquitetural** e **loop de bugfix**.

```mermaid
flowchart TD
    START(["Entrada (.json | .xml | .txt | .md)"]) --> INTAKE["Intake Universal (intake.py)"]
    INTAKE -- "--skip-po" --> SKIP_PO["Conversão Determinística 0-Tokens (01_refined_story.json)"]
    INTAKE -- "Fluxo padrão" --> PO1["1. PO Refiner (po-refiner)"]

    PO1 -- "BLOCKED / --review-po edit" --> STOP_PO(["Para com lacunas ou revisa"])
    PO1 -- "DONE" --> TL_CHECK{"Modo Tech Lead?"}
    SKIP_PO --> TL_CHECK

    TL_CHECK -- "skip (--tech-design)" --> TL_SKIP["Validação Determinística (validate_tech_design)"]
    TL_CHECK -- "design ou align (--tech-spec)" --> TL["2. Tech Lead (RAG + Design / Alinhamento)"]

    TL -- "BLOCKED (open_questions / RAG)" --> STOP_TL(["Bloqueado (responder com squad answer)"])
    TL --> BRANCH["Git: Branch da Demanda (feature/bugfix/hotfix)"]
    TL_SKIP --> BRANCH

    BRANCH --> DEV["3a. Devs em Ondas Topológicas (git worktree paralela + mvn test)"]
    BRANCH --> QAE["3b. QA Explorer (Paralelo, sem código Dev)"]

    DEV --> IMP_CHK{"Algum Impedimento?"}
    QAE --> IMP_CHK

    IMP_CHK -- "Sim (Dev/QA IMPEDED)" --> TL_IMP["Escalonamento N1: Tech Lead"]
    TL_IMP -- "Resolve tecnicamente" --> DEV
    TL_IMP -- "Regra de negócio" --> PO_IMP["Escalonamento N2: PO"]
    PO_IMP -- "Resolve pela demanda" --> TL
    PO_IMP -- "Precisa decisão humana" --> HUM_IMP["Pausa / squad resolve (pending_human.json)"]
    HUM_IMP --> PO_REV["PO revisa história e reinicia ciclo"] --> TL

    IMP_CHK -- "Não (03_dev-task-*.json + 04_test_plan.json)" --> REV_CHK{"--tech-review ativo?"}
    REV_CHK -- "Sim (padrão)" --> TR["4. Tech Lead Code Review (OWASP, JPA, Concorrência)"]
    TR -- "changes_requested" --> ARCHFIX["Dev Archfix (ARCHFIX-1)"] --> TR
    TR -- "approved" --> QAT["5. QA Tester (Auditoria + mvn test + src/test/)"]
    REV_CHK -- "--no-tech-review" --> QAT

    QAT -- "rejected (BUGFIX-N, máx. 3x)" --> BUGFIX["Dev Bugfix (dev-bugfix-N)"] --> QAT
    QAT -- "approved (05_qa_report.json)" --> PO2["6. PO Acceptor (AC-1..N + Release Notes)"]
    PO2 -- "rejected" --> FAIL_PO(["Workflow rejeitado pelo PO"])
    PO2 -- "accepted (06_po_acceptance.json)" --> PR["7. Pull Request (PULL_REQUEST.md + push + gh pr create)"]
    PR --> LEARN["8. Curador RAG (KNOWLEDGE_BASE.md + index.db) & RELATORIO_ENTREGA.md"]
```

### Três Perfis de Uso do Workflow

| Cenário Real | Comando Recomendado | Como a Squad se Comporta |
| :--- | :--- | :--- |
| **1. Demanda bruta de negócio** | `uv run squad run-workflow demanda.json` | PO refina em Gherkin → Tech Lead projeta arquitetura → Devs ‖ QA Explorer → Tech Review → QA Tester → PO Aceite → PR. |
| **2. Demanda já refinada por PO + Tech Lead humanos** | `uv run squad run-workflow card.txt --skip-po --tech-spec notas.md` | Pula PO (`0` tokens, estágio `skipped`) → Tech Lead entra em modo `align` (respeita a spec humana, valida símbolos reais no RAG e fatia `DevTask`s) → Devs → Review → QA → Aceite → PR. |
| **3. Execução direta com `TechDesign` pronto** | `uv run squad run-workflow card.json --skip-po --tech-design design.json` | Pula PO e LLM do Tech Lead (`--tech-lead-mode skip`), roda `validate_tech_design` determinístico no RAG e inicia direto Devs ‖ QA Explorer. |

---

## 5. Ciclo de Vida Interno (`BaseAgent`) e Contratos dos Agentes

Todo agente herda de [`BaseAgent`](../src/squad/core/agent.py) e executa o mesmo ciclo padronizado em `run(raw_input)`, usando o padrão **Template Method** (`on_execute_start` + `post_validate` retornando `PostValidateResult`) para centralizar retry, escalonamento de tier na última tentativa (`stage="retry"`), invalidação de sessão em mudança de rota, anti-injection e checagem de `BudgetGuard` antes de cada chamada LLM (`check_before_call`). O contexto de domínio da persona é desacoplado via `AgentConfig.domain_context` (configurável em `agent.yaml` ou `SQUAD_DOMAIN_CONTEXT`).

```mermaid
sequenceDiagram
    autonumber
    participant Orq as Orquestrador / CLI
    participant Ag as BaseAgent
    participant LLM as Antigravity / Claude CLI
    participant Hum as Humano (CLIApprover)
    participant Repo as Workspace / Worktree Java

    Orq->>Ag: run(raw_input)
    Note over Ag: 1. Readiness Determinístico (Schema Pydantic)
    alt Schema inválido
        Ag-->>Orq: Status.BLOCKED (0 tokens)
    end
    Note over Ag: 2. Readiness Semântico (readiness_checklist)
    Ag->>LLM: Avalia entrada {"ready": bool, "gaps": [...]}
    alt gaps não vazio
        Ag-->>Orq: Status.BLOCKED + gaps
    end
    opt require_approval == true
        Ag->>LLM: 3. Gera Presentation (entendimento, plano, entregáveis)
        Ag->>Hum: 4. Pausa Dashboard Live + [a]provar / [e]ditar / [r]ejeitar
    end
    Ag->>Repo: 5. gather_context() (RAG + perfil + histórico)
    loop Até max_retries + 1 (Template Method)
        Ag->>Ag: BudgetGuard.check_before_call() (aborta sem retry se excedido)
        Ag->>LLM: Prompt isolado (<untrusted_data>) + Skills + JSON Schema (escala tier no último retry)
        LLM-->>Ag: Resposta JSON validada via Pydantic
        Ag->>Repo: post_validate() (TechLead: RAG | Dev/QA: SAST + Patch + mvn -B test)
        alt Falha de validação, SAST, patch ou Maven
            Ag->>Repo: Rollback (restore_snapshot) + injeta erro/diff no próximo retry
        end
    end
    Ag-->>Orq: AgentResult(DONE | IMPEDED | FAILED, output, usage)
```

### Detalhamento dos 7 Agentes Registrados

| Agente (`list-agents`) | Papel | Aprovação Humana | Retries (`max_retries`) | Entrada → Saída | Verificações Chave (*DoR* / *DoD*) |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`po`** (`po-refiner`) | Product Owner (Refinamento) | `true` | `1` | `Demand` → `RefinedStory` (`01_refined_story.json`) | Explica o porquê, persona e escopo; gera `AC-1..N` Gherkin; separa `[Técnico - confirmar Tech Lead]` em `assumptions` e dúvidas bloqueantes de negócio em `open_questions` (máx. 3). |
| **`tech-lead`** | Tech Lead (Desenho & Code Review) | `true` | `1` | `TechLeadInput` → `TechDesign` (`02_tech_design.json`) / `TechReviewReport` (`03_tech_review.json`) | Bloqueia com `0` tokens se `story.open_questions` não estiver vazio; `validate_tech_design` exige 100% de cobertura dos `AC-*`, DAG acíclico em `depends_on` e verificação no RAG de componentes `change: modify`. |
| **`dev`** (`dev-task-1..N`) | Engenheiro de Software Java 21 / Spring Boot 4 | `false` | `2` | `DevInput` → `DevOutput` (`03_dev-task-*.json`) | Implementa em `git worktree` isolada usando `edits` (preferencial em `modify`) ou `content`; só commita se `mvn -B test` passar; suporta `execution_status: "impeded"`. |
| **`qa-explorer`** | QA (Exploração de Cenários) | `false` | `1` | `QAExploreInput` → `TestPlan` (`04_test_plan.json`) | Roda em paralelo aos Devs sem ver código de produção; cobre todos os `AC-*` com cenários `SC-1..N` (`positive`, `negative`, `boundary`, `contract`, `security`). |
| **`qa-tester`** | QA (Auditoria & Testes) | `false` | `2` | `QATestInput` → `QAReport` (`05_qa_report.json`) | Executa `mvn -B test` inicial uma única vez no readiness e reaproveita o resultado no contexto (evitando build duplicado); bloqueado fora de `src/test/`; reprova (`rejected`) com `BugReport`s estruturados se houver falha. |
| **`po-acceptor`** | Product Owner (Aceite Final) | `true` | `1` | `POAcceptInput` → `POAcceptance` (`06_po_acceptance.json`) | Bloqueia com `0` tokens se `qa_report.verdict != "approved"`; confronta evidências com `AC-1..N`, `api_contract` e `breaking_changes`; redige `release_notes`. |
| **`hello`** | Agente mínimo de exemplo | `true` | `1` | `HelloInput` → `HelloOutput` | Utilizado para testes rápidos de fluxo `run-agent`. |

---

## 6. Edição Cirúrgica (`TextEdit` / Patch) vs. Arquivo Completo

Implementado em [`models.py`](../src/squad/models.py#L176-L209), [`sandbox.py`](../src/squad/core/sandbox.py#L131-L345) e [`dev/agent.py`](../src/squad/agents/dev/agent.py), o sistema evita reescrever classes corporativas extensas por inteiro:

- **Para `action: "create"`:** exige `content` com o arquivo completo compilável.
- **Para `action: "delete"`:** exige `path` apenas (`content`, `edits` e `patch` vazios).
- **Para `action: "modify"`:** aceita **3 modos** validados pelo `FileChange`:
  1. **`edits: list[TextEdit]` (preferencial para arquivos médios/grandes):** blocos ordenados `{"search": "<trecho exato com 2-3 linhas de contexto>", "replace": "<novo trecho>"}`.
  2. **`patch: str` (opcional):** diff unificado tolerante (ignora contagem de linhas nos cabeçalhos `@@ -a,b +c,d @@` e casa pelo contexto).
  3. **`content: str` (fallback / arquivos pequenos):** conteúdo integral para classes curtas ou reescritas amplas.

### Garantias de Segurança do Motor (`apply_changes_materialized`)
1. **Atomicidade em memória:** todos os `edits`/`patch` de todos os arquivos do `DevOutput` são resolvidos e validados em memória antes de qualquer escrita em disco.
2. **Casamento estrito sem ambiguidade:** o `search` deve ocorrer **exatamente 1 vez** (com fallback seguro apenas para whitespace à direita); se não existir ou for ambíguo, lança `PatchApplyError` com sugestão de linhas próximas (`difflib`) para o retry automático do `DevAgent` corrigir antes de acionar o Maven.
3. **Preservação de EOL (`CRLF` vs `LF`):** lê e escreve em bytes mantendo `\r\n` (Windows) ou `\n` (Linux) originais do arquivo.
4. **Materialização pós-aplicação:** após gravar com sucesso em disco, o campo `ch.content` é preenchido no `DevOutput` (preservando `ch.edits`), garantindo compatibilidade integral com `gitflow.ensure_task_committed`, `report.compute_file_diffs` e `rag/curator.py`.
5. **Excertos AST em arquivos secundários grandes:** quando arquivos de apoio (fora de `files_hint`) excedem `context_chars` (`40_000`), `_ast_excerpt_for_java` extrai apenas cabeçalho/imports e métodos completos relevantes sem cortar blocos ao meio.

---

## 7. Ingestão Universal de Demandas (`.txt`, `.md`, `.xml`, `.json`) e Modo Human-Spec (`--skip-po`)

Implementado em [`src/squad/workflow/intake.py`](../src/squad/workflow/intake.py):

### 7.1 Formatos Aceitos na Entrada
Todos os comandos que recebem arquivo de demanda (`run-workflow`, `run-demand`, `workspace route` e `parse-demand`) aceitam:
- **`.json`**: JSON simplificado da `Demand` ou payload cru da API REST do Jira (`v2` string ou `v3` ADF via `Demand.from_jira`), extraindo `components`, `labels`, `parent`/`subtasks`/`issuelinks`, `attachment` e comentários com autor/data.
- **`.xml`**: exportação **Export → XML** nativa do Jira (bloqueia declarações `DOCTYPE`/`ENTITY` por segurança), convertendo HTML em Markdown limpo e capturando custom fields cujo nome contenha *Critérios de Aceite* ou *Especificação Técnica*.
- **`.txt` / `.md`**: leitura em UTF-8 com fallback `cp1252`, limpeza de Jira Wiki Markup (`h1..h6`, `{code}`, `{noformat}`, `[texto|url]`, listas `* `) e extração determinística (`0` tokens) de metadados (`Chave:`, `Título:`, `Tipo:`, `Prioridade:`, `Relator:`, `Labels:`, `Componentes:`) e seções (`Descrição`, `Critérios de Aceite`, `Regras de Negócio`, `Fora de Escopo`, `Requisitos Não Funcionais`, `Especificação Técnica`, `Comentários`).
- **`--parse-text`**: se o `.txt`/`.md` for um copia-e-cola desestruturado da tela do Jira sem seções claras, aciona uma chamada leve de normalização estruturada sem inventar regras.
- **Alertas automáticos (`detect_demand_warnings`):** avisa antes da execução se houver anexos (`contrato.yaml`, `!tela.png!`), menções a screenshots/prints ou links externos (`atlassian.net/wiki`, `confluence`, `figma.com`, `sharepoint`, `docs.google`).

### 7.2 Fast-Track para Demandas Já Definidas por Humanos
- **`--skip-po`:** converte `acceptance_criteria` (ou seção explícita `Critérios de aceite:` / `AC-1:` na descrição) diretamente para `RefinedStory` com `open_questions: []`, registrando status `skipped` e economizando 100% dos tokens/tempo do `POAgent`. Exige ao menos 1 critério identificável.
- **`--tech-spec <arquivo.md|json>` + `--tech-lead-mode align`:** fornece a arquitetura definida pelo Tech Lead humano como diretriz vinculante (`HumanTechSpec` ou Markdown). O `TechLeadAgent` consulta o RAG para confirmar classes/caminhos reais e fatiar `DevTask`s sem contrariar as escolhas humanas.
- **`--tech-design <arquivo.json>` + `--tech-lead-mode skip`:** pula também o LLM do Tech Lead, valida o JSON com `validate_tech_design` contra o RAG e inicia os Devs diretamente.

---

## 8. Motor RAG Local (`tree-sitter-java` + SQLite FTS5) e Roteamento Multi-Repo

Localizado em [`src/squad/rag/`](../src/squad/rag):

### 8.1 Camadas de Conhecimento (`<repo>/.squad/`)
- **L0 — Repo Map (`repomap.py`):** pacotes, estereótipos (`controller`, `advice`, `service`, `repository`, `entity`, `record`, `config`), endpoints HTTP e assinaturas públicas.
- **L1 — Chunks AST & BM25 (`java_parser.py` + `store.py`):** classes e métodos completos (até `4_000` chars/chunk) indexados em SQLite FTS5 com tokenizador `split_terms` que decompõe `camelCase` e `snake_case`.
- **L2 — Perfil Arquitetural (`PROJECT_PROFILE.md`):** stack Maven/Gradle, versão Spring Boot/Java, dependências, padrões (`ProblemDetail`, `record`, `Pageable`, `@Transactional`, Flyway) e frameworks de teste (`@WebMvcTest`, `@DataJpaTest`, `@SpringBootTest`, `@MockitoBean`, `Testcontainers`, `WireMock`, etc.).
- **L3 — Grafo de Impacto (`edges` + `store.impact`):** fechamento transitivo reverso para identificar quais Controllers/Services/Testes são impactados ao editar um componente.
- **L4 & L5 — Memória Evolutiva (`KNOWLEDGE_BASE.md` + `curator.py`):** após o aceite do PO, grava resumo, endpoints, componentes, ADRs, lições de QA e *Golden Example* como memória (`kind='memory'`). A leitura (`read_knowledge_summary`) realiza **corte semântico por blocos completos `## Demanda ...`** do mais recente ao mais antigo (removendo o bloco ```` ```java ```` antes de truncar se uma única demanda exceder `max_chars`, preservando metadados L2/L4/L5 e evitando *context rot*). Em demandas similares futuras, `context.py` reduz pela metade a carga de chunks brutos (`effective_k = k // 2`).

### 8.2 Orçamentos de Contexto RAG por Agente
- **`POAgent`:** apenas endpoints publicados e resumo da `KNOWLEDGE_BASE.md` (`max_chars=1200`), **sem expor código-fonte Java**.
- **`TechLeadAgent`:** `context_chars = 12_000` (inclui `include_tests=True` para detectar classes `*Test.java` no grafo de impacto).
- **`DevAgent`:** `context_chars = 40_000` (até `10` arquivos relevantes; arquivos em `files_hint` são enviados integralmente; secundários grandes usam `_ast_excerpt_for_java`).
- **`QATesterAgent`:** `context_chars = 36_000` (prioriza arquivos alterados pelos Devs + resultado real de `mvn test`).

### 8.3 Roteamento Multi-Repo Determinístico (`squad workspace`)
Em [`workspace.py`](../src/squad/rag/workspace.py), `route_demand` descobre quais repositórios do catálogo `.squad/workspace.json` são afetados com **0 tokens**, somando 5 sinais (`min_score = 2.0`):
1. Match exato de `labels`/componentes com `tags` ou nome do projeto (`+10.0` por hit);
2. Menção ao path base do endpoint da API na descrição (`+8.0`);
3. Menção ao nome/tag do serviço no texto (`+5.0`);
4. Menção a entidades/classes/services do domínio (`+3.0` por símbolo);
5. Busca BM25 no `index.db` do projeto (`+1.5` por hit, máx. `+4.0`).

Se múltiplos projetos forem atingidos, `run-workflow` e `run-demand` executam o fluxo em cada repositório compatível.

---

## 9. Dashboard Live no Terminal, `live_status.json` e Relatórios

### 9.1 Monitoramento em Tempo Real ([`events.py`](../src/squad/core/events.py) e [`dashboard.py`](../src/squad/cli/dashboard.py))
- **`TerminalDashboard` (`rich.Live`):** ativado por padrão em `run-workflow`, `run-demand`, `run-dev` e `run-qa` quando há TTY interativo (`--no-dashboard` usa log linear `PlainProgressReporter`). Exibe progresso geral ponderado por etapa, pipeline macro (`PO → Tech Lead → QA Explorer → Devs X/Y → TL Review → QA Tester → PO Aceite → RAG`), onda atual, progresso individual de cada agente/task Dev, tokens e feed de eventos.
- **Suspensão automática nos prompts:** quando `CLIApprover` solicita `[a]provar / [e]ditar / [r]ejeitar`, `ask_git_strategy`, `review_report` ou `resolve_impediment`, o `ProgressTracker.suspend_display` pausa o `rich.Live`, muda o status para `waiting_human` e retoma automaticamente após a resposta.
- **Monitoramento em janela separada (`squad watch`):** cada execução grava atomicamente `<repo>/.squad/demands/<KEY>/live_status.json`, permitindo acompanhar em outro terminal com `uv run squad watch <KEY>` (ou `squad watch <KEY> --once` para snapshot único).

### 9.2 Relatórios Gerados ([`report.py`](../src/squad/workflow/report.py))
- **Por agente (dentro de `<repo>/.squad/demands/<KEY>/`):**
  - `01_PO_REFINEMENT_REPORT.md` (opcionalmente revisável antes do Tech Lead via `--review-po`);
  - `02_TECH_DESIGN_REPORT.md` (contrato, tarefas, alertas de validação e suposições);
  - `03_TECH_REVIEW_REPORT.md` (achados de Code Review arquitetural/OWASP/JPA/concorrência);
  - `06_PO_ACCEPTANCE_REPORT.md` (auditoria dos ACs e Release Notes).
- **Consolidado (`RELATORIO_ENTREGA.md` + Resumo no Terminal):** KPIs, diagramas Mermaid (fluxo real, arquitetura, sequência), gráficos `xychart-beta` de tokens e tempo, **Custo Estimado / Real (FinOps em USD)**, comparativo **Antes vs. Depois** (diff unificado + código anterior e novo), insights automáticos de performance, resumo de segurança (`security_audit.jsonl`), commits, PR URL e diagnóstico acionável caso algum agente bloqueie ou falhe.

---

## 10. Governança Git: Git Flow, Trunk-Based, Worktrees e Pull Request

Gerenciada por [`GitFlowManager`](../src/squad/core/gitflow.py) e pela skill [`skills/gitflow/SKILL.md`](../skills/gitflow/SKILL.md):

1. **Detecção da Estratégia:** se `develop` existir (local ou `origin/develop`), usa **Git Flow** automaticamente (`base_branch = develop`). Caso contrário, pergunta **uma única vez** ao humano (`[g]itflow` vs `[t]runk-based`) e persiste em `<repo>/.squad/git_strategy.json`.
2. **Branch da Demanda:** `feature/<KEY>-<slug>`, `bugfix/<KEY>-<slug>` (quando `issue_type` é Bug) ou `hotfix/<KEY>-<slug>` (Hotfix / Bug `Highest`/`Critical`, sempre a partir de `main`/`master`).
3. **Execução Paralela Segura em Worktrees e Regressão Integral Final:** cada tarefa `TASK-N` em `execute_dev_waves` executa em sua própria worktree `.squad/worktrees/<KEY>/<task>` e branch `task/<KEY>/<task>`. Ao concluir com `mvn -B test` verde, faz merge `--no-ff` para a branch da demanda (reconciliando conflito 1x automaticamente se ocorrer), executa build integrado quando múltiplas tarefas paralelas são mergeadas na mesma onda e garante **regressão integral obrigatória** (`mvn -B test`) ao final de todas as ondas (inclusive em retomadas ou ondas sequenciais posteriores).
4. **Commits Atômicos:** Conventional Commits `feat(<KEY>): [TASK-N] ...` e `fix(<KEY>): [BUGFIX-N] ...`.
5. **Pull Request sem Merge Automático:** após `po-acceptor`, gera `PULL_REQUEST.md`, realiza `git push -u origin <branch>` (se houver remote `origin`), tenta `gh pr create` e gera a URL de abertura de PR (suporta GitHub, GitLab, Bitbucket e Azure DevOps).
6. **Proteção de Workspace:** mantém `<repo>/.squad/.gitignore` com `*` para não vazar `index.db`, `worktrees/` ou artefatos temporários nos commits da API.

---

## 11. Referência Completa da CLI (`squad`) — Todos os Comandos e Opções

Todos os comandos abaixo podem ser executados com `uv run squad <comando>` a partir da raiz do projeto `Agentes` (ou diretamente `squad <comando>` se instalado via `uv tool install --editable .`).

### 11.1 Orquestração Completa e Por Etapas

#### `squad run-workflow <demand_file>`
Executa o ciclo completo da Squad: `PO → Tech Lead → [Devs ‖ QA Explorer] → Tech Lead Review → QA Tester (loop c/ Dev) → PO Aceite → PR + RAG`.
- **Argumento obrigatório:** `demand_file` — caminho para arquivo `.json`, `.txt`, `.md` ou `.xml`.
- **Opções:**
  - `--repo <dir>`: repositório Java alvo (se omitido, descobre automaticamente via `squad workspace`).
  - `--model <str>`: modelo LLM (ex.: `gemini-3.8-flash-medium` no `agy`, `sonnet` ou `opus` no `claude`).
  - `--provider <auto|agy|claude>`: provedor CLI (padrão `auto`).
  - `--effort <low|medium|high>`: nível de raciocínio/esforço do LLM (sobrescreve `SQUAD_EFFORT`).
  - `--profile <eco|balanced|quality>`: perfil de roteamento de modelos por papel (sobrescreve `SQUAD_PROFILE`).
  - `--cache / --no-cache`: habilita/desabilita cache local persistente SQLite (`~/.squad/llm_cache.db`; padrão `--cache`).
  - `--no-resume`: ignora checkpoints salvos e executa do zero.
  - `--no-build`: desabilita execução do `mvn -B test` nos agentes Dev e QA Tester.
  - `--targeted-tests / --full-tests`: executa testes Maven direcionados (`-Dtest=<classes impactadas>`) por tarefa Dev e suíte integral no fechamento das ondas (padrão `--targeted-tests`).
  - `--allow-build-edits`: autoriza explicitamente alterações em `pom.xml`, `build.gradle*` e `application*.yml` pelos Devs.
  - `--sandbox-docker <imagem>`: executa `mvn test` em container Docker efêmero isolado (`--network none --cap-drop ALL --security-opt no-new-privileges`).
  - `--review-po / --no-review-po`: exige aprovação humana explícita de `01_PO_REFINEMENT_REPORT.md` antes de seguir para o Tech Lead (padrão `--no-review-po`).
  - `--skip-po`: pula o agente PO e converte os critérios humanos diretamente para `RefinedStory` com `0` tokens.
  - `--parse-text`: ativa normalização leve via LLM caso o `.txt`/`.md` seja um copia-e-cola desestruturado do Jira.
  - `--tech-spec <arquivo.md|json>`: fornece especificação técnica do Tech Lead humano (ativa automaticamente `--tech-lead-mode align` se o modo estiver no padrão).
  - `--tech-lead-mode <design|align|skip>`: define se o Tech Lead cria arquitetura (`design`), apenas valida no RAG e fatia tarefas seguindo a spec humana (`align`), ou é pulado (`skip`).
  - `--tech-design <arquivo.json>`: fornece um `TechDesign` JSON pronto (usado com `--tech-lead-mode skip`).
  - `--tech-review / --no-tech-review`: ativa ou desativa o Code Review arquitetural do Tech Lead pós-Devs (padrão `--tech-review`).
  - `--dashboard / --no-dashboard`: exibe Dashboard Live (`rich.Live`) ou log linear no terminal (padrão `--dashboard`).
  - `--json`: suprime dashboard/resumo e imprime apenas o JSON final `SquadWorkflowResult`.
  - `--telegram / --no-telegram`: espelha o dashboard live e os gates humanos no Telegram de forma opcional e fail-safe.
  - `--remote-only`: aguarda aprovações prioritariamente pelo Telegram (com fallback automático para terminal se o canal falhar).
  - `--max-tokens <int>`: circuit breaker FinOps de tokens do workflow (padrão `1500000`; `0` = ilimitado; sobrescreve `SQUAD_MAX_TOKENS`).
  - `--max-cost-usd <float>`: circuit breaker FinOps de custo USD do workflow (padrão `5.00`; `0` = ilimitado; sobrescreve `SQUAD_MAX_COST_USD`).

#### `squad run-demand <demand_file>`
Executa apenas a fase de refinamento (`PO → Tech Lead`), gerando `01_refined_story.json`, `02_tech_design.json` e seus respectivos relatórios Markdown.
- **Opções:** `--repo`, `--model`, `--provider`, `--review-po / --no-review-po`, `--skip-po`, `--parse-text`, `--tech-spec`, `--tech-lead-mode`, `--tech-design`, `--dashboard / --no-dashboard`, `--telegram / --no-telegram`, `--remote-only`.

#### `squad run-dev <demand_key>`
Executa apenas os agentes Dev sobre uma demanda que já possui `01_refined_story.json` e `02_tech_design.json`.
- **Argumento obrigatório:** `demand_key` (ex.: `CLI-30`).
- **Opções:** `--repo`, `--task <TASK-ID>` (roda só uma tarefa específica), `--model`, `--provider`, `--no-build`, `--dashboard / --no-dashboard`, `--telegram / --no-telegram`, `--remote-only`.

#### `squad run-qa <demand_key>`
Executa `QA Explorer → QA Tester → PO Acceptor` para uma demanda já implementada.
- **Argumento obrigatório:** `demand_key`.
- **Opções:** `--repo`, `--explore-only` (roda apenas o `QAExplorerAgent`), `--model`, `--provider`, `--no-build`, `--dashboard / --no-dashboard`, `--telegram / --no-telegram`, `--remote-only`.

#### `squad run-tech-review <demand_key>`
Executa isoladamente o Code Review arquitetural do Tech Lead (`03_tech_review.json` e `03_TECH_REVIEW_REPORT.md`) sobre as entregas `03_dev-*.json` existentes.
- **Opções:** `--repo`, `--model`, `--provider`.

---

### 11.2 Ingestão, Resposta a Pendências e Execução Avulsa

#### `squad parse-demand <demand_file>`
Converte uma história exportada do Jira (`.txt`, `.md`, `.xml` ou `.json`) para o JSON normalizado `Demand`, exibindo eventuais avisos de anexos/links sem gastar tokens (a menos que `--parse-text` seja usado).
- **Opções:** `--output / -o <arquivo.json>` (salva em arquivo em vez de imprimir no terminal), `--parse-text`, `--model`, `--provider`.

#### `squad answer <demand_key> [answer]`
Lista ou responde `open_questions` registradas pelo PO (ou impedimentos pendentes) no checkpoint da demanda, atualizando `01_refined_story.json`, regenerando `01_PO_REFINEMENT_REPORT.md` e limpando bloqueios para retomada via `run-workflow`.
- **Opções:** `--question / -q <N>` (responde apenas à pergunta `N`; se omitido, aplica a resposta a todas), `--repo`.
- *(Se `answer` for omitido, apenas lista as perguntas em aberto.)*

#### `squad resolve <demand_key> [resolution]`
Registra a decisão humana para um impedimento escalado (`impediments/pending_human.json`), permitindo retomar com `squad run-workflow` para o PO revisar a história e reiniciar o ciclo.
- **Opções:** `--repo`.

#### `squad list-agents` e `squad run-agent <agent> --input <json>`
- `squad list-agents`: lista todos os papéis registrados (`hello`, `po`, `tech-lead`, `dev`, `qa-explorer`, `qa-tester`, `po-acceptor`).
- `squad run-agent <agent> -i <arquivo.json> [--model ...] [--provider ...] [--effort ...] [--profile ...] [--cache/--no-cache] [--max-tokens 300000] [--max-cost-usd 1.50]`: executa um único agente isoladamente no terminal (readiness → apresentação → aprovação → execução) com circuit breaker FinOps próprio (padrão `300.000` tokens / `USD 1.50`; `0` = ilimitado).

---

### 11.3 Monitoramento, Relatórios e Aprendizado

#### `squad watch <demand_key>`
Acompanha em tempo real o arquivo `live_status.json` de uma demanda em execução a partir de outro terminal.
- **Opções:** `--repo`, `--interval / -n <segundos>` (padrão `0.5`), `--once` (imprime o snapshot atual do dashboard e encerra).

#### `squad report <demand_key>`
Gera e exibe o resumo no terminal + `RELATORIO_ENTREGA.md` de uma demanda concluída ou interrompida.
- **Opções:** `--repo`, `--markdown / -m` (imprime o conteúdo integral do `RELATORIO_ENTREGA.md` no terminal).

#### `squad learn <demand_key>`
Consolida manualmente o aprendizado (`L2/L4/L5`) de uma demanda já aprovada pelo PO em `<repo>/.squad/KNOWLEDGE_BASE.md` e reindexa o `index.db` (o `run-workflow` já faz isso automaticamente ao final).
- **Opções:** `--repo`.

---

### 11.4 RAG e Análise Estática (`0` Tokens de LLM)

| Comando | Para que serve | Opções |
| :--- | :--- | :--- |
| **`squad index <repo>`** | Indexa incrementalmente o repositório (AST + SHA-1) e grava `index.db` + `PROJECT_PROFILE.md`. | — |
| **`squad profile <repo>`** | Imprime stack, camadas, endpoints, convenções e estratégia de testes detectados. | — |
| **`squad map <repo>`** | Imprime o Repo Map compacto (pacotes, estereótipos, endpoints e assinaturas). | `--max-chars` (padrão `6000`) |
| **`squad search <repo> "<query>"`** | Busca léxica BM25 sobre símbolos/métodos com decomposição `camelCase`/`snake_case`. | `-k` (padrão `5`), `--full` (mostra corpo) |
| **`squad impact <repo> <symbol>`** | Calcula quem depende direta ou indiretamente da classe/interface informada. | `--depth` (padrão `3`) |

---

### 11.5 Catálogo Multi-Repo (`squad workspace ...`)

| Subcomando | Para que serve | Exemplo |
| :--- | :--- | :--- |
| **`workspace scan <root>`** | Varre recursivamente um diretório raiz ou monorepo, detecta APIs Maven/Gradle com `src/main/java` e indexa todas no catálogo. | `uv run squad workspace scan ~/dev/apis` |
| **`workspace add <repo>`** | Registra manualmente um repositório avulso com tags opcionais de negócio/Jira. | `uv run squad workspace add ~/clientes-api --tag clientes` |
| **`workspace remove <nome_ou_path>`** | Remove um projeto do catálogo `.squad/workspace.json`. | `uv run squad workspace remove clientes-api` |
| **`workspace list`** | Lista repositórios cadastrados, status (`ATIVO`/`INATIVO`), tags, entidades e endpoints. | `uv run squad workspace list` |
| **`workspace route <demand_file>`** | Simula o roteamento de um arquivo `.json`, `.txt`, `.md` ou `.xml` mostrando score e motivos sem gastar tokens. | `uv run squad workspace route PROJ-123.txt` |

---

### 11.6 Gerenciamento da Biblioteca de Skills (`squad skills ...`)

| Subcomando | Para que serve | Exemplo |
| :--- | :--- | :--- |
| **`skills list`** | Lista todas as skills instaladas em `skills/` com estimativa de tamanho em tokens. | `uv run squad skills list` |
| **`skills show <nome>`** | Exibe o conteúdo completo (`SKILL.md`) de uma skill. | `uv run squad skills show java-modern-concurrency` |
| **`skills import <caminho>`** | Importa uma skill externa (pasta com `SKILL.md` ou arquivo `.md`) para `skills/` (`--force` para sobrescrever). | `uv run squad skills import ~/.gemini/skills/minha-skill` |
| **`skills new <nome>`** | Cria um novo diretório de skill em `skills/<nome>/SKILL.md` a partir do template oficial. | `uv run squad skills new padroes-empresa` |

---

### 11.7 Canal Remoto Fail-Safe via Telegram (`squad telegram ...`)

Permite acompanhar o dashboard ao vivo e aprovar/editar/rejeitar gates humanos, escolher Git Flow/Trunk-Based ou resolver impedimentos diretamente pelo celular, usando exclusivamente HTTPS outbound (`getUpdates` long-polling em stdlib `urllib.request`, 100% gratuito e sem necessidade de túnel ou porta aberta). Caso a rede corporativa bloqueie `api.telegram.org`, a execução segue normalmente pelo terminal sem falha nem interrupção. Por segurança, código-fonte Java não é enviado para o chat (apenas progresso, IDs de tarefas, metadados e URL do PR) e mensagens fora do `chat_id` configurado são ignoradas.

| Subcomando | Para que serve | Exemplo |
| :--- | :--- | :--- |
| **`telegram chat-id`** | Descobre seu `chat_id` após enviar uma mensagem ao bot e opcionalmente grava `~/.squad/telegram.yaml`. | `uv run squad telegram chat-id --token <TOKEN> --save` |
| **`telegram check`** | Valida token, `chat_id` e conectividade HTTPS/proxy com `api.telegram.org`. | `uv run squad telegram check` |
| **`telegram test`** | Envia um card de dashboard de teste para o chat configurado. | `uv run squad telegram test` |
| **`telegram enable`** | Ativa o envio automático (`enabled: true`) em futuras execuções sem precisar passar `--telegram`. | `uv run squad telegram enable` |
| **`telegram disable`** | Desativa o envio automático mantendo token/`chat_id` salvos. | `uv run squad telegram disable` |

Comandos disponíveis no chat durante uma execução ativa: `/status`, `/tasks`, `/logs`, `/ajuda`, `/a` (aprovar gate aberto), `/e <instrução>` (editar), `/r <motivo>` (rejeitar), `g`/`t` (Git Flow ou Trunk-Based) e `/resolver <decisão>` (impedimentos).

---

### 11.8 Bateria de AI Evals e Detecção de Regressões (`squad eval ...`)

Permite rodar demandas *golden* definidas em [`evals/suite.yaml`](../evals/suite.yaml) sobre uma **cópia isolada temporária** do repositório Java de referência (sem sujar o repositório real), medindo `pass@1`, tokens totais/thinking/cache, tempo, ondas Dev, ciclos QA e presença de endpoints esperados:

| Subcomando | Para que serve | Exemplo |
| :--- | :--- | :--- |
| **`eval list`** | Lista os casos da suíte YAML com tags, budgets de tokens e limites de ondas/tempo. | `uv run squad eval list` |
| **`eval run`** | Executa os casos (filtráveis por `--case` ou `--tag`) em cópia isolada, gera `.json`/`.md` em `.squad/evals/` e compara com `--baseline` se informado. Suporta `--profile` e `--cache/--no-cache` (padrão: `--no-cache` para medição real). | `uv run squad eval run --repo ~/clientes-api --tag smoke --profile eco` |
| **`eval compare <base.json> <cur.json>`** | Compara dois runs salvos (`0` tokens), destacando deltas e falhando (exit `1`) se houver regressão (`PASS -> FAIL` ou alta > 20% em tokens). | `uv run squad eval compare .squad/evals/base.json .squad/evals/cur.json` |

---

### 11.9 Roteamento de Modelos (`squad models ...`), Cache Persistente (`squad cache ...`) e FinOps (`budget.py`)

Implementado em [`routing.py`](../src/squad/core/routing.py), [`cache.py`](../src/squad/core/cache.py) e [`budget.py`](../src/squad/core/budget.py), cada agente declara seu **tier semântico** em `agent.yaml` (`fast`, `balanced` ou `reasoning`) e `readiness_tier: fast`:

- **Precedência de resolução:** `--model`/`--effort` da CLI `>` override por papel em `~/.squad/models.yaml` `>` override no `agent.yaml` `>` mapa do provedor em `~/.squad/models.yaml` `>` defaults internos (`claude`: `haiku/low`, `sonnet/medium`, `opus/high`; `agy`: modelo padrão da sessão calibrado em `low`/`low`/`medium`, reservando `high` para `--profile quality`).
- **Perfis (`--profile` ou `SQUAD_PROFILE`):** `eco` (menor custo/esforço `low`), `balanced` (padrão) e `quality` (eleva tiers principais para `reasoning`/`high`, mantendo `readiness` enxuto).
- **Escalonamento unificado no último retry:** gerenciado centralmente pelo *Template Method* em `BaseAgent.execute` e `run_structured_task` (incluindo invalidação de `session_id` quando a rota muda). Ativo por padrão no `dev` (`escalate_tier_on_retry: true`) e suportado em qualquer agente (`tech-lead`, `qa-tester`, etc.).
- **Circuit Breaker FinOps em Runtime (`BudgetGuard`):**
  - Compartilhado de forma *thread-safe* entre todos os agentes e ondas paralelas do workflow;
  - Verifica o teto **antes** de cada chamada LLM (`check_before_call`): preserva uma resposta já paga caso conclua a etapa, mas dispara `BudgetExceededError` (não retriable) antes de qualquer novo retry ou próximo agente;
  - **Tetos padrão:** `1.500.000` tokens e `USD 5.00` em `run-workflow`; `300.000` tokens e `USD 1.50` em `run-agent` (precedência: flag CLI `>` `SQUAD_MAX_TOKENS`/`SQUAD_MAX_COST_USD` `>` padrão; passar `0` desativa o teto);
  - **Estimativa de custo fallback (`estimate_cost_usd`):** quando o provedor não informa `cost_usd` (ex.: `AntigravityProvider`), `call_llm` calcula o custo estimado considerando desconto de `cache_read_tokens` (mantendo `0.0` em *cache hits* locais e preservando valores reais do `ClaudeCodeProvider`).
- **Cache em 3 níveis:**
  1. **Prefix Caching automático:** prompts posicionam blocos estáticos (`system_prompt`, RAG e JSON Schema) antes da entrada dinâmica.
  2. **Sessões persistentes de retry:** tentativas de correção reutilizam `--conversation <id>` (`agy`) ou `--resume <id>` (`claude`) enviando apenas o delta do erro (com fallback automático stateless se a sessão expirar ou se o tier escalar).
  3. **Cache local SQLite (`~/.squad/llm_cache.db`):** indexado por `SHA-256(provider, model, effort, repo_fingerprint, system, prompt)` com TTL configurável (`SQUAD_CACHE_TTL_HOURS`, padrão `24h`) e invalidação automática sempre que qualquer arquivo indexado do repositório mudar. Ativo por padrão em `run-*` (`--cache/--no-cache`) e desativado por padrão em `eval run`.

| Subcomando | Para que serve | Exemplo |
| :--- | :--- | :--- |
| **`models show`** | Exibe a matriz efetiva de `(papel, etapa, tier, modelo, effort, origem)` para o provedor e perfil escolhidos. | `uv run squad models show --provider claude --profile eco` |
| **`models init`** | Gera o arquivo modelo `~/.squad/models.yaml` para customização de tiers e overrides por papel (`--force` para sobrescrever). | `uv run squad models init` |
| **`cache stats`** | Exibe quantidade de entradas, hits, tokens economizados, tamanho em disco e TTL do cache SQLite. | `uv run squad cache stats` |
| **`cache clear`** | Remove todas as entradas armazenadas no cache local persistente. | `uv run squad cache clear` |

---

### 11.10 Segurança de Execução, Segredos e Sandbox (`src/squad/core/security.py`)

Controles determinísticos (`0` tokens) ativos por padrão em todo o pipeline:

- **Política de Arquivos (`validate_file_access`):**
  - **Denylist inviolável:** bloqueia qualquer criação/edição/remoção em `.git/`, `.squad/`, `.github/`, `.gitlab/`, `.mvn/`, `mvnw*`, `gradlew*`, `Dockerfile*`, `docker-compose*`, `.env*`, `*.key`, `*.pem`, `*.p12`, `*.jks` e bloqueia escrita através de *symlinks*.
  - **Proteção de Build/Configuração:** `pom.xml`, `build.gradle*` e `src/main/resources/application*.{yml,yaml,properties}` são bloqueados para `DevAgent` por padrão, exigindo autorização explícita via **`--allow-build-edits`**.
  - **Escopo estrito de QA:** `QATesterAgent` valida `Path.resolve().is_relative_to(repo / "src/test")`, impedindo *path traversal* relativo (`src/test/../../src/main/...`).
- **Proteção contra Vazamento de Segredos (`redact_secrets` / `find_secrets`):**
  - `DevAgent` e `QATesterAgent` bloqueiam mudanças contendo segredos *hardcoded* (AWS keys, tokens GitHub/GitLab/Telegram, chaves API, JWTs, chaves privadas, senhas literais; placeholders `${...}` continuam liberados).
  - `indexer.py` ignora `.env*`, `application-prod*`, `application-secret*`, `application-local*`, `*.key`/`*.pem` e aplica *redaction* em configs/docs antes de persistir no `.squad/index.db` (`chmod 0o600`).
  - `curator.py` aplica *redaction* antes de gravar em `KNOWLEDGE_BASE.md`; `BuildRunner` aplica *redaction* na saída do Maven; `gitflow.py` remove `user:pass@` de `remote_url` ao montar `pr_url`; `remote.py` mascara `bot_token` em erros de rede e suporta `allowed_user_ids` (`SQUAD_TELEGRAM_ALLOWED_USER_IDS`).
- **Isolamento do Subprocesso Maven (`BuildRunner`):**
  - Executa `mvn -B test` com **allowlist mínima de variáveis de ambiente** (remove `AWS_*`, `GITHUB_TOKEN`, `SQUAD_TELEGRAM_*`, `OPENAI_API_KEY`, etc. do ambiente filho) e validação estrita de `-Dtest=...` e `demand.key`.
  - Suporta **`--sandbox-docker <imagem>`** (ex.: `--sandbox-docker maven:3.9-eclipse-temurin-21`) para rodar `mvn` em container efêmero com `--network none --cap-drop ALL --security-opt no-new-privileges`.
- **SAST Determinístico Pré-Commit (`scan_changes_sast`, 0 tokens):**
  - Roda sobre as alterações do `DevAgent` e `QATesterAgent` **antes** do `mvn test` e do `git commit`: bloqueia `Runtime.getRuntime().exec`, `ProcessBuilder`, `ScriptEngineManager`, `ObjectInputStream`, desabilitação de TLS (`TrustAll`/`HostnameVerifier`) e concatenação SQL direta em produção; registra alertas (`warning`) para `@CrossOrigin("*")`, `.csrf(...disable())` e novas dependências/plugins em `pom.xml`/`build.gradle`.
- **Defesa contra Prompt Injection e DoS de Intake:**
  - Dados externos (demandas Jira, comentários, RAG e código-fonte) são envolvidos em delimitadores `<untrusted_data_<sha256>>` (determinísticos para preservar *Prefix Caching* e Cache SQLite, mas imunes a fechamento forjado) com escape de tags de controle (`</instrucoes_do_sistema>`, `<system>`, `</lembrete_final>`) em **todas** as etapas do agente (`check_readiness`, `present`, `build_task_prompt`, `run_structured_task`, sanitização de `feedback` do aprovador e antes de gravar em `KNOWLEDGE_BASE.md`).
  - Arquivos de entrada (`.json`, `.xml`, `.txt`, `.md`, `--tech-spec`, `--tech-design`) respeitam limite máximo de `2 MB` (`MAX_INTAKE_FILE_BYTES`).
  - *Nota operacional:* o `ClaudeCodeProvider` trafega prompts via `stdin` (sem expor código em `argv`/`ps aux`); em hosts multiusuário onde a visibilidade de `argv` for sensível, prefira `--provider claude` ou execute em container isolado.
- **Trilha de Auditoria Imutável (`security_audit.jsonl`):**
  - Gravada em `<repo>/.squad/demands/<KEY>/security_audit.jsonl` (`chmod 0o600`, append-only, com *redaction* automático) registrando `workflow_start` (com limites FinOps), bloqueios de segurança (`dev_security_block`, `qa_security_block`), acionamentos do circuit breaker FinOps (`budget_exceeded`), alertas SAST (`sast_warning`), commits com SHA-256 dos arquivos alterados (`dev_commit`) e criação de PR (`pr_created`), com resumo automático na seção **9. Segurança & Conformidade** do `RELATORIO_ENTREGA.md`.

---

## 12. Biblioteca de Skills (`skills/`), Regras e Extensibilidade

### 12.1 Skills Incluídas na Biblioteca (16 Skills)

| Skill | Foco Principal | Papel Principal / Modo Típico |
| :--- | :--- | :--- |
| `user-story-writing` | Escrita de User Stories (persona, necessidade, valor) | `po` (`always`) |
| `acceptance-criteria` | Critérios testáveis Gherkin (Dado/Quando/Então), erros, limites e idempotência | `po`, `qa-explorer`, `po-acceptor` (`always`) |
| `api-product-discovery` | Slicing INVEST, checagem contra catálogo REST e separação `[Negócio]` vs `[Técnico]` | `po` (`always`) |
| `release-notes-authoring` | Auditoria cruzada `AC-1..N` vs QA/contrato e Release Notes para integradores | `po-acceptor` (`always`) |
| `api-design-and-code-reviewer` | Design RESTful, contratos HTTP, status e auditoria (*The Design of Web APIs*) | `tech-lead` (`always`), `dev` (`index`) |
| `impact-analysis` | Avaliação de impacto via grafo RAG e retrocompatibilidade | `tech-lead` (`always`) |
| `adr-writing` | Registro conciso de Architecture Decision Records | `tech-lead` (`always`) |
| `api-security-owasp` | OWASP API Top 10 (BOLA/IDOR, Mass Assignment, Bean Validation, limites, `ProblemDetail`) | `tech-lead` (`always`) |
| `database-migration-and-jpa` | Flyway retrocompatível, índices, prevenção de N+1 e escopo `@Transactional` | `tech-lead` (`trigger`) |
| `resilience-and-observability` | Timeouts, retries seguros, `correlationId` e proteção contra PII em logs | `tech-lead` (`trigger`) |
| `java-design-patterns-reviewer` | Padrões OO e refatoração (*Head First Design Patterns 2nd Ed.*) | `tech-lead`, `dev` (`trigger`) |
| `java-modern-concurrency` | JDK 21 / Project Loom: Virtual Threads, `StructuredTaskScope`, `ScopedValue`, anti-pinning e `Semaphore` | `tech-lead`, `dev` (`trigger`) |
| `spring-boot-4-dev` | Java 21 + Spring Boot 4 / Framework 7 (`@MockitoBean`, `@WebMvcTest`, `ProblemDetail`) | `dev`, `qa-tester` (`always`) |
| `gitflow` | Convenções Git Flow / Trunk-Based, branches e Conventional Commits | `dev` (`always`) |
| `api-test-design` | Particionamento de equivalência, valores limite, contrato e segurança | `qa-explorer` (`always`) |
| `bug-report` | Auditoria objetiva de cenários e registro reproduzível de defeitos | `qa-tester` (`always`) |

### 12.2 Como Personalizar para Padrões da Empresa
1. **Adicionar regras corporativas:** crie uma skill com `uv run squad skills new empresa-padroes` (ex.: libs internas de autenticação JWT, envelope de erro, observabilidade, Flyway) e vincule em `src/squad/agents/<papel>/agent.yaml` usando:
   - `mode: always` (sempre no prompt — ideal para regras curtas e universais);
   - `mode: trigger` + `triggers: [...]` (só consome tokens quando a demanda cita palavras-chave relacionadas, evitando inflar prompts simples);
   - `mode: index` (injeta só nome e descrição curta de 1 linha).
2. **Ajustar comportamento inegociável:** edite `src/squad/agents/<papel>/rules.md` ou os checklists `readiness_checklist` / `definition_of_done` em `agent.yaml`.

---

## 13. Artefatos Gerados por Demanda, Variáveis de Ambiente e Suíte de Testes

### 13.1 Artefatos em `<repo>/.squad/`
Dentro do repositório alvo da API:
- `.squad/index.db` — banco SQLite (AST, grafo de impacto, endpoints, FTS5 e memórias).
- `.squad/PROJECT_PROFILE.md` — perfil arquitetural detectado pelo RAG.
- `.squad/KNOWLEDGE_BASE.md` — base histórica de aprendizado (`L2/L4/L5`) das demandas aceitas.
- `.squad/git_strategy.json` — estratégia escolhida (`gitflow` ou `trunk-based`).
- `.squad/demands/<KEY>/`:
  - `00_demand.json` — demanda normalizada de entrada;
  - `01_refined_story.json` e `01_PO_REFINEMENT_REPORT.md`;
  - `02_tech_design.json` e `02_TECH_DESIGN_REPORT.md`;
  - `03_dev-task-1.json` .. `N.json` (contendo `edits`/`content` materializado e commit hash) + `before/` (snapshots originais para diff);
  - `03_tech_review.json` e `03_TECH_REVIEW_REPORT.md`;
  - `04_test_plan.json`;
  - `05_qa_report.json`;
  - `06_po_acceptance.json` e `06_PO_ACCEPTANCE_REPORT.md`;
  - `live_status.json` — estado ao vivo usado pelo Dashboard e `squad watch`;
  - `workflow_status.json`, `PULL_REQUEST.md` e `RELATORIO_ENTREGA.md`.

### 13.2 Variáveis de Ambiente Suportadas

| Variável | Onde é lida | Finalidade |
| :--- | :--- | :--- |
| **`SQUAD_PROVIDER`** | [`llm.py`](../src/squad/core/llm.py#L450) | Define provedor padrão (`agy` ou `claude`) quando `--provider` está em `auto`. |
| **`SQUAD_EFFORT`** | [`llm.py`](../src/squad/core/llm.py#L451) | Define o nível padrão de esforço/raciocínio (`low`, `medium` ou `high`) quando `--effort` não é informado na CLI. |
| **`SQUAD_PROFILE`** | [`routing.py`](../src/squad/core/routing.py#L175) | Define o perfil padrão de roteamento (`eco`, `balanced` ou `quality`) quando `--profile` não é informado na CLI. |
| **`SQUAD_MAX_TOKENS`** | [`budget.py`](../src/squad/core/budget.py#L121) | Sobrescreve o teto padrão de tokens do circuit breaker FinOps (`0` = ilimitado). |
| **`SQUAD_MAX_COST_USD`** | [`budget.py`](../src/squad/core/budget.py#L127) | Sobrescreve o teto padrão de custo USD do circuit breaker FinOps (`0` = ilimitado). |
| **`SQUAD_DOMAIN_CONTEXT`** | [`config.py`](../src/squad/core/config.py#L152) | Sobrescreve o contexto de domínio padrão do `BaseAgent` quando não definido em `agent.yaml`. |
| **`SQUAD_MODELS_CONFIG`** | [`routing.py`](../src/squad/core/routing.py#L95) | Sobrescreve o caminho padrão `~/.squad/models.yaml`. |
| **`SQUAD_CACHE_DB`** | [`cache.py`](../src/squad/core/cache.py#L37) | Sobrescreve o caminho padrão do banco SQLite de cache (`~/.squad/llm_cache.db`). |
| **`SQUAD_CACHE_TTL_HOURS`** | [`cache.py`](../src/squad/core/cache.py#L42) | Define o TTL em horas das entradas do cache local (padrão: `24`). |
| **`SQUAD_WORKSPACE_FILE`** | [`workspace.py`](../src/squad/rag/workspace.py#L42) | Sobrescreve o caminho de `.squad/workspace.json` (útil para isolar catálogos por cliente/time ou em testes). |
| **`SQUAD_SKILLS_DIR`** | [`config.py`](../src/squad/core/config.py#L25) | Sobrescreve o diretório padrão da biblioteca `skills/`. |
| **`SQUAD_TELEGRAM_BOT_TOKEN`** | [`remote.py`](../src/squad/core/remote.py#L58) | Token do bot gerado no `@BotFather` (tem precedência sobre `~/.squad/telegram.yaml`). |
| **`SQUAD_TELEGRAM_CHAT_ID`** | [`remote.py`](../src/squad/core/remote.py#L60) | Chat ID único autorizado a consultar e aprovar gates pelo Telegram. |
| **`SQUAD_TELEGRAM_ALLOWED_USER_IDS`** | [`remote.py`](../src/squad/core/remote.py#L61) | Lista opcional separada por vírgula de `from.id` autorizados (essencial ao usar Telegram em grupos). |
| **`SQUAD_TELEGRAM_ENABLED`** | [`remote.py`](../src/squad/core/remote.py#L62) | Habilita (`1`/`true`) ou desabilita (`0`/`false`) o canal Telegram sem alterar o YAML. |
| **`SQUAD_TELEGRAM_CONFIG`** | [`remote.py`](../src/squad/core/remote.py#L42) | Sobrescreve o caminho padrão `~/.squad/telegram.yaml`. |
| **`PYTHONUTF8`** | Python runtime (Windows) | Recomendado `PYTHONUTF8=1` no Windows para evitar erros `cp1252` com saída do Maven/console. |

### 13.3 Suíte de Testes Automatizados

O projeto conta com **25 arquivos de teste (`195` testes no total)** em [`tests/`](../tests) cobrindo contratos, `BaseAgent` (*Template Method* `post_validate`, `domain_context` e defaults seguros), RAG/AST e corte semântico da `KNOWLEDGE_BASE.md`, workspace multi-repo, Git Flow/worktrees e regressão integral pós-ondas, escalonamento de impedimentos, evolução do PO/Tech Lead, relatórios, Dashboard Live + concorrência sem deadlock, `--skip-po` / `--tech-spec`, edição por patch/`TextEdit`, ingestão Jira (`.txt`/`.md`/`.xml`/`.json`), canal remoto Telegram fail-safe, pré-build único no `QATesterAgent`, testes Maven direcionados, framework de AI Evals, roteamento de modelos por papel (`ModelRouter`), Prefix Caching, sessões persistentes de retry, cache local SQLite (`LLMCache`), FinOps em runtime (`BudgetGuard` thread-safe e `estimate_cost_usd`) e testes adversariais completos de segurança (Fases S1 a S4: política de arquivos, redaction, sandbox, SAST pré-commit, anti-injection em todas as etapas e trilha `security_audit.jsonl`):

```bash
# Linux / macOS
uv run pytest -v

# Windows (filtrando os 3 testes que simulam `agy` via shebang POSIX bash)
uv run pytest -q -k "not (test_success_parses_response_and_usage or test_error_status_raises or test_hang_after_json_output_still_succeeds_quickly)"
```
