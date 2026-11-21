# Documentação Oficial — Squad Multi-Agente para APIs Java 21 & Spring Boot 4

## 1. Visão Geral

O **Squad Multi-Agente (`squad`)** é um sistema de engenharia de software assistida por IA que simula uma **Squad Ágil completa** composta por **Product Owner (PO)**, **Tech Lead**, **Engenheiros de Software (Devs)** e **Engenheiros de Qualidade (QAs)**.

Diferente de assistentes de código tradicionais que operam em um único prompt, o `squad` divide o ciclo de vida de desenvolvimento em **papéis especializados e independentes**, cada um com:
- **Contratos formais de entrada e saída** (schemas JSON validados via Pydantic);
- **Verificação prévia de prontidão (*Definition of Ready*)** antes de iniciar qualquer atividade;
- **Apresentação formal e Gate de Aprovação Humana** antes de executar;
- **Regras (`rules.md`) e Habilidades (`skills/`)** próprias;
- **Validação de entrega (*Definition of Done*)**, incluindo compilação real e execução de testes via Maven (`mvn test`) com *rollback* automático em caso de falha;
- **RAG de Código Java e Memória Evolutiva**, capaz de aprender a arquitetura, convenções e histórico de cada repositório de API para economizar tokens em demandas futuras.

---

## 2. Arquitetura do Sistema

O diagrama abaixo representa a arquitetura completa do sistema, separando a interface de linha de comando (CLI), o núcleo de agentes (`core`), os orquestradores de workflow, o motor de RAG e o ambiente de execução/validação da API alvo.

```mermaid
flowchart TB
    subgraph Entrada["Entrada & Governança Humana"]
        JIRA["Demanda (Jira JSON / Manual)"]
        HUMAN["Usuário / Aprovador (CLI Gate)"]
    end

    subgraph Core["Núcleo do Sistema (squad.core)"]
        BASE["BaseAgent\n(Ciclo de Vida Padrão)"]
        CFG["Config & Skill Loader\n(always | trigger | index)"]
        APP["Approval Gate\n(approve | edit | reject)"]
        LLM["AntigravityProvider\n(agy CLI headless)"]
        SANDBOX["Sandbox & BuildRunner\n(Snapshot + mvn test + Rollback)"]
    end

    subgraph Agentes["Papéis da Squad (squad.agents)"]
        PO_REF["PO Refiner\n(po-refiner)"]
        TL["Tech Lead\n(tech-lead)"]
        DEV["Engenheiros de Software\n(dev-task-1..N / dev-bugfix)"]
        QAE["QA Explorer\n(qa-explorer)"]
        QAT["QA Tester\n(qa-tester)"]
        PO_ACC["PO Acceptor\n(po-acceptor)"]
    end

    subgraph RAG["Motor RAG & Memória Contínua (squad.rag)"]
        PARSER["Parser AST Java\n(tree-sitter-java)"]
        INDEXER["Indexador Incremental\n(Hash SHA-1 por arquivo)"]
        STORE["Store SQLite\n(FTS5 BM25 + Grafo de Dependências)"]
        REPOMAP["Repo Map (L0) &\nPROJECT_PROFILE.md"]
        CURATOR["Curador de Conhecimento\n(KNOWLEDGE_BASE.md - L2/L4/L5)"]
    end

    subgraph TargetRepo["Repositório da API Alvo (Java 21 / Spring Boot 4)"]
        CODE["Código-Fonte & Testes\n(src/main, src/test, pom.xml)"]
        SQUAD_DIR[".squad/\n(index.db, demands/, KNOWLEDGE_BASE.md)"]
    end

    JIRA --> PO_REF
    HUMAN <--> APP
    BASE --> CFG
    BASE --> APP
    BASE --> LLM

    PO_REF & TL & DEV & QAE & QAT & PO_ACC -. herdam .-> BASE
    DEV & QAT --> SANDBOX
    SANDBOX --> CODE

    CODE --> PARSER --> INDEXER --> STORE
    STORE --> REPOMAP
    REPOMAP & STORE --> TL & DEV & QAE & QAT
    PO_ACC --> CURATOR --> SQUAD_DIR
    CURATOR --> STORE
```

### Estrutura de Diretórios do Projeto

