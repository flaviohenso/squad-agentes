"""Testes da Etapa 2 — Escalabilidade (testes Maven direcionados + regressão integral + granularidade)."""
from __future__ import annotations

import json
from pathlib import Path

from squad.agents.dev.agent import select_targeted_tests
from squad.agents.techlead.agent import validate_tech_design
from squad.core.approval import AutoApprover
from squad.core.gitflow import GitBranchInfo, GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import (
    AcceptanceCriterion,
    DevTask,
    FileChange,
    RefinedStory,
    TechDesign,
)
from squad.rag.indexer import index_repo
from squad.workflow.development import execute_dev_waves

from conftest import create_sample_java_repo


class _SeqLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses = list(responses)

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        return LLMResponse(text=self.responses.pop(0))


class _RecordingBuilder(BuildRunner):
    def __init__(self, results: list[BuildResult]):
        super().__init__()
        self.results = list(results)
        self.calls: list[list[str] | None] = []

    def run(self, repo: Path, *, test_classes: list[str] | None = None) -> BuildResult:
        self.calls.append(list(test_classes) if test_classes is not None else None)
        return self.results.pop(0) if self.results else BuildResult(True, 0, "BUILD SUCCESS")


def test_build_runner_builds_targeted_maven_command(tmp_path: Path):
    runner = BuildRunner(cmd=["mvn", "-B", "test"])
    full_cmd = runner.build_command(tmp_path)
    assert "-Dtest=" not in " ".join(full_cmd)

    targeted_cmd = runner.build_command(tmp_path, test_classes=["ClienteServiceTest", "ClienteControllerTest", "ClienteServiceTest"])
    assert "-Dtest=ClienteControllerTest,ClienteServiceTest" in targeted_cmd
    assert "-Dsurefire.failIfNoSpecifiedTests=false" in targeted_cmd

    non_mvn = BuildRunner(cmd=["gradle", "test"]).build_command(tmp_path, test_classes=["ClienteServiceTest"])
    assert non_mvn == ["gradle", "test"]


def test_select_targeted_tests_uses_rag_impact_and_changed_tests(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    index_repo(repo)
    task = DevTask(
        id="T1",
        title="Ajustar ClienteService",
        description="Alterar service",
        files_hint=["src/main/java/com/example/clientes/service/ClienteService.java"],
    )
    changes = [
        FileChange(
            path="src/main/java/com/example/clientes/service/ClienteService.java",
            action="modify",
            content="class ClienteService {}",
        ),
        FileChange(
            path="src/test/java/com/example/clientes/dto/NovoDtoTest.java",
            action="create",
            content="class NovoDtoTest {}",
        ),
    ]
    selected = select_targeted_tests(repo, repo, task, changes)
    assert "NovoDtoTest" in selected
    assert "ClienteControllerTest" in selected


def test_execute_dev_waves_targeted_tests_then_full_regression(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig = (repo / rel_svc).read_text(encoding="utf-8")

    out1 = json.dumps({
        "task_id": "T1",
        "summary": "Ajuste service",
        "changes": [{"path": rel_svc, "action": "modify", "content": orig + "\n// t1\n"}],
    })
    story = RefinedStory(
        demand_key="CLI-80",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-80",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[
            DevTask(
                id="T1",
                title="Service",
                description="Ajustar service",
                files_hint=[rel_svc],
                covers_criteria=["AC-1"],
            )
        ],
        qa_handoff={"scope": "s"},
    )
    builder = _RecordingBuilder([BuildResult(True, 0, "OK targeted"), BuildResult(True, 0, "OK full")])
    exec_res = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=_SeqLLM(out1),
        approver=AutoApprover(),
        branch_info=GitBranchInfo(enabled=False),
        gitflow=GitFlowManager(repo, init_if_missing=False),
        out_dir=repo / ".squad" / "demands" / "CLI-80",
        builder=builder,
        run_build=True,
        targeted_tests=True,
    )
    assert exec_res.error_result is None and not exec_res.impediments
    # 1ª chamada: direcionada (-Dtest=ClienteControllerTest); 2ª chamada: regressão completa (None)
    assert len(builder.calls) == 2
    assert builder.calls[0] is not None and "ClienteControllerTest" in builder.calls[0]
    assert builder.calls[1] is None


def test_execute_dev_waves_flags_impediment_if_final_regression_fails(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig = (repo / rel_svc).read_text(encoding="utf-8")

    out1 = json.dumps({
        "task_id": "T1",
        "summary": "Ajuste service",
        "changes": [{"path": rel_svc, "action": "modify", "content": orig + "\n// t1\n"}],
    })
    story = RefinedStory(
        demand_key="CLI-81",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-81",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[DevTask(id="T1", title="Service", description="d", files_hint=[rel_svc], covers_criteria=["AC-1"])],
        qa_handoff={"scope": "s"},
    )
    builder = _RecordingBuilder([BuildResult(True, 0, "OK targeted"), BuildResult(False, 1, "[ERROR] OutroTeste falhou")])
    exec_res = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=_SeqLLM(out1),
        approver=AutoApprover(),
        branch_info=GitBranchInfo(enabled=False),
        gitflow=GitFlowManager(repo, init_if_missing=False),
        out_dir=repo / ".squad" / "demands" / "CLI-81",
        builder=builder,
        run_build=True,
        targeted_tests=True,
    )
    assert len(exec_res.impediments) == 1
    assert exec_res.impediments[0].origin_agent == "wave-regression"


