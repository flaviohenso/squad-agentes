"""Testes da Etapa 3 — Maturidade de AI Engineering (framework de AI Evals)."""
from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

import squad.cli.main as cli_main
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.evals.runner import (
    DEFAULT_SUITE_PATH,
    EvalCase,
    EvalCaseResult,
    EvalRunReport,
    EvalSuite,
    compare_eval_reports,
    format_eval_markdown,
    load_eval_suite,
    run_eval_suite,
)

from conftest import create_sample_java_repo


def test_default_eval_suite_yaml_is_valid_and_demands_exist():
    suite = load_eval_suite(DEFAULT_SUITE_PATH)
    assert suite.name == "squad-java-golden-evals"
    assert len(suite.cases) == 3
    project_root = DEFAULT_SUITE_PATH.parent.parent
    for c in suite.cases:
        assert (project_root / c.demand_file).is_file(), f"Arquivo ausente: {c.demand_file}"


def test_run_eval_suite_isolated_repo_and_metrics(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    orig_controller = (repo / "src/main/java/com/example/clientes/controller/ClienteController.java").read_text(encoding="utf-8")

    demand_file = tmp_path / "CLI-E1.json"
    demand_file.write_text(
        json.dumps({
            "key": "CLI-E1",
            "title": "Contagem de clientes",
            "description": "Criar GET /api/v1/clientes/contagem no ClienteController.",
            "acceptance_criteria": ["GET /api/v1/clientes/contagem retorna 200 OK com total"],
        }),
        encoding="utf-8",
    )

    class _MockEvalLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text='{"ready": true, "gaps": []}', input_tokens=50, output_tokens=10)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text='{"understanding": "u", "plan": ["p"], "deliverables": ["d"]}', input_tokens=60, output_tokens=20)
            if "agente 'tech-lead'" in sys_txt:
                return LLMResponse(
                    text=json.dumps({
                        "demand_key": "CLI-E1",
                        "summary": "Contagem",
                        "approach": "GET /api/v1/clientes/contagem",
                        "api_contract": [{"method": "GET", "path": "/api/v1/clientes/contagem", "summary": "Conta clientes"}],
                        "components": [{"name": "ClienteController", "layer": "controller", "change": "modify", "description": "novo GET"}],
                        "tasks": [{
                            "id": "T1",
                            "title": "Controller contagem",
                            "description": "Adicionar GET /contagem",
                            "files_hint": ["src/main/java/com/example/clientes/controller/ClienteController.java"],
                            "covers_criteria": ["AC-1"],
                        }],
                        "qa_handoff": {"scope": "contagem"},
                    }),
                    input_tokens=400,
                    output_tokens=250,
                    thinking_tokens=100,
                )
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(
                    text=json.dumps({
                        "demand_key": "CLI-E1",
                        "exploration_summary": "ok",
                        "scenarios": [{
                            "id": "SC-1",
                            "title": "Contagem",
                            "given": "base",
                            "when": "GET /api/v1/clientes/contagem",
                            "then": "200 OK",
                            "covers_criteria": ["AC-1"],
                        }],
                    }),
                    input_tokens=200,
                    output_tokens=100,
                )
            if "agente 'dev-" in sys_txt or "agente 'dev'" in sys_txt:
                return LLMResponse(
                    text=json.dumps({
                        "task_id": "T1",
                        "summary": "Adicionado GET contagem",
                        "changes": [{
                            "path": "src/main/java/com/example/clientes/controller/ClienteController.java",
                            "action": "modify",
                            "content": orig_controller + "\n// eval-change\n",
                        }],
                    }),
                    input_tokens=500,
                    output_tokens=300,
                    thinking_tokens=120,
                    cache_read_tokens=150,
                )
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(
                    text=json.dumps({
                        "demand_key": "CLI-E1",
                        "verdict": "approved",
                        "summary": "Tudo ok",
                        "build_passed": True,
                        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
                    }),
                    input_tokens=250,
                    output_tokens=120,
                )
            return LLMResponse(
                text=json.dumps({
                    "demand_key": "CLI-E1",
                    "decision": "accepted",
                    "summary": "Aceito",
                    "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}],
                    "release_notes": "Novo endpoint contagem",
                }),
                input_tokens=150,
                output_tokens=80,
            )

    class _OkBuilder(BuildRunner):
        def run(self, repo_p: Path, *, test_classes: list[str] | None = None) -> BuildResult:
            return BuildResult(True, 0, "BUILD SUCCESS")

    suite = EvalSuite(
        name="mini-eval",
        cases=[
            EvalCase(
                id="eval-smoke",
                name="Contagem smoke",
                demand_file=str(demand_file),
                skip_po=True,
                enable_tech_review=False,
                max_tokens_budget=50_000,
                max_dev_waves=2,
                expected_endpoints=["GET /api/v1/clientes/contagem"],
            )
        ],
    )
    out_dir = tmp_path / "eval_out"
    report, saved_json = run_eval_suite(
        suite,
        repo,
        _MockEvalLLM(),
        builder=_OkBuilder(),
        run_build=True,
        provider_label="mock",
        model_label="fake-1",
        effort_label="low",
        out_dir=out_dir,
    )
    assert report.passed_count == 1 and report.total_count == 1 and report.pass_rate == 100.0
    assert report.total_thinking_tokens == 220 and report.total_cache_read_tokens == 150
    assert report.results[0].checks["expected_endpoints"] is True
    assert report.results[0].dev_waves_count == 1
    assert saved_json is not None and saved_json.is_file() and saved_json.with_suffix(".md").is_file()

    # Repositório original NÃO foi modificado pelo eval isolado
    assert (repo / "src/main/java/com/example/clientes/controller/ClienteController.java").read_text(encoding="utf-8") == orig_controller