```text
Agentes/
├── pyproject.toml                  # Configuração do projeto Python e dependências
├── skills/                         # Biblioteca compartilhada de Skills (formato SKILL.md)
│   ├── acceptance-criteria/
│   ├── adr-writing/
│   ├── api-design-and-code-reviewer/
│   ├── api-test-design/
│   ├── bug-report/
│   ├── impact-analysis/
│   ├── java-design-patterns-reviewer/
│   ├── java-modern-concurrency/
│   ├── spring-boot-4-dev/
│   └── user-story-writing/
├── src/squad/
│   ├── models.py                   # Contratos Pydantic (Demand, RefinedStory, TechDesign, etc.)
│   ├── core/
│   │   ├── agent.py                # BaseAgent: readiness -> apresentação -> aprovação -> execução
│   │   ├── approval.py             # Gates de aprovação humana (CLIApprover, AutoApprover)
│   │   ├── config.py               # Carregador de agent.yaml, rules.md e skills (always/trigger/index)
│   │   ├── llm.py                  # Provedor Antigravity CLI (agy) em modo headless isolado
│   │   └── sandbox.py              # Snapshot de arquivos, execução Maven (mvn test), rollback e worktree
│   ├── rag/
│   │   ├── java_parser.py          # Parser AST com tree-sitter-java (classes, records, endpoints, refs)
│   │   ├── store.py                # Banco SQLite (símbolos, arestas de dependência, endpoints, FTS5 BM25)
│   │   ├── indexer.py              # Indexação incremental por hash SHA-1
│   │   ├── repomap.py              # Gerador determinístico de Repo Map (L0) e PROJECT_PROFILE.md
│   │   ├── context.py              # Montador de contexto em 2 estágios com orçamento de caracteres
│   │   └── curator.py              # Curador pós-demanda (atualiza KNOWLEDGE_BASE.md e camada memory)
│   ├── agents/                     # Definição individual de cada papel (agent.py, agent.yaml, rules.md)
│   │   ├── po/
│   │   ├── techlead/
│   │   ├── dev/
│   │   ├── qa_explorer/
│   │   ├── qa_tester/
│   │   └── po_acceptor/
│   ├── workflow/                   # Orquestradores de fluxo
│   │   ├── refinement.py           # Fluxo PO -> Tech Lead
│   │   ├── development.py          # Fluxo de ondas topológicas de Devs
│   │   ├── qa_flow.py              # Fluxo QA Explorer -> QA Tester -> PO Acceptor
│   │   └── orchestrator.py         # Orquestrador completo com paralelismo, loops e checkpoints
│   └── cli/
│       ├── main.py                 # Comandos principais da CLI `squad`
│       └── skills.py               # Subcomandos `squad skills`
├── examples/
│   └── clientes-api/               # API de referência em Java 21 + Spring Boot 4.0.8 + Maven
└── tests/                          # Suíte com 45 testes automatizados (pytest)
```

---

## 3. Fluxo Completo de Desenvolvimento (Workflow da Squad)

O workflow reproduz fielmente o processo de uma squad de engenharia moderna:

1. **Origem no PO (`po-refiner`):** Recebe a demanda bruta (originada do Jira ou arquivo JSON), valida se o objetivo de negócio está claro e gera a história refinada com critérios de aceite testáveis em Gherkin (`AC-1..AC-N`).
2. **Desenho no Tech Lead (`tech-lead`):** Consulta o RAG da API para entender a arquitetura e o impacto, define o contrato REST, cria a lista de tarefas técnicas para os engenheiros (`TASK-1..TASK-N`) e prepara o `qa_handoff` para os QAs.
3. **Atuação em Paralelo (Engenheiros de Software ‖ QAs):**
   - **Ramo de Desenvolvimento (`dev-task-1..N`):** Os engenheiros implementam as tarefas respeitando a ordem topológica de dependências (`depends_on`), aplicando o código na API e validando cada entrega com `mvn test`.
   - **Ramo de Exploração de QA (`qa-explorer`):** Em paralelo e **sem depender do código dos Devs** (evitando viés de implementação), o QA Explorer analisa os critérios do PO e o contrato do Tech Lead para construir a matriz de cenários de teste (`SC-1..SC-N`: positivos, negativos, limites, contrato e segurança).
4. **Execução de Testes pelos QAs (`qa-tester`):** Após os engenheiros concluírem a implementação, o QA Tester recebe o código pronto e o plano de cenários do QA Explorer, roda a suíte Maven, audita cada cenário, adiciona testes automatizados complementares em `src/test/java` se necessário e emite o parecer (`approved` ou `rejected`).
5. **Loop de Correção de Bugs (`QA Tester → Dev Bugfix`):** Caso o QA Tester reprove a entrega, o orquestrador gera automaticamente uma tarefa `BUGFIX-N` contendo os `BugReports` detalhados e aciona um agente Dev para corrigir o problema, repetindo a verificação do QA (até o limite configurável de ciclos, padrão 3).
6. **Aceite Final pelo PO (`po-acceptor`):** Com o relatório aprovado pelos QAs, a demanda retorna ao PO, que confronta as evidências de teste com cada critério de aceite original (`AC-1..AC-N`), aprova a entrega (`accepted`) e gera o *Release Notes*.
7. **Aprendizado Contínuo (`curator`):** O conhecimento arquitetural, decisões tomadas, contratos e *golden examples* da demanda são consolidados no RAG do repositório (`.squad/KNOWLEDGE_BASE.md`).

### Diagrama do Workflow e Loops de Feedback

