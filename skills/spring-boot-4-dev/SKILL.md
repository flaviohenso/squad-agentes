---
name: spring-boot-4-dev
description: Padrões de implementação em Java 21 e Spring Boot 4 (Spring Framework 7), incluindo starters modulares, validação, ProblemDetail (RFC 9457), JPA e testes.
---
# Spring Boot 4 & Java 21 Implementation Guide

## Java 21
- Use `record` para DTOs de entrada/saída imutáveis.
- Use pattern matching para `instanceof` e `switch` expressions quando aplicável.
- Prefira `.formatted(...)` em vez de `String.format(...)`.

## Spring Boot 4 / Spring Framework 7
- **Testes de Controller (Slice):** `@WebMvcTest` fica no pacote `org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest`.
- **Mocking no contexto Spring:** use `@MockitoBean` (`org.springframework.test.context.bean.override.mockito.MockitoBean`) — `@MockBean` foi removido.
- **Validação em Query/Path Params:** anote a classe `@RestController` com `@Validated` (`org.springframework.validation.annotation.Validated`) quando usar `@Email`, `@NotBlank`, `@Min`, etc. diretamente em `@RequestParam` ou `@PathVariable`. Em Spring Boot 4, violações em parâmetros de método de controller lançam `HandlerMethodValidationException` ou `ConstraintViolationException`. Garanta que o `GlobalExceptionHandler` trate `ConstraintViolationException` retornando `ProblemDetail` HTTP 400 caso `@Validated` seja usado na classe.
- **Erros de API:** siga o padrão RFC 9457 (`ProblemDetail`) no `@RestControllerAdvice`.
- **Injeção de dependência:** sempre via construtor com campos `private final`.

## Qualidade do Código Gerado
- Retorne **sempre o conteúdo completo e compilável** de cada arquivo alterado ou criado em `changes`.
- Não omita imports, pacotes ou métodos existentes que não foram alterados.
- Preserve o código existente que não faz parte do escopo da tarefa.
