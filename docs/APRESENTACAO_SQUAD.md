---
marp: true
theme: default
paginate: true
---

# `squad`: Engenharia de Software Multi-Agente para APIs Java 21 + Spring Boot 4

**Arquitetura, Recursos, Ganhos para o Time e Guia Prático de Uso**

- **Público-alvo:** Desenvolvedores Java/Spring e Tech Leads
- **Escopo:** APIs REST **Java 21 + Spring Boot 4 (Spring Framework 7)** com **Maven / Gradle**
- **Modelo operacional:** Python CLI (`>= 3.11`), execução headless sobre `agy` (Antigravity CLI) ou `claude` (Claude Code CLI)

> **Nota do apresentador:** *O objetivo desta apresentação é mostrar o `squad` sem "mágica": explicar como ele separa responsabilidade entre papéis, por que usa análise estática AST + sandbox Maven antes de gerar um PR e onde ele gera ganho real no fluxo diário de Devs e Tech Leads.*

---

## 1. O Problema Real (Por que não basta "um prompt no chat"?)

Quando times tentam usar LLMs avulsos em APIs corporativas médias/grandes, cinco problemas aparecem rápido:

| Dor no Dia a Dia com LLM Avulso | Impacto para Devs e Tech Leads | Como o `squad` Resolve |
| :--- | :--- | :--- |
| **Prompt único sem contrato** | Alucina classes, esquece validações, mistura negócio com infra | Papéis separados (`PO`, `Tech Lead`, `Dev`, `QA`) com schemas Pydantic v2 |
| **Loop caro de tool-calling** | Agente lê dezenas de arquivos à toa e estoura tokens/tempo | Contexto RAG montado antes em Python (`0` tools em runtime) |
| **Reescrita de classes grandes** | Quebra formatação, apaga métodos existentes, gera diffs enormes | Edição cirúrgica (`edits` search/replace / diff unificado) em memória |
| **Código que não compila** | Devolve trabalho para o Dev corrigir sintaxe e testes quebrados | Sandbox obrigatório (`mvn -B test`) + snapshot + rollback automático |
| **PR sem rastreabilidade** | Code Review demorado, sem critério de aceite ou evidência | Relatórios (`PO`, `Tech Design`, `Tech Review`, `QA`), diff Antes/Depois e PR sem merge automático |

---

## 2. Finalidade do Agente (e o que ele NÃO faz)

### Para que existe o `squad`
- Acelerar **demandas bem delimitadas** em APIs Java (novos endpoints, regras de negócio, correções, cobertura de testes).
- Automatizar trabalho repetitivo garantindo **padrões arquiteturais**, **compilação verde** e **auditoria de cenários de teste**.
- Preservar conhecimento vivo do repositório em `.squad/KNOWLEDGE_BASE.md` e `.squad/PROJECT_PROFILE.md`.

### Limites e Segurança Operacional (O que ele NÃO faz)
- ❌ **Não substitui o Tech Lead:** oferece o modo `--skip-po --tech-spec` exatamente para **obedecer** às definições arquiteturais humanas.
- ❌ **Não adivinha regras ausentes:** se faltar critério ou houver ambiguidade crítica, **bloqueia no DoR** e abre `squad answer` / `squad resolve`.
- ❌ **Não faz merge automático:** cria apenas commits atômicos na branch da demanda e prepara o **Pull Request** para revisão humana final.
- ❌ **Não envia código-fonte para notificações remotas:** o canal Telegram opcional transmite apenas progresso e metadados.

---

## 3. Princípios Arquiteturais

1. **Contratos Tipados Ponta a Ponta ([`src/squad/models.py`](../src/squad/models.py)):**
   Toda transição entre agentes passa por modelos Pydantic v2 validados (`Demand` → `RefinedStory` → `TechDesign` → `DevOutput` → `TechReviewReport` → `TestPlan` → `QAReport` → `POAcceptance`).
