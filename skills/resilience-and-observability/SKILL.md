---
name: resilience-and-observability
description: Diretrizes de resiliência (timeouts, retries idempotentes, circuit breaker) e observabilidade (logs estruturados, correlationId, métricas) para integrações e serviços Java 21 / Spring Boot 4.
triggers:
  - "integração"
  - "integracao"
  - "externa"
  - "externo"
  - "restclient"
  - "webclient"
  - "httpclient"
  - "timeout"
  - "retry"
  - "circuit"
  - "webhook"
  - "métrica"
  - "metrica"
  - "observability"
  - "observabilidade"
  - "correlation"
  - "resiliência"
  - "resiliente"
---
# Resilience & Observability

Ao desenhar ou revisar integrações externas e fluxos críticos:

1. **Timeouts Obrigatórios e Proteção Downstream:**
   - Todo cliente HTTP (`RestClient`, `HttpClient`, `WebClient`) deve configurar explicitamente `connectTimeout` e `readTimeout`.
   - Em fluxos concorrentes com Virtual Threads chamando serviços externos ou bancos, combine com `Semaphore` para limitar concorrência downstream (ver `java-modern-concurrency`).

2. **Retries Seguros:**
   - Só aplique retry (com backoff exponencial + jitter) em operações **idempotentes** (`GET`, `PUT`, `DELETE` ou `POST` com chave de idempotência) e apenas para falhas transitórias (`5xx`, timeout de rede) — nunca faça retry cego para `4xx`.

3. **Observabilidade e Privacidade em Logs:**
   - Propague `correlationId` / `traceId` entre chamadas (ex.: via `ScopedValue` em concorrência estruturada ou MDC/Observation do Spring).
   - Registre logs de erro/negócio relevantes sem vazar PII (CPF, e-mail completo, tokens, credenciais ou payloads sensíveis).