def test_execute_dev_waves_runs_full_regression_after_subsequent_single_task_wave(tmp_path: Path):
    """Mesmo quando uma onda anterior paralela já rodou build integrado, uma onda posterior com 1 tarefa
    deve invalidar ran_full_regression e disparar a regressão integral ao final de todas as ondas."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    rel_ctrl = "src/main/java/com/example/clientes/controller/ClienteController.java"
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
    orig_ctrl = (repo / rel_ctrl).read_text(encoding="utf-8")

    out1 = json.dumps({
        "task_id": "T1",
        "summary": "Ajuste service",
        "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t1\n"}],
    })
    out2 = json.dumps({
        "task_id": "T2",
        "summary": "Ajuste controller",
        "changes": [{"path": rel_ctrl, "action": "modify", "content": orig_ctrl + "\n// t2\n"}],
    })
    out3 = json.dumps({
        "task_id": "T3",
        "summary": "Ajuste final service",
        "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t1\n// t3\n"}],
    })
    story = RefinedStory(
        demand_key="CLI-83",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-83",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[
            DevTask(id="T1", title="Service", description="d", files_hint=[rel_svc], covers_criteria=["AC-1"]),
            DevTask(id="T2", title="Controller", description="d", files_hint=[rel_ctrl], covers_criteria=["AC-1"]),
            DevTask(id="T3", title="Final", description="d", depends_on=["T1", "T2"], files_hint=[rel_svc], covers_criteria=["AC-1"]),
        ],
        qa_handoff={"scope": "s"},
    )
    # 5 chamadas: T1 (targeted), T2 (targeted), wave-1 integration (full=None), T3 (targeted), final regression (full=None)
    builder = _RecordingBuilder([
        BuildResult(True, 0, "OK T1"),
        BuildResult(True, 0, "OK T2"),
        BuildResult(True, 0, "OK wave1 integration"),
        BuildResult(True, 0, "OK T3"),
        BuildResult(False, 1, "[ERROR] RegressaoIntegracaoTest falhou"),
    ])
    exec_res = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=_SeqLLM(out1, out2, out3),
        approver=AutoApprover(),
        branch_info=GitBranchInfo(enabled=False),
        gitflow=GitFlowManager(repo, init_if_missing=False),
        out_dir=repo / ".squad" / "demands" / "CLI-83",
        builder=builder,
        run_build=True,
        targeted_tests=True,
    )
    assert len(builder.calls) == 5
    assert builder.calls[2] is None  # integração pós-onda 1 paralela
    assert builder.calls[4] is None  # regressão integral obrigatória pós-onda 2
    assert len(exec_res.impediments) == 1
    assert exec_res.impediments[0].origin_agent == "wave-regression"


def test_execute_dev_waves_runs_full_regression_on_resume_and_without_targeted_tests(tmp_path: Path):
    """Mesmo com targeted_tests=False ou retomada de checkpoint (resume=True), a regressão integral
    deve rodar ao final das ondas de Dev."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
    out_dir = repo / ".squad" / "demands" / "CLI-84"

    out1 = json.dumps({
        "task_id": "T1",
        "summary": "Ajuste service",
        "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t1\n"}],
    })
    story = RefinedStory(
        demand_key="CLI-84",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-84",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[DevTask(id="T1", title="Service", description="d", files_hint=[rel_svc], covers_criteria=["AC-1"])],
        qa_handoff={"scope": "s"},
    )
    # 1) targeted_tests=False -> roda build da tarefa + regressão integral final
    builder1 = _RecordingBuilder([BuildResult(True, 0, "OK task"), BuildResult(True, 0, "OK final")])
    exec1 = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=_SeqLLM(out1),
        approver=AutoApprover(),
        branch_info=GitBranchInfo(enabled=False),
        gitflow=GitFlowManager(repo, init_if_missing=False),
        out_dir=out_dir,
        builder=builder1,
        run_build=True,
        targeted_tests=False,
    )
    assert not exec1.impediments
    assert builder1.calls == [None, None]

    # 2) resume=True com T1 já no checkpoint -> ainda executa regressão integral final
    builder2 = _RecordingBuilder([BuildResult(False, 1, "[ERROR] ClienteInativarLoteQaIntegrationTest falhou")])
    exec2 = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=_SeqLLM(),
        approver=AutoApprover(),
        branch_info=GitBranchInfo(enabled=False),
        gitflow=GitFlowManager(repo, init_if_missing=False),
        out_dir=out_dir,
        builder=builder2,
        run_build=True,
        targeted_tests=True,
        resume=True,
    )
    assert builder2.calls == [None]
    assert len(exec2.impediments) == 1
    assert exec2.impediments[0].origin_agent == "wave-regression"


def test_validate_tech_design_warns_on_excessive_sequential_waves():
    story = RefinedStory(
        demand_key="CLI-82",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    seq_design = TechDesign(
        demand_key="CLI-82",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[
            DevTask(id="T1", title="DTO", description="d", covers_criteria=["AC-1"]),
            DevTask(id="T2", title="Service", description="d", depends_on=["T1"], covers_criteria=["AC-1"]),
            DevTask(id="T3", title="Controller", description="d", depends_on=["T2"], covers_criteria=["AC-1"]),
            DevTask(id="T4", title="Tests", description="d", depends_on=["T3"], covers_criteria=["AC-1"]),
        ],
        qa_handoff={"scope": "s"},
    )
    errs, warns = validate_tech_design(seq_design, story)
    assert errs == []
    assert any("100% sequenciais" in w for w in warns)

    cohesive_design = TechDesign(
        demand_key="CLI-82",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[
            DevTask(id="T1", title="DTO+Service", description="d", covers_criteria=["AC-1"]),
            DevTask(id="T2", title="Controller+Tests", description="d", depends_on=["T1"], covers_criteria=["AC-1"]),
        ],
        qa_handoff={"scope": "s"},
    )
    errs2, warns2 = validate_tech_design(cohesive_design, story)
    assert errs2 == []
    assert not any("100% sequenciais" in w for w in warns2)
