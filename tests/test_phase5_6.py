from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from squad.core.approval import ApprovalResult, AutoApprover, Decision, Presentation
from squad.core.llm import LLMProvider, LLMResponse
from squad.models import Demand
from squad.rag.context import build_context
from squad.rag.curator import kb_path_for
from squad.workflow.orchestrator import run_squad_workflow

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})

STORY_JSON = json.dumps({
    "demand_key": "CLI-20",
    "summary": "Filtrar clientes ativos",
    "business_goal": "Permitir listar apenas ativos",
    "user_stories": [{"persona": "Parceiro", "want": "filtrar ativos", "benefit": "evitar inativos"}],
    "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
})

DESIGN_JSON = json.dumps({
    "demand_key": "CLI-20",
    "summary": "Adicionar filtro ativo",
    "approach": "Spring Data JPA",
    "components": [{"name": "ClienteRepository", "layer": "repository", "change": "modify", "description": "d"}],
    "tasks": [{"id": "T1", "title": "Adicionar filtro", "description": "desc", "covers_criteria": ["AC-1"]}],
    "qa_handoff": {"scope": "filtro ativo"},
})

PLAN_JSON = json.dumps({
    "demand_key": "CLI-20",
    "exploration_summary": "ok",
    "scenarios": [{
        "id": "SC-1",
        "title": "Ativos",
        "category": "positive",
        "covers_criteria": ["AC-1"],
        "given": "g",
        "when": "w",
        "then": "t",
        "request_example": "GET /api/v1/clientes?ativo=true",
        "expected_status": 200,
    }],
})

QA_REJECTED_JSON = json.dumps({
    "demand_key": "CLI-20",
    "verdict": "rejected",
    "summary": "Faltou tratar filtro ativo=false",
    "build_passed": True,
    "scenario_results": [{"scenario_id": "SC-1", "status": "failed", "evidence": "falhou"}],
    "bugs": [{
        "id": "BUG-1",
        "severity": "high",
        "title": "Filtro ignorado",
        "scenario_id": "SC-1",
        "steps_to_reproduce": "GET /api/v1/clientes?ativo=false",
        "expected": "Apenas inativos",
        "actual": "Todos",
        "file_hint": "src/main/java/com/example/clientes/service/ClienteService.java",
    }],
})

QA_APPROVED_JSON = json.dumps({
    "demand_key": "CLI-20",
    "verdict": "approved",
    "summary": "Tudo ok",
    "build_passed": True,
    "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
    "criteria_covered": ["AC-1"],
    "notes": "Cobertura validada",
})

PO_ACCEPTED_JSON = json.dumps({
    "demand_key": "CLI-20",
    "decision": "accepted",
    "summary": "Aceito pelo PO",
    "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}],
    "release_notes": "Novo filtro ?ativo=true|false",
})


class FakeLLM(LLMProvider):
    def __init__(self, repo: Path | None = None, qa_responses: list[str] | None = None):
        self.repo = repo
        self.qa_responses = list(qa_responses or [QA_APPROVED_JSON])
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def complete(self, prompt, *, system=None, model=None):
        sys_txt = system or ""
        with self._lock:
            self.calls.append(prompt)
            if "verificador de readiness" in sys_txt:
                txt = READY
            elif "Apresente-se ao time:" in prompt:
                txt = PRESENT
            elif "agente 'po-refiner'" in sys_txt:
                txt = STORY_JSON
            elif "agente 'tech-lead'" in sys_txt:
                txt = DESIGN_JSON
            elif "agente 'qa-explorer'" in sys_txt:
                txt = PLAN_JSON
            elif "agente 'dev-bugfix-1'" in sys_txt:
                assert self.repo is not None
                txt = _dev_out_json(self.repo, "BUGFIX-1")
            elif "agente 'dev-" in sys_txt:
                assert self.repo is not None
                txt = _dev_out_json(self.repo, "T1")
            elif "agente 'qa-tester'" in sys_txt:
                txt = self.qa_responses.pop(0)
            elif "agente 'po-acceptor'" in sys_txt:
                txt = PO_ACCEPTED_JSON
            else:
                raise AssertionError(f"Chamada inesperada de LLM: system={sys_txt[:120]}")
        return LLMResponse(text=txt, input_tokens=50, output_tokens=10)


class RecordingApprover(AutoApprover):
    def __init__(self):
        super().__init__()
        self.requested_agents: list[str] = []

    def request(self, presentation: Presentation) -> ApprovalResult:
        self.requested_agents.append(presentation.agent)
        return super().request(presentation)


@pytest.fixture()
def repo(tmp_path):
    return create_sample_java_repo(tmp_path / "clientes-api")


def _dev_out_json(repo: Path, task_id: str) -> str:
    rel = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    content = (repo / rel).read_text(encoding="utf-8") + f"\n// {task_id}\n"
    return json.dumps({
        "task_id": task_id,
        "summary": f"Implementado {task_id}",
        "changes": [{"path": rel, "action": "modify", "content": content}],
        "notes": f"Padrão aprendido em {task_id}",
    })


def test_orchestrator_end_to_end_and_curates_knowledge(repo):
    llm = FakeLLM(repo=repo, qa_responses=[QA_APPROVED_JSON])
    approver = RecordingApprover()
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    wf = run_squad_workflow(demand, repo, llm, approver, run_build=False, resume=False)
    assert wf.status == "done" and wf.qa_dev_cycles == 1
    assert approver.requested_agents == ["po-refiner", "tech-lead", "po-acceptor"]
    assert kb_path_for(repo).exists()
    kb_text = kb_path_for(repo).read_text(encoding="utf-8")
    assert "Demanda CLI-20" in kb_text and "Padrão aprendido em T1" in kb_text
    ctx = build_context(repo, "filtrar clientes ativos")
    assert "Aprendizado de demandas anteriores (L2/L4/L5)" in ctx


def test_orchestrator_qa_bugfix_loop_recovers(repo):
    llm = FakeLLM(repo=repo, qa_responses=[QA_REJECTED_JSON, QA_APPROVED_JSON])
    approver = RecordingApprover()
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    wf = run_squad_workflow(demand, repo, llm, approver, run_build=False, resume=False)
    assert wf.status == "done" and wf.qa_dev_cycles == 2
    assert approver.requested_agents == ["po-refiner", "tech-lead", "po-acceptor"]
    assert (repo / ".squad/demands/CLI-20/03_dev-bugfix-1.json").exists()


def test_orchestrator_resume_skips_completed_stages(repo):
    llm1 = FakeLLM(repo=repo, qa_responses=[QA_APPROVED_JSON])
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    run_squad_workflow(demand, repo, llm1, AutoApprover(), run_build=False, resume=False)

    llm2 = FakeLLM(repo=repo, qa_responses=[])  # Nenhuma chamada de LLM deve ocorrer ao retomar uma demanda já concluída
    wf2 = run_squad_workflow(demand, repo, llm2, AutoApprover(), run_build=False, resume=True)
    assert wf2.status == "done" and llm2.calls == []
