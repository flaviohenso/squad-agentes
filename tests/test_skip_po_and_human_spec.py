"""Testes para modo --skip-po, especificação técnica humana (--tech-spec) e --tech-lead-mode."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

import squad.cli.main as cli_main
from squad.agents.techlead.agent import TechLeadAgent
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.events import ProgressTracker, SquadLiveState
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import ApiEndpoint, Demand, DevTask, HumanTechSpec, TechDesign, TechLeadInput
from squad.workflow.intake import build_story_from_demand, load_human_tech_spec
from squad.workflow.orchestrator import run_squad_workflow

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


class OkBuilder(BuildRunner):
    def run(self, repo: Path) -> BuildResult:
        return BuildResult(True, 0, "BUILD SUCCESS")


def _init_git_repo(repo: Path) -> GitFlowManager:
    gf = GitFlowManager(repo, init_if_missing=True)
    gf.ensure_repo()
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(repo)).returncode != 0:
        subprocess.run(["git", "commit", "-m", "chore: seed"], cwd=str(repo), check=True)
    subprocess.run(["git", "branch", "develop", "main"], cwd=str(repo), check=True)
    return gf


def test_build_story_from_demand_parses_gherkin_and_plain_criteria():
    demand = Demand(
        key="CLI-90",
        title="Endpoint de resumo",
        description="Permitir consultar totais de clientes em uma chamada.",
        reporter="Time Corporativo",
        acceptance_criteria=[
            "AC-1: Dado clientes ativos e inativos; Quando chamar GET /api/v1/clientes/resumo; Então retorna 200 OK com totais.",
            "Deve retornar 400 se parâmetro inválido.",
        ],
        business_rules=["Não expor entidade JPA"],
        out_of_scope=["Sem alteração de schema"],
        non_functional=["@Transactional(readOnly = true)"],
    )
    story, gaps = build_story_from_demand(demand)
    assert not gaps and story is not None
    assert story.demand_key == "CLI-90"
    assert story.open_questions == []
    assert len(story.acceptance_criteria) == 2
    assert story.acceptance_criteria[0].id == "AC-1"
    assert "clientes ativos" in story.acceptance_criteria[0].given
    assert story.acceptance_criteria[0].when == "chamar GET /api/v1/clientes/resumo"
    assert "retorna 200 OK" in story.acceptance_criteria[0].then
    assert story.acceptance_criteria[1].id == "AC-2"
    assert story.acceptance_criteria[1].then == "Deve retornar 400 se parâmetro inválido."
    assert story.business_rules == ["Não expor entidade JPA"]
    assert story.out_of_scope == ["Sem alteração de schema"]


def test_build_story_from_demand_extracts_markdown_section_and_requires_criteria():
    demand_with_md = Demand(
        key="CLI-91",
        title="Buscar por domínio",
        description=(
            "Consultar clientes por domínio de e-mail.\n\n"
            "Critérios de aceite:\n"
            "- GET /api/v1/clientes?dominio=empresa.com retorna 200\n"
            "- Sem parâmetro mantém comportamento padrão\n"
        ),
    )
    story, gaps = build_story_from_demand(demand_with_md)
    assert not gaps and story is not None
    assert len(story.acceptance_criteria) == 2

    demand_empty = Demand(key="CLI-92", title="Sem critérios", description="Texto corrido sem critérios definidos.")
    story2, gaps2 = build_story_from_demand(demand_empty)
    assert story2 is None and gaps2
    assert "--skip-po" in gaps2[0]


def test_tech_lead_align_mode_injects_human_spec_into_rag_and_prompt(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    captured: list[str] = []

    class CaptureLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            captured.append(prompt)
            if "verificador de readiness" in (system or ""):
                return LLMResponse(text=READY, input_tokens=10, output_tokens=5)
            return LLMResponse(
                text=json.dumps({
                    "demand_key": "CLI-93",
                    "summary": "Alinhado à spec humana",
                    "approach": "Seguir spec em ClienteService e ClienteController",
                    "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "novo método"}],
                    "api_contract": [{"method": "GET", "path": "/api/v1/clientes/resumo", "summary": "Resumo"}],
                    "tasks": [
                        {
                            "id": "TASK-1",
                            "title": "Implementar resumo",
                            "description": "d",
                            "covers_criteria": ["AC-1"],
                            "files_hint": ["src/main/java/com/example/clientes/service/ClienteService.java"],
                        }
                    ],
                    "qa_handoff": {"scope": "Resumo"},
                }),
                input_tokens=20,
                output_tokens=15,
            )

    demand = Demand(
        key="CLI-93",
        title="Resumo",
        description="Endpoint de resumo com contagens de clientes ativos e inativos.",
        acceptance_criteria=["Retornar totais de clientes"],
        technical_spec=HumanTechSpec(
            approach="Usar ClienteService.resumo() com ClienteRepository.countByAtivo",
            target_components=["ClienteService", "ClienteController"],
            api_contract=[ApiEndpoint(method="GET", path="/api/v1/clientes/resumo", summary="Resumo")],
        ),
    )
    story, _ = build_story_from_demand(demand)
    assert story is not None
    res = TechLeadAgent(CaptureLLM(), AutoApprover(), repo=repo).run(
        TechLeadInput(story=story, human_spec=demand.technical_spec, mode="align")
    )
    assert res.status == Status.DONE
    assert any("Modo Alinhamento com Especificação Humana" in p for p in captured)
    assert any("ClienteService.resumo()" in p for p in captured)


def test_orchestrator_skip_po_and_align_mode_never_calls_po_llm(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_repo(repo)
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
    called_agents: list[str] = []

    class FakeLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY, input_tokens=5, output_tokens=2)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT, input_tokens=5, output_tokens=2)
            if "agente 'po-refiner'" in sys_txt:
                called_agents.append("po-refiner")
                raise AssertionError("PO Refiner NÃO deveria ser chamado com --skip-po")
            if "agente 'tech-lead'" in sys_txt:
                called_agents.append("tech-lead")
                assert "Modo Alinhamento com Especificação Humana" in prompt
                return LLMResponse(
                    text=json.dumps({
                        "demand_key": "CLI-94",
                        "summary": "Design alinhado",
                        "approach": "Spec humana",
                        "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "d"}],
                        "tasks": [{"id": "T1", "title": "Service", "description": "d", "covers_criteria": ["AC-1"], "files_hint": [rel_svc]}],
                        "qa_handoff": {"scope": "ok"},
                    }),
                    input_tokens=20,
                    output_tokens=10,
                )
            if "agente 'qa-explorer'" in sys_txt:
                called_agents.append("qa-explorer")
                return LLMResponse(
                    text=json.dumps({
                        "demand_key": "CLI-94",
                        "exploration_summary": "ok",
                        "scenarios": [{"id": "SC-1", "title": "t", "category": "positive", "covers_criteria": ["AC-1"], "given": "g", "when": "w", "then": "t"}],
                    }),
                    input_tokens=15,
                    output_tokens=10,
                )
            if "agente 'dev-t1'" in sys_txt:
                called_agents.append("dev-t1")
                return LLMResponse(
                    text=json.dumps({"task_id": "T1", "summary": "ok", "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// align\n"}]}),
                    input_tokens=15,
                    output_tokens=10,
                )
            if "agente 'qa-tester'" in sys_txt:
                called_agents.append("qa-tester")
                return LLMResponse(
                    text=json.dumps({"demand_key": "CLI-94", "verdict": "approved", "summary": "ok", "build_passed": True, "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}]}),
                    input_tokens=15,
                    output_tokens=10,
                )
            if "agente 'po-acceptor'" in sys_txt:
                called_agents.append("po-acceptor")
                return LLMResponse(
                    text=json.dumps({"demand_key": "CLI-94", "decision": "accepted", "summary": "ok", "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}], "release_notes": "ok"}),
                    input_tokens=15,
                    output_tokens=10,
                )
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(
        key="CLI-94",
        title="Alinhamento humano",
        description="Demanda já definida pelo Tech Lead humano.",
        acceptance_criteria=["GET /api/v1/clientes retorna OK"],
        technical_spec="Usar ClienteService existente seguindo padrão REST atual.",
    )
    tracker = ProgressTracker(demand_key="CLI-94", status_file=repo / ".squad" / "demands" / "CLI-94" / "live_status.json")
    wf = run_squad_workflow(
        demand,
        repo,
        FakeLLM(),
        AutoApprover(),
        builder=OkBuilder(),
        run_build=True,
        resume=False,
        gitflow=gf,
        tracker=tracker,
        skip_po=True,
        tech_lead_mode="align",
    )
    assert wf.status == "done"
    assert "po-refiner" not in called_agents
    assert "tech-lead" in called_agents
    assert any(s.agent == "po" and s.status == "skipped" for s in wf.steps)

    po_rep = (repo / ".squad" / "demands" / "CLI-94" / "01_PO_REFINEMENT_REPORT.md").read_text(encoding="utf-8")
    assert "--skip-po" in po_rep
    live = SquadLiveState.model_validate_json((repo / ".squad" / "demands" / "CLI-94" / "live_status.json").read_text(encoding="utf-8"))
    assert live.pipeline["po"] == "skipped"
    assert live.overall_percent == 100


def test_orchestrator_skip_both_po_and_tech_lead_with_provided_design(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_repo(repo)
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")

    class NoPlanLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY, input_tokens=5, output_tokens=2)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT, input_tokens=5, output_tokens=2)
            if "agente 'po-refiner'" in sys_txt or "agente 'tech-lead'" in sys_txt:
                raise AssertionError("PO e Tech Lead não deveriam ser chamados no modo skip")
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=json.dumps({"demand_key": "CLI-95", "exploration_summary": "ok", "scenarios": [{"id": "SC-1", "title": "t", "category": "positive", "covers_criteria": ["AC-1"], "given": "g", "when": "w", "then": "t"}]}), input_tokens=10, output_tokens=5)
            if "agente 'dev-t1'" in sys_txt:
                return LLMResponse(text=json.dumps({"task_id": "T1", "summary": "ok", "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// fast\n"}]}), input_tokens=10, output_tokens=5)
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=json.dumps({"demand_key": "CLI-95", "verdict": "approved", "summary": "ok", "build_passed": True, "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}]}), input_tokens=10, output_tokens=5)
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=json.dumps({"demand_key": "CLI-95", "decision": "accepted", "summary": "ok", "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}], "release_notes": "ok"}), input_tokens=10, output_tokens=5)
            raise AssertionError(f"Inesperado: {sys_txt[:100]}")

    demand = Demand(key="CLI-95", title="Fast-track", description="TechDesign pronto.", acceptance_criteria=["AC-1 ok"])
    bad_design = TechDesign.model_validate({
        "demand_key": "CLI-95",
        "summary": "Inválido",
        "approach": "a",
        "components": [{"name": "ClasseFantasma", "layer": "service", "change": "modify", "description": "x"}],
        "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"]}],
        "qa_handoff": {"scope": "s"},
    })
    # Validação determinística barra componente inexistente mesmo no skip
    wf_bad = run_squad_workflow(
        demand, repo, NoPlanLLM(), AutoApprover(), builder=OkBuilder(), resume=False, gitflow=gf,
        skip_po=True, tech_lead_mode="skip", tech_design_override=bad_design,
    )
    assert wf_bad.status == "tech-lead:blocked"
    assert "ClasseFantasma" in wf_bad.gaps[0]

    good_design = TechDesign.model_validate({
        "demand_key": "CLI-95",
        "summary": "Válido",
        "approach": "a",
        "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "x"}],
        "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"], "files_hint": [rel_svc]}],
        "qa_handoff": {"scope": "s"},
    })
    wf_ok = run_squad_workflow(
        demand, repo, NoPlanLLM(), AutoApprover(), builder=OkBuilder(), resume=False, gitflow=gf,
        skip_po=True, tech_lead_mode="skip", tech_design_override=good_design,
    )
    assert wf_ok.status == "done"
    assert any(s.agent == "po" and s.status == "skipped" for s in wf_ok.steps)
    assert any(s.agent == "tech-lead" and s.status == "skipped" for s in wf_ok.steps)


def test_load_human_tech_spec_and_cli_options(tmp_path: Path, monkeypatch):
    spec_md = tmp_path / "spec.md"
    spec_md.write_text("# Spec\nCriar endpoint PATCH /api/v1/clientes/foo", encoding="utf-8")
    assert "PATCH /api/v1/clientes/foo" in str(load_human_tech_spec(spec_md))

    repo = create_sample_java_repo(tmp_path / "clientes-api")
    demand_json = tmp_path / "demanda.json"
    demand_json.write_text(json.dumps({
        "key": "CLI-96",
        "title": "Teste CLI skip-po",
        "description": "Demanda para CLI.",
        "acceptance_criteria": ["Retornar 200 OK"],
    }), encoding="utf-8")

    class FakeRefLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            if "verificador de readiness" in (system or ""):
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            return LLMResponse(text=json.dumps({
                "demand_key": "CLI-96",
                "summary": "Design CLI",
                "approach": "Seguir spec.md",
                "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "ok"}],
                "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"]}],
                "qa_handoff": {"scope": "s"},
            }))

    monkeypatch.setattr(cli_main, "create_llm_provider", lambda provider="auto", default_model=None: FakeRefLLM())
    monkeypatch.setattr(cli_main, "CLIApprover", lambda tracker=None: AutoApprover())

    res = CliRunner().invoke(
        cli_main.app,
        ["run-demand", str(demand_json), "--repo", str(repo), "--skip-po", "--tech-spec", str(spec_md), "--no-dashboard"],
    )
    assert res.exit_code == 0, res.output
    assert (repo / ".squad" / "demands" / "CLI-96" / "01_refined_story.json").is_file()
    assert (repo / ".squad" / "demands" / "CLI-96" / "02_tech_design.json").is_file()
