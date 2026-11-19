"""Testes para a skill e gerenciador de Git Flow / Trunk-Based Development e criação de Pull Request."""
from __future__ import annotations

import subprocess
from pathlib import Path

from squad.agents.dev.agent import DevAgent
from squad.core.approval import AutoApprover
from squad.core.gitflow import GitFlowManager
from squad.core.llm import AntigravityProvider
from squad.models import (
    AcceptanceCriterion,
    Component,
    CriterionCheck,
    Demand,
    DevTask,
    FileChange,
    POAcceptance,
    QaHandoff,
    QAReport,
    RefinedStory,
    ScenarioResult,
    TechDesign,
    UserStory,
)


def _init_git_repo(repo: Path, create_develop: bool = False, remote_url: str = "") -> GitFlowManager:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("# API Teste\n", encoding="utf-8")
    gf = GitFlowManager(repo, init_if_missing=True)
    assert gf.ensure_repo() is True
    if remote_url:
        subprocess.run(["git", "remote", "add", "origin", remote_url], cwd=str(repo), check=True)
    if create_develop:
        subprocess.run(["git", "branch", "develop", "main"], cwd=str(repo), check=True)
    return gf


def test_gitflow_when_develop_exists_does_not_ask_human(tmp_path: Path):
    """Se a branch develop já existir, usa Git Flow automaticamente SEM perguntar ao humano."""
    repo = tmp_path / "api-com-develop"
    gf = _init_git_repo(repo, create_develop=True)
    approver = AutoApprover(default_git_strategy="trunk-based")
    demand = Demand(key="CLI-10", title="Adicionar filtro por email", description="Permitir filtrar clientes por email.")

    info = gf.prepare_demand_branch(demand, approver)

    assert approver.git_strategy_asked_count == 0
    assert info.strategy == "gitflow"
    assert info.base_branch == "develop"
    assert info.branch_name == "feature/CLI-10-adicionar-filtro-por-email"
    assert gf.current_branch() == "feature/CLI-10-adicionar-filtro-por-email"


def test_when_develop_missing_asks_human_and_respects_trunk_based_without_creating_develop(tmp_path: Path):
    """Se develop NÃO existir e o humano responder trunk-based, NÃO cria develop e usa main como base."""
    repo = tmp_path / "api-trunk-based"
    gf = _init_git_repo(repo, create_develop=False)
    approver = AutoApprover(default_git_strategy="trunk-based")
    demand = Demand(key="CLI-11", title="Reativar cliente inativo", description="Endpoint PATCH para reativar cliente.")

    info = gf.prepare_demand_branch(demand, approver)

    assert approver.git_strategy_asked_count == 1
    assert info.strategy == "trunk-based"
    assert info.base_branch == "main"
    assert gf.branch_exists("develop") is False
    assert info.branch_name == "feature/CLI-11-reativar-cliente-inativo"
    assert gf.current_branch() == "feature/CLI-11-reativar-cliente-inativo"


def test_when_develop_missing_asks_human_and_creates_develop_if_gitflow_selected(tmp_path: Path):
    """Se develop NÃO existir e o humano responder gitflow, cria develop a partir de main."""
    repo = tmp_path / "api-novo-gitflow"
    gf = _init_git_repo(repo, create_develop=False)
    approver = AutoApprover(default_git_strategy="gitflow")
    demand = Demand(key="CLI-12", title="Corrigir erro de validação", description="Corrigir erro 500 ao validar CPF.", issue_type="Bug")

    info = gf.prepare_demand_branch(demand, approver)

    assert approver.git_strategy_asked_count == 1
    assert info.strategy == "gitflow"
    assert info.base_branch == "develop"
    assert gf.branch_exists("develop") is True
    assert info.branch_name == "bugfix/CLI-12-corrigir-erro-de-validacao"
    assert gf.current_branch() == "bugfix/CLI-12-corrigir-erro-de-validacao"