2. **Provedores LLM *Single-Turn* ([`src/squad/core/llm.py`](../src/squad/core/llm.py)):**
   `AntigravityProvider` (`agy --mode plan`) e `ClaudeCodeProvider` (`claude --tools ""`) rodam sem ferramentas externas. Todo o código e contexto necessários são injetados deterministicamente pelo Python.
3. **Motor RAG Estático Local (`0` Tokens):**
   Parser AST real via **`tree-sitter-java`** + grafo de dependências + busca lexical **SQLite FTS5 BM25** com decomposição `camelCase`/`snake_case`.
4. **Isolamento por Sandbox + Worktrees Git:**
   Devs paralelos trabalham em `git worktree` isoladas, validam patches em memória e só comitam com `mvn -B test` verde.
5. **Governança Humana & Observabilidade:**
   Gates configuráveis (`[a]provar / [e]ditar / [r]ejeitar`), checkpoints retomáveis, **Dashboard Live** (`rich.Live`) e controle remoto *fail-safe* via Telegram.

---

## 4. Arquitetura Macro do Sistema (`src/squad/`)

```mermaid
flowchart TB
    subgraph Entrada["Ingestão & Governança Humana"]
        IN["Demanda (.json | .xml | .txt | .md)"]
        INTAKE["intake.py (Parser Jira + --skip-po + --tech-spec)"]
        HUMAN["Dev / Tech Lead (Terminal CLIApprover | Telegram DualApprover)"]
        DASH["TerminalDashboard (rich.Live) · squad watch · TelegramBridge"]
    end

    subgraph Core["Núcleo (squad.core)"]
        BASE["BaseAgent (Template Method: DoR -> Gate -> Execução -> post_validate)"]
        CFG["Config & Skill Loader (always | trigger | index + domain_context)"]
        FINOPS["BudgetGuard (FinOps Circuit Breaker) · ModelRouter · LLMCache · Security"]
        EVT["ProgressTracker (Estado Live & Eventos Thread-Safe)"]
        LLM["LLMProvider (agy CLI | claude CLI via stdin)"]
        SANDBOX["Sandbox (TextEdit/Patch + Snapshot + mvn -B test + Rollback)"]
        GIT["GitFlowManager (Git Flow | Trunk-Based | Worktrees | PR)"]
    end

    subgraph RAG["RAG Local 0-Tokens (squad.rag)"]
        PARSER["java_parser.py (AST tree-sitter-java)"]
        INDEXER["indexer.py (SHA-1 Incremental Thread-Safe)"]
        STORE["store.py (SQLite FTS5 + Grafo de Impacto)"]
        REPOMAP["repomap.py (Repo Map L0 & PROJECT_PROFILE)"]
        WS["workspace.py (Roteamento Multi-Repo)"]
        CURATOR["curator.py (KNOWLEDGE_BASE.md - L2/L4/L5)"]
    end

    subgraph Agentes["7 Agentes Especializados (squad.agents)"]
        ROLES["po · tech-lead · dev · qa-explorer · qa-tester · po-acceptor · hello"]
    end

    subgraph TargetRepo["Repositório Java Alvo"]
        JAVA["src/main + src/test + pom.xml"]
        META[".squad/ (index.db, demands/, worktrees/, KNOWLEDGE_BASE.md)"]
    end

    IN --> INTAKE --> ROLES
    HUMAN <--> BASE
    HUMAN <--> DASH
    EVT --> DASH
    ROLES -. "herdam" .-> BASE
    BASE --> CFG & FINOPS & LLM & EVT
    ROLES --> SANDBOX & GIT --> JAVA
    JAVA --> PARSER --> INDEXER --> STORE --> REPOMAP & WS
    REPOMAP & STORE --> ROLES
    ROLES --> CURATOR --> META
```

---

## 5. Ciclo Completo do Workflow (`orchestrator.py`)

