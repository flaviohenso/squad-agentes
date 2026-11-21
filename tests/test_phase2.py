from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from squad.agents.dev.agent import DevAgent
from squad.agents.po.agent import POAgent
from squad.agents.techlead.agent import TechLeadAgent
from squad.cli.main import app
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.config import list_library_skills, load_agent_config, parse_skill_file
from squad.core.llm import LLMProvider, LLMResponse
from squad.models import Demand, DevInput, DevTask, RefinedStory, TechLeadInput
from squad.workflow.refinement import run_refinement

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})
STORY = {
    "demand_key": "CLI-1", "summary": "Filtrar clientes por e-mail", "business_goal": "Reduzir buscas manuais",
    "user_stories": [{"persona": "Parceiro", "want": "filtrar por e-mail", "benefit": "achar cliente rápido"}],
    "acceptance_criteria": [{"id": "AC-1", "given": "cliente ana@x.com existe", "when": "GET /clientes?email=ana@x.com",
                             "then": "200 com 1 item"}],
}
DESIGN = {
    "demand_key": "CLI-1", "summary": "s", "approach": "a",
    "components": [{"name": "ClienteRepository", "layer": "repository", "change": "modify", "description": "d"}],
    "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"]}],
    "qa_handoff": {"scope": "filtro por email"},
}


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses, self.calls, self.systems = list(responses), [], []

    def complete(self, prompt, *, system=None, model=None):
        self.calls.append(prompt)
        self.systems.append(system or "")
        return LLMResponse(text=self.responses.pop(0), input_tokens=100, output_tokens=10)


@pytest.fixture()
def repo(tmp_path):
    return create_sample_java_repo(tmp_path / "clientes-api")


# ---------- skills ----------
def test_library_has_imported_and_authored_skills():
    names = {s.name for s in list_library_skills()}
    assert {
        "api-design-and-code-reviewer",
        "java-design-patterns-reviewer",
        "java-modern-concurrency",
        "acceptance-criteria",
    } <= names


def test_frontmatter_tolerates_colon_in_description(tmp_path):
    f = tmp_path / "SKILL.md"
    f.write_text("---\nname: x\ndescription: Faz isso: e aquilo\n---\ncorpo")
    s = parse_skill_file(f)
    assert s.name == "x" and s.description == "Faz isso: e aquilo" and s.body == "corpo"


def test_frontmatter_with_triggers_defaults_to_trigger_mode(tmp_path):
    f = tmp_path / "SKILL.md"
    f.write_text("---\nname: conc\ndescription: Concurrency\ntriggers:\n  - loom\n---\ncorpo")
    s = parse_skill_file(f)
    assert s.mode == "trigger" and s.triggers == ["loom"]


def test_skill_modes_always_trigger_index():
    cfg = load_agent_config(TechLeadAgent.agent_dir)
    modes = {s.name: s.mode for s in cfg.skills}
    assert modes["api-design-and-code-reviewer"] == "always"
    assert modes["java-design-patterns-reviewer"] == "trigger"
    assert modes["java-modern-concurrency"] == "trigger"
    agent = TechLeadAgent(FakeLLM(), AutoApprover(), repo=".")
    story = RefinedStory.model_validate(STORY)
    plain = agent.system_prompt(TechLeadInput(story=story))
    assert "Perspectiva do Consumidor" in plain and "Review Criteria" not in plain
    assert "java-modern-concurrency:" in plain and "Antipatterns Críticos" not in plain
    story.summary = "Aplicar padrão strategy no cálculo"
    assert "Review Criteria" in agent.system_prompt(TechLeadInput(story=story))


@pytest.mark.parametrize(
    "text",
    [
        "Usar Virtual Threads para chamadas externas",
        "Evitar pinning em blocos synchronized",
        "Processar agregação com concorrência estruturada e semáforo",
        "Orquestrar fan-out I/O-bound com StructuredTaskScope",
    ],
)
def test_techlead_and_dev_activate_java_modern_concurrency_on_triggers(repo, text):
    tl_cfg = load_agent_config(TechLeadAgent.agent_dir)
    dev_cfg = load_agent_config(DevAgent.agent_dir)
    assert {s.name: s.mode for s in tl_cfg.skills}["java-modern-concurrency"] == "trigger"
    assert {s.name: s.mode for s in dev_cfg.skills}["java-modern-concurrency"] == "trigger"

    tl = TechLeadAgent(FakeLLM(), AutoApprover(), repo=repo)
    dev = DevAgent(FakeLLM(), AutoApprover(), repo=repo, run_build=False)

    plain_dev = dev.system_prompt(
        DevInput(
            demand_key="CLI-1",
            task=DevTask(id="TASK-1", title="Criar DTO", description="Criar record de resposta", parallelizable=True),
            design_summary="Filtro por e-mail",
            approach="Endpoint REST simples",
        )
    )
    assert "java-modern-concurrency:" in plain_dev and "Antipatterns Críticos" not in plain_dev

    story = RefinedStory.model_validate({**STORY, "summary": text})
    tl_prompt = tl.system_prompt(TechLeadInput(story=story))
    assert "### java-modern-concurrency" in tl_prompt and "Antipatterns Críticos" in tl_prompt

    dev_prompt = dev.system_prompt(
        DevInput(
            demand_key="CLI-1",
            task=DevTask(id="TASK-1", title="Implementar integração", description=text),
            design_summary="Integração externa",
            approach=text,
        )
    )
    assert "### java-modern-concurrency" in dev_prompt and "Antipatterns Críticos" in dev_prompt


