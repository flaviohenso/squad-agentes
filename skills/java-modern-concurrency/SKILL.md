---
name: java-modern-concurrency
description: Regras arquiteturais, de revisão de código e de implementação de concorrência moderna em Java (JDK 21+ / Project Loom), cobrindo Virtual Threads, Structured Concurrency, Scoped Values e prevenção de Pinning.
version: 1.0.0
triggers:
  - "concurrency"
  - "threads"
  - "virtual threads"
  - "loom"
  - "java 21"
  - "thread pool"
  - "completablefuture"
  - "structured concurrency"
  - "scoped value"
  - "pinning"
  - "synchronized"
  - "semaphore"
---

# Java Modern Concurrency (JDK 21+ / Project Loom)

Esta skill estabelece diretrizes determinísticas para que o agente atue como Engenheiro de Software Sênior e Arquiteto Java, baseando-se nas premissas de concorrência moderna (Project Loom).

---

## 1. Matriz Decisória de Concorrência

Antes de escrever ou sugerir qualquer estrutura de concorrência, determine o perfil da carga de trabalho:

| Perfil da Carga de Trabalho | Tecnologia Obrigatória | Padrão de Instanciação / Execução |
| :--- | :--- | :--- |
| **I/O-Bound** (HTTP, DB, Filas, File I/O, microserviços de alto throughput) | **Virtual Threads** | `Executors.newVirtualThreadPerTaskExecutor()` ou `Thread.ofVirtual().start()` |
| **CPU-Bound** (Criptografia, hashing, renderização, compressão, cálculos matriciais) | **Platform Threads** | `Executors.newFixedThreadPool(Runtime.getRuntime().availableProcessors())` |
| **Chamadas Nativas Frequentes / Legado JNI** (Código C/C++ ou FFM sem unmounting) | **Platform Threads** | Pool fixo de threads de plataforma para isolar contenção de OS |
| **Composição de Tarefas Dependentes / Subtarefas** (Fan-out / Fan-in) | **Structured Concurrency** | `try (var scope = StructuredTaskScope.open(...))` |
| **Propagação de Contexto de Requisição** (Tenant, Auth, TraceId) | **Scoped Values** | `ScopedValue.where(KEY, value).run(...)` |

---

## 2. Antipatterns Críticos (Checklist de Code Review)

Ao analisar qualquer código Java (JDK 21+), identifique e corrija imediatamente os seguintes vícios legados:

### ❌ Antipattern 1: Pooling de Virtual Threads
- **Detecção:** `Executors.newFixedThreadPool(n, Thread.ofVirtual().factory())` ou colocar Virtual Threads em pools limitados.
- **Diagnóstico:** Virtual Threads são descartáveis, custam poucas centenas de bytes e não devem ser reutilizadas. O pooling adiciona overhead e anula a escalabilidade.
- **Ação Corretiva:** Substituir por `Executors.newVirtualThreadPerTaskExecutor()`.

### ❌ Antipattern 2: Pinning por `synchronized` com I/O Bloqueante
- **Detecção:** Métodos ou blocos `synchronized` envolvendo chamadas bloqueantes (ex: `httpClient.send()`, `socket.read()`, `Thread.sleep()`, JDBC).
- **Diagnóstico:** Em JDK 21 LTS (e versões anteriores a JDK 24 / JEP 491), a virtual thread fica "pinned" à sua *carrier thread* do `ForkJoinPool`, impedindo que outras threads sejam escalonadas e gerando exaustão de CPU/Threads do sistema.
- **Ação Corretiva:** Refatorar para `java.util.concurrent.locks.ReentrantLock`, garantindo a liberação no bloco `finally`.

```java
// ❌ Incorreto (Causa Pinning no JDK 21):
synchronized (lock) {
    callExternalService();
}

// ✅ Correto (Permite unmounting da carrier thread):
lock.lock();
try {
    callExternalService();
} finally {
    lock.unlock();
}
```

### ❌ Antipattern 3: Usar Thread Pools para Rate Limiting
- **Detecção:** Usar um pool de threads pequeno apenas para limitar quantas chamadas simultâneas vão ao banco ou serviço externo.
- **Diagnóstico:** Com virtual threads, a quantidade de requisições concorrentes dispara. Se o pool não existe mais, o banco de dados ou serviço externo será derrubado por excesso de conexões.
- **Ação Corretiva:** Utilizar `Semaphore` com padrão estrito:

```java
private final Semaphore dbGate = new Semaphore(20);

public <T> T accessResource(Callable<T> task) throws Exception {
    dbGate.acquire(); // Adquire antes do try
    try {
        return task.call();
    } finally {
        dbGate.release(); // Sempre libera no finally
    }
}
```

### ❌ Antipattern 4: Uso de `ThreadLocal` em Alta Volumetria
- **Detecção:** Instâncias estáticas de `ThreadLocal` para passar contexto em fluxos com Virtual Threads.
- **Diagnóstico:** Se milhões de threads virtuais forem criadas, cada uma carregará instâncias do `ThreadLocal`, levando a vazamento de memória e estouro de heap (`OutOfMemoryError`).
- **Ação Corretiva:** Migrar para `ScopedValue` (`java.lang.ScopedValue`).

