from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from squad.agents.dev.agent import DevAgent
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner, apply_changes, restore_snapshot, snapshot_files
from squad.models import AcceptanceCriterion, DevInput, DevTask, FileChange, RefinedStory, TechDesign
from squad.workflow.development import run_development, topological_waves

EXAMPLE = Path(__file__).parent.parent / "examples" / "clientes-api"
READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses, self.calls = list(responses), []

    def complete(self, prompt, *, system=None, model=None):
        self.calls.append(prompt)
        return LLMResponse(text=self.responses.pop(0), input_tokens=50, output_tokens=20)


class FakeBuilder(BuildRunner):
    def __init__(self, *results: BuildResult):
        super().__init__()
        self.results = list(results)
        self.runs = 0

    def run(self, repo: Path) -> BuildResult:
        self.runs += 1
        return self.results.pop(0)


@pytest.fixture()
def repo(tmp_path):
    dst = tmp_path / "clientes-api"
    shutil.copytree(EXAMPLE, dst, ignore=shutil.ignore_patterns("target", ".squad"))
    return dst


def _sample_dev_input() -> DevInput:
    return DevInput(
        demand_key="CLI-10",
        task=DevTask(
            id="TASK-1",
            title="Adicionar findByEmailIgnoreCase no ClienteRepository",
            description="Adicionar método derivado no repositório",
            layer="repository",
            files_hint=["src/main/java/com/example/clientes/repository/ClienteRepository.java"],
            covers_criteria=["AC-1"],
        ),
        design_summary="Filtro por e-mail",
        approach="Spring Data JPA",
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )


def test_topological_waves_orders_by_dependencies():
    t1 = DevTask(id="T1", title="1", description="d", depends_on=[])
    t2 = DevTask(id="T2", title="2", description="d", depends_on=["T1"])
    t3 = DevTask(id="T3", title="3", description="d", depends_on=[])
    waves = topological_waves([t2, t1, t3])
    assert [[t.id for t in w] for w in waves] == [["T1", "T3"], ["T2"]]


def test_snapshot_and_restore_rolls_back_created_and_modified_files(repo):
    rel_existing = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    rel_new = "src/main/java/com/example/clientes/dto/TempDto.java"
    original = (repo / rel_existing).read_text()
    snap = snapshot_files(repo, [rel_existing, rel_new])
    apply_changes(
        repo,
        [
            FileChange(path=rel_existing, action="modify", content="// quebrado"),
            FileChange(path=rel_new, action="create", content="package x;"),
        ],
    )
    assert (repo / rel_existing).read_text() == "// quebrado" and (repo / rel_new).exists()
    restore_snapshot(repo, snap)
    assert (repo / rel_existing).read_text() == original and not (repo / rel_new).exists()


def test_path_traversal_is_rejected(repo):
    with pytest.raises(ValueError, match="fora do repositório"):
        apply_changes(repo, [FileChange(path="../fora.txt", action="create", content="x")])


def test_dev_agent_gather_context_includes_full_target_file(repo):
    inp = _sample_dev_input()
    agent = DevAgent(FakeLLM(), AutoApprover(), repo=repo, run_build=False)
    ctx = agent.gather_context(inp)
    assert "// FILE: src/main/java/com/example/clientes/repository/ClienteRepository.java" in ctx
    assert "public interface ClienteRepository" in ctx


def test_dev_agent_retries_when_build_fails_and_rolls_back_on_final_failure(repo):
    rel = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    original = (repo / rel).read_text()
    bad_out = json.dumps({"task_id": "TASK-1", "summary": "bad", "changes": [{"path": rel, "action": "modify", "content": "bad"}]})
    good_out = json.dumps({"task_id": "TASK-1", "summary": "ok", "changes": [{"path": rel, "action": "modify", "content": original + "\n// ok\n"}]})
    llm = FakeLLM(READY, PRESENT, bad_out, good_out)
    builder = FakeBuilder(BuildResult(False, 1, "[ERROR] compilation error"), BuildResult(True, 0, "BUILD SUCCESS"))
    res = DevAgent(llm, AutoApprover(), repo=repo, builder=builder).run(_sample_dev_input())
    assert res.status == Status.DONE and builder.runs == 2
    assert "[ERROR] compilation error" in llm.calls[-1]
    assert (repo / rel).read_text().endswith("// ok\n")


def test_dev_agent_restores_repo_when_all_retries_fail(repo):
    rel = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    original = (repo / rel).read_text()
    bad_out = json.dumps({"task_id": "TASK-1", "summary": "bad", "changes": [{"path": rel, "action": "modify", "content": "quebrado"}]})
    llm = FakeLLM(READY, PRESENT, bad_out, bad_out, bad_out)
    builder = FakeBuilder(BuildResult(False, 1, "[ERROR] 1"), BuildResult(False, 1, "[ERROR] 2"), BuildResult(False, 1, "[ERROR] 3"))
    res = DevAgent(llm, AutoApprover(), repo=repo, builder=builder).run(_sample_dev_input())
    assert res.status == Status.FAILED and (repo / rel).read_text() == original


def test_run_development_pipeline_executes_tasks_in_order(repo):
    rel = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    original = (repo / rel).read_text()
    out1 = json.dumps({"task_id": "T1", "summary": "s1", "changes": [{"path": rel, "action": "modify", "content": original + "\n// t1\n"}]})
    out2 = json.dumps({"task_id": "T2", "summary": "s2", "changes": [{"path": rel, "action": "modify", "content": original + "\n// t1\n// t2\n"}]})
    llm = FakeLLM(READY, PRESENT, out1, READY, PRESENT, out2)
    builder = FakeBuilder(BuildResult(True, 0, "OK"), BuildResult(True, 0, "OK"))
    story = RefinedStory(
        demand_key="CLI-10",
        summary="s",
        business_goal="g",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )
    design = TechDesign(
        demand_key="CLI-10",
        summary="ds",
        approach="ap",
        components=[],
        tasks=[
            DevTask(id="T2", title="t2", description="d2", depends_on=["T1"], covers_criteria=["AC-1"]),
            DevTask(id="T1", title="t1", description="d1", depends_on=[], covers_criteria=["AC-1"]),
        ],
        qa_handoff={"scope": "sc"},
    )
    res = run_development(story, design, repo, llm, AutoApprover(), builder=builder)
    assert res.status == "done" and res.completed_tasks == ["T1", "T2"]
    assert (repo / rel).read_text().endswith("// t2\n")