```mermaid
flowchart TD
    START(["Demanda (.json | .xml | .txt | .md)"]) --> INTAKE["Intake Universal"]
    INTAKE -- "--skip-po" --> SKIP_PO["RefinedStory Determinística (0 tokens)"]
    INTAKE -- "Fluxo padrão" --> PO1["1. PO Refiner (História + Gherkin AC-1..N)"]

    PO1 --> TL_MODE{"Modo Tech Lead"}
    SKIP_PO --> TL_MODE
    TL_MODE -- "--tech-design (skip)" --> TL_SKIP["Validação RAG Determinística"]
    TL_MODE -- "design | align (--tech-spec)" --> TL["2. Tech Lead (Contrato + Grafo RAG + DevTasks)"]

    TL --> BRANCH["GitFlowManager: cria/ativa branch da demanda"]
    TL_SKIP --> BRANCH
    BRANCH --> REINDEX["index_repo incremental (sincroniza index.db com a branch)"]

    REINDEX --> DEV["3a. Devs em Ondas Topológicas (worktrees paralelas + mvn test)"]
    REINDEX --> QAE["3b. QA Explorer (paralelo, sem viés do código Dev)"]

    DEV --> IMP{"Impedimento?"}
    QAE --> IMP
    IMP -- "Técnico" --> TL_IMP["Tech Lead resolve e retoma Devs"]
    IMP -- "Negócio" --> PO_IMP["PO resolve ou pausa p/ squad resolve"]
    IMP -- "Sem bloqueio" --> REV{"--tech-review?"}

    REV -- "Ativo (padrão)" --> TR["4. Tech Lead Code Review (OWASP / JPA / Loom)"]
    TR -- "changes_requested" --> ARCHFIX["Dev Archfix"] --> TR
    TR -- "approved" --> QAT["5. QA Tester (mvn test + testes em src/test/)"]
    REV -- "--no-tech-review" --> QAT

    QAT -- "rejected (máx. 3x)" --> BUGFIX["Dev Bugfix"] --> QAT
    QAT -- "approved" --> PO2["6. PO Acceptor (Audit AC-1..N + Release Notes)"]
    PO2 -- "accepted" --> PR["7. PR (PULL_REQUEST.md + push + gh pr create)"]
    PR --> CUR["8. Curador RAG (KNOWLEDGE_BASE.md) + RELATORIO_ENTREGA.md"]
```

---

## 6. Por Dentro de Cada Agente (`BaseAgent`)

Todos os agentes herdam de [`BaseAgent`](../src/squad/core/agent.py) e seguem o mesmo contrato rigoroso em `run()`, usando **Template Method** (`post_validate`), isolamento anti-injection em todas as etapas (`readiness`, `present`, `execute` e `feedback`), escalonamento de tier no último retry e verificação do **Circuit Breaker FinOps (`BudgetGuard`)** antes de cada chamada LLM:

```mermaid
sequenceDiagram
    autonumber
    participant Orq as Orquestrador
    participant Ag as BaseAgent
    participant LLM as agy / claude CLI
    participant Hum as Dev / Tech Lead
    participant Repo as Worktree + Maven

    Orq->>Ag: run(input_model)
    Ag->>Ag: 1. Readiness Schema (Pydantic, 0 tokens)
    Ag->>LLM: 2. Readiness Semântico (<untrusted_data> + BudgetGuard)
    opt require_approval == true (po, tech-lead, po-acceptor)
        Ag->>LLM: 3. Gera Presentation (<untrusted_data> + BudgetGuard)
        Ag->>Hum: 4. Pausa Dashboard Live / envia botões no Telegram
        Hum-->>Ag: [a]provar | [e]ditar (+feedback sanitizado) | [r]ejeitar
    end
    Ag->>Repo: 5. gather_context() (RAG dentro do orçamento de caracteres)
    loop Até max_retries + 1 (Template Method)
        Ag->>Ag: BudgetGuard.check_before_call() (aborta sem retry se excedido)
        Ag->>LLM: Prompt isolado + Skills + JSON Schema (escala tier no último retry)
        LLM-->>Ag: JSON estrito validado pelo Pydantic OutputModel
        Ag->>Repo: post_validate() (TechLead: RAG | Dev/QA: SAST + Patch + mvn -B test)
        alt Erro de validação, SAST, patch ou Maven vermelho
            Ag->>Repo: restore_snapshot (rollback integral) + injeta erro no próximo retry
        end
    end
    Ag-->>Orq: AgentResult(DONE | BLOCKED | IMPEDED | FAILED, usage)
```

