from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from squad.rag.indexer import db_path_for, index_repo
from squad.rag.java_parser import parse_java
from squad.rag.repomap import build_profile, build_repo_map
from squad.rag.store import Store, split_terms

from conftest import create_sample_java_repo


@pytest.fixture()
def repo(tmp_path):
    dst = create_sample_java_repo(tmp_path / "clientes-api")
    index_repo(dst)
    return dst


def test_split_terms_camel_and_snake():
    t = split_terms("findByNomeContainingIgnoreCase criado_em")
    assert "findbynomecontainingignorecase" in t and {"nome", "containing", "ignore", "case", "criado", "em"} <= set(t)


def test_parse_java_controller_endpoints():
    src = '''package a.b;
    @RestController @RequestMapping("/api/v1/x")
    public class XController {
        private final XService service;
        public XController(XService service) { this.service = service; }
        @GetMapping("/{id}") public XDto get(@PathVariable Long id) { return null; }
        @RequestMapping(value = "/y", method = RequestMethod.POST) public void y() {}
        @PostMapping public void create() {}
    }'''
    t = parse_java(src).types[0]
    assert t.fqn == "a.b.XController" and t.stereotype == "controller"
    assert [(e.http, e.path) for e in t.endpoints] == [("GET", "/api/v1/x/{id}"), ("POST", "/api/v1/x/y"),
                                                       ("POST", "/api/v1/x")]
    assert t.fields[0].type == "XService"


def test_parse_records_interfaces_and_nested():
    jf = parse_java("package p; public record R(String a, Integer b) {} "
                    "interface Repo extends JpaRepository<E, Long> { E find(); } "
                    "class O { class I {} }")
    kinds = {t.fqn: (t.kind, t.stereotype) for t in jf.types}
    assert kinds["p.R"] == ("record", "record")
    assert kinds["p.Repo"] == ("interface", "repository")
    assert "p.O.I" in kinds
    assert [f.name for f in jf.types[0].fields] == ["a", "b"]


def test_index_repo_symbols_and_endpoints(repo):
    store = Store(db_path_for(repo))
    names = {s["name"] for s in store.symbols()}
    assert {"ClienteController", "ClienteService", "ClienteRepository", "Cliente"} <= names
    assert len(store.endpoints()) >= 5


def test_search_finds_relevant_chunk(repo):
    store = Store(db_path_for(repo))
    top = store.search("email duplicado conflito", k=3)
    assert any("EmailJaCadastradoException" in r["title"] or "ClienteService" in r["title"] for r in top)
    assert store.search("flyway migration cliente", k=3, kinds=["migration"])[0]["file"].endswith(".sql")


def test_impact_is_transitive(repo):
    store = Store(db_path_for(repo))
    impact = {fqn.rsplit(".", 1)[-1]: d for d, fqn, _ in store.impact("ClienteRepository")}
    assert impact["ClienteService"] == 1 and impact["ClienteController"] == 2
    deps = {r["fqn"].rsplit(".", 1)[-1] for r in store.dependencies("ClienteService")}
    assert "ClienteRepository" in deps


def test_incremental_index(repo):
    assert str(index_repo(repo)) == "+0 ~0 -0 =" + str(index_repo(repo).unchanged)  # nada mudou
    svc = repo / "src/main/java/com/example/clientes/service/ClienteService.java"
    svc.write_text(svc.read_text() + "\n// alterado\n")
    (repo / "src/main/java/com/example/clientes/dto/Novo.java").write_text("package x; public record Novo(int a) {}")
    svc2 = index_repo(repo)
    assert svc2.changed == 1 and svc2.added == 1
    (repo / "src/main/java/com/example/clientes/dto/Novo.java").unlink()
    assert index_repo(repo).removed == 1
    assert "Novo" not in {s["name"] for s in Store(db_path_for(repo)).symbols()}


def test_repo_map_and_profile(repo):
    m = build_repo_map(repo)
    assert "[controller] ClienteController" in m and "GET /api/v1/clientes" in m
    assert len(build_repo_map(repo, max_chars=200)) <= 230
    p = build_profile(repo)
    assert "Spring Boot: 4.0.8" in p and "ProblemDetail" in p and "@WebMvcTest" in p


def test_stale_index_after_branch_switch_and_dev_gather_context(repo):
    from concurrent.futures import ThreadPoolExecutor

    from squad.agents.dev.agent import DevAgent
    from squad.core.approval import AutoApprover
    from squad.core.llm import LLMProvider, LLMResponse
    from squad.models import DevInput, DevTask

    # Simula arquivo de outra branch (ex.: CLI-30) que estava indexado em index.db
    ghost = repo / "src/main/java/com/example/clientes/dto/ClienteReativacaoLoteRequest.java"
    ghost.write_text("package com.example.clientes.dto;\npublic record ClienteReativacaoLoteRequest(java.util.List<Long> ids) {}\n")
    index_repo(repo)
    # Ao trocar de branch, o arquivo deixa de existir mas index.db ainda guarda o registro antigo
    ghost.unlink()

    # build_repo_map e build_profile nunca podem lançar FileNotFoundError
    rmap = build_repo_map(repo)
    prof = build_profile(repo)
    assert "ClienteReativacaoLoteRequest" not in rmap
    assert "ClienteController" in rmap and "Spring Boot" in prof

    # Chamadas concorrentes a index_repo devem ser thread-safe e limpar o fantasma
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(index_repo, repo) for _ in range(4)]
        for f in futs:
            f.result()
    assert "ClienteReativacaoLoteRequest" not in {s["name"] for s in Store(db_path_for(repo)).symbols()}

    # Simula exatamente a coleta de contexto do DevAgent após troca de branch com DB sujo
    ghost.write_text("package com.example.clientes.dto;\npublic record ClienteReativacaoLoteRequest(java.util.List<Long> ids) {}\n")
    index_repo(repo)
    ghost.unlink()

    class _DummyLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str = "", model: str | None = None) -> LLMResponse:
            return LLMResponse(text="{}")

    dev = DevAgent(_DummyLLM(), AutoApprover(), repo=repo)
    ctx = dev.gather_context(
        DevInput(
            demand_key="CLI-31",
            design_summary="Endpoint PATCH /api/v1/clientes/{id}/nome",
            approach="Adicionar DTO e serviço",
            task=DevTask(id="T1", title="Atualizar nome", description="Criar DTO"),
        )
    )
    assert "ClienteReativacaoLoteRequest" not in ctx
    assert "ClienteController" in ctx
