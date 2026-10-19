"""Testes para o gerador de Relatório de Entrega e resumo de finalização (sucesso e erro)."""
from __future__ import annotations

from pathlib import Path

from squad.core.agent import Usage
from squad.workflow.orchestrator import SquadWorkflowResult
from squad.workflow.report import StepExecutionRecord, format_terminal_summary, generate_delivery_report


def test_report_generation_on_completed_demand():
    repo = Path("examples/clientes-api").resolve()
    wf = SquadWorkflowResult(
        demand_key="CLI-25",
        status="done",
        qa_dev_cycles=1,
        learned_kb_path=str(repo / ".squad/KNOWLEDGE_BASE.md"),
        usage=Usage(input_tokens=240371, output_tokens=68582),
    )
    rep_path = generate_delivery_report(repo, wf)
    assert rep_path.is_file()
    md = rep_path.read_text(encoding="utf-8")
    assert "CONCLUÍDO COM SUCESSO" in md
    assert "flowchart LR" in md
    assert "sequenceDiagram" in md
    assert "xychart-beta" in md
    assert "Diff Unificado" in md
    assert "ANTES da Demanda" in md
    assert "DEPOIS da Demanda" in md

    term = format_terminal_summary(repo, wf, rep_path)
    assert "WORKFLOW CONCLUÍDO COM SUCESSO" in term
    assert "RESUMO DE EXECUÇÃO DOS AGENTES" in term
    assert "ARQUIVOS ALTERADOS E COMPARATIVO ANTES vs. DEPOIS" in term
    assert "ANÁLISE DE PERFORMANCE E MÉTRICAS" in term


def test_report_and_terminal_summary_on_agent_failure(tmp_path: Path):
    repo = tmp_path / "fake-api"
    (repo / ".squad/demands/ERR-1").mkdir(parents=True)
    wf = SquadWorkflowResult(
        demand_key="ERR-1",
        status="dev-task-2:failed",
        stopped_at="dev-task-2",
        gaps=["Falha de compilação em ClienteService.java: linha 42"],
        steps=[
            StepExecutionRecord(
                agent="po",
                role="Product Owner (Refinamento)",
                status="done",
                summary="4 critérios Gherkin definidos.",
                duration_seconds=12.4,
                input_tokens=5000,
                output_tokens=1200,
            ),
            StepExecutionRecord(
                agent="tech-lead",
                role="Tech Lead (Arquitetura)",
                status="done",
                summary="2 tarefas técnicas definidas.",
                duration_seconds=18.1,
                input_tokens=12000,
                output_tokens=3400,
            ),
            StepExecutionRecord(
                agent="dev-task-1",
                role="Engenheiro de Software (TASK-1)",
                status="done",
                summary="Repositório atualizado com sucesso.",
                duration_seconds=25.0,
                input_tokens=14000,
                output_tokens=4100,
            ),
            StepExecutionRecord(
                agent="dev-task-2",
                role="Engenheiro de Software (TASK-2)",
                status="failed",
                summary="Falha ao implementar TASK-2",
                duration_seconds=40.2,
                input_tokens=19000,
                output_tokens=5200,
                errors=["Falha de compilação em ClienteService.java: linha 42"],
            ),
        ],
        usage=Usage(input_tokens=50000, output_tokens=13900),
    )
    rep_path = generate_delivery_report(repo, wf)
    md = rep_path.read_text(encoding="utf-8")
    assert "INTERROMPIDO (dev-task-2:failed)" in md
    assert "Falha de compilação em ClienteService.java: linha 42" in md

    term = format_terminal_summary(repo, wf, rep_path)
    assert "WORKFLOW INTERROMPIDO — DEMANDA ERR-1" in term
    assert "Sucesso: 3 | Com Erro/Bloqueio: 1" in term
    assert "DIAGNÓSTICO DE FALHA E COMO RETOMAR" in term
    assert "Falha de compilação em ClienteService.java: linha 42" in term


def test_claude_code_provider_and_auto_detection(monkeypatch):
    import json
    import subprocess
    from squad.core.llm import AntigravityProvider, ClaudeCodeProvider, create_llm_provider

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        out = json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": '{"ok": true}',
                "total_cost_usd": 0.015,
                "usage": {
                    "input_tokens": 1000,
                    "cache_read_input_tokens": 250,
                    "cache_creation_input_tokens": 50,
                    "output_tokens": 300,
                },
            }
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = ClaudeCodeProvider(default_model="sonnet")
    resp = provider.complete("Gere JSON", system="Sistema")
    assert resp.text == '{"ok": true}'
    assert resp.input_tokens == 1300
    assert resp.output_tokens == 300
    assert resp.cost_usd == 0.015
    assert "-p" in captured["cmd"]
    assert "--tools" in captured["cmd"]
    assert "--model" in captured["cmd"] and "sonnet" in captured["cmd"]
    assert "Gere JSON" in captured["input"]

    # Testa auto-detecção quando apenas claude existe no PATH (cenário Windows do usuário)
    monkeypatch.setattr("shutil.which", lambda b: "C:\\Users\\user\\claude.exe" if b == "claude" else None)
    auto_llm = create_llm_provider("auto", default_model="sonnet")
    assert isinstance(auto_llm, ClaudeCodeProvider)

    # Testa escolha explícita
    assert isinstance(create_llm_provider("claude"), ClaudeCodeProvider)
    assert isinstance(create_llm_provider("agy"), AntigravityProvider)
