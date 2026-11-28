"""Testes das melhorias de PO (discovery, contexto leve, aceite, relatório) e Tech Lead (RAG testes, validação determinística, code review, relatórios e skills)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from squad.agents.po.agent import POAgent
from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.techlead.agent import TechLeadAgent, validate_tech_design
from squad.cli.main import app
from squad.core.agent import Status
from squad.core.approval import ApprovalResult, AutoApprover, Decision
from squad.core.config import list_library_skills, load_agent_config
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import (
    AcceptanceCriterion,
    ApiEndpoint,
    Component,
    Demand,
    DevTask,
    QaHandoff,
    RefinedStory,
    TechDesign,
    TechLeadInput,
    TechReviewInput,
)
from squad.rag.indexer import index_repo
from squad.workflow.orchestrator import run_squad_workflow
from squad.workflow.refinement import run_refinement

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses = list(responses)
        self.calls: list[str] = []
        self.systems: list[str] = []

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        self.calls.append(prompt)
        self.systems.append(system or "")
        return LLMResponse(text=self.responses.pop(0), input_tokens=40, output_tokens=15)


class OkBuilder(BuildRunner):
    def run(self, repo: Path) -> BuildResult:
        return BuildResult(True, 0, "BUILD SUCCESS")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return create_sample_java_repo(tmp_path / "clientes-api")


def test_new_po_and_techlead_skills_loaded():
    names = {s.name for s in list_library_skills()}
    assert {
        "api-product-discovery",
        "release-notes-authoring",
        "api-security-owasp",
        "database-migration-and-jpa",
        "resilience-and-observability",
    } <= names

    po_modes = {s.name: s.mode for s in load_agent_config(POAgent.agent_dir).skills}
    assert po_modes["api-product-discovery"] == "always"

    po_acc_modes = {s.name: s.mode for s in load_agent_config(POAcceptorAgent.agent_dir).skills}
    assert po_acc_modes["release-notes-authoring"] == "always"

    tl_modes = {s.name: s.mode for s in load_agent_config(TechLeadAgent.agent_dir).skills}
    assert tl_modes["api-security-owasp"] == "always"
    assert tl_modes["database-migration-and-jpa"] == "trigger"
    assert tl_modes["resilience-and-observability"] == "trigger"

    tl = TechLeadAgent(FakeLLM(), AutoApprover(), repo=".")
    plain_story = RefinedStory(
        demand_key="CLI-1",
        summary="Consultar cliente",
        business_goal="Ver dados",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    plain_sys = tl.system_prompt(TechLeadInput(story=plain_story))
    assert "OWASP API Top 10" in plain_sys
    assert "Database Migration & JPA Performance" not in plain_sys
    assert "Resilience & Observability" not in plain_sys

    db_story = plain_story.model_copy(update={"summary": "Criar migration Flyway e índice para query JPA"})
    assert "Database Migration & JPA Performance" in tl.system_prompt(TechLeadInput(story=db_story))

    res_story = plain_story.model_copy(update={"summary": "Integração externa via RestClient com timeout e retry"})
    assert "Resilience & Observability" in tl.system_prompt(TechLeadInput(story=res_story))


def test_po_gather_context_exposes_only_endpoints_not_java_source(repo: Path):
    index_repo(repo)
    po = POAgent(FakeLLM(), AutoApprover(), repo=repo)
    demand = Demand(key="CLI-90", title="Novo endpoint de clientes", description="Precisamos consultar clientes ativos.")
    prompt = po.build_task_prompt(demand)
    assert "Endpoints já publicados na API" in prompt
    assert "/api/v1/clientes" in prompt
    assert "@Transactional(readOnly = true)" not in prompt


def test_techlead_gather_context_uses_non_functional_and_includes_test_impact(repo: Path):
    index_repo(repo)
    story = RefinedStory(
        demand_key="CLI-91",
        summary="Ajustar ClienteController",
        business_goal="Atualizar endpoint",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="GET /api/v1/clientes", then="200")],
        non_functional=["Respeitar tratamento GlobalExceptionHandler"],
        assumptions=["[Técnico - confirmar Tech Lead] Validar ClienteService"],
    )
    tl = TechLeadAgent(FakeLLM(), AutoApprover(), repo=repo)
    ctx = tl.gather_context(TechLeadInput(story=story))
    assert "ClienteControllerTest" in ctx
    assert "GlobalExceptionHandler" in ctx or "ClienteService" in ctx


def test_techlead_deterministic_validation_and_retry(repo: Path):
    index_repo(repo)
    story = RefinedStory(
        demand_key="CLI-92",
        summary="Evoluir clientes",
        business_goal="Cobrir todos ACs",
        user_stories=[],
        acceptance_criteria=[
            AcceptanceCriterion(id="AC-1", given="g1", when="w1", then="t1"),
            AcceptanceCriterion(id="AC-2", given="g2", when="w2", then="t2"),
        ],
        assumptions=["[Técnico - confirmar Tech Lead] Manter paginação"],
    )

    # 1ª resposta: esqueceu AC-2 e citou classe inexistente como modify
    bad_design = TechDesign(
        demand_key="CLI-92",
        summary="s",
        approach="a",
        components=[Component(name="ClasseFantasmaService", layer="service", change="modify", description="d")],
        tasks=[DevTask(id="T1", title="t", description="d", covers_criteria=["AC-1"])],
        qa_handoff=QaHandoff(scope="ok"),
    ).model_dump_json()

    # 2ª resposta corrigida (mas com colisão de files_hint em paralelo -> gera warning)
    good_design = TechDesign(
        demand_key="CLI-92",
        summary="s",
        approach="a",
        components=[Component(name="ClienteService", layer="service", change="modify", description="d")],
        tasks=[
            DevTask(
                id="T1",
                title="t1",
                description="d1",
                parallelizable=True,
                covers_criteria=["AC-1"],
                files_hint=["src/main/java/com/example/clientes/service/ClienteService.java"],
            ),
            DevTask(
                id="T2",
                title="t2",
                description="d2",
                parallelizable=True,
                covers_criteria=["AC-2"],
                files_hint=["src/main/java/com/example/clientes/service/ClienteService.java"],
            ),
        ],
        qa_handoff=QaHandoff(scope="ok"),
        assumptions_resolution=["Confirmado: manter Pageable padrão"],
    ).model_dump_json()

    llm = FakeLLM(READY, PRESENT, bad_design, good_design)
    tl = TechLeadAgent(llm, AutoApprover(), repo=repo)
    res = tl.run(TechLeadInput(story=story))
    assert res.status == Status.DONE
    assert "AC-2" in llm.calls[-1]
    assert "ClasseFantasmaService" in llm.calls[-1]
    assert any("múltiplas tarefas paralelas" in w for w in tl.last_warnings)

    # Modo estrito trata colisão de files_hint paralelo como erro
    strict_errors, _ = validate_tech_design(res.output, story, repo, strict_parallel_files=True)
    assert any("múltiplas tarefas paralelas" in e for e in strict_errors)


def test_refinement_generates_po_and_techlead_reports_and_supports_po_review_edit(repo: Path):
    story_v1 = {
        "demand_key": "CLI-93",
        "summary": "Versão 1",
        "business_goal": "Objetivo",
        "user_stories": [{"persona": "P", "want": "w", "benefit": "b"}],
        "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
    }
    story_v2 = {
        **story_v1,
        "summary": "Versão 2 revisada",
        "success_metrics": ["Reduzir chamadas em 80%"],
    }
    design = {
        "demand_key": "CLI-93",
        "summary": "Desenho",
        "approach": "Spring Boot",
        "components": [{"name": "ClienteRepository", "layer": "repository", "change": "modify", "description": "d"}],
        "api_contract": [{"method": "GET", "path": "/api/v1/clientes", "summary": "Listar", "status_codes": ["200 OK"]}],
        "tasks": [{"id": "T1", "title": "Repo", "description": "d", "covers_criteria": ["AC-1"]}],
        "qa_handoff": {"scope": "s"},
        "assumptions_resolution": ["Paginação confirmada"],
        "security_and_performance_notes": ["Validar @Size no lote"],
    }

    class EditAfterPOReportApprover(AutoApprover):
        def review_report(self, title, report_path, summary_lines):
            assert Path(report_path).is_file()
            return ApprovalResult(decision=Decision.EDIT, feedback="Incluir métrica de sucesso")

    llm = FakeLLM(READY, PRESENT, json.dumps(story_v1), json.dumps(story_v2), READY, PRESENT, json.dumps(design))
    demand = Demand(key="CLI-93", title="Relatórios por agente", description="Gerar relatórios individuais após PO e Tech Lead.")
    res = run_refinement(demand, repo, llm, EditAfterPOReportApprover(), review_po_output=True)

    assert res.status == "done"
    out_dir = repo / ".squad" / "demands" / "CLI-93"
    po_md = (out_dir / "01_PO_REFINEMENT_REPORT.md").read_text(encoding="utf-8")
    tl_md = (out_dir / "02_TECH_DESIGN_REPORT.md").read_text(encoding="utf-8")
    assert "Versão 2 revisada" in po_md and "Reduzir chamadas em 80%" in po_md
    assert "Paginação confirmada" in tl_md and "Validar @Size no lote" in tl_md


def test_orchestrator_with_tech_review_loop_and_enriched_po_acceptance(repo: Path):
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
    bad_svc = orig_svc.replace("}", "    public synchronized void syncExterno() {}\n}")
    good_svc = orig_svc.replace("}", "    public void semPinning() {}\n}")

    story_json = json.dumps({
        "demand_key": "CLI-94",
        "summary": "Sincronização externa",
        "business_goal": "Integrar dados",
        "user_stories": [{"persona": "Parceiro", "want": "sincronizar", "benefit": "dados atualizados"}],
        "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
        "assumptions": ["[Técnico - confirmar Tech Lead] Usar RestClient"],
    })
    design_json = json.dumps({
        "demand_key": "CLI-94",
        "summary": "Design",
        "approach": "Virtual Threads",
        "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "sync"}],
        "api_contract": [{"method": "POST", "path": "/api/v1/clientes/sync", "summary": "Sync", "status_codes": ["200 OK"]}],
        "tasks": [{"id": "T1", "title": "Svc", "description": "d", "covers_criteria": ["AC-1"], "files_hint": [rel_svc]}],
        "qa_handoff": {"scope": "sync"},
        "assumptions_resolution": ["RestClient com timeout configurado"],
        "breaking_changes": ["Nenhuma"],
    })
    plan_json = json.dumps({
        "demand_key": "CLI-94",
        "exploration_summary": "ok",
        "scenarios": [{
            "id": "SC-1",
            "title": "Sync ok",
            "category": "positive",
            "covers_criteria": ["AC-1"],
            "given": "g",
            "when": "w",
            "then": "t",
        }],
    })
    dev_t1 = json.dumps({
        "task_id": "T1",
        "summary": "Sync implementado",
        "changes": [{"path": rel_svc, "action": "modify", "content": bad_svc}],
    })
    review_changes = json.dumps({
        "demand_key": "CLI-94",
        "verdict": "changes_requested",
        "summary": "Bloco synchronized em virtual thread causa pinning.",
        "design_compliance": False,
        "findings": [{
            "id": "REV-1",
            "severity": "high",
            "category": "concurrency",
            "title": "Risco de pinning com synchronized",
            "description": "Uso de synchronized em chamada externa.",
            "recommendation": "Remover synchronized e usar ReentrantLock.",
            "file_hint": rel_svc,
        }],
    })
    dev_archfix = json.dumps({
        "task_id": "ARCHFIX-1",
        "summary": "Removido synchronized",
        "changes": [{"path": rel_svc, "action": "modify", "content": good_svc}],
    })
    review_approved = json.dumps({
        "demand_key": "CLI-94",
        "verdict": "approved",
        "summary": "Código em conformidade com arquitetura e concorrência.",
        "design_compliance": True,
        "findings": [],
        "positive_highlights": ["Sem pinning"],
    })
    qa_ok = json.dumps({
        "demand_key": "CLI-94",
        "verdict": "approved",
        "summary": "Tudo ok",
        "build_passed": True,
        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
    })
    po_acc = json.dumps({
        "demand_key": "CLI-94",
        "decision": "accepted",
        "summary": "Homologado",
        "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}],
        "release_notes": "Novo endpoint POST /api/v1/clientes/sync",
    })

    po_accept_prompts: list[str] = []
    review_systems: list[str] = []
    rev_idx = {"i": 0}

    class ReviewWorkflowLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                return LLMResponse(text=story_json)
            if "agente 'tech-lead'" in sys_txt:
                if "Code Review de Tech Lead" in prompt:
                    review_systems.append(sys_txt)
                    rev_idx["i"] += 1
                    return LLMResponse(text=review_changes if rev_idx["i"] == 1 else review_approved)
                return LLMResponse(text=design_json)
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=plan_json)
            if "agente 'dev-t1'" in sys_txt:
                return LLMResponse(text=dev_t1)
            if "agente 'dev-archfix-1'" in sys_txt:
                return LLMResponse(text=dev_archfix)
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=qa_ok)
            if "agente 'po-acceptor'" in sys_txt:
                po_accept_prompts.append(prompt)
                return LLMResponse(text=po_acc)
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-94", title="Sincronização", description="Endpoint de sincronização de clientes.")
    wf = run_squad_workflow(
        demand,
        repo,
        ReviewWorkflowLLM(),
        AutoApprover(),
        builder=OkBuilder(),
        run_build=True,
        resume=False,
        enable_tech_review=True,
    )

    assert wf.status == "done"
    assert rev_idx["i"] == 2
    # O diff com `synchronized` ativou automaticamente a skill java-modern-concurrency durante o code review!
    assert "### java-modern-concurrency" in review_systems[0]
    # POAcceptor recebeu api_contract, breaking_changes e assumptions_resolution
    assert "/api/v1/clientes/sync" in po_accept_prompts[0]
    assert "RestClient com timeout configurado" in po_accept_prompts[0]

    out_dir = repo / ".squad" / "demands" / "CLI-94"
    assert (out_dir / "01_PO_REFINEMENT_REPORT.md").is_file()
    assert (out_dir / "02_TECH_DESIGN_REPORT.md").is_file()
    assert (out_dir / "03_TECH_REVIEW_REPORT.md").is_file()
    assert (out_dir / "06_PO_ACCEPTANCE_REPORT.md").is_file()
    delivery_md = (out_dir / "RELATORIO_ENTREGA.md").read_text(encoding="utf-8")
    assert "Code Review Arquitetural (Tech Lead)" in delivery_md
    assert "Resolução das Suposições do PO" in delivery_md


def test_cli_run_tech_review_command(repo: Path):
    out_dir = repo / ".squad" / "demands" / "CLI-95"
    out_dir.mkdir(parents=True)
    (out_dir / "01_refined_story.json").write_text(
        json.dumps({
            "demand_key": "CLI-95",
            "summary": "s",
            "business_goal": "g",
            "user_stories": [{"persona": "P", "want": "w", "benefit": "b"}],
            "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
        }),
        encoding="utf-8",
    )
    (out_dir / "02_tech_design.json").write_text(
        json.dumps({
            "demand_key": "CLI-95",
            "summary": "s",
            "approach": "a",
            "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "d"}],
            "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"]}],
            "qa_handoff": {"scope": "s"},
        }),
        encoding="utf-8",
    )
    (out_dir / "03_dev-t1.json").write_text(
        json.dumps({
            "task_id": "T1",
            "summary": "ok",
            "changes": [{"path": "src/main/java/com/example/clientes/service/ClienteService.java", "action": "modify", "content": "// ok"}],
        }),
        encoding="utf-8",
    )

    from unittest.mock import patch

    fake = FakeLLM(json.dumps({
        "demand_key": "CLI-95",
        "verdict": "approved",
        "summary": "Tudo certo",
        "design_compliance": True,
        "findings": [],
    }))
    with patch("squad.cli.main.create_llm_provider", return_value=fake):
        res = CliRunner().invoke(app, ["run-tech-review", "CLI-95", "--repo", str(repo)])
    assert res.exit_code == 0, res.output
    assert (out_dir / "03_TECH_REVIEW_REPORT.md").is_file()
