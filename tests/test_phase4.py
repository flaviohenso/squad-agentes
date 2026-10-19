from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.qa_explorer.agent import QAExplorerAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import (
    AcceptanceCriterion,
    POAcceptInput,
    QAExploreInput,
    QaHandoff,
    QAReport,
    QATestInput,
    RefinedStory,
    ScenarioResult,
    TechDesign,
    TestPlan,
    TestScenario,
)
from squad.workflow.qa_flow import run_qa_and_acceptance

EXAMPLE = Path(__file__).parent.parent / "examples" / "clientes-api"
READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses, self.calls = list(responses), []

    def complete(self, prompt, *, system=None, model=None):
        self.calls.append(prompt)
        return LLMResponse(text=self.responses.pop(0), input_tokens=40, output_tokens=15)


class FakeBuilder(BuildRunner):
    def __init__(self, *results: BuildResult):
        super().__init__()
        self.results = list(results)

    def run(self, repo: Path) -> BuildResult:
        return self.results.pop(0)


@pytest.fixture()
def repo(tmp_path):
    dst = tmp_path / "clientes-api"
    shutil.copytree(EXAMPLE, dst, ignore=shutil.ignore_patterns("target", ".squad"))
    return dst


def _story() -> RefinedStory:
    return RefinedStory(
        demand_key="CLI-10",
        summary="Filtro por e-mail",
        business_goal="Reduzir suporte",
        user_stories=[],
        acceptance_criteria=[AcceptanceCriterion(id="AC-1", given="g", when="w", then="t")],
    )


def _plan() -> TestPlan:
    return TestPlan(
        demand_key="CLI-10",
        exploration_summary="ok",
        scenarios=[
            TestScenario(
                id="SC-1",
                title="Busca exata",
                category="positive",
                covers_criteria=["AC-1"],
                given="g",
                when="w",
                then="t",
                request_example="GET /api/v1/clientes?email=a@b.com",
                expected_status=200,
            )
        ],
    )


def test_qa_explorer_runs_without_dev_code(repo):
    plan_json = _plan().model_dump_json()
    llm = FakeLLM(READY, PRESENT, plan_json)
    res = QAExplorerAgent(llm, AutoApprover(), repo=repo).run(
        QAExploreInput(demand_key="CLI-10", story=_story(), qa_handoff=QaHandoff(scope="filtro"))
    )
    assert res.status == Status.DONE and res.output.scenarios[0].id == "SC-1"


def test_qa_tester_blocks_if_pre_build_fails(repo):
    llm = FakeLLM()
    builder = FakeBuilder(BuildResult(False, 1, "[ERROR] test failure"))
    res = QATesterAgent(llm, AutoApprover(), repo=repo, builder=builder).run(
        QATestInput(demand_key="CLI-10", story=_story(), test_plan=_plan())
    )
    assert res.status == Status.BLOCKED and llm.calls == []
    assert "falharam antes do início do QA" in res.gaps[0]


def test_qa_tester_rejects_production_file_modification(repo):
    bad_report = QAReport(
        demand_key="CLI-10",
        verdict="approved",
        summary="s",
        scenario_results=[ScenarioResult(scenario_id="SC-1", status="passed", evidence="ok")],
        additional_test_changes=[{"path": "src/main/java/X.java", "action": "modify", "content": "x"}],
    ).model_dump_json()
    good_report = QAReport(
        demand_key="CLI-10",
        verdict="approved",
        summary="s",
        scenario_results=[ScenarioResult(scenario_id="SC-1", status="passed", evidence="ok")],
    ).model_dump_json()
    llm = FakeLLM(READY, PRESENT, bad_report, good_report)
    builder = FakeBuilder(BuildResult(True, 0, "OK"), BuildResult(True, 0, "OK"))
    res = QATesterAgent(llm, AutoApprover(), repo=repo, builder=builder).run(
        QATestInput(demand_key="CLI-10", story=_story(), test_plan=_plan())
    )
    assert res.status == Status.DONE and "src/test/" in llm.calls[-1]


def test_po_acceptor_blocks_when_qa_rejected_without_llm():
    rejected_qa = QAReport(
        demand_key="CLI-10",
        verdict="rejected",
        summary="falhou",
        scenario_results=[ScenarioResult(scenario_id="SC-1", status="failed", evidence="bug")],
    )
    llm = FakeLLM()
    res = POAcceptorAgent(llm, AutoApprover()).run(
        POAcceptInput(demand_key="CLI-10", story=_story(), qa_report=rejected_qa)
    )
    assert res.status == Status.BLOCKED and llm.calls == []


def test_full_qa_and_po_acceptance_flow(repo):
    plan_json = _plan().model_dump_json()
    qa_json = QAReport(
        demand_key="CLI-10",
        verdict="approved",
        summary="Tudo verde",
        scenario_results=[ScenarioResult(scenario_id="SC-1", status="passed", evidence="ClienteIntegrationTest")],
        criteria_covered=["AC-1"],
    ).model_dump_json()
    acc_json = json.dumps({
        "demand_key": "CLI-10",
        "decision": "accepted",
        "summary": "Aprovado pelo PO",
        "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1 passou"}],
        "release_notes": "Novo filtro ?email= no GET /api/v1/clientes",
    })
    llm = FakeLLM(READY, PRESENT, plan_json, READY, PRESENT, qa_json, READY, PRESENT, acc_json)
    design = TechDesign(
        demand_key="CLI-10",
        summary="s",
        approach="a",
        components=[],
        tasks=[{"id": "T1", "title": "t", "description": "d"}],
        qa_handoff=QaHandoff(scope="filtro"),
    )
    flow = run_qa_and_acceptance(_story(), design, repo, llm, AutoApprover(), run_build=False)
    assert flow.status == "done" and flow.po_acceptance.decision == "accepted"
    out = repo / ".squad" / "demands" / "CLI-10"
    assert (out / "04_test_plan.json").exists()
    assert (out / "05_qa_report.json").exists()
    assert (out / "06_po_acceptance.json").exists()