def test_atomic_commits_and_pr_url_without_automatic_merge(tmp_path: Path):
    """Após aceite do PO, NÃO faz merge automático em develop/main; gera o PR e disponibiliza a URL para revisão humana."""
    repo = tmp_path / "clientes-api"
    gf = _init_git_repo(repo, create_develop=True, remote_url="git@github.com:flaviohenso/clientes-api.git")
    approver = AutoApprover()
    demand = Demand(key="CLI-25", title="Reativar cliente inativo", description="Endpoint PATCH /api/v1/clientes/{id}/reativar")

    branch_info = gf.prepare_demand_branch(demand, approver)
    develop_head_before = subprocess.run(
        ["git", "rev-parse", "develop"], cwd=str(repo), text=True, capture_output=True, check=True
    ).stdout.strip()

    # Simula alteração e commit atômico de uma tarefa do DevAgent
    java_rel = "src/main/java/com/exemplo/ClienteService.java"
    java_path = repo / java_rel
    java_path.parent.mkdir(parents=True, exist_ok=True)
    java_path.write_text("package com.exemplo;\npublic class ClienteService {}\n", encoding="utf-8")

    commit_msg, commit_hash = gf.commit_task_changes(
        demand_key="CLI-25",
        task_id="TASK-1",
        task_title="Adicionar metodo reativar no ClienteService",
        changes=[FileChange(path=java_rel, action="create", content="package com.exemplo;\npublic class ClienteService {}\n")],
        raw_commit_message="feat(CLI-25): [TASK-1] adicionar metodo reativar no ClienteService",
    )
    assert commit_hash != ""
    assert commit_msg == "feat(CLI-25): [TASK-1] adicionar metodo reativar no ClienteService"

    # Verifica que o commit entrou na branch da demanda e que a branch develop NÃO sofreu alteração
    feature_head = subprocess.run(
        ["git", "rev-parse", branch_info.branch_name], cwd=str(repo), text=True, capture_output=True, check=True
    ).stdout.strip()
    assert feature_head != develop_head_before

    story = RefinedStory(
        demand_key="CLI-25",
        summary="Reativar cliente inativo",
        business_goal="Permitir reativação via PATCH",
        user_stories=[UserStory(persona="Operador", want="reativar cliente", benefit="recuperar cadastro")],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="cliente inativo", when="PATCH /reativar", then="retorna 200")],
    )
    design = TechDesign(
        demand_key="CLI-25",
        summary="Endpoint PATCH",
        approach="Método transacional no ClienteService",
        components=[Component(name="ClienteService", layer="service", change="modify", description="reativar")],
        tasks=[DevTask(id="TASK-1", title="Adicionar metodo reativar", description="Implementar no service")],
        qa_handoff=QaHandoff(scope="Testar PATCH"),
    )
    qa_report = QAReport(
        demand_key="CLI-25",
        verdict="approved",
        summary="Todos os testes passaram",
        scenario_results=[ScenarioResult(scenario_id="SC-1", status="passed", evidence="ClienteServiceTest")],
    )
    acceptance = POAcceptance(
        demand_key="CLI-25",
        decision="accepted",
        summary="Critérios atendidos",
        criteria_evaluation=[CriterionCheck(criterion_id="AC-1", met=True, evidence="SC-1")],
        release_notes="Novo endpoint PATCH /reativar",
    )

    pr_url, pr_file = gf.create_pull_request(
        demand=demand,
        story=story,
        design=design,
        dev_outputs=[],
        qa_report=qa_report,
        acceptance=acceptance,
        branch_info=branch_info,
    )

    # Verifica URL do PR gerada para revisão humana e que develop NÃO sofreu merge automático
    assert pr_url == "https://github.com/flaviohenso/clientes-api/compare/develop...feature/CLI-25-reativar-cliente-inativo?expand=1"
    assert pr_file.is_file()
    assert "Pull Request — `CLI-25`" in pr_file.read_text(encoding="utf-8")

    develop_head_after = subprocess.run(
        ["git", "rev-parse", "develop"], cwd=str(repo), text=True, capture_output=True, check=True
    ).stdout.strip()
    assert develop_head_after == develop_head_before


def test_dev_agent_loads_gitflow_skill(tmp_path: Path):
    """Garante que o DevAgent carrega a skill `gitflow` (mode: always) no system prompt."""
    from conftest import create_sample_java_repo
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    agent = DevAgent(AntigravityProvider(), AutoApprover(), repo=repo)
    sys_prompt = agent.system_prompt()
    assert "### gitflow" in sys_prompt
    assert "Conventional Commits" in sys_prompt


