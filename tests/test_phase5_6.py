from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from squad.core.approval import AutoApprover
from squad.core.llm import LLMProvider, LLMResponse
from squad.models import Demand
from squad.rag.context import build_context
from squad.rag.curator import kb_path_for
from squad.workflow.orchestrator import run_squad_workflow

EXAMPLE = Path(__file__).parent.parent / "examples" / "clientes-api"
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
    def __init__(self, *responses: str):
        self.responses, self.calls = list(responses), []

    def complete(self, prompt, *, system=None, model=None):
        self.calls.append(prompt)
        return LLMResponse(text=self.responses.pop(0), input_tokens=50, output_tokens=10)


@pytest.fixture()
def repo(tmp_path):
    dst = tmp_path / "clientes-api"
    shutil.copytree(EXAMPLE, dst, ignore=shutil.ignore_patterns("target", ".squad"))
    return dst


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
    llm = FakeLLM(
        READY, PRESENT, STORY_JSON,          # PO Refiner
        READY, PRESENT, DESIGN_JSON,         # Tech Lead
        READY, PRESENT, PLAN_JSON,           # QA Explorer
        READY, PRESENT, _dev_out_json(repo, "T1"),  # Dev T1
        READY, PRESENT, QA_APPROVED_JSON,    # QA Tester
        READY, PRESENT, PO_ACCEPTED_JSON,    # PO Acceptor
    )
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    wf = run_squad_workflow(demand, repo, llm, AutoApprover(), run_build=False, resume=False)
    assert wf.status == "done" and wf.qa_dev_cycles == 1
    assert kb_path_for(repo).exists()
    kb_text = kb_path_for(repo).read_text(encoding="utf-8")
    assert "Demanda CLI-20" in kb_text and "Padrão aprendido em T1" in kb_text
    ctx = build_context(repo, "filtrar clientes ativos")
    assert "Aprendizado de demandas anteriores (L2/L4/L5)" in ctx


def test_orchestrator_qa_bugfix_loop_recovers(repo):
    llm = FakeLLM(
        READY, PRESENT, STORY_JSON,                     # PO Refiner
        READY, PRESENT, DESIGN_JSON,                    # Tech Lead
        READY, PRESENT, PLAN_JSON,                      # QA Explorer
        READY, PRESENT, _dev_out_json(repo, "T1"),      # Dev T1
        READY, PRESENT, QA_REJECTED_JSON,               # QA Tester (ciclo 1 -> reprova com BUG-1)
        READY, PRESENT, _dev_out_json(repo, "BUGFIX-1"),  # Dev Bugfix-1
        READY, PRESENT, QA_APPROVED_JSON,               # QA Tester (ciclo 2 -> aprova)
        READY, PRESENT, PO_ACCEPTED_JSON,               # PO Acceptor
    )
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    wf = run_squad_workflow(demand, repo, llm, AutoApprover(), run_build=False, resume=False)
    assert wf.status == "done" and wf.qa_dev_cycles == 2
    assert (repo / ".squad/demands/CLI-20/03_dev-bugfix-1.json").exists()


def test_orchestrator_resume_skips_completed_stages(repo):
    llm1 = FakeLLM(
        READY, PRESENT, STORY_JSON,
        READY, PRESENT, DESIGN_JSON,
        READY, PRESENT, PLAN_JSON,
        READY, PRESENT, _dev_out_json(repo, "T1"),
        READY, PRESENT, QA_APPROVED_JSON,
        READY, PRESENT, PO_ACCEPTED_JSON,
    )
    demand = Demand(key="CLI-20", title="Filtrar clientes ativos", description="Permitir filtrar clientes ativos na API.")
    run_squad_workflow(demand, repo, llm1, AutoApprover(), run_build=False, resume=False)

    llm2 = FakeLLM()  # Nenhuma chamada de LLM deve ocorrer ao retomar uma demanda já concluída
    wf2 = run_squad_workflow(demand, repo, llm2, AutoApprover(), run_build=False, resume=True)
    assert wf2.status == "done" and llm2.calls == []