```mermaid
flowchart TD
    START(["Demanda (Jira / JSON)"]) --> PO1["1. PO Refiner\n(Histórias + Critérios AC-1..N)"]
    PO1 -- "BLOCKED (faltam infos de negócio)" --> STOP1(["Retorna lacunas ao solicitante"])
    PO1 -- "DONE (01_refined_story.json)" --> TL["2. Tech Lead\n(RAG + Contrato API + Tasks + QA Handoff)"]
    TL -- "BLOCKED (open_questions)" --> PO1

    TL -- "Ramo Dev (Ondas Topológicas)" --> DEV["3a. Devs (dev-task-1..N)\nImplementação + mvn test"]
    TL -- "Ramo QA (Paralelo)" --> QAE["3b. QA Explorer\nCenários SC-1..N (04_test_plan.json)"]

    DEV -- "03_dev-task-*.json" --> JOIN{"Sincronização\n(Dev + Cenários prontos)"}
    QAE -- "04_test_plan.json" --> JOIN

    JOIN --> QAT["4. QA Tester\nAuditoria + Testes + mvn test"]
    QAT -- "verdict == rejected\n(Gera tarefa BUGFIX-N, máx. 3x)" --> BUGFIX["Dev Bugfix\n(dev-bugfix-N)"]
    BUGFIX --> QAT

    QAT -- "verdict == approved\n(05_qa_report.json)" --> PO2["5. PO Acceptor\nAvaliação AC-1..N + Release Notes"]
    PO2 -- "decision == rejected" --> TL
    PO2 -- "decision == accepted\n(06_po_acceptance.json)" --> LEARN["6. Curador RAG\nAtualiza KNOWLEDGE_BASE.md + index.db"]
    LEARN --> END(["Demanda Concluída"])
```

---

## 4. Ciclo de Vida Interno de Cada Agente (`BaseAgent`)

