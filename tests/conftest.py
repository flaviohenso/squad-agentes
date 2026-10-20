"""Fixtures sintéticas em memória (`tmp_path`) para os testes unitários da Squad.

Evita manter projetos Java (`clientes-api`) dentro do repositório do agente Python.
"""
from __future__ import annotations

from pathlib import Path

import pytest


def create_sample_java_repo(dst: Path) -> Path:
    """Cria um repositório Java 21 / Spring Boot 4 sintético em `dst` (dentro de `tmp_path`)."""
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "pom.xml").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>4.0.8</version>
  </parent>
  <groupId>com.example</groupId>
  <artifactId>clientes-api</artifactId>
  <version>0.0.1-SNAPSHOT</version>
  <description>API de clientes</description>
  <properties><java.version>21</java.version></properties>
  <dependencies>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-webmvc</artifactId></dependency>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-data-jpa</artifactId></dependency>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-validation</artifactId></dependency>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-flyway</artifactId></dependency>
    <dependency><groupId>com.h2database</groupId><artifactId>h2</artifactId></dependency>
  </dependencies>
</project>
""",
        encoding="utf-8",
    )

    main_java = dst / "src/main/java/com/example/clientes"
    for sub in ("domain", "dto", "exception", "repository", "service", "controller"):
        (main_java / sub).mkdir(parents=True, exist_ok=True)

    (main_java / "domain/Cliente.java").write_text(
        """package com.example.clientes.domain;
import jakarta.persistence.*;
@Entity
@Table(name = "clientes")
public class Cliente {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    private String nome;
    private String email;
    private boolean ativo = true;
    protected Cliente() {}
    public Cliente(String nome, String email) { this.nome = nome; this.email = email; }
}
""",
        encoding="utf-8",
    )

    (main_java / "dto/ClienteRequest.java").write_text(
        """package com.example.clientes.dto;
import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
public record ClienteRequest(@NotBlank String nome, @NotBlank @Email String email) {}
""",
        encoding="utf-8",
    )

    (main_java / "dto/ClienteResponse.java").write_text(
        """package com.example.clientes.dto;
public record ClienteResponse(Long id, String nome, String email, boolean ativo) {}
""",
        encoding="utf-8",
    )

    (main_java / "exception/EmailJaCadastradoException.java").write_text(
        """package com.example.clientes.exception;
// Erro de email duplicado conflito
public class EmailJaCadastradoException extends RuntimeException {
    public EmailJaCadastradoException(String email) { super("Email duplicado conflito: " + email); }
}
""",
        encoding="utf-8",
    )

    (main_java / "exception/GlobalExceptionHandler.java").write_text(
        """package com.example.clientes.exception;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
@RestControllerAdvice
public class GlobalExceptionHandler {
    @ExceptionHandler(EmailJaCadastradoException.class)
    public ProblemDetail handleConflict(EmailJaCadastradoException ex) {
        return ProblemDetail.forStatusAndDetail(org.springframework.http.HttpStatus.CONFLICT, ex.getMessage());
    }
}
""",
        encoding="utf-8",
    )

    (main_java / "repository/ClienteRepository.java").write_text(
        """package com.example.clientes.repository;
import com.example.clientes.domain.Cliente;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
public interface ClienteRepository extends JpaRepository<Cliente, Long> {
    boolean existsByEmailIgnoreCase(String email);
    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);
}
""",
        encoding="utf-8",
    )

    (main_java / "service/ClienteService.java").write_text(
        """package com.example.clientes.service;
import com.example.clientes.domain.Cliente;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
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
    public ClienteService(ClienteRepository repository) { this.repository = repository; }
    public Page<ClienteResponse> listar(String nome, Pageable pageable) { return Page.empty(); }
    @Transactional
    public ClienteResponse criar(ClienteRequest req) {
        if (repository.existsByEmailIgnoreCase(req.email())) throw new EmailJaCadastradoException(req.email());
        return new ClienteResponse(1L, req.nome(), req.email(), true);
    }
}
""",
        encoding="utf-8",
    )

    (main_java / "controller/ClienteController.java").write_text(
        """package com.example.clientes.controller;
import com.example.clientes.dto.ClienteRequest;
import com.example.clientes.dto.ClienteResponse;
import com.example.clientes.service.ClienteService;
import jakarta.validation.Valid;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import java.net.URI;
@RestController
@RequestMapping("/api/v1/clientes")
public class ClienteController {
    private final ClienteService service;
    public ClienteController(ClienteService service) { this.service = service; }
    @GetMapping public Page<ClienteResponse> listar(@RequestParam(required = false) String nome, Pageable pageable) { return service.listar(nome, pageable); }
    @GetMapping("/{id}") public ClienteResponse buscar(@PathVariable Long id) { return null; }
    @PostMapping public ResponseEntity<ClienteResponse> criar(@Valid @RequestBody ClienteRequest req) {
        return ResponseEntity.created(URI.create("/api/v1/clientes/1")).body(service.criar(req));
    }
    @PutMapping("/{id}") public ClienteResponse atualizar(@PathVariable Long id, @Valid @RequestBody ClienteRequest req) { return null; }
    @DeleteMapping("/{id}") public void inativar(@PathVariable Long id) {}
}
""",
        encoding="utf-8",
    )

    mig_dir = dst / "src/main/resources/db/migration"
    mig_dir.mkdir(parents=True, exist_ok=True)
    (mig_dir / "V1__create_cliente.sql").write_text(
        "-- flyway migration cliente\nCREATE TABLE clientes (id BIGINT PRIMARY KEY, nome VARCHAR(120), email VARCHAR(160));\n",
        encoding="utf-8",
    )

    test_java = dst / "src/test/java/com/example/clientes"
    (test_java / "controller").mkdir(parents=True, exist_ok=True)
    (test_java / "controller/ClienteControllerTest.java").write_text(
        """package com.example.clientes.controller;
import com.example.clientes.service.ClienteService;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
@WebMvcTest(ClienteController.class)
class ClienteControllerTest {
    @MockitoBean ClienteService service;
}
""",
        encoding="utf-8",
    )
    (test_java / "ClienteIntegrationTest.java").write_text(
        """package com.example.clientes;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.boot. data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.boot.test.context.SpringBootTest;
@SpringBootTest
@DataJpaTest
@ExtendWith(MockitoExtension.class)
class ClienteIntegrationTest {}
""",
        encoding="utf-8",
    )
    return dst
