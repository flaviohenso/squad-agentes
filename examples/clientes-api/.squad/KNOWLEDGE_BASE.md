# Knowledge Base & Aprendizado da Squad (L2 / L4 / L5)

## Demanda CLI-10
- **Resumo & Abordagem (L4):** Permitir a filtragem de clientes por endereço de e-mail exato (case-insensitive) na API de clientes. — Abordagem: Ajustar o endpoint existente de listagem de clientes (GET /api/v1/clientes) para suportar o query parameter opcional 'email'. O repositório ClienteRepository receberá o método derivado 'findByEmailIgnoreCase(String email, Pageable pageable)' garantindo a correspondência exata sem diferenciação de maiúsculas/minúsculas. O ClienteService aplicará sanitização básica (trim) no parâmetro de e-mail e priorizará o filtro por e-mail quando informado, delegando para o repositório e retornando Page<ClienteResponse> (vazio caso não encontrado, sem lançar 404). O ClienteController terá a anotação @Validated e o parâmetro anotado com @Email(message = "...") para que requisições com formato inválido disparem HandlerMethodValidationException / ConstraintViolationException, convertidas automaticamente pelo Spring Boot 4 em RFC 9457 ProblemDetail com HTTP 400 Bad Request.
- **Componentes impactados:** ClienteRepository [repository:modify], ClienteService [service:modify], ClienteController [controller:modify]
- **Contratos/Endpoints (L3):** GET /api/v1/clientes (Listar clientes com suporte a paginação e filtros opcionais por nome ou e-mail exato (case-insensitive))
- **Padrões & Decisões (L2):**
  - O método findByEmailIgnoreCase foi declarado no ClienteRepository preservando os métodos existentes. A suíte de testes de repositório utiliza @DataJpaTest com Spring Boot 4 e valida os critérios de aceitação AC-1, AC-2, AC-3 e AC-5.
  - Foi mantido o método sobrecarregado listar(String nome, Pageable pageable) delegando para listar(nome, null, pageable) para assegurar total compatibilidade com os chamadores existentes (como o ClienteController antes da TASK-3) e garantir que o projeto permaneça compilável sem quebras.
  - A anotação @Validated foi adicionada na classe ClienteController para habilitar a validação de parâmetros soltos em métodos de controller conforme o padrão Spring Boot 4. O parâmetro email foi exposto com @RequestParam(required = false) e validado com @Email(message = "Formato de e-mail inválido"), delegando a chamada para o método service.listar(nome, email, pageable) implementado na TASK-2.
  - No teste de integração de trecho parcial (AC-5), utilizou-se o endereço 'cliente@exemplo.co', que cumpre a validação @Email e valida a correspondência exata sem retornar o cliente cadastrado 'cliente@exemplo.com'. No GlobalExceptionHandler, o tratamento de ConstraintViolationException assegura que violações em query params com @Validated retornem HTTP 400 ProblemDetail.
- **Lições Aprendidas / Qualidade (L5):**
  - QA: A cobertura de testes existente abrange todos os níveis da pirâmide (Repository, Service, Controller e Integração), respeitando rigorosamente os padrões de Spring Boot 4 e Java 21 com ProblemDetail (RFC 9457), validação de query params com @Validated e sem regressões contratuais.
- **Release Notes:** ### Novidades na API de Clientes (CLI-10)
```java
// Golden Example (CLI-10) - src/main/java/com/example/clientes/service/ClienteService.java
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
        } else if (nome != n
```

## Demanda CLI-25
- **Resumo & Abordagem (L4):** Reativação de cadastro de clientes inativos e filtro por status na listagem de clientes — Abordagem: Implementação da operação de reativação idempotente de clientes por meio do endpoint PATCH /api/v1/clientes/{id}/reativar e evolução da consulta de listagem em GET /api/v1/clientes para suportar o parâmetro opcional 'ativo' (Boolean). A camada de persistência ClienteRepository será estendida com métodos de busca considerando o status de ativação; o ClienteService orquestrará a atualização de estado (ativo=true) tratando idempotência e ClienteNaoEncontradoException (HTTP 404 ProblemDetail), além de suportar a sobrecarga de listagem com filtro de status; o ClienteController mapeará o novo endpoint e integrará o novo query parameter de forma retrocompatível.
- **Componentes impactados:** com.example.clientes.domain.Cliente [entity:modify], com.example.clientes.repository.ClienteRepository [repository:modify], com.example.clientes.service.ClienteService [service:modify], com.example.clientes.controller.ClienteController [controller:modify]
- **Contratos/Endpoints (L3):** PATCH /api/v1/clientes/{id}/reativar (Reativa um cliente inativo cadastrado de forma idempotente); GET /api/v1/clientes (Listagem paginada de clientes com suporte a filtro opcional por status de ativação)
- **Padrões & Decisões (L2):**
  - ADR ADR-001: Definição do verbo HTTP e URI para Reativação de Cliente: Adotar o método PATCH com a URI /api/v1/clientes/{id}/reativar, sem corpo de requisição, retornando HTTP 200 OK com o ClienteResponse atualizado.
  - Os métodos adicionados ao ClienteRepository seguem o padrão Spring Data JPA e suportam a busca paginada com filtro pelo atributo ativo de forma isolada e em combinação com nome ou e-mail, cobrindo os critérios AC-4, AC-5 e AC-6 mantendo total compatibilidade retroativa.
  - A entidade Cliente agora encapsula a operação reativar() alterando o estado interno ativo para true. No ClienteService, o método reativar(Long id) busca a entidade com tratamento para ClienteNaoEncontradoException e orquestra a transação com segurança idempotente. O método listar() foi sobrecarregado para suportar o parâmetro opcional 'Boolean ativo', preservando retrocompatibilidade total com as assinaturas anteriores para não quebrar consumidores existentes.
  - Os testes existentes que chamavam service.listar com 3 argumentos foram atualizados para 4 argumentos (incluindo o parâmetro ativo como isNull()), garantindo compatibilidade com o stub do Mockito após a mudança de chamada no controller.
- **Lições Aprendidas / Qualidade (L5):**
  - QA: A suíte existente cobre adequadamente testes unitários (Service e Repository), fatiamento web (Controller) e testes de integração de ponta a ponta (E2E com H2 em memória). Nenhuma alteração adicional em src/test/java se fez necessária e o código de produção permanece inalterado por QA.
- **Release Notes:** ### Novidades da API de Clientes (CLI-25)
```java
// Golden Example (CLI-25) - src/main/java/com/example/clientes/service/ClienteService.java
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
        Page<C
```