---

## 7. Os 7 Papéis Especializados

| Papel | Aprovação | Retries | Entrada → Artefato | Foco Principal |
| :--- | :---: | :---: | :--- | :--- |
| **`po`** (`po-refiner`) | `true` | `1` | `Demand` → `01_refined_story.json` | Critérios Gherkin (`AC-1..N`), escopo, separa dúvidas bloqueantes (`open_questions`) de suposições técnicas. |
| **`tech-lead`** | `true` | `1` | `TechLeadInput` → `02_tech_design.json` / `03_tech_review.json` | Desenho arquitetural (ou modo `align` c/ `--tech-spec`), ADRs, quebra em `DevTask`s topológicas e Code Review. |
| **`dev`** (`dev-task-1..N`) | `false` | `2` | `DevInput` → `03_dev-task-*.json` | Implementa em `git worktree` usando `edits`/`patch`, exige `mvn -B test` verde e cria commit atômico. |
| **`qa-explorer`** | `false` | `1` | `QAExploreInput` → `04_test_plan.json` | Roda em paralelo aos Devs sem ver o código de produção, evitando viés de implementação. |
| **`qa-tester`** | `false` | `2` | `QATestInput` → `05_qa_report.json` | Executa pré-build Maven uma única vez (reaproveitado no contexto) e audita cenários `SC-1..N`; bloqueado fora de `src/test/`; abre `BugReport`s se reprovar. |
| **`po-acceptor`** | `true` | `1` | `POAcceptInput` → `06_po_acceptance.json` | Confere `AC-1..N` + contrato contra evidências de QA e gera Release Notes. |
| **`hello`** | `true` | `1` | `HelloInput` → `HelloOutput` | Agente mínimo para validação rápida de ambiente via `squad run-agent hello`. |

---

## 8. Motor RAG Local & Roteamento Multi-Repo (`0` Tokens)

Tudo fica em `<repo>/.squad/` (automaticamente isolado pelo `.gitignore` interno):

### 5 Camadas de Conhecimento
- **L0 — Repo Map (`repomap.py`):** pacotes, estereótipos (`controller`, `advice`, `service`, `repository`, `entity`, `record`), rotas HTTP e assinaturas públicas.
- **L1 — Chunks AST + FTS5 BM25 (`java_parser.py` + `store.py`):** métodos e classes Java extraídos via `tree-sitter-java`, indexados por SHA-1 incremental com tokenizador `camelCase`/`snake_case`.
- **L2 — `PROJECT_PROFILE.md`:** detecta Spring Boot, Java, dependências, `ProblemDetail`, `record`, `@Transactional`, Flyway e frameworks de teste (`@WebMvcTest`, `@DataJpaTest`, `@MockitoBean`, `Testcontainers`, etc.).
- **L3 — Grafo de Impacto (`edges`):** fechamento transitivo reverso para saber quem depende de quem (inclusive `*Test.java`).
- **L4/L5 — `KNOWLEDGE_BASE.md` (`curator.py`):** registra entregas aceitas como *Golden Examples* e lições aprendidas, lidas via **corte semântico por blocos completos `## Demanda ...`** (sem truncar snippets ou listas no meio) e reduzindo pela metade o volume de chunks necessários em demandas futuras (`effective_k = k // 2`).

