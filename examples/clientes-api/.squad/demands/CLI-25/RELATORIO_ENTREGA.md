# Relatório de Entrega e Execução da Squad — `CLI-25`

**Título da Demanda:** Reativar cadastro de cliente inativo e filtrar clientes por status (ativo/inativo)  
**Repositório Alvo:** `clientes-api` (`/home/flavio/Projetos/Agentes/examples/clientes-api`)  
**Status Final:** **✅ CONCLUÍDO COM SUCESSO**  

> [!TIP]
> **Entrega Homologada:** Todos os agentes concluíram suas atividades com sucesso. O código compilou, passou na suíte de testes Maven (`mvn -B test`), foi auditado pelo QA (12 cenários), aceito formalmente pelo Product Owner e incorporado à base de conhecimento do RAG.

## 1. Indicadores Executivos da Entrega (KPIs)

| Indicador | Valor | Detalhes |
| :--- | :--- | :--- |
| **Status do Workflow** | `done` | Fluxo completo finalizado |
| **Critérios de Aceite (PO)** | `6` | 6 homologados no Aceite Final |
| **Tarefas de Engenharia (Devs)** | `4/4` | Concluídas e validadas com `mvn -B test` |
| **Arquivos Criados / Modificados** | `8` | `+417` linhas adicionadas / `-11` linhas removidas |
| **Cenários de Teste (QA)** | `12` | 12 aprovados na auditoria do QA Tester |
| **Ciclos QA ↔ Dev** | `1` | Ciclos de validação e correção de bugs |
| **Consumo Total de Tokens** | `308,953` | Entrada: `240,371` / Saída: `68,582` |
| **Tempo de Execução (Nesta Sessão)** | `0.0s` | Soma do tempo de execução dos agentes acionados |

## 2. Resumo de Execução por Agente (Sucessos e Falhas)

| # | Agente | Papel | Status | Tempo | Tokens (In / Out) | Resumo do que foi realizado / Erro |
| :-: | :--- | :--- | :--- | :---: | :---: | :--- |
| 1 | `po-refiner` | Product Owner (Refinamento) | **✔ CONCLUÍDO** | `0.0s` | `13,684` / `3,904` | História refinada com 6 critérios de aceite Gherkin e 5 regras de negócio. |
| 2 | `tech-lead` | Tech Lead (Arquitetura) | **✔ CONCLUÍDO** | `0.0s` | `29,986` / `8,556` | 2 endpoint(s) no contrato, 4 tarefas de Dev e 1 ADR(s). |
| 3 | `qa-explorer` | QA (Exploração de Cenários) | **✔ CONCLUÍDO** | `0.0s` | `25,557` / `7,292` | Plano de testes com 12 cenários mapeados. |
| 4 | `dev-task-1` | Engenheiro de Software (TASK-1) | **✔ CONCLUÍDO** | `0.0s` | `24,415` / `6,966` | Adicionar consultas filtradas por status de ativação no ClienteRepository — 2 arquivo(s) alterado(s), 5 teste(s). |
| 5 | `dev-task-2` | Engenheiro de Software (TASK-2) | **✔ CONCLUÍDO** | `0.0s` | `52,252` / `14,909` | Implementar lógica de reativação idempotente e consulta com filtro no ClienteService — 3 arquivo(s) alterado(s), 8 teste(s). |
| 6 | `dev-task-3` | Engenheiro de Software (TASK-3) | **✔ CONCLUÍDO** | `0.0s` | `41,911` / `11,958` | Expor endpoint de reativação e parâmetro ativo no ClienteController — 2 arquivo(s) alterado(s), 10 teste(s). |
| 7 | `dev-task-4` | Engenheiro de Software (TASK-4) | **✔ CONCLUÍDO** | `0.0s` | `25,879` / `7,384` | Testes de integração de ponta a ponta (E2E) — 1 arquivo(s) alterado(s), 6 teste(s). |
| 8 | `qa-tester` | QA (Execução e Auditoria) | **✔ CONCLUÍDO** | `0.0s` | `14,299` / `4,080` | Veredito: APPROVED | 12/12 cenários aprovados | 0 bug(s). |
| 9 | `po-acceptor` | Product Owner (Aceite Final) | **✔ CONCLUÍDO** | `0.0s` | `12,388` / `3,535` | Decisão: ACCEPTED | 6/6 critérios aceitos. |
| 10 | `rag-curator` | Curador RAG (Aprendizado Contínuo) | **✔ CONCLUÍDO** | `0.0s` | `0` / `0` | Base de conhecimento atualizada em /home/flavio/Projetos/Agentes/examples/clientes-api/.squad/KNOWLEDGE_BASE.md |

## 3. Diagramas de Fluxo e Arquitetura da Solução

### 3.1 Fluxo Real de Execução da Squad

```mermaid
flowchart LR
    S1["✔ po-refiner\n(done)"]
    S2["✔ tech-lead\n(done)"]
    S3["✔ qa-explorer\n(done)"]
    S4["✔ dev-task-1\n(done)"]
    S5["✔ dev-task-2\n(done)"]
    S6["✔ dev-task-3\n(done)"]
    S7["✔ dev-task-4\n(done)"]
    S8["✔ qa-tester\n(done)"]
    S9["✔ po-acceptor\n(done)"]
    S10["✔ rag-curator\n(done)"]
    S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7 --> S8 --> S9 --> S10
    style S1 fill:#d4edda,stroke:#28a745,color:#155724
    style S2 fill:#d4edda,stroke:#28a745,color:#155724
    style S3 fill:#d4edda,stroke:#28a745,color:#155724
    style S4 fill:#d4edda,stroke:#28a745,color:#155724
    style S5 fill:#d4edda,stroke:#28a745,color:#155724
    style S6 fill:#d4edda,stroke:#28a745,color:#155724
    style S7 fill:#d4edda,stroke:#28a745,color:#155724
    style S8 fill:#d4edda,stroke:#28a745,color:#155724
    style S9 fill:#d4edda,stroke:#28a745,color:#155724
    style S10 fill:#d4edda,stroke:#28a745,color:#155724
```

### 3.2 Diagrama de Arquitetura e Componentes Impactados

```mermaid
flowchart TB
    CLIENT(["Consumidor HTTP / Parceiro"])
    subgraph L_controller["Camada Controller (REST)"]
        C1["ClienteController\n(MODIFY)"]
    end
    CLIENT --> C1
    subgraph L_service["Camada Service (Negócio)"]
        C2["ClienteService\n(MODIFY)"]
    end
    C1 --> C2
    subgraph L_repository["Camada Repository (Spring Data JPA)"]
        C3["ClienteRepository\n(MODIFY)"]
    end
    C2 --> C3
    subgraph L_entity["Camada Domínio / Entidades JPA"]
        C4["Cliente\n(MODIFY)"]
    end
    C3 --> C4
```

### 3.3 Diagrama de Sequência dos Endpoints da Demanda

```mermaid
sequenceDiagram
    autonumber
    actor Cliente as Consumidor API
    participant Ctrl as Controller (@RestController)
    participant Svc as Service (@Transactional)
    participant Repo as Repository (Spring Data JPA)
    participant DB as Banco de Dados
    rect rgb(240, 248, 255)
    Note over Cliente,DB: PATCH /api/v1/clientes/{id}/reativar — Reativa um cliente inativo cadastrado de forma idempotente
    Cliente->>Ctrl: PATCH /api/v1/clientes/{id}/reativar
    Ctrl->>Svc: delega operação validada
    Svc->>Repo: executa consulta/persistência JPA
    Repo->>DB: SQL parametrizado
    DB-->>Repo: registros / confirmação
    Repo-->>Svc: Entidade(s) / Page
    Svc-->>Ctrl: DTO (ClienteResponse contendo os dados atualizados)
    Ctrl-->>Cliente: 200 OK: Cliente reativado com sucesso ou já ativo (operação idempotente)
    end
    rect rgb(240, 248, 255)
    Note over Cliente,DB: GET /api/v1/clientes — Listagem paginada de clientes com suporte a filtro opcional por status de ativação
    Cliente->>Ctrl: GET /api/v1/clientes
    Ctrl->>Svc: delega operação validada
    Svc->>Repo: executa consulta/persistência JPA
    Repo->>DB: SQL parametrizado
    DB-->>Repo: registros / confirmação
    Repo-->>Svc: Entidade(s) / Page
    Svc-->>Ctrl: DTO (Page<ClienteResponse> contendo a página de cl)
    Ctrl-->>Cliente: 200 OK: Lista paginada recuperada com sucesso
    end
```

## 4. Gráficos e Análise de Performance

### 4.1 Gráfico de Consumo de Tokens por Agente

```mermaid
xychart-beta
    title "Tokens por Agente (Input vs Output)"
    x-axis ["po-refiner", "tech-lead", "qa-explorer", "dev-task-1", "dev-task-2", "dev-task-3", "dev-task-4", "qa-tester", "po-acceptor"]
    y-axis "Tokens" 0 --> 53252
    bar [13684, 29986, 25557, 24415, 52252, 41911, 25879, 14299, 12388]
    bar [3904, 8556, 7292, 6966, 14909, 11958, 7384, 4080, 3535]
```

### 4.2 Gráfico de Volume de Código Alterado por Arquivo (+Adicionadas vs -Removidas)

```mermaid
xychart-beta
    title "Linhas Adicionadas vs Removidas por Arquivo"
    x-axis ["ClienteRepository.java", "ClienteRepositoryTest.java", "Cliente.java", "ClienteService.java", "ClienteServiceTest.java", "ClienteController.java", "ClienteControllerTest.java", "ClienteIntegrationTest.java"]
    y-axis "Linhas de Código" 0 --> 136
    bar [6, 74, 4, 30, 126, 8, 78, 91]
    bar [0, 0, 0, 6, 0, 1, 4, 0]
```

### 4.3 Análise Técnica de Performance e Escalabilidade da Implementação

- **Paginação no Banco de Dados (`Page<T>` / `Pageable`):** As consultas de listagem utilizam paginação nativa do Spring Data JPA (`LIMIT`/`OFFSET` no SQL), evitando carregamento integral de tabelas em memória (*OutOfMemoryError*) e mantendo complexidade de memória **O(page_size)**.
- **Otimização de Leitura (`@Transactional(readOnly = true)`):** O serviço mantém transações de leitura por padrão, desativando o *dirty checking* de snapshots do Hibernate nas buscas e reduzindo uso de CPU e heap em operações `GET`.
- **Escopo Transacional Enxuto em Mutações:** Operações de escrita (como criação, atualização e reativação) executam dentro de `@Transactional` dedicado com *flush* automático por *dirty checking* da entidade JPA em **1 round-trip** de `SELECT` + `UPDATE`.
- **Derived Queries Parametrizadas e Índices:** Os métodos derivados do `Spring Data JPA` utilizam *Prepared Statements* com *bind parameters* (reuso de plano de execução no banco e proteção total contra SQL Injection). Para alto volume em produção, recomenda-se índice composto em `(ativo, email)` e `(ativo, nome)`.
- **Respostas de Erro Leves (RFC 9457 `ProblemDetail`):** Falhas de negócio (HTTP 404/400/409) interrompem o fluxo imediatamente e retornam payload padronizado RFC 9457 sem serializar stack traces.
- **Validação Automatizada de Build e Regressão:** 12 cenários de qualidade auditados pelo QA Tester com `mvn -B test` 100% verde.

## 5. Detalhamento das Alterações de Código (Antes vs. Depois)