def test_compare_eval_reports_and_cli_commands(tmp_path: Path):
    base = EvalRunReport(
        run_id="eval-base",
        timestamp="2026-11-29T07:00:00",
        suite_name="suite",
        passed_count=2,
        total_count=2,
        pass_rate=100.0,
        total_tokens=100_000,
        total_duration_seconds=120.0,
        results=[
            EvalCaseResult(case_id="c1", name="C1", demand_key="CLI-1", passed=True, workflow_status="done", total_tokens=40_000, duration_seconds=50.0, dev_waves_count=2),
            EvalCaseResult(case_id="c2", name="C2", demand_key="CLI-2", passed=True, workflow_status="done", total_tokens=60_000, duration_seconds=70.0, dev_waves_count=2),
        ],
    )
    regressed = EvalRunReport(
        run_id="eval-cur",
        timestamp="2026-11-29T08:00:00",
        suite_name="suite",
        passed_count=1,
        total_count=2,
        pass_rate=50.0,
        total_tokens=130_000,
        total_duration_seconds=150.0,
        results=[
            EvalCaseResult(case_id="c1", name="C1", demand_key="CLI-1", passed=True, workflow_status="done", total_tokens=60_000, duration_seconds=70.0, dev_waves_count=3),
            EvalCaseResult(case_id="c2", name="C2", demand_key="CLI-2", passed=False, workflow_status="qa-tester:failed", total_tokens=70_000, duration_seconds=80.0, dev_waves_count=2),
        ],
    )
    comp = compare_eval_reports(base, regressed)
    assert comp.pass_rate_delta == -50.0
    assert comp.total_tokens_delta == 30_000
    assert len(comp.regressions) == 2  # c1 +50% tokens e c2 PASS -> FAIL

    md = format_eval_markdown(regressed, comp)
    assert "Regressões detectadas" in md and "PASS -> FAIL" in md

    runner = CliRunner()
    list_res = runner.invoke(cli_main.app, ["eval", "list"])
    assert list_res.exit_code == 0, list_res.output
    assert "eval-01-contagem-fast-track" in list_res.output

    f_base = tmp_path / "base.json"
    f_cur = tmp_path / "cur.json"
    f_base.write_text(base.model_dump_json(), encoding="utf-8")
    f_cur.write_text(regressed.model_dump_json(), encoding="utf-8")

    cmp_res = runner.invoke(cli_main.app, ["eval", "compare", str(f_base), str(f_cur)])
    assert cmp_res.exit_code == 1  # retorna 1 quando há regressão
    assert "PASS -> FAIL" in cmp_res.output

    # Transição FAIL -> PASS com mais tokens NÃO deve disparar falso alarme de regressão
    fail_base = EvalRunReport(
        run_id="b-fail",
        timestamp="2026-11-29T08:00:00",
        suite_name="suite",
        passed_count=0,
        total_count=1,
        pass_rate=0.0,
        total_tokens=10_000,
        results=[EvalCaseResult(case_id="c1", name="C1", demand_key="CLI-1", passed=False, workflow_status="tech-lead:blocked", total_tokens=10_000)],
    )
    pass_cur = EvalRunReport(
        run_id="c-pass",
        timestamp="2026-11-29T08:30:00",
        suite_name="suite",
        passed_count=1,
        total_count=1,
        pass_rate=100.0,
        total_tokens=200_000,
        results=[EvalCaseResult(case_id="c1", name="C1", demand_key="CLI-1", passed=True, workflow_status="done", total_tokens=200_000)],
    )
    comp_improved = compare_eval_reports(fail_base, pass_cur)
    assert comp_improved.regressions == []
    assert comp_improved.case_deltas[0].status_change == "improved"


def test_skip_po_extracts_combined_headers_and_fills_defaults_for_cli26_and_cli31():
    from squad.workflow.intake import build_story_from_demand, load_demand_file

    root = DEFAULT_SUITE_PATH.parent.parent
    d26 = load_demand_file(root / "examples/demands/CLI-26-contagem-clientes.json").demand
    s26, g26 = build_story_from_demand(d26)
    assert g26 == [] and s26 is not None
    assert len(s26.out_of_scope) >= 1 and len(s26.non_functional) >= 1

    d31 = load_demand_file(root / "examples/demands/CLI-31-atualizar-nome-cliente.json").demand
    s31, g31 = build_story_from_demand(d31)
    assert g31 == [] and s31 is not None
    assert any("Flyway" in x for x in s31.out_of_scope)
    assert any("PII" in x or "autenticação" in x for x in s31.non_functional)


def test_evaluate_workflow_result_includes_gaps_and_avg_duration(tmp_path: Path):
    from squad.evals.runner import evaluate_workflow_result
    from squad.workflow.orchestrator import SquadWorkflowResult

    case = EvalCase(id="c-blk", name="Bloqueado", demand_file="x.json", skip_po=True)
    wf = SquadWorkflowResult(
        demand_key="CLI-99",
        status="tech-lead:blocked",
        stopped_at="tech-lead",
        gaps=["Faltou definir requisitos não funcionais"],
    )
    res = evaluate_workflow_result(case, wf, tmp_path, 9.5)
    assert res.passed is False
    assert any("Faltou definir requisitos não funcionais" in n for n in res.notes)

    rep = EvalRunReport(
        run_id="r1",
        timestamp="2026-11-29T08:30:00",
        suite_name="s",
        passed_count=0,
        total_count=1,
        pass_rate=0.0,
        total_duration_seconds=9.5,
        avg_duration_seconds=9.5,
        results=[res],
    )
    md = format_eval_markdown(rep)
    assert "Média/caso: `9.5s`" in md
    assert "Faltou definir requisitos não funcionais" in md