def test_cli_skills_import_new_and_list(tmp_path, monkeypatch):
    monkeypatch.setenv("SQUAD_SKILLS_DIR", str(tmp_path / "lib"))
    src = tmp_path / "ext" / "clean-code"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: clean-code\ndescription: Clean code\n---\nregras")
    r = CliRunner()
    assert r.invoke(app, ["skills", "import", str(src)]).exit_code == 0
    assert r.invoke(app, ["skills", "import", str(src)]).exit_code != 0  # já existe
    assert r.invoke(app, ["skills", "new", "minha-skill"]).exit_code == 0
    out = r.invoke(app, ["skills", "list"]).output
    assert "clean-code" in out and "minha-skill" in out


# ---------- demanda / Jira ----------
def test_demand_from_jira_adf():
    issue = {"key": "API-7", "fields": {
        "summary": "Filtro por e-mail", "issuetype": {"name": "Story"}, "priority": {"name": "High"},
        "reporter": {"displayName": "Maria"}, "labels": ["clientes"],
        "description": {"type": "doc", "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Parceiros precisam buscar por e-mail."}]}]}}}
    d = Demand.from_jira(issue)
    assert d.key == "API-7" and d.priority == "High" and "buscar por e-mail" in d.description


# ---------- agentes ----------
def test_po_blocks_short_demand_without_llm():
    llm = FakeLLM()
    r = POAgent(llm, AutoApprover()).run({"title": "x", "description": "curta"})
    assert r.status == Status.BLOCKED and llm.calls == []


def test_techlead_blocks_on_open_questions_without_llm(repo):
    story = RefinedStory.model_validate({**STORY, "open_questions": ["Busca é exata ou parcial?"]})
    llm = FakeLLM()
    r = TechLeadAgent(llm, AutoApprover(), repo=repo).run(TechLeadInput(story=story))
    assert r.status == Status.BLOCKED and "exata ou parcial" in r.gaps[0] and llm.calls == []


def test_techlead_prompt_includes_rag_context(repo):
    llm = FakeLLM(READY, PRESENT, json.dumps(DESIGN))
    r = TechLeadAgent(llm, AutoApprover(), repo=repo).run(TechLeadInput(story=RefinedStory.model_validate(STORY)))
    assert r.status == Status.DONE and r.output.tasks[0].covers_criteria == ["AC-1"]
    exec_prompt = llm.calls[-1]
    assert "Contexto do repositório (RAG)" in exec_prompt and "ClienteRepository" in exec_prompt
    assert "Project Profile" in exec_prompt and "Spring Boot: 4.0.8" in exec_prompt


# ---------- fluxo PO → TL ----------
def test_refinement_pipeline_persists_artifacts(repo):
    llm = FakeLLM(READY, PRESENT, json.dumps(STORY), READY, PRESENT, json.dumps(DESIGN))
    demand = Demand(key="CLI-1", title="Filtrar por e-mail",
                    description="Parceiros precisam filtrar clientes por e-mail para achar cadastros rápido.")
    res = run_refinement(demand, repo, llm, AutoApprover())
    assert res.status == "done" and res.usage.input_tokens == 600
    base = repo / ".squad" / "demands" / "CLI-1"
    assert {p.name for p in base.iterdir()} >= {"00_demand.json", "01_refined_story.json", "02_tech_design.json"}


def test_refinement_stops_when_po_blocks(repo):
    llm = FakeLLM(json.dumps({"ready": False, "gaps": ["Qual o objetivo?"]}))
    demand = Demand(key="CLI-2", title="Algo vago", description="Fazer uma coisa nova no sistema de clientes.")
    res = run_refinement(demand, repo, llm, AutoApprover())
    assert res.status == "po-refiner:blocked" and res.gaps == ["Qual o objetivo?"] and len(llm.calls) == 1