def test_orchestrator_trunk_based_and_pr_url_in_report(tmp_path: Path):
    """Valida o fluxo completo da Squad em um repositório Git sem branch develop quando o humano escolhe trunk-based."""
    import json
    from conftest import create_sample_java_repo
    from squad.core.llm import LLMProvider, LLMResponse
    from squad.core.sandbox import BuildResult, BuildRunner
    from squad.workflow.orchestrator import run_squad_workflow
    from squad.workflow.report import format_terminal_summary

    class FakeLLM(LLMProvider):
        def __init__(self, responses_by_role: dict[str, str]):
            self.responses_by_role = responses_by_role

        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                txt = self.responses_by_role["ready"]
            elif "Apresente-se ao time:" in prompt:
                txt = self.responses_by_role["present"]
            elif "agente 'po-refiner'" in sys_txt:
                txt = self.responses_by_role["po"]
            elif "agente 'tech-lead'" in sys_txt:
                txt = self.responses_by_role["tl"]
            elif "agente 'qa-explorer'" in sys_txt:
                txt = self.responses_by_role["qa_exp"]
            elif "agente 'dev-" in sys_txt:
                txt = self.responses_by_role["dev"]
            elif "agente 'qa-tester'" in sys_txt:
                txt = self.responses_by_role["qa_test"]
            elif "agente 'po-acceptor'" in sys_txt:
                txt = self.responses_by_role["po_acc"]
            else:
                raise AssertionError(f"Chamada inesperada de LLM: {sys_txt[:100]}")
            return LLMResponse(text=txt, input_tokens=100, output_tokens=40)

    class OkBuilder(BuildRunner):
        def run(self, repo: Path) -> BuildResult:
            return BuildResult(True, 0, "BUILD SUCCESS")

    dst = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_repo(dst, create_develop=False, remote_url="https://github.com/flaviohenso/clientes-api.git")

    rel = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    updated_code = (dst / rel).read_text(encoding="utf-8") + "\n// trunk-based commit\n"

    ready = json.dumps({"ready": True, "gaps": []})
    present = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})
    story_json = json.dumps({
        "demand_key": "CLI-30",
        "summary": "Busca rapida de cliente",
        "business_goal": "Permitir busca rapida de clientes na API",
        "user_stories": [{"persona": "Parceiro", "want": "buscar", "benefit": "rapidez"}],
        "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
    })
    design_json = json.dumps({
        "demand_key": "CLI-30",
        "summary": "Busca rapida",
        "approach": "Spring Data JPA",
        "components": [{"name": "ClienteRepository", "layer": "repository", "change": "modify", "description": "d"}],
        "tasks": [{"id": "TASK-1", "title": "Adicionar query", "description": "desc", "covers_criteria": ["AC-1"]}],
        "qa_handoff": {"scope": "busca"},
    })
    plan_json = json.dumps({
        "demand_key": "CLI-30",
        "exploration_summary": "ok",
        "scenarios": [{
            "id": "SC-1",
            "title": "Busca",
            "category": "positive",
            "covers_criteria": ["AC-1"],
            "given": "g",
            "when": "w",
            "then": "t",
        }],
    })
    dev_json = json.dumps({
        "task_id": "TASK-1",
        "summary": "Query adicionada",
        "changes": [{"path": rel, "action": "modify", "content": updated_code}],
        "commit_message": "feat(CLI-30): [TASK-1] adicionar query de busca rapida",
    })
    qa_json = json.dumps({
        "demand_key": "CLI-30",
        "verdict": "approved",
        "summary": "Aprovado",
        "build_passed": True,
        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
    })
    po_acc_json = json.dumps({
        "demand_key": "CLI-30",
        "decision": "accepted",
        "summary": "Homologado",
        "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}],
        "release_notes": "Release CLI-30",
    })

    llm = FakeLLM(
        {
            "ready": ready,
            "present": present,
            "po": story_json,
            "tl": design_json,
            "qa_exp": plan_json,
            "dev": dev_json,
            "qa_test": qa_json,
            "po_acc": po_acc_json,
        }
    )
    approver = AutoApprover(default_git_strategy="trunk-based")
    demand = Demand(key="CLI-30", title="Busca rapida de cliente", description="Permitir busca rapida de clientes na API.")

    wf = run_squad_workflow(demand, dst, llm, approver, builder=OkBuilder(), run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert approver.git_strategy_asked_count == 1
    assert wf.git_strategy == "trunk-based"
    assert wf.base_branch == "main"
    assert wf.branch_name == "feature/CLI-30-busca-rapida-de-cliente"
    assert gf.branch_exists("develop") is False
    assert wf.pr_url == "https://github.com/flaviohenso/clientes-api/compare/main...feature/CLI-30-busca-rapida-de-cliente?expand=1"

    term = format_terminal_summary(dst, wf, Path(wf.report_path) if wf.report_path else None)
    assert "trunk-based" in term
    assert wf.pr_url in term
    assert "O merge NÃO é feito automaticamente" in term

    md = Path(wf.report_path).read_text(encoding="utf-8")
    assert wf.pr_url in md
    assert "trunk-based" in md