### Orçamentos de Contexto e Segurança
- **`POAgent`:** recebe apenas lista de endpoints e resumo da KB — **nunca** vê código Java bruto.
- **`TechLeadAgent`:** `12.000` chars com impacto em classes de teste (`include_tests=True`).
- **`DevAgent`:** `40.000` chars (arquivos em `files_hint` vão completos; arquivos secundários grandes recebem excerto AST `_ast_excerpt_for_java`).
- **`squad workspace route <demanda>`:** pontua repositórios Java do catálogo usando `labels`, endpoints, tags, entidades e BM25 com **0 tokens de LLM**.

---

## 9. Sandbox, Edição Cirúrgica (`TextEdit`) e Governança Git

### Motor de Alteração de Arquivos ([`src/squad/core/sandbox.py`](../src/squad/core/sandbox.py))
- **`action: "create"`** → arquivo completo compilável.
- **`action: "modify"`** → suporta:
  1. **`edits: list[TextEdit]`** (*search* + *replace* exatos): exige **ocorrência única**; se errar, aponta linhas próximas via `difflib` antes mesmo de chamar o Maven.
  2. **`patch`:** diff unificado tolerante.
  3. **`content`:** apenas para arquivos pequenos.
- **Atomicidade + EOL:** valida todos os arquivos em memória antes de gravar em disco e preserva `\r\n` (`CRLF`) ou `\n` (`LF`) originais.
- **Snapshot & Rollback:** se `mvn -B test` falhar, `restore_snapshot` desfaz 100% das alterações da tentativa.

### Governança Git ([`src/squad/core/gitflow.py`](../src/squad/core/gitflow.py))
- **Estratégia automática:** detecta `develop` (Git Flow) ou pergunta uma vez (`gitflow` vs `trunk-based`) e grava em `.squad/git_strategy.json`.
- **Branches semânticas:** `feature/<KEY>-...`, `bugfix/<KEY>-...` ou `hotfix/<KEY>-...`.
- **Execução paralela sem conflito:** tarefas sem dependência entre si executam em `.squad/worktrees/<KEY>/<TASK>` e recebem merge `--no-ff` com build integrado pós-onda.
- **Pull Request seguro:** cria `PULL_REQUEST.md`, faz `push` da branch e gera o link / PR via `gh`, **sem nunca mergear em `develop`/`main`**.

---

## 10. Biblioteca de Skills Corporativas (16 Skills + Extensibilidade)

O loader ([`src/squad/core/config.py`](../src/squad/core/config.py)) injeta instruções conforme 3 modos definidos em `agent.yaml`:

| Modo | Comportamento | Objetivo |
| :--- | :--- | :--- |
| `always` | Sempre carregada no `system_prompt` | Padrões universais do papel (ex.: `spring-boot-4-dev`, `acceptance-criteria`, `api-security-owasp`) |
| `trigger` | Carregada só quando palavras-chave aparecem na entrada/contexto | Regras pesadas usadas só quando necessárias (`database-migration-and-jpa`, `resilience-and-observability`, `java-modern-concurrency`, `java-design-patterns-reviewer`) |
| `index` | Apenas nome + resumo de 1 linha | Referência leve com economia máxima de tokens |

### Customização para a sua Empresa (`squad skills ...`)
- **Criar padrão interno:** `uv run squad skills new padroes-empresa` (auth JWT interna, envelope padrão, observabilidade, Flyway).
- **Importar skill existente:** `uv run squad skills import <caminho>`.
- **Inspecionar:** `uv run squad skills list` / `uv run squad skills show <nome>`.

---

## 11. Ingestão Jira & Fast-Track para Tech Leads

Nem sempre a demanda chega em JSON limpo — e muitas vezes **o PO e o Tech Lead humanos já definiram tudo**:

### 1. Ingestão Universal (`squad parse-demand` / `--parse-text`)
- Aceita **`.json`** (Jira REST v2/v3 ADF), **`.xml`** (Jira *Export → XML*), **`.txt`** e **`.md`** (inclusive `cp1252` no Windows e Jira Wiki Markup `{code}`, `h2.`, `[link|url]`).
- Emite alertas automáticos antes de rodar se detectar menção a **anexos, imagens/prints ou links do Confluence/Figma** ausentes do texto.