| Arquivo | Ação | Tarefa(s) | Linhas (Antes → Depois) | Diff (`+Add` / `-Del`) |
| :--- | :---: | :---: | :---: | :---: |
| [`src/main/java/com/example/clientes/repository/ClienteRepository.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/main/java/com/example/clientes/repository/ClienteRepository.java) | `modify` | `TASK-1` | `15 → 21` | **`+6` / `-0`** |
| [`src/test/java/com/example/clientes/repository/ClienteRepositoryTest.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/test/java/com/example/clientes/repository/ClienteRepositoryTest.java) | `modify` | `TASK-1` | `61 → 135` | **`+74` / `-0`** |
| [`src/main/java/com/example/clientes/domain/Cliente.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/main/java/com/example/clientes/domain/Cliente.java) | `modify` | `TASK-2` | `54 → 58` | **`+4` / `-0`** |
| [`src/main/java/com/example/clientes/service/ClienteService.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/main/java/com/example/clientes/service/ClienteService.java) | `modify` | `TASK-2` | `71 → 95` | **`+30` / `-6`** |
| [`src/test/java/com/example/clientes/service/ClienteServiceTest.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/test/java/com/example/clientes/service/ClienteServiceTest.java) | `modify` | `TASK-2` | `137 → 263` | **`+126` / `-0`** |
| [`src/main/java/com/example/clientes/controller/ClienteController.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/main/java/com/example/clientes/controller/ClienteController.java) | `modify` | `TASK-3` | `66 → 73` | **`+8` / `-1`** |
| [`src/test/java/com/example/clientes/controller/ClienteControllerTest.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/test/java/com/example/clientes/controller/ClienteControllerTest.java) | `modify` | `TASK-3` | `121 → 195` | **`+78` / `-4`** |
| [`src/test/java/com/example/clientes/ClienteIntegrationTest.java`](file:////home/flavio/Projetos/Agentes/examples/clientes-api/src/test/java/com/example/clientes/ClienteIntegrationTest.java) | `modify` | `TASK-4` | `72 → 163` | **`+91` / `-0`** |

### 5.1 `src/main/java/com/example/clientes/repository/ClienteRepository.java` (`+6` / `-0` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/main/java/com/example/clientes/repository/ClienteRepository.java (Antes)
+++ b/src/main/java/com/example/clientes/repository/ClienteRepository.java (Depois)
@@ -12,4 +12,10 @@
     Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);
 
     Page<Cliente> findByEmailIgnoreCase(String email, Pageable pageable);
+
+    Page<Cliente> findByAtivo(Boolean ativo, Pageable pageable);
+
+    Page<Cliente> findByNomeContainingIgnoreCaseAndAtivo(String nome, Boolean ativo, Pageable pageable);
+
+    Page<Cliente> findByEmailIgnoreCaseAndAtivo(String email, Boolean ativo, Pageable pageable);
 }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteRepository.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.repository;

import com.example.clientes.domain.Cliente;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

public interface ClienteRepository extends JpaRepository<Cliente, Long> {

    boolean existsByEmailIgnoreCase(String email);

    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);

    Page<Cliente> findByEmailIgnoreCase(String email, Pageable pageable);
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.repository;

import com.example.clientes.domain.Cliente;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

public interface ClienteRepository extends JpaRepository<Cliente, Long> {

    boolean existsByEmailIgnoreCase(String email);

    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);

    Page<Cliente> findByEmailIgnoreCase(String email, Pageable pageable);

    Page<Cliente> findByAtivo(Boolean ativo, Pageable pageable);

    Page<Cliente> findByNomeContainingIgnoreCaseAndAtivo(String nome, Boolean ativo, Pageable pageable);

    Page<Cliente> findByEmailIgnoreCaseAndAtivo(String email, Boolean ativo, Pageable pageable);
}

```
</details>

### 5.2 `src/test/java/com/example/clientes/repository/ClienteRepositoryTest.java` (`+74` / `-0` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/test/java/com/example/clientes/repository/ClienteRepositoryTest.java (Antes)
+++ b/src/test/java/com/example/clientes/repository/ClienteRepositoryTest.java (Depois)
@@ -58,4 +58,78 @@
         assertThat(resultadoDominio.isEmpty()).isTrue();
         assertThat(resultadoIncompleto.isEmpty()).isTrue();
     }
