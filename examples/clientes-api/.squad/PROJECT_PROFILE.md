# Project Profile: clientes-api

## Stack
- Build: Maven
- Spring Boot: 4.0.8 | Java: 21
- Dependências: h2, spring-boot-starter-data-jpa, spring-boot-starter-data-jpa-test, spring-boot-starter-flyway, spring-boot-starter-validation, spring-boot-starter-webmvc, spring-boot-starter-webmvc-test

## Estrutura
- Pacotes: com.example.clientes, com.example.clientes.controller, com.example.clientes.domain, com.example.clientes.dto, com.example.clientes.exception, com.example.clientes.repository, com.example.clientes.service
- Camadas (nº de tipos): controller=1, advice=1, service=1, repository=1, entity=1, record=2, class=3
- Classes de teste: 5

## Endpoints
- `GET /api/v1/clientes` → ClienteController.listar
- `POST /api/v1/clientes` → ClienteController.criar
- `DELETE /api/v1/clientes/{id}` → ClienteController.inativar
- `GET /api/v1/clientes/{id}` → ClienteController.buscar
- `PUT /api/v1/clientes/{id}` → ClienteController.atualizar
- `PATCH /api/v1/clientes/{id}/reativar` → ClienteController.reativar

## Convenções detectadas
- Erros de API no formato ProblemDetail (RFC 9457) via @RestControllerAdvice
- DTOs como `record` (2 records)
- Validação com Bean Validation (@Valid + anotações jakarta.validation)
- Paginação com Spring Data `Pageable`/`Page`
- Transações no service (@Transactional; readOnly por padrão na classe quando presente)
- POST retorna 201 com header Location
- Migrações de banco versionadas (1) em db/migration
- Versionamento de API por URL: /api/v1
- Injeção por construtor (campos `final`)

## Estratégia de testes
- slice de controller (@WebMvcTest + MockMvc)
- slice de repositório (@DataJpaTest)
- teste de integração (@SpringBootTest)
- unitário com Mockito (@ExtendWith(MockitoExtension))
- @MockitoBean (Spring Framework 6.2+/7)