### 2. Três Modos de Operação para o Dia a Dia

| Cenário | Comando | Fluxo Executado |
| :--- | :--- | :--- |
| **A. Demanda bruta de negócio** | `uv run squad run-workflow card.txt` | Fluxo completo com refinamento PO → Tech Lead → Devs → Review → QA → Aceite → PR |
| **B. Spec já definida pelo Tech Lead humano** | `uv run squad run-workflow card.txt --skip-po --tech-spec spec-tl.md` | **Pula PO (`0` tokens)** → Tech Lead em modo **`align`** (valida nomes reais no RAG e fatia `DevTask`s fiéis à spec humana) → Devs → Review → QA → Aceite |
| **C. `TechDesign` JSON pronto** | `uv run squad run-workflow card.json --skip-po --tech-design design.json` | Pula PO e LLM do Tech Lead (`--tech-lead-mode skip`), valida determinístico no RAG e inicia Devs diretamente |

---

## 12. Observabilidade, Auditoria & Telegram Fail-Safe

### No Terminal e por Arquivos
- **Dashboard Live (`rich.Live`):** mostra barra de progresso geral ponderada, estágio atual, ondas paralelas, progresso individual de cada Dev, tokens, tempo e últimos eventos.
- **Segundo terminal (`squad watch <KEY>`):** lê `.squad/demands/<KEY>/live_status.json` sem interferir na execução.
- **Relatórios completos em Markdown (`squad report <KEY>`):**
  - Individuais (`01_PO_REFINEMENT_REPORT.md`, `02_TECH_DESIGN_REPORT.md`, `03_TECH_REVIEW_REPORT.md`, `06_PO_ACCEPTANCE_REPORT.md`);
  - **`RELATORIO_ENTREGA.md`:** KPIs, diagramas Mermaid, gráfico de tokens/tempo por agente, **Custo Estimado / Real (USD)**, resumo da trilha **`security_audit.jsonl`**, diff completo **Antes vs. Depois**, branch/PR e diagnóstico caso pare em erro ou impedimento.

### Controle Remoto via Telegram (`--telegram` / `--remote-only`)
- **100% gratuito e sem túnel/webhook:** usa apenas *long-polling* HTTPS outbound em stdlib (`UrllibTelegramTransport`), respeitando proxy corporativo (`HTTP_PROXY`/`HTTPS_PROXY`).
- **Fail-safe garantido:** se `api.telegram.org` estiver bloqueado na rede da empresa, registra apenas um aviso e **a execução continua 100% normal no terminal**.
- **Privacidade e segurança:** aceita comandos só do seu `chat_id`, usa IDs sequenciais (`G1`, `G2`) em botões *inline* e **nunca envia código-fonte Java**.
- **Comandos no celular:** `/status`, `/tasks`, `/logs`, `/a`, `/e <instrução>`, `/r <motivo>`, `g`/`t` (Git), `/resolver <decisão>`.

---

## 13. Ganhos Reais vs. Boas Práticas (Visão Crítica)

### Ganhos Comprovados para o Time
- **Para Desenvolvedores:**
  - Elimina criação manual repetitiva de DTOs `record`, validações Bean Validation, endpoints REST boilerplate e suíte inicial `@WebMvcTest` / serviço / integração;
  - Entrega commits atômicos que **já compilam e passam no `mvn test`** com código revisado para OWASP/JPA/Spring Boot 4;
  - Ferramentas de análise local instantânea com **0 tokens**: `squad map`, `squad profile`, `squad search`, `squad impact`.
- **Para Tech Leads:**
  - Garante aderência à arquitetura e convenções do repositório antes do PR humano (`validate_tech_design` + `tech-lead-review`);
  - Transforma decisões de arquitetura em tarefas paralelizáveis e auditadas contra `AC-1..N`;
  - Padroniza entregáveis (`RELATORIO_ENTREGA.md` + `PULL_REQUEST.md`) e retroalimenta a `KNOWLEDGE_BASE.md`.

