# Especificação Técnica — CLI-32 (Tech Lead Humano)

## Diretrizes Arquiteturais Vinculantes
1. **Repository (`ClienteRepository`):**
   - Garantir `Optional<Cliente> findByEmailIgnoreCase(String email)` e `long countByAtivo(boolean ativo)` (reaproveitando `count()` nativo para total, ou derivando `total = ativos + inativos` com consistência).
2. **DTO (`ClienteResumoResponse`):**
   - Criar record imutável `com.example.clientes.dto.ClienteResumoResponse(long total, long ativos, long inativos)`.
3. **Service (`ClienteService`):**
   - `buscarPorEmail(String email)` com `@Transactional(readOnly = true)`: aplica `trim()`, valida formato básico (ou via Bean Validation no controller) e lança `ClienteNaoEncontradoException` quando ausente.
   - `obterResumo()` com `@Transactional(readOnly = true)`: consulta ativos/inativos sem carregar entidades em memória (evitar `findAll()`).
4. **Controller (`ClienteController`):**
   - `GET /api/v1/clientes/por-email` com `@RequestParam` validado (`@NotBlank`, `@Email` ou validação explícita retornando `400 ProblemDetail`).
   - `GET /api/v1/clientes/resumo` retornando `200 OK` com `ClienteResumoResponse`.
5. **Granularidade Sugerida (2 tarefas coesas):**
   - `T1`: `ClienteResumoResponse` + métodos em `ClienteRepository` e `ClienteService` + testes unitários/repository.
   - `T2`: endpoints no `ClienteController` + testes `@WebMvcTest` / integração ponta a ponta cobrindo `AC-1`..`AC-5`.