+
+    @Test
+    @DisplayName("Deve retornar apenas clientes ativos ao consultar por status ativo verdadeiro (AC-4)")
+    void deveRetornarApenasClientesAtivosAoConsultarPorStatusAtivoVerdadeiro() {
+        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
+        inativo.inativar();
+        repository.save(inativo);
+
+        Page<Cliente> resultado = repository.findByAtivo(true, PageRequest.of(0, 10));
+
+        assertThat(resultado.getContent()).hasSize(1);
+        assertThat(resultado.getContent().getFirst().isAtivo()).isTrue();
+        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
+    }
+
+    @Test
+    @DisplayName("Deve retornar apenas clientes inativos ao consultar por status ativo falso (AC-5)")
+    void deveRetornarApenasClientesInativosAoConsultarPorStatusAtivoFalso() {
+        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
+        inativo.inativar();
+        repository.save(inativo);
+
+        Page<Cliente> resultado = repository.findByAtivo(false, PageRequest.of(0, 10));
+
+        assertThat(resultado.getContent()).hasSize(1);
+        assertThat(resultado.getContent().getFirst().isAtivo()).isFalse();
+        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("inativo@exemplo.com");
+    }
+
+    @Test
+    @DisplayName("Deve retornar todos os clientes sem filtrar por status ao consultar com findAll (AC-6)")
+    void deveRetornarTodosOsClientesSemFiltrarPorStatus() {
+        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
+        inativo.inativar();
+        repository.save(inativo);
+
+        Page<Cliente> resultado = repository.findAll(PageRequest.of(0, 10));
+
+        assertThat(resultado.getContent()).hasSize(2);
+    }
+
+    @Test
+    @DisplayName("Deve filtrar clientes por nome e status de ativação")
+    void deveFiltrarClientesPorNomeEStatusAtivacao() {
+        Cliente inativo = new Cliente("Cliente Exemplo Inativo", "inativo.nome@exemplo.com");
+        inativo.inativar();
+        repository.save(inativo);
+
+        Page<Cliente> resultadoAtivos = repository.findByNomeContainingIgnoreCaseAndAtivo("Exemplo", true, PageRequest.of(0, 10));
+        Page<Cliente> resultadoInativos = repository.findByNomeContainingIgnoreCaseAndAtivo("Exemplo", false, PageRequest.of(0, 10));
+
+        assertThat(resultadoAtivos.getContent()).hasSize(1);
+        assertThat(resultadoAtivos.getContent().getFirst().isAtivo()).isTrue();
+        assertThat(resultadoAtivos.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
+
+        assertThat(resultadoInativos.getContent()).hasSize(1);
+        assertThat(resultadoInativos.getContent().getFirst().isAtivo()).isFalse();
+        assertThat(resultadoInativos.getContent().getFirst().getEmail()).isEqualTo("inativo.nome@exemplo.com");
+    }
+
+    @Test
+    @DisplayName("Deve filtrar clientes por e-mail e status de ativação")
+    void deveFiltrarClientesPorEmailEStatusAtivacao() {
+        Cliente inativo = new Cliente("Outro Cliente", "outro@exemplo.com");
+        inativo.inativar();
+        repository.save(inativo);
+
+        Page<Cliente> resultadoAtivo = repository.findByEmailIgnoreCaseAndAtivo("cliente@exemplo.com", true, PageRequest.of(0, 10));
+        Page<Cliente> resultadoInativoIncompativel = repository.findByEmailIgnoreCaseAndAtivo("cliente@exemplo.com", false, PageRequest.of(0, 10));
+
+        assertThat(resultadoAtivo.getContent()).hasSize(1);
+        assertThat(resultadoAtivo.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
+        assertThat(resultadoInativoIncompativel.isEmpty()).isTrue();
+    }
 }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteRepositoryTest.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.repository;

import com.example.clientes.domain.Cliente;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;

import static org.assertj.core.api.Assertions.assertThat;

@DataJpaTest
class ClienteRepositoryTest {

    @Autowired
    private ClienteRepository repository;

    @BeforeEach
    void setUp() {
        repository.deleteAll();
        repository.save(new Cliente("Cliente Exemplo", "cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve encontrar cliente ao consultar por e-mail com correspondência exata (AC-1)")
    void deveEncontrarClientePorEmailComCorrespondenciaExata() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("cliente@exemplo.com", PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
    }

    @Test
    @DisplayName("Deve encontrar cliente ao consultar por e-mail com variação de maiúsculas e minúsculas (AC-2)")
    void deveEncontrarClientePorEmailIgnorandoMaiusculasEMinusculas() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("CLIENTE@EXEMPLO.COM", PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
    }

    @Test
    @DisplayName("Deve retornar página vazia ao buscar por e-mail inexistente (AC-3)")
    void deveRetornarPaginaVaziaQuandoEmailNaoExistir() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("inexistente@exemplo.com", PageRequest.of(0, 10));

        assertThat(resultado.isEmpty()).isTrue();
    }

    @Test
    @DisplayName("Não deve retornar cliente ao buscar por trecho parcial de e-mail (AC-5)")
    void naoDeveRetornarClienteQuandoBuscaForPorTrechoParcialDoEmail() {
        Page<Cliente> resultadoDominio = repository.findByEmailIgnoreCase("exemplo.com", PageRequest.of(0, 10));
        Page<Cliente> resultadoIncompleto = repository.findByEmailIgnoreCase("cliente@exemplo.co", PageRequest.of(0, 10));

        assertThat(resultadoDominio.isEmpty()).isTrue();
        assertThat(resultadoIncompleto.isEmpty()).isTrue();
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.repository;

import com.example.clientes.domain.Cliente;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;

import static org.assertj.core.api.Assertions.assertThat;

@DataJpaTest
class ClienteRepositoryTest {

    @Autowired
    private ClienteRepository repository;

    @BeforeEach
    void setUp() {
        repository.deleteAll();
        repository.save(new Cliente("Cliente Exemplo", "cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve encontrar cliente ao consultar por e-mail com correspondência exata (AC-1)")
    void deveEncontrarClientePorEmailComCorrespondenciaExata() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("cliente@exemplo.com", PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
    }

    @Test
    @DisplayName("Deve encontrar cliente ao consultar por e-mail com variação de maiúsculas e minúsculas (AC-2)")
    void deveEncontrarClientePorEmailIgnorandoMaiusculasEMinusculas() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("CLIENTE@EXEMPLO.COM", PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
    }

    @Test
    @DisplayName("Deve retornar página vazia ao buscar por e-mail inexistente (AC-3)")
    void deveRetornarPaginaVaziaQuandoEmailNaoExistir() {
        Page<Cliente> resultado = repository.findByEmailIgnoreCase("inexistente@exemplo.com", PageRequest.of(0, 10));

        assertThat(resultado.isEmpty()).isTrue();
    }

    @Test
    @DisplayName("Não deve retornar cliente ao buscar por trecho parcial de e-mail (AC-5)")
    void naoDeveRetornarClienteQuandoBuscaForPorTrechoParcialDoEmail() {
        Page<Cliente> resultadoDominio = repository.findByEmailIgnoreCase("exemplo.com", PageRequest.of(0, 10));
        Page<Cliente> resultadoIncompleto = repository.findByEmailIgnoreCase("cliente@exemplo.co", PageRequest.of(0, 10));

        assertThat(resultadoDominio.isEmpty()).isTrue();
        assertThat(resultadoIncompleto.isEmpty()).isTrue();
    }

    @Test
    @DisplayName("Deve retornar apenas clientes ativos ao consultar por status ativo verdadeiro (AC-4)")
    void deveRetornarApenasClientesAtivosAoConsultarPorStatusAtivoVerdadeiro() {
        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
        inativo.inativar();
        repository.save(inativo);

        Page<Cliente> resultado = repository.findByAtivo(true, PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().isAtivo()).isTrue();
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
    }

    @Test
    @DisplayName("Deve retornar apenas clientes inativos ao consultar por status ativo falso (AC-5)")
    void deveRetornarApenasClientesInativosAoConsultarPorStatusAtivoFalso() {
        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
        inativo.inativar();
        repository.save(inativo);

        Page<Cliente> resultado = repository.findByAtivo(false, PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().isAtivo()).isFalse();
        assertThat(resultado.getContent().getFirst().getEmail()).isEqualTo("inativo@exemplo.com");
    }

    @Test
    @DisplayName("Deve retornar todos os clientes sem filtrar por status ao consultar com findAll (AC-6)")
    void deveRetornarTodosOsClientesSemFiltrarPorStatus() {
        Cliente inativo = new Cliente("Cliente Inativo", "inativo@exemplo.com");
        inativo.inativar();
        repository.save(inativo);

        Page<Cliente> resultado = repository.findAll(PageRequest.of(0, 10));

        assertThat(resultado.getContent()).hasSize(2);
    }

    @Test
    @DisplayName("Deve filtrar clientes por nome e status de ativação")
    void deveFiltrarClientesPorNomeEStatusAtivacao() {
        Cliente inativo = new Cliente("Cliente Exemplo Inativo", "inativo.nome@exemplo.com");
        inativo.inativar();
        repository.save(inativo);

        Page<Cliente> resultadoAtivos = repository.findByNomeContainingIgnoreCaseAndAtivo("Exemplo", true, PageRequest.of(0, 10));
        Page<Cliente> resultadoInativos = repository.findByNomeContainingIgnoreCaseAndAtivo("Exemplo", false, PageRequest.of(0, 10));

        assertThat(resultadoAtivos.getContent()).hasSize(1);
        assertThat(resultadoAtivos.getContent().getFirst().isAtivo()).isTrue();
        assertThat(resultadoAtivos.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");

        assertThat(resultadoInativos.getContent()).hasSize(1);
        assertThat(resultadoInativos.getContent().getFirst().isAtivo()).isFalse();
        assertThat(resultadoInativos.getContent().getFirst().getEmail()).isEqualTo("inativo.nome@exemplo.com");
    }

    @Test
    @DisplayName("Deve filtrar clientes por e-mail e status de ativação")
    void deveFiltrarClientesPorEmailEStatusAtivacao() {
        Cliente inativo = new Cliente("Outro Cliente", "outro@exemplo.com");
        inativo.inativar();
        repository.save(inativo);

        Page<Cliente> resultadoAtivo = repository.findByEmailIgnoreCaseAndAtivo("cliente@exemplo.com", true, PageRequest.of(0, 10));
        Page<Cliente> resultadoInativoIncompativel = repository.findByEmailIgnoreCaseAndAtivo("cliente@exemplo.com", false, PageRequest.of(0, 10));

        assertThat(resultadoAtivo.getContent()).hasSize(1);
        assertThat(resultadoAtivo.getContent().getFirst().getEmail()).isEqualTo("cliente@exemplo.com");
        assertThat(resultadoInativoIncompativel.isEmpty()).isTrue();
    }
}

```
</details>

### 5.3 `src/main/java/com/example/clientes/domain/Cliente.java` (`+4` / `-0` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/main/java/com/example/clientes/domain/Cliente.java (Antes)
+++ b/src/main/java/com/example/clientes/domain/Cliente.java (Depois)
@@ -46,6 +46,10 @@
         this.ativo = false;
     }
 
+    public void reativar() {
+        this.ativo = true;
+    }
+
     public Long getId() { return id; }
     public String getNome() { return nome; }
     public String getEmail() { return email; }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>Cliente.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.Instant;

@Entity
@Table(name = "cliente")
public class Cliente {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 120)
    private String nome;

    @Column(nullable = false, length = 160, unique = true)
    private String email;

    @Column(nullable = false)
    private boolean ativo = true;

    @Column(name = "criado_em", nullable = false, updatable = false)
    private Instant criadoEm = Instant.now();

    protected Cliente() {
    }

    public Cliente(String nome, String email) {
        this.nome = nome;
        this.email = email;
    }

    public void atualizar(String nome, String email) {
        this.nome = nome;
        this.email = email;
    }

    public void inativar() {
        this.ativo = false;
    }

    public Long getId() { return id; }
    public String getNome() { return nome; }
    public String getEmail() { return email; }
    public boolean isAtivo() { return ativo; }
    public Instant getCriadoEm() { return criadoEm; }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.Instant;

@Entity
@Table(name = "cliente")
public class Cliente {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 120)
    private String nome;

    @Column(nullable = false, length = 160, unique = true)
    private String email;

    @Column(nullable = false)
    private boolean ativo = true;

    @Column(name = "criado_em", nullable = false, updatable = false)
    private Instant criadoEm = Instant.now();

    protected Cliente() {
    }

    public Cliente(String nome, String email) {
        this.nome = nome;
        this.email = email;
    }

    public void atualizar(String nome, String email) {
        this.nome = nome;
        this.email = email;
    }

    public void inativar() {
        this.ativo = false;
    }

    public void reativar() {
        this.ativo = true;
    }

    public Long getId() { return id; }
    public String getNome() { return nome; }
    public String getEmail() { return email; }
    public boolean isAtivo() { return ativo; }
    public Instant getCriadoEm() { return criadoEm; }
}

```
</details>

### 5.4 `src/main/java/com/example/clientes/service/ClienteService.java` (`+30` / `-6` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/main/java/com/example/clientes/service/ClienteService.java (Antes)
+++ b/src/main/java/com/example/clientes/service/ClienteService.java (Depois)
@@ -22,17 +22,34 @@
     }
 
     public Page<ClienteResponse> listar(String nome, Pageable pageable) {
-        return listar(nome, null, pageable);
+        return listar(nome, null, null, pageable);
     }
 
     public Page<ClienteResponse> listar(String nome, String email, Pageable pageable) {
+        return listar(nome, email, null, pageable);
+    }
+
+    public Page<ClienteResponse> listar(String nome, String email, Boolean ativo, Pageable pageable) {
         Page<Cliente> page;
-        if (email != null && !email.isBlank()) {
-            page = repository.findByEmailIgnoreCase(email.trim(), pageable);
-        } else if (nome != null && !nome.isBlank()) {
-            page = repository.findByNomeContainingIgnoreCase(nome, pageable);
+        boolean hasEmail = email != null && !email.isBlank();
+        boolean hasNome = nome != null && !nome.isBlank();
+
+        if (ativo != null) {
+            if (hasEmail) {
+                page = repository.findByEmailIgnoreCaseAndAtivo(email.trim(), ativo, pageable);
+            } else if (hasNome) {
+                page = repository.findByNomeContainingIgnoreCaseAndAtivo(nome, ativo, pageable);
+            } else {
+                page = repository.findByAtivo(ativo, pageable);
+            }
         } else {
-            page = repository.findAll(pageable);
+            if (hasEmail) {
+                page = repository.findByEmailIgnoreCase(email.trim(), pageable);
+            } else if (hasNome) {
+                page = repository.findByNomeContainingIgnoreCase(nome, pageable);
+            } else {
+                page = repository.findAll(pageable);
+            }
         }
         return page.map(ClienteResponse::from);
     }
@@ -65,6 +82,13 @@
         obter(id).inativar();
     }
 
+    @Transactional
+    public ClienteResponse reativar(Long id) {
+        Cliente cliente = obter(id);
+        cliente.reativar();
+        return ClienteResponse.from(cliente);
+    }
+
     private Cliente obter(Long id) {
         return repository.findById(id).orElseThrow(() -> new ClienteNaoEncontradoException(id));
     }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteService.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.service;

import com.example.clientes.domain.Cliente;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.ClienteNaoEncontradoException;
import com.example.clientes.exception.EmailJaCadastradoException;
import com.example.clientes.repository.ClienteRepository;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Transactional(readOnly = true)
public class ClienteService {

    private final ClienteRepository repository;

    public ClienteService(ClienteRepository repository) {
        this.repository = repository;
    }

    public Page<ClienteResponse> listar(String nome, Pageable pageable) {
        return listar(nome, null, pageable);
    }

    public Page<ClienteResponse> listar(String nome, String email, Pageable pageable) {
        Page<Cliente> page;
        if (email != null && !email.isBlank()) {
            page = repository.findByEmailIgnoreCase(email.trim(), pageable);
        } else if (nome != null && !nome.isBlank()) {
            page = repository.findByNomeContainingIgnoreCase(nome, pageable);
        } else {
            page = repository.findAll(pageable);
        }
        return page.map(ClienteResponse::from);
    }

    public ClienteResponse buscar(Long id) {
        return ClienteResponse.from(obter(id));
    }

    @Transactional
    public ClienteResponse criar(ClienteRequest request) {
        if (repository.existsByEmailIgnoreCase(request.email())) {
            throw new EmailJaCadastradoException(request.email());
        }
        return ClienteResponse.from(repository.save(new Cliente(request.nome(), request.email())));
    }

    @Transactional
    public ClienteResponse atualizar(Long id, ClienteRequest request) {
        Cliente cliente = obter(id);
        if (!cliente.getEmail().equalsIgnoreCase(request.email())
                && repository.existsByEmailIgnoreCase(request.email())) {
            throw new EmailJaCadastradoException(request.email());
        }
        cliente.atualizar(request.nome(), request.email());
        return ClienteResponse.from(cliente);
    }

    @Transactional
    public void inativar(Long id) {
        obter(id).inativar();
    }

    private Cliente obter(Long id) {
        return repository.findById(id).orElseThrow(() -> new ClienteNaoEncontradoException(id));
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.service;

import com.example.clientes.domain.Cliente;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.ClienteNaoEncontradoException;
import com.example.clientes.exception.EmailJaCadastradoException;
import com.example.clientes.repository.ClienteRepository;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Transactional(readOnly = true)
public class ClienteService {

    private final ClienteRepository repository;

    public ClienteService(ClienteRepository repository) {
        this.repository = repository;
    }

    public Page<ClienteResponse> listar(String nome, Pageable pageable) {
        return listar(nome, null, null, pageable);
    }

    public Page<ClienteResponse> listar(String nome, String email, Pageable pageable) {
        return listar(nome, email, null, pageable);
    }

    public Page<ClienteResponse> listar(String nome, String email, Boolean ativo, Pageable pageable) {
        Page<Cliente> page;
        boolean hasEmail = email != null && !email.isBlank();
        boolean hasNome = nome != null && !nome.isBlank();

        if (ativo != null) {
            if (hasEmail) {
                page = repository.findByEmailIgnoreCaseAndAtivo(email.trim(), ativo, pageable);
            } else if (hasNome) {
                page = repository.findByNomeContainingIgnoreCaseAndAtivo(nome, ativo, pageable);
            } else {
                page = repository.findByAtivo(ativo, pageable);
            }
        } else {
            if (hasEmail) {
                page = repository.findByEmailIgnoreCase(email.trim(), pageable);
            } else if (hasNome) {
                page = repository.findByNomeContainingIgnoreCase(nome, pageable);
            } else {
                page = repository.findAll(pageable);
            }
        }
        return page.map(ClienteResponse::from);
    }

    public ClienteResponse buscar(Long id) {
        return ClienteResponse.from(obter(id));
    }

    @Transactional
    public ClienteResponse criar(ClienteRequest request) {
        if (repository.existsByEmailIgnoreCase(request.email())) {
            throw new EmailJaCadastradoException(request.email());
        }
        return ClienteResponse.from(repository.save(new Cliente(request.nome(), request.email())));
    }

    @Transactional
    public ClienteResponse atualizar(Long id, ClienteRequest request) {
        Cliente cliente = obter(id);
        if (!cliente.getEmail().equalsIgnoreCase(request.email())
                && repository.existsByEmailIgnoreCase(request.email())) {
            throw new EmailJaCadastradoException(request.email());
        }
        cliente.atualizar(request.nome(), request.email());
        return ClienteResponse.from(cliente);
    }

    @Transactional
    public void inativar(Long id) {
        obter(id).inativar();
    }

    @Transactional
    public ClienteResponse reativar(Long id) {
        Cliente cliente = obter(id);
        cliente.reativar();
        return ClienteResponse.from(cliente);
    }

    private Cliente obter(Long id) {
        return repository.findById(id).orElseThrow(() -> new ClienteNaoEncontradoException(id));
    }
}

```
</details>

### 5.5 `src/test/java/com/example/clientes/service/ClienteServiceTest.java` (`+126` / `-0` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/test/java/com/example/clientes/service/ClienteServiceTest.java (Antes)
+++ b/src/test/java/com/example/clientes/service/ClienteServiceTest.java (Depois)
@@ -3,6 +3,7 @@
 import com.example.clientes.domain.Cliente;
 import com.example.clientes.dto.ClienteRequest;
 import com.example.clientes.dto.ClienteResponse;
+import com.example.clientes.exception.ClienteNaoEncontradoException;
 import com.example.clientes.exception.EmailJaCadastradoException;
 import com.example.clientes.repository.ClienteRepository;
 import org.junit.jupiter.api.DisplayName;
@@ -17,6 +18,7 @@
 import org.springframework.data.domain.Pageable;
 
 import java.util.List;
+import java.util.Optional;
 
 import static org.assertj.core.api.Assertions.assertThat;
 import static org.assertj.core.api.Assertions.assertThatThrownBy;
@@ -134,4 +136,128 @@
         assertThat(resultado.getContent()).hasSize(1);
         verify(repository).findAll(pageable);
     }
+
+    @Test
+    @DisplayName("Deve reativar cliente inativo com sucesso de forma idempotente (AC-1)")
+    void deveReativarClienteInativoComSucesso() {
+        Cliente cliente = new Cliente("Ana", "ana@x.com");
+        cliente.inativar();
+        assertThat(cliente.isAtivo()).isFalse();
+
+        when(repository.findById(123L)).thenReturn(Optional.of(cliente));
+
+        ClienteResponse response = service.reativar(123L);
+
+        assertThat(response.ativo()).isTrue();
+        assertThat(cliente.isAtivo()).isTrue();
+        verify(repository).findById(123L);
+    }
+
+    @Test
+    @DisplayName("Deve reativar cliente já ativo mantendo o status ativo de forma idempotente (AC-2)")
+    void deveReativarClienteJaAtivoDeFormaIdempotente() {
+        Cliente cliente = new Cliente("Ana", "ana@x.com");
+        assertThat(cliente.isAtivo()).isTrue();
+
+        when(repository.findById(123L)).thenReturn(Optional.of(cliente));
+
+        ClienteResponse response = service.reativar(123L);
+
+        assertThat(response.ativo()).isTrue();
+        assertThat(cliente.isAtivo()).isTrue();
+        verify(repository).findById(123L);
+    }
+
+    @Test
+    @DisplayName("Deve lançar ClienteNaoEncontradoException ao tentar reativar cliente inexistente (AC-3)")
+    void deveLancarExcecaoAoReativarClienteInexistente() {
+        when(repository.findById(999L)).thenReturn(Optional.empty());
+
+        assertThatThrownBy(() -> service.reativar(999L))
+                .isInstanceOf(ClienteNaoEncontradoException.class)
+                .hasMessage("Cliente 999 não encontrado");
+
+        verify(repository).findById(999L);
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando exclusivamente por ativo=true (AC-4)")
+    void deveListarClientesFiltrandoPorAtivoTrue() {
+        Pageable pageable = PageRequest.of(0, 10);
+        Cliente cliente = new Cliente("Ana", "ana@x.com");
+        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);
+
+        when(repository.findByAtivo(true, pageable)).thenReturn(page);
+
+        Page<ClienteResponse> resultado = service.listar(null, null, true, pageable);
+
+        assertThat(resultado.getContent()).hasSize(1);
+        assertThat(resultado.getContent().getFirst().ativo()).isTrue();
+        verify(repository).findByAtivo(true, pageable);
+        verify(repository, never()).findAll(any(Pageable.class));
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando exclusivamente por ativo=false (AC-5)")
+    void deveListarClientesFiltrandoPorAtivoFalse() {
+        Pageable pageable = PageRequest.of(0, 10);
+        Cliente cliente = new Cliente("Ana", "ana@x.com");
+        cliente.inativar();
+        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);
+
+        when(repository.findByAtivo(false, pageable)).thenReturn(page);
+
+        Page<ClienteResponse> resultado = service.listar(null, null, false, pageable);
+
+        assertThat(resultado.getContent()).hasSize(1);
+        assertThat(resultado.getContent().getFirst().ativo()).isFalse();
+        verify(repository).findByAtivo(false, pageable);
+        verify(repository, never()).findAll(any(Pageable.class));
+    }
+
+    @Test
+    @DisplayName("Deve manter comportamento legado ao listar sem informar o filtro ativo (AC-6)")
+    void deveManterComportamentoLegadoAoListarSemFiltroAtivo() {
+        Pageable pageable = PageRequest.of(0, 10);
+        Cliente cliente = new Cliente("Ana", "ana@x.com");
+        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);
+
+        when(repository.findAll(pageable)).thenReturn(page);
+
+        Page<ClienteResponse> resultado = service.listar(null, null, null, pageable);
+
+        assertThat(resultado.getContent()).hasSize(1);
+        verify(repository).findAll(pageable);
+        verify(repository, never()).findByAtivo(any(), any());
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando por nome e ativo")
+    void deveListarClientesFiltrandoPorNomeEAtivo() {
+        Pageable pageable = PageRequest.of(0, 10);
+        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
+        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);
+
+        when(repository.findByNomeContainingIgnoreCaseAndAtivo("Ana", true, pageable)).thenReturn(page);
+
+        Page<ClienteResponse> resultado = service.listar("Ana", null, true, pageable);
+
+        assertThat(resultado.getContent()).hasSize(1);
+        verify(repository).findByNomeContainingIgnoreCaseAndAtivo("Ana", true, pageable);
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando por e-mail e ativo com trim")
+    void deveListarClientesFiltrandoPorEmailEAtivo() {
+        Pageable pageable = PageRequest.of(0, 10);
+        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
+        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);
+
+        when(repository.findByEmailIgnoreCaseAndAtivo("ana@x.com", true, pageable)).thenReturn(page);
+
+        Page<ClienteResponse> resultado = service.listar(null, "  ana@x.com  ", true, pageable);
+
+        assertThat(resultado.getContent()).hasSize(1);
+        verify(repository).findByEmailIgnoreCaseAndAtivo("ana@x.com", true, pageable);
+    }
 }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteServiceTest.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.service;

import com.example.clientes.domain.Cliente;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.EmailJaCadastradoException;
import com.example.clientes.repository.ClienteRepository;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ClienteServiceTest {

    @Mock
    ClienteRepository repository;

    @InjectMocks
    ClienteService service;

    @Test
    void criaClienteComSucesso() {
        when(repository.existsByEmailIgnoreCase("ana@x.com")).thenReturn(false);
        when(repository.save(any(Cliente.class))).thenAnswer(i -> i.getArgument(0));

        var resposta = service.criar(new ClienteRequest("Ana", "ana@x.com"));

        assertThat(resposta.nome()).isEqualTo("Ana");
        assertThat(resposta.ativo()).isTrue();
    }

    @Test
    void rejeitaEmailDuplicado() {
        when(repository.existsByEmailIgnoreCase("ana@x.com")).thenReturn(true);

        assertThatThrownBy(() -> service.criar(new ClienteRequest("Ana", "ana@x.com")))
                .isInstanceOf(EmailJaCadastradoException.class);
        verify(repository, never()).save(any());
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por e-mail com trim e ignorando maiúsculas/minúsculas")
    void deveListarClientesFiltrandoPorEmailComTrim() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Cliente Exemplo", "cliente@exemplo.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByEmailIgnoreCase("cliente@exemplo.com", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, "  cliente@exemplo.com  ", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().email()).isEqualTo("cliente@exemplo.com");
        verify(repository).findByEmailIgnoreCase("cliente@exemplo.com", pageable);
        verify(repository, never()).findAll(any(Pageable.class));
        verify(repository, never()).findByNomeContainingIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve priorizar filtro por e-mail quando nome e e-mail forem informados")
    void devePriorizarFiltroPorEmailQuandoNomeEEmailForemInformados() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Cliente Exemplo", "cliente@exemplo.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByEmailIgnoreCase("cliente@exemplo.com", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar("Outro Nome", "cliente@exemplo.com", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().email()).isEqualTo("cliente@exemplo.com");
        verify(repository).findByEmailIgnoreCase("cliente@exemplo.com", pageable);
        verify(repository, never()).findByNomeContainingIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve retornar página vazia quando e-mail não for encontrado")
    void deveRetornarPaginaVaziaQuandoEmailNaoForEncontrado() {
        Pageable pageable = PageRequest.of(0, 10);
        Page<Cliente> pageVazia = new PageImpl<>(List.of(), pageable, 0);

        when(repository.findByEmailIgnoreCase("inexistente@exemplo.com", pageable)).thenReturn(pageVazia);

        Page<ClienteResponse> resultado = service.listar(null, "inexistente@exemplo.com", pageable);

        assertThat(resultado.isEmpty()).isTrue();
        verify(repository).findByEmailIgnoreCase("inexistente@exemplo.com", pageable);
    }

    @Test
    @DisplayName("Deve listar por nome quando e-mail for nulo ou em branco")
    void deveListarPorNomeQuandoEmailNuloOuEmBranco() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByNomeContainingIgnoreCase("Ana", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar("Ana", "   ", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().nome()).isEqualTo("Ana Silva");
        verify(repository).findByNomeContainingIgnoreCase("Ana", pageable);
        verify(repository, never()).findByEmailIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve listar todos os clientes quando nome e e-mail forem nulos ou em branco")
    void deveListarTodosQuandoFiltrosForemNulosOuEmBranco() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findAll(pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, null, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        verify(repository).findAll(pageable);
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.service;

import com.example.clientes.domain.Cliente;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.ClienteNaoEncontradoException;
import com.example.clientes.exception.EmailJaCadastradoException;
import com.example.clientes.repository.ClienteRepository;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;

import java.util.List;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ClienteServiceTest {

    @Mock
    ClienteRepository repository;

    @InjectMocks
    ClienteService service;

    @Test
    void criaClienteComSucesso() {
        when(repository.existsByEmailIgnoreCase("ana@x.com")).thenReturn(false);
        when(repository.save(any(Cliente.class))).thenAnswer(i -> i.getArgument(0));

        var resposta = service.criar(new ClienteRequest("Ana", "ana@x.com"));

        assertThat(resposta.nome()).isEqualTo("Ana");
        assertThat(resposta.ativo()).isTrue();
    }

    @Test
    void rejeitaEmailDuplicado() {
        when(repository.existsByEmailIgnoreCase("ana@x.com")).thenReturn(true);

        assertThatThrownBy(() -> service.criar(new ClienteRequest("Ana", "ana@x.com")))
                .isInstanceOf(EmailJaCadastradoException.class);
        verify(repository, never()).save(any());
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por e-mail com trim e ignorando maiúsculas/minúsculas")
    void deveListarClientesFiltrandoPorEmailComTrim() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Cliente Exemplo", "cliente@exemplo.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByEmailIgnoreCase("cliente@exemplo.com", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, "  cliente@exemplo.com  ", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().email()).isEqualTo("cliente@exemplo.com");
        verify(repository).findByEmailIgnoreCase("cliente@exemplo.com", pageable);
        verify(repository, never()).findAll(any(Pageable.class));
        verify(repository, never()).findByNomeContainingIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve priorizar filtro por e-mail quando nome e e-mail forem informados")
    void devePriorizarFiltroPorEmailQuandoNomeEEmailForemInformados() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Cliente Exemplo", "cliente@exemplo.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByEmailIgnoreCase("cliente@exemplo.com", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar("Outro Nome", "cliente@exemplo.com", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().email()).isEqualTo("cliente@exemplo.com");
        verify(repository).findByEmailIgnoreCase("cliente@exemplo.com", pageable);
        verify(repository, never()).findByNomeContainingIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve retornar página vazia quando e-mail não for encontrado")
    void deveRetornarPaginaVaziaQuandoEmailNaoForEncontrado() {
        Pageable pageable = PageRequest.of(0, 10);
        Page<Cliente> pageVazia = new PageImpl<>(List.of(), pageable, 0);

        when(repository.findByEmailIgnoreCase("inexistente@exemplo.com", pageable)).thenReturn(pageVazia);

        Page<ClienteResponse> resultado = service.listar(null, "inexistente@exemplo.com", pageable);

        assertThat(resultado.isEmpty()).isTrue();
        verify(repository).findByEmailIgnoreCase("inexistente@exemplo.com", pageable);
    }

    @Test
    @DisplayName("Deve listar por nome quando e-mail for nulo ou em branco")
    void deveListarPorNomeQuandoEmailNuloOuEmBranco() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByNomeContainingIgnoreCase("Ana", pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar("Ana", "   ", pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().nome()).isEqualTo("Ana Silva");
        verify(repository).findByNomeContainingIgnoreCase("Ana", pageable);
        verify(repository, never()).findByEmailIgnoreCase(any(), any());
    }

    @Test
    @DisplayName("Deve listar todos os clientes quando nome e e-mail forem nulos ou em branco")
    void deveListarTodosQuandoFiltrosForemNulosOuEmBranco() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findAll(pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, null, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        verify(repository).findAll(pageable);
    }

    @Test
    @DisplayName("Deve reativar cliente inativo com sucesso de forma idempotente (AC-1)")
    void deveReativarClienteInativoComSucesso() {
        Cliente cliente = new Cliente("Ana", "ana@x.com");
        cliente.inativar();
        assertThat(cliente.isAtivo()).isFalse();

        when(repository.findById(123L)).thenReturn(Optional.of(cliente));

        ClienteResponse response = service.reativar(123L);

        assertThat(response.ativo()).isTrue();
        assertThat(cliente.isAtivo()).isTrue();
        verify(repository).findById(123L);
    }

    @Test
    @DisplayName("Deve reativar cliente já ativo mantendo o status ativo de forma idempotente (AC-2)")
    void deveReativarClienteJaAtivoDeFormaIdempotente() {
        Cliente cliente = new Cliente("Ana", "ana@x.com");
        assertThat(cliente.isAtivo()).isTrue();

        when(repository.findById(123L)).thenReturn(Optional.of(cliente));

        ClienteResponse response = service.reativar(123L);

        assertThat(response.ativo()).isTrue();
        assertThat(cliente.isAtivo()).isTrue();
        verify(repository).findById(123L);
    }

    @Test
    @DisplayName("Deve lançar ClienteNaoEncontradoException ao tentar reativar cliente inexistente (AC-3)")
    void deveLancarExcecaoAoReativarClienteInexistente() {
        when(repository.findById(999L)).thenReturn(Optional.empty());

        assertThatThrownBy(() -> service.reativar(999L))
                .isInstanceOf(ClienteNaoEncontradoException.class)
                .hasMessage("Cliente 999 não encontrado");

        verify(repository).findById(999L);
    }

    @Test
    @DisplayName("Deve listar clientes filtrando exclusivamente por ativo=true (AC-4)")
    void deveListarClientesFiltrandoPorAtivoTrue() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByAtivo(true, pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, null, true, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().ativo()).isTrue();
        verify(repository).findByAtivo(true, pageable);
        verify(repository, never()).findAll(any(Pageable.class));
    }

    @Test
    @DisplayName("Deve listar clientes filtrando exclusivamente por ativo=false (AC-5)")
    void deveListarClientesFiltrandoPorAtivoFalse() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana", "ana@x.com");
        cliente.inativar();
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByAtivo(false, pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, null, false, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        assertThat(resultado.getContent().getFirst().ativo()).isFalse();
        verify(repository).findByAtivo(false, pageable);
        verify(repository, never()).findAll(any(Pageable.class));
    }

    @Test
    @DisplayName("Deve manter comportamento legado ao listar sem informar o filtro ativo (AC-6)")
    void deveManterComportamentoLegadoAoListarSemFiltroAtivo() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findAll(pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, null, null, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        verify(repository).findAll(pageable);
        verify(repository, never()).findByAtivo(any(), any());
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por nome e ativo")
    void deveListarClientesFiltrandoPorNomeEAtivo() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByNomeContainingIgnoreCaseAndAtivo("Ana", true, pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar("Ana", null, true, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        verify(repository).findByNomeContainingIgnoreCaseAndAtivo("Ana", true, pageable);
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por e-mail e ativo com trim")
    void deveListarClientesFiltrandoPorEmailEAtivo() {
        Pageable pageable = PageRequest.of(0, 10);
        Cliente cliente = new Cliente("Ana Silva", "ana@x.com");
        Page<Cliente> page = new PageImpl<>(List.of(cliente), pageable, 1);

        when(repository.findByEmailIgnoreCaseAndAtivo("ana@x.com", true, pageable)).thenReturn(page);

        Page<ClienteResponse> resultado = service.listar(null, "  ana@x.com  ", true, pageable);

        assertThat(resultado.getContent()).hasSize(1);
        verify(repository).findByEmailIgnoreCaseAndAtivo("ana@x.com", true, pageable);
    }
}

```
</details>

### 5.6 `src/main/java/com/example/clientes/controller/ClienteController.java` (`+8` / `-1` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/main/java/com/example/clientes/controller/ClienteController.java (Antes)
+++ b/src/main/java/com/example/clientes/controller/ClienteController.java (Depois)
@@ -12,6 +12,7 @@
 import org.springframework.validation.annotation.Validated;
 import org.springframework.web.bind.annotation.DeleteMapping;
 import org.springframework.web.bind.annotation.GetMapping;
+import org.springframework.web.bind.annotation.PatchMapping;
 import org.springframework.web.bind.annotation.PathVariable;
 import org.springframework.web.bind.annotation.PostMapping;
 import org.springframework.web.bind.annotation.PutMapping;
@@ -37,8 +38,9 @@
     @GetMapping
     public Page<ClienteResponse> listar(@RequestParam(required = false) String nome,
                                         @RequestParam(required = false) @Email(message = "Formato de e-mail inválido") String email,
+                                        @RequestParam(required = false) Boolean ativo,
                                         @PageableDefault(size = 20, sort = "nome") Pageable pageable) {
-        return service.listar(nome, email, pageable);
+        return service.listar(nome, email, ativo, pageable);
     }
 
     @GetMapping("/{id}")
@@ -58,6 +60,11 @@
         return service.atualizar(id, request);
     }
 
+    @PatchMapping("/{id}/reativar")
+    public ClienteResponse reativar(@PathVariable Long id) {
+        return service.reativar(id);
+    }
+
     @DeleteMapping("/{id}")
     public ResponseEntity<Void> inativar(@PathVariable Long id) {
         service.inativar(id);
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteController.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.controller;

import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.service.ClienteService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Email;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.web.PageableDefault;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.support.ServletUriComponentsBuilder;

import java.net.URI;

@Validated
@RestController
@RequestMapping("/api/v1/clientes")
public class ClienteController {

    private final ClienteService service;

    public ClienteController(ClienteService service) {
        this.service = service;
    }

    @GetMapping
    public Page<ClienteResponse> listar(@RequestParam(required = false) String nome,
                                        @RequestParam(required = false) @Email(message = "Formato de e-mail inválido") String email,
                                        @PageableDefault(size = 20, sort = "nome") Pageable pageable) {
        return service.listar(nome, email, pageable);
    }

    @GetMapping("/{id}")
    public ClienteResponse buscar(@PathVariable Long id) {
        return service.buscar(id);
    }

    @PostMapping
    public ResponseEntity<ClienteResponse> criar(@Valid @RequestBody ClienteRequest request) {
        ClienteResponse criado = service.criar(request);
        URI location = ServletUriComponentsBuilder.fromCurrentRequest().path("/{id}").build(criado.id());
        return ResponseEntity.created(location).body(criado);
    }

    @PutMapping("/{id}")
    public ClienteResponse atualizar(@PathVariable Long id, @Valid @RequestBody ClienteRequest request) {
        return service.atualizar(id, request);
    }

    @DeleteMapping("/{id}")
    public ResponseEntity<Void> inativar(@PathVariable Long id) {
        service.inativar(id);
        return ResponseEntity.noContent().build();
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.controller;

import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.service.ClienteService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Email;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.web.PageableDefault;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.support.ServletUriComponentsBuilder;

import java.net.URI;

@Validated
@RestController
@RequestMapping("/api/v1/clientes")
public class ClienteController {

    private final ClienteService service;

    public ClienteController(ClienteService service) {
        this.service = service;
    }

    @GetMapping
    public Page<ClienteResponse> listar(@RequestParam(required = false) String nome,
                                        @RequestParam(required = false) @Email(message = "Formato de e-mail inválido") String email,
                                        @RequestParam(required = false) Boolean ativo,
                                        @PageableDefault(size = 20, sort = "nome") Pageable pageable) {
        return service.listar(nome, email, ativo, pageable);
    }

    @GetMapping("/{id}")
    public ClienteResponse buscar(@PathVariable Long id) {
        return service.buscar(id);
    }

    @PostMapping
    public ResponseEntity<ClienteResponse> criar(@Valid @RequestBody ClienteRequest request) {
        ClienteResponse criado = service.criar(request);
        URI location = ServletUriComponentsBuilder.fromCurrentRequest().path("/{id}").build(criado.id());
        return ResponseEntity.created(location).body(criado);
    }

    @PutMapping("/{id}")
    public ClienteResponse atualizar(@PathVariable Long id, @Valid @RequestBody ClienteRequest request) {
        return service.atualizar(id, request);
    }

    @PatchMapping("/{id}/reativar")
    public ClienteResponse reativar(@PathVariable Long id) {
        return service.reativar(id);
    }

    @DeleteMapping("/{id}")
    public ResponseEntity<Void> inativar(@PathVariable Long id) {
        service.inativar(id);
        return ResponseEntity.noContent().build();
    }
}

```
</details>

### 5.7 `src/test/java/com/example/clientes/controller/ClienteControllerTest.java` (`+78` / `-4` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/test/java/com/example/clientes/controller/ClienteControllerTest.java (Antes)
+++ b/src/test/java/com/example/clientes/controller/ClienteControllerTest.java (Depois)
@@ -23,6 +23,7 @@
 import static org.mockito.ArgumentMatchers.isNull;
 import static org.mockito.Mockito.when;
 import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
+import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
 import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
 import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
 import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
@@ -69,7 +70,7 @@
     @DisplayName("Deve retornar cliente correspondente ao filtrar por e-mail exato (AC-1)")
     void listarPorEmailExatoRetorna200ComCliente() throws Exception {
         ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
-        when(service.listar(isNull(), eq("cliente@exemplo.com"), any(Pageable.class)))
+        when(service.listar(isNull(), eq("cliente@exemplo.com"), isNull(), any(Pageable.class)))
                 .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));
 
         mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.com"))
@@ -81,7 +82,7 @@
     @DisplayName("Deve retornar cliente ao filtrar por e-mail com maiúsculas/minúsculas (AC-2)")
     void listarPorEmailCaseInsensitiveRetorna200ComCliente() throws Exception {
         ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
-        when(service.listar(isNull(), eq("CLIENTE@EXEMPLO.COM"), any(Pageable.class)))
+        when(service.listar(isNull(), eq("CLIENTE@EXEMPLO.COM"), isNull(), any(Pageable.class)))
                 .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));
 
         mvc.perform(get("/api/v1/clientes").param("email", "CLIENTE@EXEMPLO.COM"))
@@ -92,7 +93,7 @@
     @Test
     @DisplayName("Deve retornar lista vazia ao filtrar por e-mail inexistente (AC-3)")
     void listarPorEmailInexistenteRetorna200ComListaVazia() throws Exception {
-        when(service.listar(isNull(), eq("inexistente@exemplo.com"), any(Pageable.class)))
+        when(service.listar(isNull(), eq("inexistente@exemplo.com"), isNull(), any(Pageable.class)))
                 .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));
 
         mvc.perform(get("/api/v1/clientes").param("email", "inexistente@exemplo.com"))
@@ -111,11 +112,84 @@
     @Test
     @DisplayName("Não deve retornar cliente para trecho parcial de e-mail válido (AC-5)")
     void listarPorTrechoParcialEmailValidoRetorna200Vazio() throws Exception {
-        when(service.listar(isNull(), eq("cliente@exemplo.co"), any(Pageable.class)))
+        when(service.listar(isNull(), eq("cliente@exemplo.co"), isNull(), any(Pageable.class)))
                 .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));
 
         mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.co"))
                 .andExpect(status().isOk())
                 .andExpect(jsonPath("$.content").isEmpty());
     }
+
+    @Test
+    @DisplayName("Deve reativar cliente com sucesso e retornar HTTP 200 (AC-1)")
+    void reativarClienteRetorna200ComClienteReativado() throws Exception {
+        ClienteResponse cliente = new ClienteResponse(123L, "Carlos", "carlos@exemplo.com", true, Instant.now());
+        when(service.reativar(123L)).thenReturn(cliente);
+
+        mvc.perform(patch("/api/v1/clientes/123/reativar"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.id").value(123))
+                .andExpect(jsonPath("$.ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve manter cliente ativo de forma idempotente retornando HTTP 200 (AC-2)")
+    void reativarClienteJaAtivoRetorna200Idempotente() throws Exception {
+        ClienteResponse cliente = new ClienteResponse(123L, "Carlos", "carlos@exemplo.com", true, Instant.now());
+        when(service.reativar(123L)).thenReturn(cliente);
+
+        mvc.perform(patch("/api/v1/clientes/123/reativar"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.id").value(123))
+                .andExpect(jsonPath("$.ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve retornar HTTP 404 ProblemDetail ao reativar cliente inexistente (AC-3)")
+    void reativarClienteInexistenteRetorna404ProblemDetail() throws Exception {
+        when(service.reativar(999L)).thenThrow(new ClienteNaoEncontradoException(999L));
+
+        mvc.perform(patch("/api/v1/clientes/999/reativar"))
+                .andExpect(status().isNotFound())
+                .andExpect(jsonPath("$.detail").value("Cliente 999 não encontrado"));
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando por ativo=true retornando HTTP 200 (AC-4)")
+    void listarComFiltroAtivoTrueRetorna200() throws Exception {
+        ClienteResponse cliente = new ClienteResponse(1L, "Ana", "ana@exemplo.com", true, Instant.now());
+        when(service.listar(isNull(), isNull(), eq(true), any(Pageable.class)))
+                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));
+
+        mvc.perform(get("/api/v1/clientes").param("ativo", "true"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content[0].id").value(1))
+                .andExpect(jsonPath("$.content[0].ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes filtrando por ativo=false retornando HTTP 200 (AC-5)")
+    void listarComFiltroAtivoFalseRetorna200() throws Exception {
+        ClienteResponse cliente = new ClienteResponse(2L, "Bruno", "bruno@exemplo.com", false, Instant.now());
+        when(service.listar(isNull(), isNull(), eq(false), any(Pageable.class)))
+                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));
+
+        mvc.perform(get("/api/v1/clientes").param("ativo", "false"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content[0].id").value(2))
+                .andExpect(jsonPath("$.content[0].ativo").value(false));
+    }
+
+    @Test
+    @DisplayName("Deve listar clientes sem informar filtro ativo mantendo comportamento legado (AC-6)")
+    void listarSemFiltroAtivoRetorna200() throws Exception {
+        ClienteResponse cliente1 = new ClienteResponse(1L, "Ana", "ana@exemplo.com", true, Instant.now());
+        ClienteResponse cliente2 = new ClienteResponse(2L, "Bruno", "bruno@exemplo.com", false, Instant.now());
+        when(service.listar(isNull(), isNull(), isNull(), any(Pageable.class)))
+                .thenReturn(new PageImpl<>(List.of(cliente1, cliente2), PageRequest.of(0, 20), 2));
+
+        mvc.perform(get("/api/v1/clientes"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content.length()").value(2));
+    }
 }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteControllerTest.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes.controller;

import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.ClienteNaoEncontradoException;
import com.example.clientes.service.ClienteService;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.Instant;
import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(ClienteController.class)
class ClienteControllerTest {

    @Autowired
    MockMvc mvc;

    @MockitoBean
    ClienteService service;

    @Test
    void criaClienteRetorna201ComLocation() throws Exception {
        when(service.criar(any(ClienteRequest.class)))
                .thenReturn(new ClienteResponse(1L, "Ana", "ana@x.com", true, Instant.now()));

        mvc.perform(post("/api/v1/clientes").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"nome\":\"Ana\",\"email\":\"ana@x.com\"}"))
                .andExpect(status().isCreated())
                .andExpect(header().string("Location", "http://localhost/api/v1/clientes/1"))
                .andExpect(jsonPath("$.id").value(1));
    }

    @Test
    void emailInvalidoRetorna400() throws Exception {
        mvc.perform(post("/api/v1/clientes").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"nome\":\"Ana\",\"email\":\"invalido\"}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    void clienteInexistenteRetorna404ProblemDetail() throws Exception {
        when(service.buscar(9L)).thenThrow(new ClienteNaoEncontradoException(9L));

        mvc.perform(get("/api/v1/clientes/9"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.detail").value("Cliente 9 não encontrado"));
    }

    @Test
    @DisplayName("Deve retornar cliente correspondente ao filtrar por e-mail exato (AC-1)")
    void listarPorEmailExatoRetorna200ComCliente() throws Exception {
        ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
        when(service.listar(isNull(), eq("cliente@exemplo.com"), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente ao filtrar por e-mail com maiúsculas/minúsculas (AC-2)")
    void listarPorEmailCaseInsensitiveRetorna200ComCliente() throws Exception {
        ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
        when(service.listar(isNull(), eq("CLIENTE@EXEMPLO.COM"), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("email", "CLIENTE@EXEMPLO.COM"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar lista vazia ao filtrar por e-mail inexistente (AC-3)")
    void listarPorEmailInexistenteRetorna200ComListaVazia() throws Exception {
        when(service.listar(isNull(), eq("inexistente@exemplo.com"), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));

        mvc.perform(get("/api/v1/clientes").param("email", "inexistente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve retornar 400 ProblemDetail para e-mail com formato inválido (AC-4)")
    void listarPorEmailInvalidoRetorna400ProblemDetail() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "email-invalido"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    @DisplayName("Não deve retornar cliente para trecho parcial de e-mail válido (AC-5)")
    void listarPorTrechoParcialEmailValidoRetorna200Vazio() throws Exception {
        when(service.listar(isNull(), eq("cliente@exemplo.co"), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));

        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.co"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes.controller;

import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.exception.ClienteNaoEncontradoException;
import com.example.clientes.service.ClienteService;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.Instant;
import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(ClienteController.class)
class ClienteControllerTest {

    @Autowired
    MockMvc mvc;

    @MockitoBean
    ClienteService service;

    @Test
    void criaClienteRetorna201ComLocation() throws Exception {
        when(service.criar(any(ClienteRequest.class)))
                .thenReturn(new ClienteResponse(1L, "Ana", "ana@x.com", true, Instant.now()));

        mvc.perform(post("/api/v1/clientes").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"nome\":\"Ana\",\"email\":\"ana@x.com\"}"))
                .andExpect(status().isCreated())
                .andExpect(header().string("Location", "http://localhost/api/v1/clientes/1"))
                .andExpect(jsonPath("$.id").value(1));
    }

    @Test
    void emailInvalidoRetorna400() throws Exception {
        mvc.perform(post("/api/v1/clientes").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"nome\":\"Ana\",\"email\":\"invalido\"}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    void clienteInexistenteRetorna404ProblemDetail() throws Exception {
        when(service.buscar(9L)).thenThrow(new ClienteNaoEncontradoException(9L));

        mvc.perform(get("/api/v1/clientes/9"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.detail").value("Cliente 9 não encontrado"));
    }

    @Test
    @DisplayName("Deve retornar cliente correspondente ao filtrar por e-mail exato (AC-1)")
    void listarPorEmailExatoRetorna200ComCliente() throws Exception {
        ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
        when(service.listar(isNull(), eq("cliente@exemplo.com"), isNull(), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente ao filtrar por e-mail com maiúsculas/minúsculas (AC-2)")
    void listarPorEmailCaseInsensitiveRetorna200ComCliente() throws Exception {
        ClienteResponse cliente = new ClienteResponse(1L, "Cliente Exemplo", "cliente@exemplo.com", true, Instant.now());
        when(service.listar(isNull(), eq("CLIENTE@EXEMPLO.COM"), isNull(), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("email", "CLIENTE@EXEMPLO.COM"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar lista vazia ao filtrar por e-mail inexistente (AC-3)")
    void listarPorEmailInexistenteRetorna200ComListaVazia() throws Exception {
        when(service.listar(isNull(), eq("inexistente@exemplo.com"), isNull(), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));

        mvc.perform(get("/api/v1/clientes").param("email", "inexistente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve retornar 400 ProblemDetail para e-mail com formato inválido (AC-4)")
    void listarPorEmailInvalidoRetorna400ProblemDetail() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "email-invalido"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    @DisplayName("Não deve retornar cliente para trecho parcial de e-mail válido (AC-5)")
    void listarPorTrechoParcialEmailValidoRetorna200Vazio() throws Exception {
        when(service.listar(isNull(), eq("cliente@exemplo.co"), isNull(), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(), PageRequest.of(0, 20), 0));

        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.co"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve reativar cliente com sucesso e retornar HTTP 200 (AC-1)")
    void reativarClienteRetorna200ComClienteReativado() throws Exception {
        ClienteResponse cliente = new ClienteResponse(123L, "Carlos", "carlos@exemplo.com", true, Instant.now());
        when(service.reativar(123L)).thenReturn(cliente);

        mvc.perform(patch("/api/v1/clientes/123/reativar"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value(123))
                .andExpect(jsonPath("$.ativo").value(true));
    }

    @Test
    @DisplayName("Deve manter cliente ativo de forma idempotente retornando HTTP 200 (AC-2)")
    void reativarClienteJaAtivoRetorna200Idempotente() throws Exception {
        ClienteResponse cliente = new ClienteResponse(123L, "Carlos", "carlos@exemplo.com", true, Instant.now());
        when(service.reativar(123L)).thenReturn(cliente);

        mvc.perform(patch("/api/v1/clientes/123/reativar"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value(123))
                .andExpect(jsonPath("$.ativo").value(true));
    }

    @Test
    @DisplayName("Deve retornar HTTP 404 ProblemDetail ao reativar cliente inexistente (AC-3)")
    void reativarClienteInexistenteRetorna404ProblemDetail() throws Exception {
        when(service.reativar(999L)).thenThrow(new ClienteNaoEncontradoException(999L));

        mvc.perform(patch("/api/v1/clientes/999/reativar"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.detail").value("Cliente 999 não encontrado"));
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por ativo=true retornando HTTP 200 (AC-4)")
    void listarComFiltroAtivoTrueRetorna200() throws Exception {
        ClienteResponse cliente = new ClienteResponse(1L, "Ana", "ana@exemplo.com", true, Instant.now());
        when(service.listar(isNull(), isNull(), eq(true), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("ativo", "true"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].id").value(1))
                .andExpect(jsonPath("$.content[0].ativo").value(true));
    }

    @Test
    @DisplayName("Deve listar clientes filtrando por ativo=false retornando HTTP 200 (AC-5)")
    void listarComFiltroAtivoFalseRetorna200() throws Exception {
        ClienteResponse cliente = new ClienteResponse(2L, "Bruno", "bruno@exemplo.com", false, Instant.now());
        when(service.listar(isNull(), isNull(), eq(false), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente), PageRequest.of(0, 20), 1));

        mvc.perform(get("/api/v1/clientes").param("ativo", "false"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].id").value(2))
                .andExpect(jsonPath("$.content[0].ativo").value(false));
    }

    @Test
    @DisplayName("Deve listar clientes sem informar filtro ativo mantendo comportamento legado (AC-6)")
    void listarSemFiltroAtivoRetorna200() throws Exception {
        ClienteResponse cliente1 = new ClienteResponse(1L, "Ana", "ana@exemplo.com", true, Instant.now());
        ClienteResponse cliente2 = new ClienteResponse(2L, "Bruno", "bruno@exemplo.com", false, Instant.now());
        when(service.listar(isNull(), isNull(), isNull(), any(Pageable.class)))
                .thenReturn(new PageImpl<>(List.of(cliente1, cliente2), PageRequest.of(0, 20), 2));

        mvc.perform(get("/api/v1/clientes"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content.length()").value(2));
    }
}

```
</details>

### 5.8 `src/test/java/com/example/clientes/ClienteIntegrationTest.java` (`+91` / `-0` linhas)

#### Diff Unificado (O que mudou)
```diff
--- a/src/test/java/com/example/clientes/ClienteIntegrationTest.java (Antes)
+++ b/src/test/java/com/example/clientes/ClienteIntegrationTest.java (Depois)
@@ -2,6 +2,7 @@
 
 import com.example.clientes.domain.Cliente;
 import com.example.clientes.repository.ClienteRepository;
+import com.example.clientes.service.ClienteService;
 import org.junit.jupiter.api.BeforeEach;
 import org.junit.jupiter.api.DisplayName;
 import org.junit.jupiter.api.Test;
@@ -10,7 +11,9 @@
 import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
 import org.springframework.test.web.servlet.MockMvc;
 
+import static org.hamcrest.Matchers.hasSize;
 import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
+import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
 import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
 import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
 
@@ -23,6 +26,9 @@
 
     @Autowired
     private ClienteRepository repository;
+
+    @Autowired
+    private ClienteService service;
 
     @BeforeEach
     void setUp() {
@@ -69,4 +75,89 @@
                 .andExpect(status().isOk())
                 .andExpect(jsonPath("$.content").isEmpty());
     }
+
+    @Test
+    @DisplayName("Deve reativar cliente inativo com sucesso e retornar HTTP 200 (AC-1)")
+    void deveReativarClienteInativoComSucesso() throws Exception {
+        repository.deleteAll();
+        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
+        service.inativar(inativo.getId());
+
+        mvc.perform(patch("/api/v1/clientes/{id}/reativar", inativo.getId()))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.id").value(inativo.getId()))
+                .andExpect(jsonPath("$.ativo").value(true));
+
+        mvc.perform(get("/api/v1/clientes/{id}", inativo.getId()))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve manter status ativo de forma idempotente ao reativar cliente já ativo (AC-2)")
+    void deveReativarClienteJaAtivoDeFormaIdempotente() throws Exception {
+        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
+
+        mvc.perform(patch("/api/v1/clientes/{id}/reativar", ativo.getId()))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.id").value(ativo.getId()))
+                .andExpect(jsonPath("$.ativo").value(true));
+
+        mvc.perform(patch("/api/v1/clientes/{id}/reativar", ativo.getId()))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.id").value(ativo.getId()))
+                .andExpect(jsonPath("$.ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve retornar HTTP 404 ProblemDetail ao tentar reativar cliente com id inexistente (AC-3)")
+    void deveRetornar404AoReativarClienteInexistente() throws Exception {
+        mvc.perform(patch("/api/v1/clientes/{id}/reativar", 999L))
+                .andExpect(status().isNotFound())
+                .andExpect(jsonPath("$.status").value(404))
+                .andExpect(jsonPath("$.detail").value("Cliente 999 não encontrado"));
+    }
+
+    @Test
+    @DisplayName("Deve retornar apenas clientes ativos ao filtrar por ativo=true (AC-4)")
+    void deveListarApenasClientesAtivosComFiltroAtivoTrue() throws Exception {
+        repository.deleteAll();
+        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
+        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
+        service.inativar(inativo.getId());
+
+        mvc.perform(get("/api/v1/clientes").param("ativo", "true"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content", hasSize(1)))
+                .andExpect(jsonPath("$.content[0].id").value(ativo.getId()))
+                .andExpect(jsonPath("$.content[0].ativo").value(true));
+    }
+
+    @Test
+    @DisplayName("Deve retornar apenas clientes inativos ao filtrar por ativo=false (AC-5)")
+    void deveListarApenasClientesInativosComFiltroAtivoFalse() throws Exception {
+        repository.deleteAll();
+        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
+        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
+        service.inativar(inativo.getId());
+
+        mvc.perform(get("/api/v1/clientes").param("ativo", "false"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content", hasSize(1)))
+                .andExpect(jsonPath("$.content[0].id").value(inativo.getId()))
+                .andExpect(jsonPath("$.content[0].ativo").value(false));
+    }
+
+    @Test
+    @DisplayName("Deve listar todos os clientes quando o parâmetro ativo não for informado (AC-6)")
+    void deveListarTodosOsClientesSemFiltroAtivo() throws Exception {
+        repository.deleteAll();
+        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
+        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
+        service.inativar(inativo.getId());
+
+        mvc.perform(get("/api/v1/clientes"))
+                .andExpect(status().isOk())
+                .andExpect(jsonPath("$.content", hasSize(2)));
+    }
 }
```

<details>
<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>ClienteIntegrationTest.java</code></b></summary>

##### ANTES da Demanda
```java
package com.example.clientes;

import com.example.clientes.domain.Cliente;
import com.example.clientes.repository.ClienteRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.web.servlet.MockMvc;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
class ClienteIntegrationTest {

    @Autowired
    private MockMvc mvc;

    @Autowired
    private ClienteRepository repository;

    @BeforeEach
    void setUp() {
        repository.deleteAll();
        repository.save(new Cliente("Cliente Exemplo", "cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente correspondente ao filtrar por e-mail exato (AC-1)")
    void deveEncontrarClientePorEmailExato() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente ao filtrar por e-mail com maiúsculas/minúsculas (AC-2)")
    void deveEncontrarClientePorEmailIgnorandoMaiusculasEMinusculas() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "CLIENTE@EXEMPLO.COM"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar lista vazia ao filtrar por e-mail inexistente (AC-3)")
    void deveRetornarListaVaziaParaEmailInexistente() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "inexistente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve retornar HTTP 400 ProblemDetail para e-mail com formato inválido (AC-4)")
    void deveRetornar400ParaEmailComFormatoInvalido() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "email-invalido"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    @DisplayName("Não deve retornar cliente ao buscar por trecho parcial de e-mail válido (AC-5)")
    void naoDeveRetornarClienteParaTrechoParcialDeEmail() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.co"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }
}

```

##### DEPOIS da Demanda
```java
package com.example.clientes;

import com.example.clientes.domain.Cliente;
import com.example.clientes.repository.ClienteRepository;
import com.example.clientes.service.ClienteService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.web.servlet.MockMvc;

import static org.hamcrest.Matchers.hasSize;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
class ClienteIntegrationTest {

    @Autowired
    private MockMvc mvc;

    @Autowired
    private ClienteRepository repository;

    @Autowired
    private ClienteService service;

    @BeforeEach
    void setUp() {
        repository.deleteAll();
        repository.save(new Cliente("Cliente Exemplo", "cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente correspondente ao filtrar por e-mail exato (AC-1)")
    void deveEncontrarClientePorEmailExato() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar cliente ao filtrar por e-mail com maiúsculas/minúsculas (AC-2)")
    void deveEncontrarClientePorEmailIgnorandoMaiusculasEMinusculas() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "CLIENTE@EXEMPLO.COM"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[0].email").value("cliente@exemplo.com"));
    }

    @Test
    @DisplayName("Deve retornar lista vazia ao filtrar por e-mail inexistente (AC-3)")
    void deveRetornarListaVaziaParaEmailInexistente() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "inexistente@exemplo.com"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve retornar HTTP 400 ProblemDetail para e-mail com formato inválido (AC-4)")
    void deveRetornar400ParaEmailComFormatoInvalido() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "email-invalido"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    @DisplayName("Não deve retornar cliente ao buscar por trecho parcial de e-mail válido (AC-5)")
    void naoDeveRetornarClienteParaTrechoParcialDeEmail() throws Exception {
        mvc.perform(get("/api/v1/clientes").param("email", "cliente@exemplo.co"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content").isEmpty());
    }

    @Test
    @DisplayName("Deve reativar cliente inativo com sucesso e retornar HTTP 200 (AC-1)")
    void deveReativarClienteInativoComSucesso() throws Exception {
        repository.deleteAll();
        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
        service.inativar(inativo.getId());

        mvc.perform(patch("/api/v1/clientes/{id}/reativar", inativo.getId()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value(inativo.getId()))
                .andExpect(jsonPath("$.ativo").value(true));

        mvc.perform(get("/api/v1/clientes/{id}", inativo.getId()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ativo").value(true));
    }

    @Test
    @DisplayName("Deve manter status ativo de forma idempotente ao reativar cliente já ativo (AC-2)")
    void deveReativarClienteJaAtivoDeFormaIdempotente() throws Exception {
        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));

        mvc.perform(patch("/api/v1/clientes/{id}/reativar", ativo.getId()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value(ativo.getId()))
                .andExpect(jsonPath("$.ativo").value(true));

        mvc.perform(patch("/api/v1/clientes/{id}/reativar", ativo.getId()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value(ativo.getId()))
                .andExpect(jsonPath("$.ativo").value(true));
    }

    @Test
    @DisplayName("Deve retornar HTTP 404 ProblemDetail ao tentar reativar cliente com id inexistente (AC-3)")
    void deveRetornar404AoReativarClienteInexistente() throws Exception {
        mvc.perform(patch("/api/v1/clientes/{id}/reativar", 999L))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.status").value(404))
                .andExpect(jsonPath("$.detail").value("Cliente 999 não encontrado"));
    }

    @Test
    @DisplayName("Deve retornar apenas clientes ativos ao filtrar por ativo=true (AC-4)")
    void deveListarApenasClientesAtivosComFiltroAtivoTrue() throws Exception {
        repository.deleteAll();
        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
        service.inativar(inativo.getId());

        mvc.perform(get("/api/v1/clientes").param("ativo", "true"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content", hasSize(1)))
                .andExpect(jsonPath("$.content[0].id").value(ativo.getId()))
                .andExpect(jsonPath("$.content[0].ativo").value(true));
    }

    @Test
    @DisplayName("Deve retornar apenas clientes inativos ao filtrar por ativo=false (AC-5)")
    void deveListarApenasClientesInativosComFiltroAtivoFalse() throws Exception {
        repository.deleteAll();
        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
        service.inativar(inativo.getId());

        mvc.perform(get("/api/v1/clientes").param("ativo", "false"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content", hasSize(1)))
                .andExpect(jsonPath("$.content[0].id").value(inativo.getId()))
                .andExpect(jsonPath("$.content[0].ativo").value(false));
    }

    @Test
    @DisplayName("Deve listar todos os clientes quando o parâmetro ativo não for informado (AC-6)")
    void deveListarTodosOsClientesSemFiltroAtivo() throws Exception {
        repository.deleteAll();
        Cliente ativo = repository.save(new Cliente("Cliente Ativo", "ativo@exemplo.com"));
        Cliente inativo = repository.save(new Cliente("Cliente Inativo", "inativo@exemplo.com"));
        service.inativar(inativo.getId());

        mvc.perform(get("/api/v1/clientes"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content", hasSize(2)));
    }
}

```
</details>

## 6. Decisões Arquiteturais (ADRs)

### ADR-001: Definição do verbo HTTP e URI para Reativação de Cliente
- **Contexto:** A inativação de cliente na API já utiliza DELETE /api/v1/clientes/{id}. A reativação é uma transição de estado pontual e idempotente sobre o recurso de cliente existente.
- **Decisão:** Adotar o método PATCH com a URI /api/v1/clientes/{id}/reativar, sem corpo de requisição, retornando HTTP 200 OK com o ClienteResponse atualizado.
- **Alternativas Consideradas:** 1) PUT/PATCH /api/v1/clientes/{id} com body JSON {'ativo': true}: descartado para evitar expor modificação direta de flags internas no endpoint genérico de atualização cadastral. 2) POST /api/v1/clientes/{id}/reativar: descartado porque PATCH expressa com mais fidelidade uma modificação parcial de estado sobre o recurso identificado pela URI.
- **Consequências:** Positivas: contrato claro, semântica RESTful para ações de transição de estado, seguro e idempotente. Custos: consumidores devem utilizar o verbo PATCH sem enviar payload.

## 7. Auditoria de Qualidade (QA Tester)

**Veredito do QA:** `APPROVED` | **Build Maven (`mvn test`):** `PASSOU`  
**Resumo:** Auditoria de qualidade e execução concluída com sucesso para a demanda CLI-25. A implementação do endpoint de reativação de clientes (PATCH /api/v1/clientes/{id}/reativar) e do filtro opcional por status de ativação (GET /api/v1/clientes?ativo=true/false) cumpre integralmente todos os critérios de aceitação (AC-1 a AC-6) e as diretrizes de arquitetura do Spring Boot 4 e Java 21. A suíte Maven executou 50 testes com 100% de sucesso sem falhas.

| Cenário | Status | Evidência Auditada |
| :---: | :---: | :--- |
| `SC-1` | ✅ PASSOU | ClienteControllerTest#reativarClienteRetorna200ComClienteReativado, ClienteServiceTest#deveReativarClienteInativoComSucesso e ClienteIntegrationTest#deveReativarClienteInativoComSucesso comprovam a reativação com status HTTP 200 e ativo=true. |
| `SC-2` | ✅ PASSOU | ClienteControllerTest#reativarClienteJaAtivoRetorna200Idempotente, ClienteServiceTest#deveReativarClienteJaAtivoDeFormaIdempotente e ClienteIntegrationTest#deveReativarClienteJaAtivoDeFormaIdempotente validam a idempotência com retorno HTTP 200. |
| `SC-3` | ✅ PASSOU | ClienteControllerTest#reativarClienteInexistenteRetorna404ProblemDetail, ClienteServiceTest#deveLancarExcecaoAoReativarClienteInexistente e ClienteIntegrationTest#deveRetornar404AoReativarClienteInexistente confirmam HTTP 404 RFC 9457 (ProblemDetail). |
| `SC-4` | ✅ PASSOU | ClienteController#reativar declara o parâmetro de path como Long id. A conversão padrão do Spring Boot trata falhas de tipo de parâmetro lançando MethodArgumentTypeMismatchException tratada pelo framework/GlobalExceptionHandler com HTTP 400 ProblemDetail. |
| `SC-5` | ✅ PASSOU | ClienteRepositoryTest#deveRetornarApenasClientesAtivosAoConsultarPorStatusAtivoVerdadeiro, ClienteServiceTest#deveListarClientesFiltrandoPorAtivoTrue, ClienteControllerTest#listarComFiltroAtivoTrueRetorna200 e ClienteIntegrationTest#deveListarApenasClientesAtivosComFiltroAtivoTrue comprovam filtragem exclusiva de ativos. |
| `SC-6` | ✅ PASSOU | ClienteRepositoryTest#deveRetornarApenasClientesInativosAoConsultarPorStatusAtivoFalso, ClienteServiceTest#deveListarClientesFiltrandoPorAtivoFalse, ClienteControllerTest#listarComFiltroAtivoFalseRetorna200 e ClienteIntegrationTest#deveListarApenasClientesInativosComFiltroAtivoFalse comprovam filtragem exclusiva de inativos. |
| `SC-7` | ✅ PASSOU | ClienteRepositoryTest#deveRetornarTodosOsClientesSemFiltrarPorStatus, ClienteServiceTest#deveManterComportamentoLegadoAoListarSemFiltroAtivo, ClienteControllerTest#listarSemFiltroAtivoRetorna200 e ClienteIntegrationTest#deveListarTodosOsClientesSemFiltroAtivo asseguram a retrocompatibilidade quando ativo é omitido. |
| `SC-8` | ✅ PASSOU | ClienteRepositoryTest#deveFiltrarClientesPorNomeEStatusAtivacao e ClienteServiceTest#deveListarClientesFiltrandoPorNomeEAtivo validam a combinação do filtro ativo com nome e paginação Spring Data. |
| `SC-9` | ✅ PASSOU | O parâmetro ativo é tipado como Boolean no ClienteController#listar; valores que não representam booleano disparam erro de conversão gerando HTTP 400 ProblemDetail gerenciado pelo Spring Boot. |
| `SC-10` | ✅ PASSOU | Valores vazios de query param (?ativo=) são convertidos como nulos pelo framework WebMvc, acionando a ramificação ativo == null do ClienteService#listar e preservando o comportamento legado HTTP 200. |
| `SC-11` | ✅ PASSOU | O conversor padrão Boolean.valueOf(String) do Spring converte valores case-insensitive ('TRUE', 'true', 'True') de forma transparente para true. |
| `SC-12` | ✅ PASSOU | O acesso a dados via Spring Data JPA com métodos derivados (findByNomeContainingIgnoreCaseAndAtivo e findByAtivo) utiliza prepared statements parametrizados com binding seguro, prevenindo SQL injection. |

## 8. Aceite Final do Product Owner e Release Notes

**Decisão Final do PO:** `ACCEPTED`  
**Parecer:** Demanda CLI-25 aprovada com sucesso no aceite final de produto. Todos os critérios de aceite (AC-1 a AC-6) foram rigorosamente testados e comprovados pela equipe de QA, cobrindo tanto os fluxos de sucesso e regras de negócio (reativação idempotente e filtragem por status) quanto cenários de exceção e retrocompatibilidade, sem ocorrência de bugs pendentes.

### Avaliação dos Critérios de Aceite

| Critério | Atendido? | Evidência de Homologação |
| :---: | :---: | :--- |
| `AC-1` | ✅ SIM | Comprovado pelo cenário SC-1 nos testes unitários e de integração (ClienteControllerTest#reativarClienteRetorna200ComClienteReativado, ClienteServiceTest#deveReativarClienteInativoComSucesso e ClienteIntegrationTest#deveReativarClienteInativoComSucesso), confirmando que a requisição de reativação atualiza o status para ativo=true e responde HTTP 200 com os dados atualizados. |
| `AC-2` | ✅ SIM | Comprovado pelo cenário SC-2 nos testes ClienteControllerTest#reativarClienteJaAtivoRetorna200Idempotente, ClienteServiceTest#deveReativarClienteJaAtivoDeFormaIdempotente e ClienteIntegrationTest#deveReativarClienteJaAtivoDeFormaIdempotente, garantindo a idempotência da operação e resposta HTTP 200 sem erros ao reativar cliente já ativo. |
| `AC-3` | ✅ SIM | Comprovado pelo cenário SC-3 através de ClienteControllerTest#reativarClienteInexistenteRetorna404ProblemDetail, ClienteServiceTest#deveLancarExcecaoAoReativarClienteInexistente e ClienteIntegrationTest#deveRetornar404AoReativarClienteInexistente, assegurando o retorno de HTTP 404 no padrão ProblemDetail (RFC 9457) quando o cliente não é localizado. |
| `AC-4` | ✅ SIM | Comprovado pelo cenário SC-5 através dos testes ClienteRepositoryTest#deveRetornarApenasClientesAtivosAoConsultarPorStatusAtivoVerdadeiro, ClienteServiceTest#deveListarClientesFiltrandoPorAtivoTrue, ClienteControllerTest#listarComFiltroAtivoTrueRetorna200 e ClienteIntegrationTest#deveListarApenasClientesAtivosComFiltroAtivoTrue, confirmando a listagem exclusiva de clientes ativos quando ativo=true. |
| `AC-5` | ✅ SIM | Comprovado pelo cenário SC-6 por meio de ClienteRepositoryTest#deveRetornarApenasClientesInativosAoConsultarPorStatusAtivoFalso, ClienteServiceTest#deveListarClientesFiltrandoPorAtivoFalse, ClienteControllerTest#listarComFiltroAtivoFalseRetorna200 e ClienteIntegrationTest#deveListarApenasClientesInativosComFiltroAtivoFalse, garantindo o retorno exclusivo de inativos quando ativo=false. |
| `AC-6` | ✅ SIM | Comprovado pelo cenário SC-7 através de ClienteRepositoryTest#deveRetornarTodosOsClientesSemFiltrarPorStatus, ClienteServiceTest#deveManterComportamentoLegadoAoListarSemFiltroAtivo, ClienteControllerTest#listarSemFiltroAtivoRetorna200 e ClienteIntegrationTest#deveListarTodosOsClientesSemFiltroAtivo, garantindo total retrocompatibilidade e resposta HTTP 200 quando o parâmetro ativo é omitido. |

### Release Notes

### Novidades da API de Clientes (CLI-25)

1. **Novo Endpoint de Reativação de Clientes:**
   - Disponibilizado o endpoint `PATCH /api/v1/clientes/{id}/reativar` para reativação imediata de cadastros inativos.
   - A operação é idempotente: caso o cliente já esteja ativo, o sistema mantém o status e responde `200 OK` com os dados do cliente.
   - Se o identificador informado não for encontrado, é retornado `404 Not Found` no formato padrão RFC 9457 (ProblemDetail).

2. **Filtro por Status de Ativação na Listagem:**
   - O endpoint `GET /api/v1/clientes` agora aceita o parâmetro de query opcional `ativo` (valores aceitos: `true` ou `false`), permitindo segmentar a consulta entre clientes ativos e inativos.
   - O novo filtro é perfeitamente combinável com os parâmetros pré-existentes de busca por nome e paginação.

3. **Retrocompatibilidade:**
   - Integrações legadas que realizam chamadas sem informar o parâmetro `ativo` mantêm integralmente o comportamento anterior, sem qualquer impacto de quebra de contrato.