### Boas Práticas e Cuidados (Engenharia Consciente)
- **Escopo explícito economiza tokens e retries:** informar claramente *"não alterar schema/Flyway, sem auth adicional"* evita falsos bloqueios de *DoR*.
- **Consumo de tokens e FinOps em runtime:** modelos com *thinking* pesado + micro-quebra elevam custo — o `squad` combina **roteamento por perfil** (`--profile eco | balanced | quality`), **cache SQLite em 3 níveis** e **Circuit Breaker FinOps** nativo (`--max-tokens`, `--max-cost-usd`; padrões `1.5M / USD 5.00` no workflow e `300k / USD 1.50` em agente isolado; `0` desabilita), além de `--skip-po` e `--no-tech-review` para CRUDs triviais.
- **Revisão humana final sempre:** o `squad` prepara o PR testado; o merge final continua sendo decisão do time.

---

## 14. Como Utilizar na Prática (Linux, macOS e Windows Zero-Admin)

### 1. Preparação Inicial (1 vez)
```bash
# Instalar dependências (via uv, sem necessidade de Admin no Windows)
uv sync

# (Opcional) Configurar Telegram para acompanhar e aprovar gates fora da mesa
uv run squad telegram chat-id --token "SEU_BOT_TOKEN" --save
uv run squad telegram check
```
*(No Windows corporativo: use `setx PYTHONUTF8 1`, `setx UV_NATIVE_TLS true` e prefira `--provider claude` para enviar prompts via `stdin`, evitando o limite de 32 KB do `CreateProcessW`.)*

### 2. Cadastrar APIs e Analisar Código com `0` Tokens
```bash
uv run squad workspace scan ~/Projetos            # descobre e indexa todas as APIs Maven/Gradle
uv run squad workspace add ~/Projetos/clientes-api --tag clientes
uv run squad profile ~/Projetos/clientes-api      # stack, padrões e endpoints
uv run squad impact ~/Projetos/clientes-api ClienteService
```

### 3. Executar, Retomar e Acompanhar Demandas
```bash
uv run squad workspace route demanda.txt          # valida qual API será alterada (0 tokens)
uv run squad run-workflow demanda.json --telegram # fluxo completo com acompanhamento live
uv run squad watch CLI-31                         # acompanhar em outra janela
uv run squad answer CLI-31 "Decisão de negócio"   # responder dúvidas do PO (ou squad resolve)
uv run squad report CLI-31 --markdown             # relatório final detalhado + URL do PR
```

---

## 15. Roteiro Sugerido de Demo ao Vivo (5–10 min)

Para demonstrar o agente ao vivo para Devs e Tech Leads com a demanda de exemplo já pronta no repositório:

1. **Análise estática `0` tokens (1 min):**
   ```bash
   uv run squad workspace route examples/demands/CLI-31-atualizar-nome-cliente.json
   uv run squad impact /caminho/para/clientes-api ClienteService
   ```
2. **Execução Fast-Track com Gate no Terminal + Telegram (3–5 min):**
   ```bash
   uv run squad run-workflow examples/demands/CLI-31-atualizar-nome-cliente.json --skip-po --telegram
   ```
   - Mostrar o **Dashboard Live** no terminal + card em tempo real no Telegram;
   - Aprovar o gate do `tech-lead` diretamente pelo botão do celular (`/status` e `/tasks` no chat);
   - Mostrar o `DevAgent` aplicando mudanças cirúrgicas, rodando `mvn -B test` e comitando na branch `feature/CLI-31-...`.
3. **Inspeção dos Entregáveis (2 min):**
   ```bash
   uv run squad report CLI-31
   ```
   - Abrir `RELATORIO_ENTREGA.md` (Antes vs. Depois, diagramas e consumo por agente) e `PULL_REQUEST.md` / URL do PR.