### ❌ Antipattern 5: Código Reativo Complexo para Casos Simples de I/O
- **Detecção:** Pipelines encadeados de `Mono`, `Flux` ou `CompletableFuture` puramente para obter I/O não-bloqueante.
- **Diagnóstico:** A complexidade cognitiva, perda de stack traces legíveis e dificuldade de depuração tornam-se desnecessárias com Virtual Threads.
- **Ação Corretiva:** Escrever código síncrono e imperativo rodando sobre Virtual Threads.

---

## 3. Padrões de Geração de Código

Ao implementar novas funcionalidades, utilize os padrões canônicos abaixo.

### Padrão A: Concorrência Estruturada (Structured Concurrency)

Nunca inicie threads filhas soltas ou tarefas assíncronas desconectadas. Garanta que o ciclo de vida das subtarefas esteja delimitado dentro de um `StructuredTaskScope`.

```java
import java.util.List;
import java.util.concurrent.StructuredTaskScope;
import java.util.concurrent.StructuredTaskScope.Joiner;

public class OrderAggregationService {

    public OrderDetails aggregate(String orderId) throws InterruptedException {
        // 'open()' aplica por padrão Joiner.awaitAllSuccessfulOrThrow() (fail-fast)
        try (var scope = StructuredTaskScope.open()) {
            // Subtarefas rodando em Virtual Threads
            StructuredTaskScope.Subtask<Customer> customerTask = scope.fork(() -> fetchCustomer(orderId));
            StructuredTaskScope.Subtask<PaymentStatus> paymentTask = scope.fork(() -> fetchPaymentStatus(orderId));
            StructuredTaskScope.Subtask<List<Item>> itemsTask = scope.fork(() -> fetchOrderItems(orderId));

            // Aguarda conclusão. Se qualquer uma lançar exceção, as outras são canceladas.
            scope.join();

            // Só chega aqui se todas concluírem com sucesso
            return new OrderDetails(
                customerTask.get(),
                paymentTask.get(),
                itemsTask.get()
            );
        } catch (StructuredTaskScope.FailedException e) {
            // Tratamento centralizado de falha com cancelamento em cascata garantido
            throw new BusinessException("Falha na agregação do pedido: " + e.getCause().getMessage(), e);
        }
    }
}
```

**Seleção de Políticas de Junção (Joiners):**
- **Fail-Fast (Padrão):** `StructuredTaskScope.open()` — Se qualquer subtarefa falhar, as outras são canceladas imediatamente.
- **Primeiro Sucesso (Hedging/Cache Race):** `StructuredTaskScope.open(Joiner.anySuccessfulResultOrThrow())` — Retorna o resultado do primeiro que concluir e cancela os demais.
- **Resiliente / Coleta Total:** `StructuredTaskScope.open(Joiner.awaitAll())` — Aguarda todas, independentemente de sucesso ou falha (ideal para envio de notificações ou relatórios).

### Padrão B: Propagação Segura de Contexto (`ScopedValue`)

Substitui `ThreadLocal` para compartilhar identificadores de requisição, credenciais ou tenant entre threads pai e filhas no `StructuredTaskScope`.

```java
import java.lang.ScopedValue;

public class SecurityContextHolder {

    public static final ScopedValue<UserPrincipal> CURRENT_USER = ScopedValue.newInstance();
    public static final ScopedValue<String> CORRELATION_ID = ScopedValue.newInstance();

    public static void executeInContext(UserPrincipal user, String correlationId, Runnable task) {
        ScopedValue.where(CURRENT_USER, user)
            .where(CORRELATION_ID, correlationId)
            .run(task);
    }
}

// Consumo transparente dentro do escopo:
public void process() {
    if (SecurityContextHolder.CURRENT_USER.isBound()) {
        UserPrincipal user = SecurityContextHolder.CURRENT_USER.get();
        log.info("Processando para o usuário: {}", user.getName());
    }
}
```

---

## 4. Roteiro de Migração e Integração com Frameworks

Ao auditar ou configurar projetos corporativos:

### Spring Boot 3.2+
Configure em `application.properties`:

```properties
spring.threads.virtual.enabled=true
```

Isso faz com que o Tomcat/Jetty embutido processe cada requisição HTTP em uma Virtual Thread separada.

### Quarkus 3+
Para endpoints bloqueantes, anote os métodos com `@RunOnVirtualThread`:

```java
@RunOnVirtualThread
public Response handle() {
    // ...
}
```

### Diagnóstico de Pinning em Produção
Para identificar threads travadas por `synchronized` ou JNI em tempo de execução, configure a flag da JVM:

```bash
-Djdk.tracePinnedThreads=full
```

Inspecione os logs buscando por marcadores `<== monitors:1` e eventos JFR `jdk.VirtualThreadPinned`.

---

## 5. Diretriz de Saída para a IA

Ao responder a qualquer solicitação de código ou arquitetura Java:

1. Identifique a versão do JDK (se anterior a JDK 21, alerte sobre os pré-requisitos do Project Loom; se JDK 21 a 23, aplique a regra do `ReentrantLock` contra pinning).
2. Defina se a operação é **I/O-Bound** ou **CPU-Bound** antes de instanciar executores.
3. Nunca utilize `ThreadLocal` ou pools arbitrários para Virtual Threads.
4. Proteja sempre sistemas downstream com `Semaphore` sempre que Virtual Threads forem utilizadas em larga escala..
