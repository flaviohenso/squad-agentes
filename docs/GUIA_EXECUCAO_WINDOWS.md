# Guia Completo de Implantação e Execução no Windows (Sem Permissão de Administrador)

Este guia descreve, passo a passo, como instalar, configurar e operar o **`squad`** (Squad Multi-Agente para APIs Java 21 / Spring Boot 4) em uma máquina **Windows 10 / Windows 11** corporativa:

- **100% sem permissão de Administrador** (toda a instalação, ferramentas portáteis, pacotes Python e variáveis de ambiente ficam no perfil do usuário `C:\Users\<SeuUsuario>\`);
- Compatível com **Claude Code (`claude`)** (recomendado no Windows por não ter limite de 32 KB de linha de comando) e **Antigravity CLI (`agy`)**;
- Operando sobre um ou vários repositórios Java/Maven locais.

---

## Sumário

1. [Por que funciona sem Administrador](#1-por-que-funciona-sem-administrador)
2. [Escolha do Provedor de LLM (`claude` vs `agy`)](#2-escolha-do-provedor-de-llm-claude-vs-agy)
3. [Passo 1 — Preparar o Ambiente Windows (Zero-Admin)](#3-passo-1--preparar-o-ambiente-windows-zero-admin)
4. [Passo 2 — Instalar o Projeto `squad` no Windows](#4-passo-2--instalar-o-projeto-squad-no-windows)
5. [Passo 3 — Cadastrar Seus Repositórios Java (`squad workspace`)](#5-passo-3--cadastrar-seus-repositórios-java-squad-workspace)
6. [Passo 4 — Executar Demandas, Gates Humanos e Retomada](#6-passo-4--executar-demandas-gates-humanos-e-retomada)
7. [Passo 5 — Relatórios de Entrega e Pull Request](#7-passo-5--relatórios-de-entrega-e-pull-request)
8. [Proxy, Certificados Corporativos e Boas Práticas no Windows](#8-proxy-certificados-corporativos-e-boas-práticas-no-windows)
9. [Troubleshooting (Problemas Comuns no Windows)](#9-troubleshooting-problemas-comuns-no-windows)

---

## 1. Por que funciona sem Administrador

Nenhum componente do `squad` requer privilégios elevados (`UAC` / `Run as Administrator`) ou instaladores `.msi`:

| Componente | Precisa de Admin? | Como funciona no modo Zero-Admin |
| :--- | :---: | :--- |
| **`uv` + Python 3.12+** | **Não** | O `uv.exe` é um binário único em `%USERPROFILE%\.local\bin\`. Ele baixa e gerencia o Python isoladamente em `%APPDATA%\uv\python\` sem tocar em `C:\Program Files` nem no registro do sistema. |
| **Dependências Python** (`pydantic`, `pyyaml`, `typer`, `tree-sitter`, `tree-sitter-java`) | **Não** | Todas possuem *wheels* pré-compilados para Windows (`win_amd64.whl`). **Não exige** Visual Studio Build Tools nem compilador C/C++. |
| **Banco RAG (`SQLite FTS5`)** | **Não** | Usa o `sqlite3` embutido no Python, gravando apenas o arquivo `<repo>\.squad\index.db`. Não instala serviço nem banco externo. |
| **JDK 21, Maven, Git e `gh`** | **Não** | Se não estiverem instalados na máquina, todos podem ser extraídos via pacotes **`.zip` portáteis** em `%USERPROFILE%\tools\`. Para Maven, o [`BuildRunner`](../src/squad/core/sandbox.py#L32-L109) também detecta automaticamente `mvnw.cmd` dentro do repositório Java. |
| **Variáveis de Ambiente** | **Não** | `PYTHONUTF8`, `JAVA_HOME`, `SQUAD_PROVIDER`, `SQUAD_PROFILE`, `SQUAD_MAX_TOKENS`, `SQUAD_MAX_COST_USD` e `PATH` são configuradas no escopo **Variáveis de usuário** (`HKEY_CURRENT_USER\Environment`). |
| **GPO bloqueando `.ps1` no PowerShell** | **Não** | Todos os comandos funcionam normalmente no **Prompt de Comando (`cmd.exe`)** ou invocando `uv run squad ...` (sem precisar rodar `.venv\Scripts\activate.ps1`). |

---

## 2. Escolha do Provedor de LLM (`claude` vs `agy`)

Em [`src/squad/core/llm.py`](../src/squad/core/llm.py#L437-L482), a seleção funciona assim:

- **`--provider auto` (padrão):** usa a variável `SQUAD_PROVIDER` se definida; caso contrário, procura `agy` no `PATH` e, se não encontrar, procura `claude`.
- **`--provider claude` (Recomendado no Windows):**
  - O `ClaudeCodeProvider` executa `claude -p --output-format json --permission-mode plan --no-session-persistence --tools ""` e envia o prompt completo via **`stdin`**.
  - **Vantagem crítica no Windows:** contorna totalmente o limite de **32.767 caracteres** da API `CreateProcessW` do Windows, permitindo enviar skills e múltiplos arquivos Java completos sem truncamento.
- **`--provider agy`:**
  - O `AntigravityProvider` passa o prompt na linha de comando (`-p=...`).
  - No Windows (`os.name == "nt"`), quando o prompt excede `WINDOWS_MAX_PROMPT_CHARS` (`30_000` caracteres), ele trunca automaticamente o miolo do prompt preservando início (regras/entrada) e fim (schema JSON/erros). Para demandas com muitos arquivos no `DevAgent`, prefira `--provider claude` quando disponível.

---

## 3. Passo 1 — Preparar o Ambiente Windows (Zero-Admin)

> [!TIP]
> Prefira criar sua pasta de trabalho em um caminho curto dentro do seu usuário, como `C:\Users\<SeuUsuario>\dev\`, para reduzir o risco de atingir limites de tamanho de caminho do Windows ao usar `git worktree` e pacotes Java profundos.

### 3.1 Configurar UTF-8 (Obrigatório no Windows)

Os subprocessos do Maven (`BuildRunner`) e saídas de console do Windows podem usar `cp1252` por padrão. Configure `PYTHONUTF8=1` no seu usuário para evitar `UnicodeDecodeError`:

No **Prompt de Comando (`cmd.exe`)**:
```cmd
setx PYTHONUTF8 1
```

*(Opcional, para fixar o Claude Code como padrão sem precisar passar `--provider claude`:)*
```cmd
setx SQUAD_PROVIDER claude
```

Feche e reabra o terminal após usar `setx` para que as variáveis entrem em vigor.

*(Alternativa via **PowerShell**, caso esteja liberado:)*
```powershell
[System.Environment]::SetEnvironmentVariable("PYTHONUTF8", "1", "User")
$env:PYTHONUTF8 = "1"
```

### 3.2 Instalar o `uv` (sem Admin)

#### Opção A — Via PowerShell (se scripts estiverem liberados)
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

#### Opção B — Via `.zip` oficial (se a política da empresa bloquear scripts `.ps1`)
1. Baixe `uv-x86_64-pc-windows-msvc.zip` em `https://github.com/astral-sh/uv/releases/latest`.
2. Extraia `uv.exe` para `C:\Users\<SeuUsuario>\.local\bin\uv.exe`.
3. Pressione a tecla **Windows**, digite **`Editar variáveis de ambiente para a sua conta`** (não pede Admin), selecione `Path` em **Variáveis de usuário**, clique em **Editar** → **Novo** e adicione:
   ```text
   C:\Users\<SeuUsuario>\.local\bin
   ```

Abra um novo terminal (`cmd.exe` ou PowerShell) e valide:
```cmd
uv --version
```

### 3.3 Verificar ou Instalar JDK 21, Maven, Git e CLI de LLM (Sem Admin)

Verifique o que já existe na máquina:
```cmd
java -version
mvn -version
git --version
claude --version
```
*(Ou `agy --version`, se estiver usando Antigravity CLI.)*

Se algum deles faltar e você não puder rodar instaladores `.msi`/`.exe` com elevação, use versões portáteis em `C:\Users\<SeuUsuario>\tools\`:

1. **JDK 21 portátil (`.zip`):**
   - Baixe o **`.zip`** (não `.msi`) do Eclipse Temurin 21 (`Windows x64`) em `https://adoptium.net/temurin/releases/?version=21&os=windows&arch=x64&package=jdk`.
   - Extraia em `C:\Users\<SeuUsuario>\tools\jdk-21`.
   - Nas **Variáveis de usuário** (sem Admin): crie `JAVA_HOME=C:\Users\<SeuUsuario>\tools\jdk-21` e adicione `%JAVA_HOME%\bin` ao `Path` do usuário.
2. **Apache Maven portátil (`.zip`):**
   - Baixe `apache-maven-3.9.x-bin.zip` em `https://maven.apache.org/download.cgi`.
   - Extraia em `C:\Users\<SeuUsuario>\tools\maven` e adicione `C:\Users\<SeuUsuario>\tools\maven\bin` ao `Path` do usuário.
   - *(Observação: se os seus projetos Spring Boot já tiverem `mvnw.cmd`, o `squad` usa `mvnw.cmd` automaticamente quando `mvn` não está no `PATH`.)*
3. **Git portátil (obrigatório para branches e `worktrees`):**
   - Se `git --version` falhar, baixe **MinGit** (`MinGit-*-64-bit.zip`) ou **PortableGit** (`PortableGit-*-64-bit.7z.exe` — autoextraível sem Admin) em `https://git-scm.com/downloads/win`.
   - Extraia em `C:\Users\<SeuUsuario>\tools\git` e adicione `C:\Users\<SeuUsuario>\tools\git\cmd` ao `Path` do usuário.
4. **GitHub CLI (`gh`) portátil (opcional, só para abertura automática de PR no GitHub):**
   - Baixe o `.zip` do `gh` para Windows em `https://github.com/cli/cli/releases/latest` e extraia `bin\gh.exe` em `%USERPROFILE%\.local\bin\`. Sem `gh`, o `squad` ainda faz `git push`, gera `PULL_REQUEST.md` e exibe a URL de criação do PR no navegador.

Configure o Git no escopo do usuário (sem Admin):
```cmd
git config --global core.autocrlf input
git config --global core.longpaths true
git config --global user.name "Seu Nome"
git config --global user.email "seu.email@empresa.com"
```

---

## 4. Passo 2 — Instalar o Projeto `squad` no Windows

### 4.1 Obter o projeto no perfil do usuário

**Via Git (recomendado):**
```cmd
mkdir C:\Users\%USERNAME%\dev 2>nul
cd C:\Users\%USERNAME%\dev
git clone <URL_DO_REPOSITORIO_AGENTES> Agentes
cd Agentes
```

**Ou copiando a pasta manualmente (ex.: do Linux/WSL para o Windows):**
Copie `pyproject.toml`, `uv.lock`, `README.md`, `docs\`, `skills\`, `src\`, `tests\` e `examples\` para `C:\Users\<SeuUsuario>\dev\Agentes` e remova eventuais artefatos de ambiente Linux antes de sincronizar:
```cmd
cd C:\Users\%USERNAME%\dev\Agentes
rmdir /s /q .venv 2>nul
del /f /q .squad\workspace.json 2>nul
```

### 4.2 Criar o ambiente virtual e instalar o comando `squad`

No `cmd.exe`, dentro da pasta `Agentes`:
```cmd
uv sync
uv tool install --editable .
```

- `uv sync` baixa o Python compatível (`>=3.11`, usando `3.12`) e instala as dependências em `.venv\` dentro do projeto.
- `uv tool install --editable .` instala o executável `squad.exe` em `%USERPROFILE%\.local\bin\`, permitindo rodar `squad ...` de qualquer diretório (desde que `%USERPROFILE%\.local\bin` esteja no `Path` do usuário). Se preferir não instalar globalmente, basta usar `uv run squad ...` a partir da pasta `Agentes`.

### 4.3 Validar a instalação

```cmd
uv run squad --help
uv run squad list-agents
uv run squad skills list
```

**Sobre a suíte de testes (`pytest`) no Windows:**
```cmd
uv run pytest -q -k "not (test_success_parses_response_and_usage or test_error_status_raises or test_hang_after_json_output_still_succeeds_quickly)"
```
> [!NOTE]
> Em [`tests/test_llm_provider.py`](../tests/test_llm_provider.py#L11-L63), 3 testes unitários do `AntigravityProvider` criam scripts simulados com `#!/usr/bin/env bash` e `chmod`, que são específicos de ambiente POSIX/Linux e falham no Windows nativo ao tentar executar o script via `subprocess.Popen`. Os demais testes da suíte são multiplataforma.

---

## 5. Passo 3 — Cadastrar Seus Repositórios Java (`squad workspace`)

Os repositórios de APIs Java 21 / Spring Boot 4 devem ficar fora da pasta `Agentes` (por exemplo, em `C:\Users\<SeuUsuario>\dev\apis\`):

```cmd
cd C:\Users\%USERNAME%\dev\Agentes

:: Opção A: escanear recursivamente uma pasta com vários repositórios ou monorepo
uv run squad workspace scan C:\Users\%USERNAME%\dev\apis

:: Opção B: registrar um repositório avulso com tags opcionais
uv run squad workspace add C:\Users\%USERNAME%\dev\pagamentos-api --tag pix --tag cobranca

:: Conferir projetos, endpoints e entidades indexadas
uv run squad workspace list
```

Comandos úteis de inspeção do RAG (custo zero de LLM):
```cmd
uv run squad profile C:\Users\%USERNAME%\dev\apis\clientes-api
uv run squad map C:\Users\%USERNAME%\dev\apis\clientes-api
uv run squad impact C:\Users\%USERNAME%\dev\apis\clientes-api ClienteRepository
```

---

## 6. Passo 4 — Executar Demandas, Gates Humanos e Retomada

### 6.1 Testar roteamento, converter exportações do Jira e executar o fluxo completo

```cmd
cd C:\Users\%USERNAME%\dev\Agentes

:: (Opcional) Converter história exportada do Jira (.txt, .md ou .xml) para JSON antes de rodar
uv run squad parse-demand C:\caminho\PROJ-123.txt -o PROJ-123.json

:: Simula qual(is) API(s) do catálogo serão afetadas pela demanda (0 tokens) — aceita .json, .txt, .md ou .xml
uv run squad workspace route examples\demands\CLI-25-reativar-e-filtrar-ativo.json

:: Executa o workflow completo usando Claude Code (recomendado no Windows)
uv run squad run-workflow examples\demands\CLI-25-reativar-e-filtrar-ativo.json --provider claude --profile balanced

:: Fast-track quando PO e Tech Lead humanos já definiram critérios e abordagem técnica
uv run squad run-workflow C:\caminho\PROJ-123.txt --skip-po --tech-spec C:\caminho\spec.md --provider claude --profile eco

:: (Opcional) Ajustar ou desativar o Circuit Breaker FinOps (padrão: 1500000 tokens / USD 5.00; 0 = ilimitado)
uv run squad run-workflow examples\demands\CLI-25-reativar-e-filtrar-ativo.json --provider claude --max-tokens 2000000 --max-cost-usd 8.0
```

Para informar o repositório explicitamente (sem depender do catálogo):
```cmd
uv run squad run-workflow C:\caminho\demanda.json --repo C:\Users\%USERNAME%\dev\apis\clientes-api --provider claude --model sonnet
```

Para acompanhar o progresso em tempo real em uma segunda janela do `cmd.exe`:
```cmd
uv run squad watch CLI-25
```

### 6.2 Como funcionam os Gates Humanos e Checkpoints

1. **Aprovação de agentes (`[a]provar / [e]ditar / [r]ejeitar`):**
   - Na configuração atual, os agentes com aprovação humana habilitada (`require_approval: true`) são **`po`**, **`tech-lead`** e **`po-acceptor`**.
   - Os agentes **`qa-explorer`**, **`dev`** (em ondas topológicas com `git worktree` isolada por tarefa) e **`qa-tester`** executam automaticamente (`require_approval: false`).
2. **Estratégia Git (`Git Flow` vs `Trunk-Based`):**
   - Se a branch `develop` já existir no repositório da API, o `squad` adota **Git Flow** automaticamente.
   - Se `develop` **não** existir, o terminal perguntará uma única vez **`[g]itflow`** ou **`[t]runk-based`** e salvará a escolha em `<repo>\.squad\git_strategy.json`.
3. **Perguntas em aberto ou impedimentos escalados:**
   - Se o PO gerar `open_questions` ou algum agente escalar um impedimento ao humano, você pode responder na hora (quando solicitado) ou pausar e responder depois via CLI:
     ```cmd
     uv run squad answer CLI-27 "Sua resposta de negócio"
     uv run squad resolve CLI-28 "Sua decisão para o impedimento"
     ```
   - Depois de responder, basta rodar novamente `uv run squad run-workflow ...` para retomar do checkpoint salvo em `<repo>\.squad\demands\<KEY>\` (use `--no-resume` apenas se quiser recomeçar do zero).

### 6.3 Comandos por etapa ou agente avulso

```cmd
uv run squad run-demand examples\demands\CLI-25-reativar-e-filtrar-ativo.json --provider claude --model sonnet
uv run squad run-dev CLI-25 --provider claude --model sonnet
uv run squad run-qa CLI-25 --provider claude --model sonnet
```

---

## 7. Passo 5 — Relatórios de Entrega e Pull Request

Ao concluir uma demanda:
- O relatório detalhado é gerado em `<repo>\.squad\demands\<KEY>\RELATORIO_ENTREGA.md` (com KPIs, diagramas Mermaid, diff Antes vs. Depois, análise de tokens/tempo/custo estimado em `USD` e trilha de auditoria `security_audit.jsonl`).
- O manifesto de PR é salvo em `<repo>\.squad\demands\<KEY>\PULL_REQUEST.md`, a branch da demanda é enviada ao `origin` (quando configurado) e **nenhum merge automático** é feito na branch base (`develop`/`main`).
- Para consultar ou reimprimir no terminal:
  ```cmd
  uv run squad report CLI-25
  uv run squad report CLI-25 --markdown
  ```

---

## 8. Proxy, Certificados Corporativos e Boas Práticas no Windows

1. **Certificados TLS corporativos (Zscaler, Netskope, proxy HTTPS) sem Admin:**
   - Para o `uv` aceitar a cadeia de certificados instalada no Windows do usuário:
     ```cmd
     setx UV_NATIVE_TLS true
     ```
   - Se houver proxy HTTP/HTTPS corporativo, configure no escopo do usuário (`setx HTTP_PROXY ...` e `setx HTTPS_PROXY ...`).
   - Para o **Maven** aceitar certificados da empresa sem editar o `cacerts` do JDK como Admin:
     ```cmd
     setx MAVEN_OPTS "-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT"
     ```
   - Configure o repositório interno (Nexus/Artifactory) em `C:\Users\<SeuUsuario>\.m2\settings.xml`.
2. **Controle do que entra no Git das APIs:**
   - O `GitFlowManager` cria automaticamente `<repo>\.squad\.gitignore` com `*` para impedir que `index.db*`, `worktrees/` e `demands/*/before/` sujem commits de código.
   - Se quiser versionar apenas a memória/relatórios (`KNOWLEDGE_BASE.md`, `PROJECT_PROFILE.md`, `RELATORIO_ENTREGA.md`), ajuste `<repo>\.squad\.gitignore` conforme a política do seu time.

3. **Monitoramento e Aprovação Remota via Telegram (Opcional / Fail-Safe):**
   - Funciona normalmente atrás de proxy corporativo usando as mesmas variáveis `HTTP_PROXY` / `HTTPS_PROXY` e suporte nativo a terminal Windows (`msvcrt`), sem precisar abrir portas no firewall nem instalar bibliotecas extras:
     ```cmd
     uv run squad telegram chat-id --token SEU_BOT_TOKEN --save
     uv run squad telegram check
     uv run squad run-workflow PROJ-123.txt --telegram
     ```
   - Se a rede da empresa bloquear `api.telegram.org`, o `squad` registra apenas um aviso no dashboard e continua funcionando 100% pelo terminal local.

---

## 9. Troubleshooting (Problemas Comuns no Windows)

| Sintoma no Windows | Causa Provável | Solução (Sem Admin) |
| :--- | :--- | :--- |
| `O arquivo .ps1 não pode ser carregado porque a execução de scripts foi desabilitada` | GPO corporativa bloqueou scripts PowerShell. | Use o **Prompt de Comando (`cmd.exe`)** ou execute `uv run squad ...` diretamente (não precisa ativar `.venv\Scripts\activate.ps1`). |
| `'uv' não é reconhecido como um comando interno ou externo` | `%USERPROFILE%\.local\bin` não está no `Path` do usuário ou o terminal não foi reaberto. | Adicione `C:\Users\<SeuUsuario>\.local\bin` em **Variáveis de usuário** → `Path` e abra um novo terminal. |
| `Binário 'claude' não encontrado no PATH` (ou `'agy'`) | Pasta da CLI não está no `Path` do usuário. | Rode `where claude` no terminal onde o Claude Code funciona e adicione esse diretório ao `Path` das variáveis de usuário. |
| `UnicodeDecodeError: 'charmap' codec can't decode byte` | Terminal/Python rodando em `cp1252`. | Rode `setx PYTHONUTF8 1` e abra uma nova janela do terminal. |
| `Executável 'mvn' não encontrado no PATH nem wrapper mvnw` | Maven não está no `Path` do usuário e o projeto não tem `mvnw.cmd`. | Extraia o Apache Maven `.zip` em `%USERPROFILE%\tools\maven` e adicione `\bin` ao `Path` do usuário. |
| Erro SSL/TLS ao rodar `uv sync` ou `mvn test` em rede corporativa | Proxy com inspeção SSL sem certificado no truststore padrão. | Configure `setx UV_NATIVE_TLS true` e `setx MAVEN_OPTS "-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT"`, e reinicie o terminal. |
| Falha ao remover/criar `.squad\worktrees` (`PermissionError` / arquivo em uso) | Antivírus, Windows Search ou IDE (IntelliJ/VS Code) travando pasta temporária de `git worktree`. | Use caminhos curtos (ex.: `C:\Users\<Usuario>\dev\`), marque `.squad\worktrees` como excluída na IDE e habilite `git config --global core.longpaths true`. |
| Erro de `WinError 193` em `tests\test_llm_provider.py` ao rodar `pytest` | Os 3 mocks de `agy` nesse arquivo usam `#!/usr/bin/env bash`. | Execute os testes filtrando esses 3 mocks POSIX com o comando da Seção 4.3. |
