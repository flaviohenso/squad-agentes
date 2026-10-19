# Guia Completo de Implantação e Execução da Squad Multi-Agente no Windows (Com Claude Code e Zero-Admin)

Este documento descreve, passo a passo e em nível de detalhe operacional, tudo o que você precisa fazer para instalar, configurar e operar a **Squad Multi-Agente (`squad`)** em uma máquina **Windows 10 / Windows 11** corporativa:
- Utilizando o **Claude Code (`claude`)** (ou Antigravity `agy`) como motor de LLM;
- **Sem necessitar de permissão de Administrador** no Windows (instalação 100% em escopo de usuário `C:\Users\<SeuUsuario>\`);
- Operando sobre múltiplos repositórios de APIs em **Java 21 + Spring Boot 4**.

---

## Sumário

1. [Arquitetura de Execução no Windows (Claude Code + Zero-Admin)](#1-arquitetura-de-execução-no-windows-claude-code--zero-admin)
2. [Como o `squad` Funciona sem Permissão de Administrador no Windows](#2-como-o-squad-funciona-sem-permissão-de-administrador-no-windows)
3. [Passo 1 — Preparação do Ambiente Windows (100% Sem Admin)](#3-passo-1--preparação-do-ambiente-windows-100-sem-admin)
4. [Passo 2 — Transferindo e Instalando o Agente `squad` no Windows](#4-passo-2--transferindo-e-instalando-o-agente-squad-no-windows)
5. [Passo 3 — Cadastrando Seus Repositórios Java 21 / Spring Boot 4 (`squad workspace`)](#5-passo-3--cadastrando-seus-repositórios-java-21--spring-boot-4-squad-workspace)
6. [Passo 4 — Executando Demandas com o Claude Code no Windows](#6-passo-4--executando-demandas-com-o-claude-code-no-windows)
7. [Passo 5 — Relatório de Entrega (`RELATORIO_ENTREGA.md`) e Auditoria](#7-passo-5--relatório-de-entrega-relatorio_entregamd-e-auditoria)
8. [Configurações Corporativas (Nexus, Docker/Testcontainers, Gitignore)](#8-configurações-corporativas-nexus-dockertestcontainers-gitignore)
9. [Troubleshooting (Solução de Problemas Comuns no Windows)](#9-troubleshooting-solução-de-problemas-comuns-no-windows)

---

## 1. Arquitetura de Execução no Windows (Claude Code + Zero-Admin)

```mermaid
flowchart TB
    subgraph WinUser["Perfil do Usuário no Windows (C:\\Users\\<SeuUsuario>\\ — Sem Admin)"]
        USER(["Desenvolvedor / Tech Lead\n(Aprova etapas: [a] / [e] / [r])"])
        CLI["CLI: squad.exe\n(Python 3.12 em %APPDATA%\\uv)"]
        CAT[(".squad\\workspace.json\nCatálogo Híbrido de Projetos")]
        SKILLS["skills\\\n(Spring Boot 4, REST API, Design Patterns)"]
        CLAUDE["Claude Code CLI (claude)\n(claude -p --output-format json --tools '')"]
        MVN["Apache Maven + JDK 21\n(mvn.cmd ou mvnw.cmd -B test)"]
    end

    subgraph Repos["Repositórios Locais no Windows (C:\\ ou D:\\)"]
        R1["C:\\Users\\<Usuario>\\Projetos\\clientes-api\n└─ .squad\\ (index.db, KNOWLEDGE_BASE.md)"]
        R2["C:\\Users\\<Usuario>\\Projetos\\pedidos-api\n└─ .squad\\ (index.db, KNOWLEDGE_BASE.md)"]
        R3["D:\\Microservicos\\pagamentos-api\n└─ .squad\\ (index.db, KNOWLEDGE_BASE.md)"]
    end

    USER --> CLI
    CLI --> CAT
    CLI --> SKILLS
    CLI -- "Prompt via stdin (Sem limite de 32 KB!)" --> CLAUDE
    CLI -- "Validação de Build e Testes" --> MVN
    CAT -- "Roteamento Automático (0 Tokens)" --> R1 & R2 & R3
    MVN --> R1 & R2 & R3
```

### Como o `ClaudeCodeProvider` ([`src/squad/core/llm.py`](file:///home/flavio/Projetos/Agentes/src/squad/core/llm.py)) integra com o Claude Code:
1. **Detecção Automática (`--provider auto`):**
   - Na máquina Windows onde você tem o `claude` instalado (e não tem `agy`), o `squad` detecta automaticamente o binário `claude` no `PATH` e ativa o `ClaudeCodeProvider`.
   - Você também pode fixar explicitamente com `--provider claude` ou definindo a variável de ambiente `SQUAD_PROVIDER=claude`.
2. **Envio de Prompt via `stdin` (Zero Limite de Caracteres no Windows):**
   - O `ClaudeCodeProvider` invoca `claude -p --output-format json --permission-mode plan --no-session-persistence --tools ""` e transmite todo o prompt (regras + skills + contexto RAG) via **`stdin`**.
   - Isso **elimina completamente o limite de 32.767 caracteres** da linha de comando do Windows (`CreateProcessW`).
3. **Desativação Nativa de Ferramentas (`--tools ""`):**
   - Passa `--tools ""` para que o Claude Code responda diretamente com o JSON estruturado em um único turno rápido, sem tentar rodar comandos Bash/PowerShell por conta própria.
4. **Contabilização Real de Custos e Tokens:**
   - Extrai automaticamente `input_tokens`, `cache_read_input_tokens`, `output_tokens` e `total_cost_usd` do JSON do Claude Code e exibe no relatório final.

---

## 2. Como o `squad` Funciona sem Permissão de Administrador no Windows

Nenhum componente da Squad exige privilégios de Administrador (`Run as Administrator` / UAC):

| Componente | Precisa de Admin? | Como funciona no modo Zero-Admin (Usuário Comum) |
| :--- | :---: | :--- |
| **Gerenciador `uv` + Python 3.12** | **Não** | O `uv.exe` é apenas um executável único salvo em `C:\Users\<SeuUsuario>\.local\bin\uv.exe`. Ele baixa o Python 3.12 isolado em `%APPDATA%\uv\python` sem tocar no Registro do Sistema nem em `C:\Program Files`. |
| **Bibliotecas (`tree-sitter-java`, `pydantic`, `typer`)** | **Não** | Todas têm pacotes binários pré-compilados (*wheels* `win_amd64.whl`). **Não exige** Visual Studio Build Tools nem compilador C/C++. |
| **Banco RAG (`SQLite FTS5`)** | **Não** | Já vem embutido na biblioteca padrão do Python (`sqlite3`). Não instala serviço de banco de dados. |
| **Variáveis de Ambiente (`PYTHONUTF8`, `PATH`, `JAVA_HOME`)** | **Não** | São gravadas no escopo `"User"` (`HKEY_CURRENT_USER\Environment`), que qualquer usuário comum do Windows tem permissão total para editar. |
| **Bloqueio de `.ps1` no PowerShell (GPO Corporativa)** | **Não** | Se a sua empresa bloquear scripts `.ps1` no PowerShell, você pode usar o **Prompt de Comando (`cmd.exe`)** ou chamar diretamente o executável `uv.exe run squad ...` (não é necessário rodar `.venv\Scripts\activate.ps1`). |
| **Java 21 / Maven / Git** | **Não** | Se ainda não estiverem instalados na máquina e você não puder rodar instaladores `.msi`, basta extrair os pacotes **`.zip` portáteis** em `C:\Users\<SeuUsuario>\tools\` (veja a Seção 3.3). |

---

## 3. Passo 1 — Preparação do Ambiente Windows (100% Sem Admin)

Você pode usar tanto o **PowerShell normal (sem Admin)** quanto o **Prompt de Comando (`cmd.exe`)**.

### 3.1 Configurar UTF-8 e Variáveis do Usuário (Sem Admin)

No **PowerShell (usuário comum)**:
```powershell
# Configura o Python para usar UTF-8 por padrão no seu usuário (não requer Admin)
[System.Environment]::SetEnvironmentVariable("PYTHONUTF8", "1", "User")
$env:PYTHONUTF8 = "1"

# Define o Claude Code como provedor padrão no seu usuário (opcional, pois a auto-detecção já o encontra)
[System.Environment]::SetEnvironmentVariable("SQUAD_PROVIDER", "claude", "User")
$env:SQUAD_PROVIDER = "claude"
```

*(Alternativa pelo **Prompt de Comando `cmd.exe`** caso prefira não usar PowerShell:)*
```cmd
setx PYTHONUTF8 1
setx SQUAD_PROVIDER claude
```

### 3.2 Instalar o `uv` (Python 3.12+) Sem Permissão de Administrador

#### Opção 1 — Via PowerShell (se scripts estiverem liberados para o usuário):
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

#### Opção 2 — Via Download Direto do `.zip` (Caso o PowerShell `.ps1` seja bloqueado pela empresa):
1. Baixe pelo navegador o arquivo oficial:
   `https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip`
2. Extraia o arquivo `uv.exe` dentro da pasta `C:\Users\<SeuUsuario>\.local\bin\`
3. Adicione `C:\Users\<SeuUsuario>\.local\bin` ao `PATH` da sua conta:
   - Pressione a tecla **Windows** e digite: **`Editar variáveis de ambiente para a sua conta`** (essa tela é do seu usuário e **não pede senha de Administrador**);
   - Na caixa superior (**Variáveis de usuário**), selecione `Path` → **Editar** → **Novo** → adicione `C:\Users\<SeuUsuario>\.local\bin` → **OK**.

Feche e reabra o terminal e verifique:
```cmd
uv --version
```

### 3.3 Verificar Java 21, Maven, Git e Claude Code (Com Alternativa Portátil Sem Admin)

Rode no terminal (`PowerShell` ou `cmd.exe`):
```cmd
java -version
mvn -version
git --version
claude --version
```

> [!TIP]
> **E se faltar o JDK 21 ou o Maven e eu não tiver permissão de Administrador para instalar `.msi`?**
> 1. Crie uma pasta no seu usuário: `C:\Users\<SeuUsuario>\tools\`
> 2. **JDK 21 Portátil (`.zip`):** Baixe o arquivo **`.zip`** (e não `.msi`) do Eclipse Temurin 21 em [adoptium.net](https://adoptium.net/temurin/releases/?version=21&os=windows&arch=x64&package=jdk) e extraia em `C:\Users\<SeuUsuario>\tools\jdk-21`.
> 3. **Apache Maven Portátil (`.zip`):** Baixe o `apache-maven-3.9.x-bin.zip` em [maven.apache.org/download.cgi](https://maven.apache.org/download.cgi) e extraia em `C:\Users\<SeuUsuario>\tools\maven`. *(Ou simplesmente tenha o `mvnw.cmd` dentro dos seus repositórios Spring Boot, que o `squad` usa automaticamente!).*
> 4. Abra **"Editar variáveis de ambiente para a sua conta"** (sem Admin):
>    - Crie `JAVA_HOME` = `C:\Users\<SeuUsuario>\tools\jdk-21`
>    - Edite `Path` do usuário e adicione `%JAVA_HOME%\bin` e `C:\Users\<SeuUsuario>\tools\maven\bin`.

Configure também no Git do seu usuário (não requer Admin):
```cmd
git config --global core.autocrlf input
git config --global core.longpaths true
```

---

## 4. Passo 2 — Transferindo e Instalando o Agente `squad` no Windows

### 4.1 Copiar a Pasta do Projeto para o Seu Usuário Windows

Copie a pasta deste projeto para um diretório dentro do seu usuário no Windows, por exemplo:
`C:\Users\<SeuUsuario>\Projetos\Agentes`

**Arquivos e pastas que devem estar presentes:**
```text
C:\Users\<SeuUsuario>\Projetos\Agentes\
├── pyproject.toml
├── README.md
├── docs\
├── skills\
├── src\
│   └── squad\
├── tests\
└── examples\
```

### 4.2 Criar o Ambiente Virtual e Instalar o `squad` (Sem Admin)

Abra o terminal (`cmd.exe` ou `PowerShell`) na pasta do projeto:

```cmd
cd C:\Users\<SeuUsuario>\Projetos\Agentes

:: Se você copiou a pasta direto do Linux, apague a pasta .venv e .squad\workspace.json do Linux:
rmdir /s /q .venv 2>nul
del /f /q .squad\workspace.json 2>nul

:: O uv baixa o Python 3.12 em pasta de usuário e instala todas as dependências em segundos:
uv sync

:: Instala o executável squad.exe em C:\Users\<SeuUsuario>\.local\bin:
uv tool install --editable .
```

### 4.3 Testar a Instalação

```cmd
uv run pytest -q
uv run squad --help
uv run squad list-agents
uv run squad skills list
```

---

## 5. Passo 3 — Cadastrando Seus Repositórios Java 21 / Spring Boot 4 (`squad workspace`)

Suponha que seus repositórios de APIs estejam em `C:\Users\<SeuUsuario>\Projetos\APIs\` (ou em um monorepo):

```cmd
cd C:\Users\<SeuUsuario>\Projetos\Agentes

:: Escaneia recursivamente uma pasta raiz e indexa todas as APIs com pom.xml:
uv run squad workspace scan C:\Users\<SeuUsuario>\Projetos\APIs

:: Ou adiciona um repositório específico em outro caminho:
uv run squad workspace add C:\Users\<SeuUsuario>\OutrosProjetos\pagamentos-api --tag pix --tag cobranca

:: Lista todos os projetos descobertos, seus endpoints e tags:
uv run squad workspace list
```

---

## 6. Passo 4 — Executando Demandas com o Claude Code no Windows

### 6.1 Escolhendo o Modelo do Claude Code (`--model`)

Ao usar o Claude Code, você pode passar em `--model` qualquer alias ou nome de modelo suportado pela sua conta do Claude Code:
- `--model sonnet` (Recomendado: excelente equilíbrio entre velocidade, qualidade de código Java 21 e custo — usa o Claude Sonnet mais recente da sua conta);
- `--model opus` (Para demandas arquiteturais altamente complexas);
- `--model haiku` (Mais rápido e econômico para demandas simples);
- Ou omitir `--model` para usar o modelo padrão já configurado no seu `claude`.

### 6.2 Comandos de Execução no Windows (Em Linha Única)

```cmd
cd C:\Users\<SeuUsuario>\Projetos\Agentes

:: 1. (Opcional) Verificar quais repositórios serão impactados pela demanda (0 tokens):
uv run squad workspace route examples\demands\CLI-25-reativar-e-filtrar-ativo.json

:: 2. Executar o workflow completo usando o Claude Code (auto-detectado ou com --provider claude):
uv run squad run-workflow examples\demands\CLI-25-reativar-e-filtrar-ativo.json --provider claude --model sonnet
```

*(Caso queira apontar manualmente para um repositório específico sem usar o roteador automático:)*
```cmd
uv run squad run-workflow C:\caminho\demanda.json --repo C:\Users\<SeuUsuario>\Projetos\APIs\minha-api --provider claude --model sonnet
```

### 6.3 Gate de Aprovação Humana e Retomada (Checkpoint)

1. Cada agente (`po`, `tech-lead`, `qa-explorer`, `dev-task-1..N`, `qa-tester`, `po-acceptor`) apresentará no terminal seu **Entendimento**, **Plano** e **Entregáveis**, aguardando sua decisão:
   - `a` + `Enter` → **Aprovar** e executar;
   - `e` + `Enter` → **Editar/Orientar** (digite instruções extras que serão injetadas no prompt do agente);
   - `r` + `Enter` → **Rejeitar** e parar o fluxo.
2. **Retomada automática:** Se qualquer etapa falhar ou se você interromper a execução (`Ctrl+C`), basta rodar o **mesmo comando `uv run squad run-workflow ...`** novamente: ele pulará todas as etapas já salvas em `<repo>\.squad\demands\<KEY>\` e continuará exatamente do agente onde parou!

---

## 7. Passo 5 — Relatório de Entrega (`RELATORIO_ENTREGA.md`) e Auditoria

Ao término do workflow (tanto no sucesso quanto em caso de erro em qualquer agente), o `squad`:

1. **Imprime no Terminal o Resumo Detalhado de Finalização:**
   - Status individual de cada agente (`✔ CONCLUÍDO`, `⏭ RETOMADO`, `✖ FALHOU`);
   - Diagnóstico detalhado caso algum agente tenha apresentado erro;
   - Tabela de arquivos alterados com linhas Antes → Depois (`+Adicionadas / -Removidas`) e barras visuais;
   - Distribuição de tokens/tempo por agente e análise de performance do código gerado.
2. **Gera o arquivo `<repo>\.squad\demands\<KEY>\RELATORIO_ENTREGA.md`** contendo:
   - Indicadores Executivos (KPIs);
   - Diagramas Mermaid (Fluxo de execução real, Arquitetura em camadas e Sequência HTTP);
   - Gráficos Mermaid (`xychart-beta`) de Tokens por Agente e Linhas `+Add/-Del` por Arquivo;
   - **Comparativo Antes vs. Depois da Implementação** (Diff unificado + código completo *Antes* e *Depois* de cada arquivo);
   - Análise de Performance da API, Matriz de QA, ADRs e Release Notes.

Para consultar ou regerar o relatório de qualquer demanda a qualquer momento:
```cmd
uv run squad report CLI-25
uv run squad report CLI-25 --markdown
```

---

## 8. Configurações Corporativas (Nexus, Docker/Testcontainers, Gitignore)

1. **Maven Corporativo (`settings.xml`):**
   - O arquivo `C:\Users\<SeuUsuario>\.m2\settings.xml` fica na pasta do seu usuário (não exige Admin). Certifique-se de que ele aponta para o Nexus/Artifactory da empresa caso suas APIs usem dependências internas.
2. ** `.gitignore` Recomendado nas APIs:**
   - Adicione `.squad/index.db*` e `.squad/demands/*/before/` ao `.gitignore` da API;
   - Versione `.squad/KNOWLEDGE_BASE.md`, `.squad/PROJECT_PROFILE.md` e `.squad/demands/*/RELATORIO_ENTREGA.md` para compartilhar o conhecimento acumulado e os relatórios da Squad com o time.

---

## 9. Troubleshooting (Solução de Problemas Comuns no Windows)

| Sintoma / Mensagem no Windows | Causa Provável | Solução Imediata (Sem Admin) |
| :--- | :--- | :--- |
| `O arquivo .ps1 não pode ser carregado porque a execução de scripts foi desabilitada neste sistema` | Política de grupo (GPO) da empresa bloqueou scripts PowerShell `.ps1`. | Abra o **Prompt de Comando (`cmd.exe`)** em vez do PowerShell, ou chame diretamente `%USERPROFILE%\.local\bin\uv.exe run squad ...`. |
| `'uv' não é reconhecido como um comando interno ou externo` | `%USERPROFILE%\.local\bin` ainda não está no `Path` da sua conta de usuário. | Abra o menu Iniciar → digite **"Editar variáveis de ambiente para a sua conta"** → edite `Path` (usuário) → adicione `C:\Users\<SeuUsuario>\.local\bin` e reabra o terminal. |
| `Binário 'claude' não encontrado no PATH` | O diretório onde o Claude Code está instalado não está no `PATH` da sessão atual. | Verifique com `where claude` no terminal onde você costuma usar o Claude Code e garanta que esse caminho está no `Path` das variáveis do seu usuário. |
| `UnicodeDecodeError: 'charmap' codec can't decode byte` | Console Windows usando página de código `cp1252` legada. | Execute `setx PYTHONUTF8 1` no terminal e reabra a janela do terminal. |
| `Executável 'mvn' não encontrado no PATH` | Maven não está no `Path` do usuário e o repositório não tem `mvnw.cmd`. | Extraia o Maven `.zip` em `C:\Users\<SeuUsuario>\tools\maven` e adicione `C:\Users\<SeuUsuario>\tools\maven\bin` no `Path` das variáveis de usuário. |