Todo agente do sistema herda de [`BaseAgent`](file:///home/flavio/Projetos/Agentes/src/squad/core/agent.py) e executa exatamente o mesmo protocolo de 7 etapas. Isso garante que qualquer agente possa rodar tanto dentro do workflow completo quanto de forma **100% independente**.

```mermaid
sequenceDiagram
    autonumber
    participant Caller as Orquestrador / CLI
    participant Agent as BaseAgent (PO, TL, Dev, QA)
    participant LLM as Antigravity CLI (agy)
    participant Human as Usuário (Terminal)
    participant Repo as Repositório Java (Maven)

    Caller->>Agent: run(raw_input)
    Note over Agent: 1. Readiness Determinístico (Pydantic Schema)
    alt Schema Inválido
        Agent-->>Caller: Status.BLOCKED (0 tokens gastos)
    end

    Note over Agent: 2. Readiness Semântico (Checklist do Papel)
    Agent->>LLM: Avalia entrada contra readiness_checklist
    LLM-->>Agent: {"ready": bool, "gaps": [...]}
    alt Entrada insuficiente (ready == false)
        Agent-->>Caller: Status.BLOCKED + lista de lacunas objetivas
    end

    Note over Agent: 3. Apresentação do Agente
    Agent->>LLM: Gera entendimento, plano de ação e entregáveis
    LLM-->>Agent: Presentation JSON

    Note over Agent,Human: 4. Gate de Aprovação Humana
    Agent->>Human: Exibe Apresentação + Solicita [a]provar / [e]ditar / [r]ejeitar
    alt Usuário Rejeita [r]
        Human-->>Agent: Decision.REJECT + motivo
        Agent-->>Caller: Status.REJECTED
    else Usuário Edita [e] ou Aprova [a]
        Human-->>Agent: Decision.APPROVE / Decision.EDIT (+ instruções extras)
    end

    Note over Agent,Repo: 5. Coleta de Contexto RAG & Execução
    Agent->>Repo: gather_context() (Profile + RepoMap + Código + Memória)
    loop Até max_retries + 1
        Agent->>LLM: Prompt da Tarefa + Contexto RAG + Skills Ativas + JSON Schema
        LLM-->>Agent: Artefato JSON
        Note over Agent,Repo: 6. Validação de Schema e Sandbox Build (para Dev/QA)
        opt Agente é Dev ou QA Tester
            Agent->>Repo: Snapshot -> Aplica arquivos -> Roda `mvn -B test`
            alt Build/Testes falharam
                Repo-->>Agent: Erro de compilação/teste
                Agent->>Repo: Rollback automático para o Snapshot
                Note over Agent: Injeta erro do Maven no prompt e tenta novamente
            end
        end
    end

    Note over Agent: 7. Publicação do Artefato
    Agent-->>Caller: AgentResult(Status.DONE, output, usage)
```

---

## 5. Detalhamento dos Papéis e Agentes

| Papel | Nome do Agente | Entrada (`InputModel`) | Saída (`OutputModel`) | Readiness Check (*Definition of Ready*) | Validação (*Definition of Done*) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Product Owner (Refinamento)** | `po` (`po-refiner`) | `Demand` (JSON Jira ou manual) | `RefinedStory` (`01_refined_story.json`) | Explica o problema/porquê, identifica a persona/consumidor, escopo compreensível e sem contradições. | Mínimo 1 história (Como/Quero/Para) e 1 critério Gherkin (`AC-1..N`); dúvidas técnicas em `assumptions`, dúvidas de negócio em `open_questions`. |
| **Tech Lead** | `tech-lead` | `TechLeadInput` (`RefinedStory` + prioridade) | `TechDesign` (`02_tech_design.json`) | Bloqueia deterministicamente (0 tokens) se `story.open_questions` não estiver vazio; valida se há critérios testáveis e escopo claro. | Componentes reais do repositório mapeados, contrato de API REST definido, tarefas com `depends_on` e `covers_criteria`, `qa_handoff` preenchido. |
| **Engenheiro de Software** | `dev` (`dev-task-1..N`, `dev-bugfix-N`) | `DevInput` (`DevTask` + resumo do design + contrato + ACs) | `DevOutput` (`03_dev-task-*.json`) | Tarefa com objetivo técnico claro e contexto de arquivos suficiente. | Código completo (sem omissões) aplicado no repositório, **compilando e passando em `mvn -B test`**; reindexa o RAG após sucesso. |
| **QA Explorer** | `qa-explorer` | `QAExploreInput` (`RefinedStory` + contrato + `qa_handoff`) | `TestPlan` (`04_test_plan.json`) | Critérios de aceite claros e `qa_handoff`/contrato presentes. | Todos os `AC-1..N` cobertos por cenários `SC-1..N` nas categorias `positive`, `negative`, `boundary`, `contract` e `security`. |
| **QA Tester** | `qa-tester` | `QATestInput` (`RefinedStory` + `TestPlan` + `dev_outputs`) | `QAReport` (`05_qa_report.json`) | Verifica antes de iniciar se `mvn -B test` está passando no repositório. | Todos os cenários `SC-1..N` avaliados com evidências; bloqueia qualquer tentativa de alterar `src/main/`; se adicionar testes em `src/test/`, valida com `mvn test`. |
| **Product Owner (Aceite Final)** | `po-acceptor` | `POAcceptInput` (`RefinedStory` + `QAReport`) | `POAcceptance` (`06_po_acceptance.json`) | Bloqueia deterministicamente (0 tokens) se `qa_report.verdict != "approved"`. | Avalia individualmente cada `AC-1..N` em `criteria_evaluation`, emite decisão (`accepted`/`rejected`) e redige o `release_notes`. |

---

## 6. Como Funciona o RAG e a Otimização de Tokens

O motor de RAG em [`src/squad/rag/`](file:///home/flavio/Projetos/Agentes/src/squad/rag) foi projetado especificamente para repositórios **Java 21 / Spring Boot 4**, combinando análise estática determinística (custo zero de LLM) com recuperação textual e memória evolutiva.

### 6.1 As Camadas de Conhecimento do RAG

```mermaid
flowchart LR
    subgraph Camadas["Camadas de Conhecimento por Repositório (.squad/)"]
        L0["L0: Repo Map\nPacotes, classes, estereótipos,\nendpoints e assinaturas públicas"]
        L1["L1: Chunks de Código & AST\nClasses e métodos extraídos via\ntree-sitter-java + busca FTS5 BM25"]
        L2["L2: Perfil & Arquitetura\nPROJECT_PROFILE.md (stack, versões,\nProblemDetail, records, Pageable)"]
        L3["L3: Grafo de Impacto\nTabelas symbols, edges e endpoints\n(Controller -> Service -> Repository)"]
        L4_5["L4 & L5: Memória Evolutiva\nKNOWLEDGE_BASE.md (histórico de demandas,\nADRs, lições de QA e Golden Examples)"]
    end

    L0 & L2 & L4_5 --> STAGE1["Estágio 1: Visão Geral Compacta\n(~2k a 4k caracteres fixos)"]
    L1 & L3 --> STAGE2["Estágio 2: Contexto Cirúrgico\n(Apenas arquivos e dependências afetadas)"]
    STAGE1 & STAGE2 --> PROMPT["Prompt do Agente\n(Dentro do orçamento max_chars)"]
```

1. **Parsing AST com `tree-sitter-java` ([`java_parser.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/java_parser.py)):**
   - Não quebra arquivos por número arbitrário de linhas: extrai a árvore sintática completa de `class`, `interface`, `record` e `enum`.
   - Identifica automaticamente o estereótipo arquitetural (`controller`, `advice`, `service`, `repository`, `entity`, `record`, `config`).
   - Calcula os endpoints HTTP completos combinando `@RequestMapping` da classe com `@GetMapping`, `@PostMapping`, `@PutMapping`, `@DeleteMapping` e `@PatchMapping` dos métodos.
   - Extrai todas as referências de tipos em campos, construtores e assinaturas de métodos para alimentar o grafo de dependências.

2. **Indexação Incremental por Hash ([`indexer.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/indexer.py)):**
   - Calcula o hash `SHA-1` de cada arquivo relevante (`.java`, `pom.xml`, `application.yml`, migrações Flyway `.sql`).
   - Em reexecuções (`squad index`), reprocessa **apenas os arquivos adicionados, modificados ou removidos**, levando poucos milissegundos.

3. **Busca Léxica Inteligente para Código ([`store.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/store.py)):**
   - Utiliza SQLite FTS5 com ranking **BM25** e um tokenizador customizado (`split_terms`) que decompõe identificadores `camelCase` e `snake_case`.
   - Exemplo: o método `findByNomeContainingIgnoreCase` é indexado tanto pelo nome completo quanto pelos termos `find`, `by`, `nome`, `containing`, `ignore`, `case`.

4. **Análise de Impacto Determinística (`store.impact`):**
   - Calcula o fechamento transitivo reverso no grafo de dependências **sem usar LLM**.
   - Se `ClienteRepository` é alterado, o grafo responde instantaneamente que `ClienteService` (nível 1) e `ClienteController` (nível 2) são impactados.

5. **Aprendizado Contínuo e Redução de Tokens ([`curator.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/curator.py) e [`context.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/context.py)):**
   - Ao final de cada demanda aceita pelo PO, o `curator` grava no arquivo `.squad/KNOWLEDGE_BASE.md` da API o resumo da abordagem, componentes alterados, padrões estabelecidos pelos Devs, lições do QA e um *Golden Example* de código, além de indexar esse registro no SQLite com `kind='memory'`.
   - Quando uma **futura demanda similar** chega ao `build_context`, o RAG encontra a memória anterior (`mem_hits`) e **reduz automaticamente pela metade a quantidade de chunks brutos de código (`effective_k = k // 2`)**, entregando o padrão já mastigado para o agente e economizando tokens.

---

## 7. Guia de Execução Passo a Passo

Todos os comandos são executados a partir da raiz do projeto (`/home/flavio/Projetos/Agentes`) usando `uv run squad`.

### 7.1 Preparar e Inspecionar o RAG de uma API

```bash
# 1. Indexar um repositório de API Java (cria <repo>/.squad/index.db e PROJECT_PROFILE.md)
~/.local/bin/uv run squad index examples/clientes-api

# 2. Visualizar o Perfil Arquitetural detectado automaticamente
~/.local/bin/uv run squad profile examples/clientes-api

# 3. Visualizar o Mapa Compacto do Repositório (pacotes, classes, endpoints e assinaturas)
~/.local/bin/uv run squad map examples/clientes-api

# 4. Consultar quem é impactado por uma alteração em uma classe/interface
~/.local/bin/uv run squad impact examples/clientes-api ClienteRepository

# 5. Buscar trechos de código no índice BM25
~/.local/bin/uv run squad search examples/clientes-api "validação email duplicado" -k 5 --full
```

### 7.2 Catálogo Híbrido de Projetos e Roteamento Automático (`squad workspace`)

Você **não precisa informar `--repo`** ao executar uma demanda! O `squad` possui um **Catálogo Híbrido de Projetos** (`.squad/workspace.json`) que combina **auto-descoberta recursiva** (ideal para pastas raiz ou monorepos) e **registro explícito** (ideal para repositórios avulsos em outros diretórios):

```bash
# Opção A: Escanear uma pasta raiz (descobre recursivamente todos os projetos com pom.xml)
~/.local/bin/uv run squad workspace scan /caminho/para/meus-projetos

# Opção B: Registrar um repositório avulso em outro diretório e adicionar tags opcionais
~/.local/bin/uv run squad workspace add /outro/disco/pagamentos-api --tag pix --tag cobranca

# Listar todos os projetos catalogados (endpoints, entidades e tags extraídos via AST)
~/.local/bin/uv run squad workspace list

# Simular quais projetos são afetados por uma demanda (0 tokens de LLM)
~/.local/bin/uv run squad workspace route examples/demands/CLI-25-reativar-e-filtrar-ativo.json
```

### 7.3 Criar o Arquivo de Demanda (Formato Simplificado ou Jira REST API)

Você pode passar tanto o JSON exportado diretamente da API REST do Jira (`GET /rest/api/3/issue/{key}`, com campos em Atlassian Document Format) quanto um JSON simplificado:

```json
{
  "key": "CLI-10",
  "title": "Filtrar clientes por e-mail",
  "description": "Parceiros que integram com a API de clientes precisam localizar um cadastro pelo e-mail...",
  "priority": "High",
  "reporter": "Maria (Suporte)"
}
```

### 7.4 Executar o Workflow Completo da Squad (Com ou Sem `--repo`)

```bash
# Sem --repo: identifica automaticamente qual(is) API(s) do catálogo são afetadas pela demanda!
~/.local/bin/uv run squad run-workflow examples/demands/CLI-25-reativar-e-filtrar-ativo.json \
  --model gemini-3.8-flash-medium

# Ou especificando explicitamente um repositório (--repo continua suportado como override):
~/.local/bin/uv run squad run-workflow demanda.json \
  --repo examples/clientes-api \
  --model gemini-3.8-flash-medium
```

> [!TIP]
> **Demandas Cross-Repo (Mais de uma API afetada):** Se o roteador detectar que uma demanda impacta múltiplos projetos do catálogo (ex.: `pedidos-bff` e `clientes-api`), o `squad run-workflow` notificará os projetos identificados com o motivo de cada match e executará o ciclo completo da Squad para cada repositório afetado!

Durante a execução:
1. Cada agente (`po-refiner`, `tech-lead`, `qa-explorer`, `dev-task-1..N`, `qa-tester`, `po-acceptor`) fará seu *readiness check*.
2. Em seguida, exibirá no terminal seu **Entendimento**, **Plano de Ação** e **Entregáveis**, aguardando sua decisão:
   - Digite `a` para **aprovar** e iniciar a atividade;
   - Digite `e` para **editar/adicionar instruções** (o feedback é injetado diretamente no prompt de execução do agente);
   - Digite `r` para **rejeitar** e interromper o fluxo.
3. **Checkpoint e Retomada Automática:** Todos os artefatos são salvos em `<repo>/.squad/demands/<KEY>/`. Se você interromper o processo no meio ou se um agente falhar, basta rodar o mesmo comando `squad run-workflow` novamente: ele pulará as etapas já concluídas e retomará exatamente do agente onde parou (use `--no-resume` apenas se quiser recomeçar do zero).

### 7.5 Executar Etapas ou Agentes Individualmente

Em todos os comandos abaixo, `--repo` é **opcional** quando o projeto está registrado no `squad workspace`:

```bash
# Rodar apenas Refinamento (PO -> Tech Lead)
~/.local/bin/uv run squad run-demand examples/demands/CLI-25-reativar-e-filtrar-ativo.json --model gemini-3.8-flash-medium

# Rodar apenas os Engenheiros de Software (localiza automaticamente o repositório onde a demanda CLI-25 foi iniciada)
~/.local/bin/uv run squad run-dev CLI-25 --model gemini-3.8-flash-medium
~/.local/bin/uv run squad run-dev CLI-25 --task TASK-2 --model gemini-3.8-flash-medium

# Rodar apenas o QA Explorer (em paralelo/isolado) ou o fluxo completo de QA + Aceite do PO
~/.local/bin/uv run squad run-qa CLI-25 --explore-only --model gemini-3.8-flash-medium
~/.local/bin/uv run squad run-qa CLI-25 --model gemini-3.8-flash-medium

# Rodar qualquer agente de forma avulsa
~/.local/bin/uv run squad list-agents
~/.local/bin/uv run squad run-agent po -i demanda.json --model gemini-3.8-flash-medium
```

### 7.6 Artefatos Gerados por Demanda

Para cada demanda `<KEY>`, o diretório `<repo>/.squad/demands/<KEY>/` armazena toda a trilha auditável:
- `00_demand.json` — Demanda normalizada de entrada;
- `01_refined_story.json` — User stories e critérios de aceite Gherkin gerados pelo PO;
- `02_tech_design.json` — Arquitetura, contrato de API, tarefas de Dev e `qa_handoff` do Tech Lead;
- `03_dev-task-1.json` .. `03_dev-task-N.json` — Código-fonte produzido e testes adicionados por cada Dev;
- `04_test_plan.json` — Matriz de cenários de teste elaborada pelo QA Explorer;
- `05_qa_report.json` — Resultado da auditoria e execução de testes pelo QA Tester;
- `06_po_acceptance.json` — Termo de aceite final do PO e *Release Notes*;
- `workflow_status.json` — Resumo de execução, ciclos de QA/Dev e consumo total de tokens.

---

## 8. Como Expandir o Sistema: Skills, Regras e Novos Agentes

O sistema foi desenhado para evoluir continuamente sem necessidade de alterar código Python para adicionar conhecimentos de arquitetura, Clean Code, segurança ou padrões da sua empresa.

### 8.1 Como Funciona a Biblioteca de Skills (`skills/`)

As skills ficam no diretório [`skills/`](file:///home/flavio/Projetos/Agentes/skills) e seguem o padrão `SKILL.md` (frontmatter YAML + instruções em Markdown), totalmente compatível com as skills do `~/.gemini/skills`.

#### Comandos de Gerenciamento de Skills

```bash
# Listar todas as skills instaladas e seu custo aproximado em tokens
~/.local/bin/uv run squad skills list

# Visualizar o conteúdo completo de uma skill
~/.local/bin/uv run squad skills show api-design-and-code-reviewer

# Importar uma skill existente de qualquer diretório (ex.: ~/.gemini/skills/...)
~/.local/bin/uv run squad skills import /home/flavio/.gemini/skills/pr-review-java-bff

# Criar uma nova skill a partir do template oficial
~/.local/bin/uv run squad skills new java-clean-code
```

#### Modos de Carregamento de Skills (Controle de Tokens)

Ao vincular uma skill a um agente no arquivo `src/squad/agents/<papel>/agent.yaml`, você escolhe um dos 3 modos de carga:

1. **`mode: always`** — O corpo completo da skill é sempre injetado no prompt do agente. Ideal para skills essenciais e enxutas daquele papel (ex.: `spring-boot-4-dev` para o Dev).
2. **`mode: trigger`** — O corpo completo da skill **só é carregado se a entrada contiver alguma das palavras-chave listadas em `triggers`**. Caso contrário, apenas o nome e a descrição de 1 linha entram no prompt. Ideal para skills especializadas ou grandes (ex.: padrões de projeto GoF, mensageria Kafka, segurança OAuth2).
3. **`mode: index`** — Apenas o nome e a descrição curta entram no prompt como referência leve.

Exemplo prático em `src/squad/agents/dev/agent.yaml` adicionando uma nova skill `java-clean-code`:

```yaml
name: dev
role: Engenheiro de Software (Desenvolvedor Java 21 / Spring Boot 4)
require_approval: true
max_retries: 2
skills:
  - name: spring-boot-4-dev
    mode: always
  - name: java-clean-code
    mode: always
  - name: java-design-patterns-reviewer
    mode: trigger
    triggers: [padrão, pattern, strategy, factory, refator, acoplamento, refactor]
  - name: api-design-and-code-reviewer
    mode: index
```

### 8.2 Como Ajustar Regras (`rules.md`) e Checklists (`agent.yaml`)

Cada agente possui sua própria pasta em `src/squad/agents/<papel>/`:
- **`rules.md`**: Regras inegociáveis de comportamento daquele papel (ex.: *"Nunca altere arquivos fora de `src/test/`"*, *"Sempre retorne erros no padrão ProblemDetail RFC 9457"*). Basta editar o arquivo Markdown e a regra passa a valer imediatamente.
- **`readiness_checklist` (no `agent.yaml`)**: Lista de pré-condições que a entrada precisa cumprir para o agente aceitar iniciar o trabalho.
- **`definition_of_done` (no `agent.yaml`)**: Critérios de qualidade que o próprio agente deve cumprir antes de entregar seu artefato.

---

## 9. Como a Squad Ajuda em Múltiplos Projetos de API (Multi-Repo e Monorepo)

O módulo [`workspace.py`](file:///home/flavio/Projetos/Agentes/src/squad/rag/workspace.py) implementa o **Catálogo Híbrido de Projetos** e o **Roteador Determinístico de Demandas (0 tokens)**, permitindo que a Squad opere sobre dezenas de microsserviços (em múltiplos repositórios ou em um monorepo) identificando sozinha quais APIs são impactadas por uma demanda:

```mermaid
flowchart TB
    DEMAND["Demanda Jira / JSON\n(Sem informar --repo)"] --> ROUTER["Roteador de Demandas\n(workspace.py | 0 Tokens LLM)"]
    CATALOG[(".squad/workspace.json\nCatálogo Híbrido:\nscan <raiz> + add <repo>")] --> ROUTER

    subgraph RepoA["Repositório: clientes-api"]
        RA_PROF[".squad/PROJECT_PROFILE.md\n(Camadas MVC, H2/Postgres)"]
        RA_KB[".squad/KNOWLEDGE_BASE.md\n(Histórico CLI-10, CLI-20...)"]
        RA_DB[".squad/index.db"]
    end

    subgraph RepoB["Repositório: pagamentos-api"]
        RB_PROF[".squad/PROJECT_PROFILE.md\n(Arquitetura Hexagonal, Kafka)"]
        RB_KB[".squad/KNOWLEDGE_BASE.md\n(Histórico PAG-01, PAG-02...)"]
        RB_DB[".squad/index.db"]
    end

    subgraph RepoC["Repositório: pedidos-bff"]
        RC_PROF[".squad/PROJECT_PROFILE.md\n(RestClient, Cache, Resiliência)"]
        RC_KB[".squad/KNOWLEDGE_BASE.md\n(Histórico BFF-15...)"]
        RC_DB[".squad/index.db"]
    end

    ROUTER -- "Score de Match:\nLabels + Endpoints + Entidades + BM25" --> RepoA
    ROUTER -- "Score de Match:\nLabels + Endpoints + Entidades + BM25" --> RepoB
    ROUTER -- "Score de Match:\nLabels + Endpoints + Entidades + BM25" --> RepoC
```

### Como o Roteador Identifica os Projetos Afetados (Zero Tokens)
Quando uma demanda chega sem `--repo`, a função [`route_demand`](file:///home/flavio/Projetos/Agentes/src/squad/rag/workspace.py#L223-L320) pontua cada projeto do catálogo combinando 5 sinais determinísticos extraídos do código Java:
1. **Labels/Componentes do Jira vs. Tags/Nome da API** (`+12 pts`);
2. **Endpoints HTTP citados na descrição da demanda** (ex.: `/api/v1/clientes` comparado aos `@RequestMapping` extraídos via Tree-sitter, `+10 pts`);
3. **Nome do serviço ou recurso de negócio no texto** (`+5 a +8 pts`);
4. **Classes/Entidades JPA/Records de domínio mencionadas** (ex.: `Cliente`, `Pagamento`, `+3 pts`);
5. **Busca semântico-léxica cruzada (FTS5 BM25)** nos índices `.squad/index.db` de cada repositório (`+2.5 pts` por hit relevante).

### Benefícios Práticos no Dia a Dia da Engenharia

1. **Padronização Transversal com Adaptação Local:**
   - As **Skills globais** (`skills/`) garantem que todas as APIs da empresa sigam as mesmas boas práticas de design REST (Arnaud Lauret), Design Patterns, Clean Code e Java 21 / Spring Boot 4.
   - Ao mesmo tempo, o **RAG local de cada repositório (`<repo>/.squad/`)** detecta automaticamente o estilo daquele projeto específico (`PROJECT_PROFILE.md` e `Repo Map`), fazendo com que o Tech Lead e os Devs respeitem os pacotes, nomenclaturas e estrutura já existentes em cada microsserviço.

2. **Aceleração na Criação de Novas Funcionalidades (Evolução de APIs):**
   - Transforma descrições funcionais do Jira em histórias refinadas com critérios Gherkin, contratos OpenAPI/REST, código implementado e testes unitários/integração validados pelo Maven em minutos.
   - O trabalho paralelo do `qa-explorer` garante que casos de borda, segurança e regressão de contrato sejam pensados antes mesmo de o código ir para revisão.

3. **Segurança em Alterações e Manutenção de Legado / Microsserviços:**
   - **Análise de Impacto antes de codificar:** O grafo de dependências mostra ao Tech Lead e aos Devs todas as classes e testes afetados ao modificar um método de repositório ou serviço.
   - **Rede de proteção com `mvn test` e Rollback:** Nenhuma alteração gerada por um agente Dev ou QA Tester permanece no repositório se quebrar a compilação ou qualquer teste existente.
   - **Prevenção de *Breaking Changes*:** A skill `api-design-and-code-reviewer` e as regras do Tech Lead auditam se alterações em endpoints existentes mantêm retrocompatibilidade para os consumidores.

4. **Memória Institucional Viva (Redução de Tokens e Onboarding):**
   - O arquivo `.squad/KNOWLEDGE_BASE.md` de cada repositório pode ser versionado no Git junto com a API, funcionando como um histórico vivo de decisões arquiteturais (ADRs), contratos e lições aprendidas de qualidade daquele microsserviço.
   - A cada demanda concluída, a squad conhece melhor o serviço e precisa explorar menos arquivos brutos nas demandas seguintes, otimizando o consumo de tokens e o tempo de resposta.

---

## 10. Governança de Versionamento: Git Flow, Trunk-Based e Pull Request (`gitflow.py`)

O módulo [`gitflow.py`](file:///home/flavio/Projetos/Agentes/src/squad/core/gitflow.py) e a skill [`skills/gitflow/SKILL.md`](file:///home/flavio/Projetos/Agentes/skills/gitflow/SKILL.md) (`mode: always` no agente `dev`) integram o ciclo de desenvolvimento da Squad diretamente ao Git do repositório da API alvo:

1. **Detecção Inteligente da Branch `develop` vs. Pergunta ao Humano:**
   - Se a branch `develop` **já existir** no repositório da API (localmente ou em `origin/develop`), o sistema adota **Git Flow** automaticamente (`base_branch = develop`), **sem perguntar nada ao humano**.
   - **Somente se a branch `develop` NÃO existir**, a CLI pausa e pergunta ao humano se aquele projeto utiliza:
     - **`[g] Git Flow`**: cria a branch `develop` a partir de `main`/`master` e ramifica a demanda a partir de `develop`;
     - **`[t] Trunk-Based`**: **não** cria a branch `develop` em hipótese alguma e ramifica a demanda diretamente de `main`/`master`.
   - A decisão fica salva em `<repo>/.squad/git_strategy.json` para não precisar perguntar novamente nas tarefas seguintes daquele projeto.
2. **Nomenclatura Padronizada da Branch da Demanda:**
   - `feature/<DEMAND_KEY>-<slug>` para histórias e melhorias (`Story`, `Task`);
   - `bugfix/<DEMAND_KEY>-<slug>` para correções de bugs (`Bug`);
   - `hotfix/<DEMAND_KEY>-<slug>` para incidentes críticos (`Hotfix` ou `Bug` com prioridade `Highest`/`Critical`), sempre ramificando de `main`/`master`.
3. **Commits Atômicos por Tarefa (Conventional Commits):**
   - Após cada tarefa do `DevAgent` (`TASK-1`, `TASK-2`, `BUGFIX-1`...) passar 100% no `mvn -B test`, o `GitFlowManager` faz stage apenas dos arquivos listados em `changes` e realiza um commit atômico:
     - `feat(<KEY>): [TASK-1] <descrição>`
     - `fix(<KEY>): [BUGFIX-1] <descrição>`
   - O arquivo `<repo>/.squad/.gitignore` ignora automaticamente `index.db*` e `demands/*/before/` para não sujar os commits da API.
4. **Pull Request para Revisão Humana (Sem Merge Automático):**
   - Após o aceite final do Product Owner (`po-acceptor`), o sistema **nunca faz merge automático** na branch base (`develop` ou `main`).
   - Em vez disso, gera o manifesto `<repo>/.squad/demands/<KEY>/PULL_REQUEST.md`, envia a branch para `origin` (quando configurada), cria o Pull Request (via `gh pr create` ou URL de comparação do provedor Git) e exibe a **URL do Pull Request** tanto no resumo final do terminal quanto no `RELATORIO_ENTREGA.md` para revisão humana.
