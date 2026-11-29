"""Testes dos Quick Wins do roadmap de Engenharia de IA."""
from __future__ import annotations

import json
from pathlib import Path

from squad.agents.dev.agent import DevAgent
from squad.agents.po.agent import POAgent
from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.qa_explorer.agent import QAExplorerAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.agents.techlead.agent import TechLeadAgent
from squad.core.agent import Usage
from squad.core.approval import AutoApprover
from squad.core.config import Skill
from squad.core.llm import LLMProvider, LLMResponse, create_llm_provider, extract_json
from squad.models import (
    AcceptanceCriterion,
    DevInput,
    DevOutput,
    DevTask,
    POAcceptance,
    QAReport,
    RefinedStory,
    TechDesign,
)
from squad.rag.curator import curate_demand_knowledge, kb_path_for
from squad.workflow.orchestrator import SquadWorkflowResult
from squad.workflow.report import StepExecutionRecord, format_terminal_summary, generate_delivery_report

from conftest import create_sample_java_repo


class _NoopLLM(LLMProvider):
    def __init__(self):
        self.calls: list[str] = []

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        self.calls.append(prompt)
        return LLMResponse(text="{}")


def test_llm_readiness_disabled_for_internal_agents_and_enabled_for_boundaries(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "repo")
    llm = _NoopLLM()
    approver = AutoApprover()

    assert POAgent(llm, approver, repo=repo).config.llm_readiness is True
    assert TechLeadAgent(llm, approver, repo=repo).config.llm_readiness is True

    dev = DevAgent(llm, approver, repo=repo, run_build=False)
    qae = QAExplorerAgent(llm, approver, repo=repo)
    qat = QATesterAgent(llm, approver, repo=repo, run_build=False)
    poa = POAcceptorAgent(llm, approver)

    for ag in (dev, qae, qat, poa):
        assert ag.config.llm_readiness is False

    # DevAgent.check_readiness não deve gastar nenhuma chamada de LLM
    usage = Usage()
    inp = DevInput(
        demand_key="CLI-1",
        design_summary="d",
        approach="a",
        task=DevTask(id="T1", title="DTO", description="Criar DTO"),
    )
    assert dev.check_readiness(inp, usage) == []
    assert llm.calls == []


def test_skill_triggers_word_boundary_and_no_java21_false_positive(tmp_path: Path):
    sk = Skill(name="s", description="d", body="b", mode="trigger", triggers=["async", "refator"])
    assert sk.is_active_for("precisamos de chamada async no cliente") is True
    assert sk.is_active_for("vamos refatoração de código") is True
    assert sk.is_active_for("campo nonasync ou myasync não dispara") is False

    repo = create_sample_java_repo(tmp_path / "repo")
    dev = DevAgent(_NoopLLM(), AutoApprover(), repo=repo, run_build=False)
    crud_input = DevInput(
        demand_key="CLI-31",
        design_summary="Endpoint PATCH /api/v1/clientes/{id}/nome em Java 21 / Spring Boot 4",
        approach="DTO record + service",
        task=DevTask(id="T1", title="Atualizar nome", description="CRUD simples em Java 21"),
    )
    sys_crud = dev.system_prompt(crud_input)
    assert "### java-modern-concurrency" not in sys_crud

    loom_input = DevInput(
        demand_key="CLI-32",
        design_summary="Processamento paralelo com virtual threads",
        approach="Usar StructuredTaskScope",
        task=DevTask(id="T1", title="Processar lote", description="Usar virtual threads sem pinning"),
    )
    sys_loom = dev.system_prompt(loom_input)
    assert "### java-modern-concurrency" in sys_loom


def test_extract_json_handles_prose_with_braces_and_fenced_blocks():
    raw_fenced = 'Nota {irrelevante} antes:\n```json\n{"status": "ok", "count": 2}\n```\nObservação {final}.'
    assert extract_json(raw_fenced) == {"status": "ok", "count": 2}

    raw_inline = 'Explicação com {chave invalida} seguida do JSON real: {"ready": true, "gaps": []} e nota {x}.'
    assert extract_json(raw_inline) == {"ready": True, "gaps": []}


def test_usage_thinking_cache_tokens_and_report_breakdown(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "repo")
    u1 = Usage()
    u1.add(LLMResponse(text="{}", input_tokens=1500, output_tokens=800, thinking_tokens=650, cache_read_tokens=400))
    u2 = Usage()
    u2.merge(u1)
    assert u2.thinking_tokens == 650 and u2.cache_read_tokens == 400

    wf = SquadWorkflowResult(
        demand_key="CLI-77",
        status="done",
        usage=u2,
        steps=[
            StepExecutionRecord(
                agent="dev-t1",
                role="Dev",
                status="done",
                summary="DTO criado",
                duration_seconds=12.0,
                input_tokens=1500,
                output_tokens=800,
                thinking_tokens=650,
                cache_read_tokens=400,
            )
        ],
    )
    rep_path = generate_delivery_report(repo, wf)
    md = rep_path.read_text(encoding="utf-8")
    assert "cache: `400`" in md and "thinking: `650`" in md

    term = format_terminal_summary(repo, wf, rep_path)
    assert "Cache: 400" in term and "Thinking: 650" in term


def test_create_llm_provider_reads_effort_flag_and_env(monkeypatch):
    monkeypatch.setenv("SQUAD_EFFORT", "low")
    p_env = create_llm_provider(provider="agy")
    assert p_env.effort == "low"

    p_flag = create_llm_provider(provider="claude", effort="medium")
    assert p_flag.effort == "medium"


def test_curator_reprocessing_preserves_subsequent_demands_in_kb(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "repo")

    def _curate(key: str, summary: str):
        story = RefinedStory(
            demand_key=key,
            summary=summary,
            business_goal="g",
            user_stories=[],
            acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
        )
        design = TechDesign(
            demand_key=key,
            summary="ds",
            approach=f"ap-{key}",
            components=[],
            tasks=[DevTask(id="T1", title=f"Task {key}", description="d", covers_criteria=["AC-1"])],
            qa_handoff={"scope": "ok"},
        )
        qa = QAReport(
            demand_key=key,
            verdict="approved",
            summary="ok",
            scenario_results=[{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
        )
        acc = POAcceptance(
            demand_key=key,
            decision="accepted",
            summary="ok",
            criteria_evaluation=[{"criterion_id": "AC-1", "met": True, "evidence": "ok"}],
            release_notes=f"RN {key}",
        )
        dev_out = DevOutput(
            task_id="T1",
            summary="ok",
            changes=[{"path": f"src/main/java/{key.replace('-', '')}Service.java", "action": "create", "content": "class S {}"}],
        )
        curate_demand_knowledge(repo, story, design, [dev_out], qa, acc)

    _curate("CLI-1", "Primeira demanda")
    _curate("CLI-2", "Segunda demanda v1")
    _curate("CLI-3", "Terceira demanda")

    # Reprocessar CLI-2 não pode apagar CLI-3!
    _curate("CLI-2", "Segunda demanda v2 atualizada")

    kb = kb_path_for(repo).read_text(encoding="utf-8")
    assert "## Demanda CLI-1" in kb and "Primeira demanda" in kb
    assert "## Demanda CLI-2" in kb and "Segunda demanda v2 atualizada" in kb
    assert "Segunda demanda v1" not in kb
    assert "## Demanda CLI-3" in kb and "Terceira demanda" in kb
