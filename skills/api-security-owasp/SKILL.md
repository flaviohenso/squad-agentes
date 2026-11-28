---
name: api-security-owasp
description: Diretrizes de segurança para design e revisão de APIs Java / Spring Boot com foco em OWASP API Security Top 10 (BOLA, Mass Assignment, validação, exposição de dados e limites).
---
# API Security (OWASP API Top 10)

Ao projetar (`TechDesign`) ou revisar código (`TechReviewReport`), verifique rigorosamente:

1. **Broken Object Level Authorization (BOLA/IDOR) & Autenticação:**
   - Se a API possuir contexto de autenticação/usuário/tenant, todo endpoint por `{id}` ou em lote deve validar que o chamador tem permissão sobre cada recurso acessado.
   - Se a API for declaradamente aberta por decisão de produto, registre a confirmação em `security_and_performance_notes` sem inventar segurança fora do escopo.

2. **Mass Assignment & Exposição Excessiva de Dados:**
   - NUNCA exponha entidades JPA (`@Entity`) diretamente em `@RequestBody` ou retorno de `@RestController`; utilize DTOs `record` dedicados de entrada e saída.
   - Nunca exponha senhas, segredos, tokens ou campos internos sensíveis em respostas, URLs (`GET ?cpf=...`), logs ou `ProblemDetail`.

3. **Consumo Irrestrito de Recursos e Validação de Entrada:**
   - Toda entrada externa deve usar Bean Validation (`@Valid`, `@Validated`, `@NotBlank`, `@Size`, `@Max`).
   - Operações em lote devem limitar quantidade máxima de itens (`@Size(max = ...)`), e listagens devem usar `Pageable` com limite razoável.
   - Em buscas dinâmicas (`LIKE`), evite SQL concatenado; use queries parametrizadas do Spring Data JPA e atenção a wildcards abusivos.

4. **Tratamento Seguro de Erros:**
   - Exceções tratadas via `@RestControllerAdvice` com `ProblemDetail` (RFC 9457) sem vazar stack traces, nomes de tabelas SQL ou detalhes internos ao consumidor.
