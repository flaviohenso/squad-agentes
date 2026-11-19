---
name: gitflow
description: Governança de versionamento Git Flow e Trunk-Based Development, nomenclatura de branches por demanda, commits atômicos (Conventional Commits) após build verde e criação de Pull Request para revisão humana.
---
# Git Flow & Trunk-Based Development — Guia para Engenheiros da Squad

## 1. Estratégia de Branches do Projeto (`Git Flow` vs `Trunk-Based`)
- **Detecção Automática:**
  - Se a branch `develop` **já existir** no repositório (local ou em `origin/develop`), o projeto opera em **Git Flow** (`base_branch = develop` para `feature/*` e `bugfix/*`, ou `main`/`master` para `hotfix/*`).
  - Se a branch `develop` **não existir**, o humano define se o repositório utiliza **Git Flow** (criando `develop` a partir de `main`/`master`) ou **Trunk-Based Development** (sem criar `develop`, ramificando diretamente de `main`/`master`).
- **Nomenclatura da Branch da Demanda:**
  - Novas funcionalidades (`Story`, `Task`, `Feature`): `feature/<DEMAND_KEY>-<slug>` (ex.: `feature/CLI-25-reativar-cliente-inativo`)
  - Correções de defeitos (`Bug`): `bugfix/<DEMAND_KEY>-<slug>` (ex.: `bugfix/CLI-30-corrigir-paginacao`)
  - Correções emergenciais (`Hotfix` ou prioridade `Highest`/`Critical` em Bug): `hotfix/<DEMAND_KEY>-<slug>`
- **Branches Isoladas por Tarefa (Execução Paralela):**
  - Cada tarefa (`TASK-1`, `TASK-2`...) é implementada em uma branch/worktree própria (`task/<DEMAND_KEY>/<task-id>`) criada a partir da branch principal da demanda.
  - Após build verde e commit atômico, a branch da tarefa é mergeada (`--no-ff`) de volta para a branch principal da demanda e a branch temporária da tarefa é removida.
  - Tarefas impedidas nunca são mergeadas na branch da demanda.

## 2. Commits Atômicos por Tarefa (Conventional Commits)
- Cada tarefa (`TASK-1`, `TASK-2`, `BUGFIX-1`, etc.) gera **exatamente um commit atômico** na branch da demanda, mas **somente após** o build e os testes automatizados (`mvn -B test`) passarem 100%.
- Caso o build/testes falhem, o snapshot anterior dos arquivos é restaurado e **nenhum commit quebrado** é registrado no histórico.
- Preencha sempre o campo `commit_message` no JSON de saída (`DevOutput`) seguindo o padrão **Conventional Commits**:
  - Formato: `<tipo>(<DEMAND_KEY>): [<TASK_ID>] <descrição curta no imperativo em português>`
  - Tipos permitidos:
    - `feat`: nova funcionalidade, endpoint, método de negócio ou entidade (`TASK-*` de camada `entity`, `repository`, `service`, `controller`, `dto`)
    - `fix`: correção de bug ou ciclo de correção apontado pelo QA (`BUGFIX-*`)
    - `refactor`: refatoração sem alterar contrato externo
    - `test`: criação ou ajuste exclusivo de testes automatizados
  - Exemplos:
    - `feat(CLI-25): [TASK-1] adicionar metodo reativar no ClienteService e endpoint PATCH`
    - `test(CLI-25): [TASK-2] cobrir cenarios de reativacao e idempotencia nos testes unitarios`
    - `fix(CLI-25): [BUGFIX-1] corrigir status HTTP ao reativar cliente inexistente`

## 3. Escopo Limpo de Stage e Pull Request para Revisão Humana
- Apenas os arquivos listados em `changes` pertencentes à tarefa são adicionados ao stage (`git add <arquivos>`). Artefatos operacionais de runtime em `.squad/index.db*` ou `.squad/demands/*/before/` nunca devem poluir commits de código.
- **Proibição de Merge Automático:** O aceite final do Product Owner (`po-acceptor`) **não realiza merge automático** na branch base (`develop` ou `main`). Ao final do workflow aprovado, a branch da demanda é enviada/preparada e um **Pull Request (PR)** é aberto (ou sua URL de criação/comparação é disponibilizada) para revisão e merge humano.
