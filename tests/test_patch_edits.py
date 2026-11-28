"""Testes para edição por patch/search-replace (`TextEdit`), rollback e materialização no DevAgent/QATester."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from squad.agents.dev.agent import DevAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner, PatchApplyError, apply_changes, apply_changes_materialized
from squad.models import (
    AcceptanceCriterion,
    DevInput,
    DevOutput,
    DevTask,
    FileChange,
    POAcceptance,
    QAReport,
    QATestInput,
    RefinedStory,
    TechDesign,
    TestPlan,
    TestScenario,
    TextEdit,
)
from squad.rag.curator import curate_demand_knowledge
from squad.workflow.report import compute_file_diffs

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses = list(responses)
        self.calls: list[str] = []

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        self.calls.append(prompt)
        return LLMResponse(text=self.responses.pop(0), input_tokens=40, output_tokens=20)


class FakeBuilder(BuildRunner):
    def __init__(self, *results: BuildResult):
        super().__init__()
        self.results = list(results)
        self.runs = 0

    def run(self, repo: Path) -> BuildResult:
        self.runs += 1
        return self.results.pop(0)


def test_file_change_payload_validation():
    with pytest.raises(ValidationError):
        FileChange(path="a.java", action="create", content="")
    with pytest.raises(ValidationError):
        FileChange(path="a.java", action="modify", content="", edits=[])
    with pytest.raises(ValidationError):
        FileChange(path="a.java", action="delete", content="oops")

    fc_edits = FileChange(
        path="a.java",
        action="modify",
        edits=[TextEdit(search="old line", replace="new line")],
    )
    assert fc_edits.content == "" and len(fc_edits.edits) == 1
    fc_del = FileChange(path="a.java", action="delete")
    assert fc_del.action == "delete"


def test_apply_changes_materialized_multiple_edits_crlf_and_idempotency(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "Service.java"
    target.write_bytes(
        b"public class Service {\r\n    public int a() {\r\n        return 1;\r\n    }\r\n    public int b() {\r\n        return 2;\r\n    }\r\n}\r\n"
    )

    ch = FileChange(
        path="Service.java",
        action="modify",
        edits=[
            TextEdit(search="    public int a() {\n        return 1;\n    }", replace="    public int a() {\n        return 10;\n    }"),
            TextEdit(search="    public int b() {\n        return 2;\n    }", replace="    public int b() {\n        return 20;\n    }"),
        ],
    )
    materialized = apply_changes_materialized(repo, [ch])
    raw_after = target.read_bytes()
    assert b"\r\n" in raw_after
    assert b"return 10;" in raw_after and b"return 20;" in raw_after
    assert "return 10;" in materialized[0].content and "return 20;" in materialized[0].content

    # Reaplicação idempotente com o FileChange já materializado não falha mesmo com o arquivo já editado
    apply_changes(repo, materialized)
    assert target.read_bytes() == raw_after


def test_apply_changes_tolerant_unified_diff_patch(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "Demo.java"
    target.write_text("class Demo {\n    int x = 1;\n    int y = 2;\n}\n", encoding="utf-8")

    # Números de linha no @@ propositalmente incorretos; matcher pelo contexto deve aplicar normalmente
    patch = (
        "--- a/Demo.java\n"
        "+++ b/Demo.java\n"
        "@@ -99,3 +99,4 @@\n"
        " class Demo {\n"
        "-    int x = 1;\n"
        "+    int x = 42;\n"
        "+    int z = 3;\n"
        "     int y = 2;\n"
    )
    materialized = apply_changes_materialized(repo, [FileChange(path="Demo.java", action="modify", patch=patch)])
    expected = "class Demo {\n    int x = 42;\n    int z = 3;\n    int y = 2;\n}\n"
    assert target.read_text(encoding="utf-8") == expected
    assert materialized[0].content == expected


def test_apply_changes_errors_are_atomic_and_diagnose(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    f1 = repo / "One.java"
    f2 = repo / "Two.java"
    f1.write_text("class One { int v = 1; }\n", encoding="utf-8")
    f2.write_text("class Two {\n  void dup() {}\n  void dup() {}\n}\n", encoding="utf-8")

    # 1º edit é válido, 2º falha (ambíguo) -> NENHUM arquivo deve ser alterado (atômico)
    with pytest.raises(PatchApplyError, match="ambíguo"):
        apply_changes_materialized(
            repo,
            [
                FileChange(path="One.java", action="modify", edits=[TextEdit(search="int v = 1;", replace="int v = 9;")]),
                FileChange(path="Two.java", action="modify", edits=[TextEdit(search="  void dup() {}", replace="  void x() {}")]),
            ],
        )
    assert f1.read_text(encoding="utf-8") == "class One { int v = 1; }\n"

    # Trecho ausente fornece dica de linha próxima
    with pytest.raises(PatchApplyError, match="Trecho mais próximo"):
        apply_changes_materialized(
            repo,
            [FileChange(path="One.java", action="modify", edits=[TextEdit(search="class One { int v = 999; }", replace="x")])],
        )


def test_dev_agent_uses_edits_recovers_from_patch_error_and_integrates_report_git_curator(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = GitFlowManager(repo, init_if_missing=True)
    gf.ensure_repo()
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(repo)).returncode != 0:
        subprocess.run(["git", "commit", "-m", "chore: seed"], cwd=str(repo), check=True)
    subprocess.run(["git", "checkout", "-b", "feature/CLI-99-patch"], cwd=str(repo), check=True)

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    bad_edit = json.dumps({
        "task_id": "TASK-1",
        "summary": "tentativa 1 erro search",
        "changes": [
            {
                "path": rel_repo,
                "action": "modify",
                "edits": [{"search": "long countByInexistente();", "replace": "long countByAtivo(boolean ativo);"}],
            }
        ],
    })
    good_edit = json.dumps({
        "task_id": "TASK-1",
        "summary": "adicionado countByAtivo via patch",
        "changes": [
            {
                "path": rel_repo,
                "action": "modify",
                "edits": [
                    {
                        "search": "    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);\n}",
                        "replace": "    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);\n    long countByAtivo(boolean ativo);\n}",
                    }
                ],
            }
        ],
    })

    llm = FakeLLM(READY, bad_edit, good_edit)
    builder = FakeBuilder(BuildResult(True, 0, "BUILD SUCCESS"))
    dev = DevAgent(llm, AutoApprover(), repo=repo, builder=builder)
    inp = DevInput(
        demand_key="CLI-99",
        task=DevTask(
            id="TASK-1",
            title="Adicionar countByAtivo",
            description="Adicionar método em ClienteRepository",
            layer="repository",
            files_hint=[rel_repo],
            covers_criteria=["AC-1"],
        ),
        design_summary="Contagem",
        approach="JPA",
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
        branch_name="feature/CLI-99-patch",
    )
    res = dev.run(inp)
    assert res.status == Status.DONE
    assert builder.runs == 1  # tentativa 1 nem acionou Maven pois patch falhou antes
    assert "não encontrado" in llm.calls[-1]
    assert "long countByAtivo(boolean ativo);" in (repo / rel_repo).read_text(encoding="utf-8")

    # Materialização garantiu content completo + preservação dos edits
    dev_out: DevOutput = res.output
    assert "long countByAtivo(boolean ativo);" in dev_out.changes[0].content
    assert len(dev_out.changes[0].edits) == 1

    # Compatibilidade total com report.py e curator.py
    diffs = compute_file_diffs(repo, "CLI-99", [dev_out])
    assert diffs and diffs[0].added >= 1
    story = RefinedStory(
        demand_key="CLI-99", summary="s", business_goal="g", user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-99", summary="ds", approach="ap", components=[],
        tasks=[inp.task], qa_handoff={"scope": "s"},
    )
    rec = curate_demand_knowledge(
        repo, story, design, [dev_out],
        QAReport(demand_key="CLI-99", verdict="approved", summary="ok", scenario_results=[{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}]),
        POAcceptance(demand_key="CLI-99", decision="accepted", summary="ok", criteria_evaluation=[{"criterion_id": "AC-1", "met": True, "evidence": "ok"}]),
    )
    assert rec.demand_key == "CLI-99"


def test_dev_agent_edits_rollback_on_maven_failure(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    bad_java_edit = json.dumps({
        "task_id": "TASK-1",
        "summary": "syntax error",
        "changes": [{
            "path": rel_repo,
            "action": "modify",
            "edits": [{"search": "    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);\n}", "replace": "    Page<Cliente> erro_sintaxe\n}"}],
        }],
    })
    good_java_edit = json.dumps({
        "task_id": "TASK-1",
        "summary": "ok",
        "changes": [{
            "path": rel_repo,
            "action": "modify",
            "edits": [{"search": "    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);\n}", "replace": "    Page<Cliente> findByNomeContainingIgnoreCase(String nome, Pageable pageable);\n    long countByAtivo(boolean ativo);\n}"}],
        }],
    })
    llm = FakeLLM(READY, bad_java_edit, good_java_edit)
    builder = FakeBuilder(BuildResult(False, 1, "[ERROR] ';' expected"), BuildResult(True, 0, "BUILD SUCCESS"))
    res = DevAgent(llm, AutoApprover(), repo=repo, builder=builder).run(
        DevInput(
            demand_key="CLI-100",
            task=DevTask(id="TASK-1", title="Repo", description="d", files_hint=[rel_repo], covers_criteria=["AC-1"]),
            design_summary="d",
            approach="a",
            acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
        )
    )
    assert res.status == Status.DONE and builder.runs == 2
    assert "DIFF DA TENTATIVA ANTERIOR" in llm.calls[-1]
    assert "countByAtivo" in (repo / rel_repo).read_text(encoding="utf-8")


def test_qa_tester_supports_edits_in_additional_test_changes(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    test_rel = "src/test/java/com/example/clientes/SmokeTest.java"
    test_file = repo / test_rel
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("class SmokeTest {\n    void base() {}\n}\n", encoding="utf-8")

    qa_out = json.dumps({
        "demand_key": "CLI-101",
        "verdict": "approved",
        "summary": "ok",
        "build_passed": True,
        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "SmokeTest"}],
        "additional_test_changes": [
            {
                "path": test_rel,
                "action": "modify",
                "edits": [{"search": "    void base() {}\n}", "replace": "    void base() {}\n    void extraQa() {}\n}"}],
            }
        ],
    })
    llm = FakeLLM(READY, json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]}), qa_out)
    builder = FakeBuilder(BuildResult(True, 0, "OK"), BuildResult(True, 0, "OK"), BuildResult(True, 0, "OK"))
    res = QATesterAgent(llm, AutoApprover(), repo=repo, builder=builder).run(
        QATestInput(
            demand_key="CLI-101",
            story=RefinedStory(demand_key="CLI-101", summary="s", business_goal="g", user_stories=[], acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")]),
            test_plan=TestPlan(demand_key="CLI-101", exploration_summary="ok", scenarios=[TestScenario(id="SC-1", title="t", given="g", when="w", then="t")]),
            dev_outputs=[],
        )
    )
    assert res.status == Status.DONE
    assert "void extraQa()" in test_file.read_text(encoding="utf-8")
    assert "void extraQa()" in res.output.additional_test_changes[0].content
