"""Fluxo de QA e aceite do PO (Fase 4): QA Explorer → QA Tester → PO Acceptor."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.qa_explorer.agent import QAExplorerAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver
from squad.core.events import QA_ONLY_WEIGHTS, ProgressTracker
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.models import (
    DevOutput,
    POAcceptance,
    POAcceptInput,
    QAExploreInput,
    QAReport,
    QATestInput,
    RefinedStory,
    TechDesign,
    TestPlan,
)
from squad.workflow.report import generate_po_acceptance_report


class QAFlowResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agent>:<status>"
    stopped_at: str | None = None
    test_plan: TestPlan | None = None
    qa_report: QAReport | None = None
    po_acceptance: POAcceptance | None = None
    gaps: list[str] = []
    artifacts: list[str] = []
    usage: Usage = Usage()


def _save(out: Path, name: str, obj: BaseModel | dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    data = obj.model_dump_json(indent=2) if isinstance(obj, BaseModel) else json.dumps(obj, indent=2, ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    return str(path)


def run_qa_exploration(
    story: RefinedStory,
    design: TechDesign,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    out_dir: Path | None = None,
    tracker: ProgressTracker | None = None,
) -> AgentResult[TestPlan]:
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / design.demand_key
    explorer = QAExplorerAgent(llm, approver, repo=repo, tracker=tracker)
    inp = QAExploreInput(
        demand_key=design.demand_key,
        story=story,
        api_contract=design.api_contract,
        qa_handoff=design.qa_handoff,
    )
    res = explorer.run(inp)
    if res.status == Status.DONE and res.output is not None:
        _save(out, "04_test_plan.json", res.output)
    else:
        _save(out, f"04_qa-explorer_{res.status.value}.json", res)
    return res


def run_qa_and_acceptance(
    story: RefinedStory,
    design: TechDesign,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    dev_outputs: list[DevOutput] | None = None,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    out_dir: Path | None = None,
    tracker: ProgressTracker | None = None,
) -> QAFlowResult:
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / design.demand_key
    flow = QAFlowResult(demand_key=design.demand_key, status="done")
    active_tracker = tracker or ProgressTracker(
        demand_key=design.demand_key,
        demand_title=story.summary,
        repo_name=repo.name,
        status_file=out / "live_status.json",
        stage_weights=QA_ONLY_WEIGHTS,
    )
    if active_tracker.status_file is None:
        active_tracker.status_file = out / "live_status.json"

    def account(r: AgentResult) -> None:
        flow.usage.input_tokens += r.usage.input_tokens
        flow.usage.output_tokens += r.usage.output_tokens
        flow.usage.cost_usd += r.usage.cost_usd

    plan_path = out / "04_test_plan.json"
    if plan_path.exists():
        flow.test_plan = TestPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
        flow.artifacts.append(str(plan_path))
        active_tracker.set_pipeline_stage("qa-explorer", "resumed")
        active_tracker.update_agent("qa-explorer", status="resumed", phase="Retomado do checkpoint", percent=100)
    else:
        active_tracker.set_pipeline_stage("qa-explorer", "running")
        exp = run_qa_exploration(story, design, repo, llm, approver, out_dir=out, tracker=active_tracker)
        account(exp)
        if exp.status != Status.DONE or exp.output is None:
            flow.status = f"{exp.agent}:{exp.status.value}"
            flow.stopped_at = exp.agent
            flow.gaps = exp.gaps or ([exp.feedback] if exp.feedback else [])
            active_tracker.set_pipeline_stage("qa-explorer", exp.status.value)
            active_tracker.finish_workflow(False, flow.status)
            return flow
        flow.test_plan = exp.output
        flow.artifacts.append(str(plan_path))
        active_tracker.set_pipeline_stage("qa-explorer", "done")

    if dev_outputs is None:
        dev_outputs = [
            DevOutput.model_validate_json(p.read_text(encoding="utf-8"))
            for p in sorted(out.glob("03_dev-task-*.json"))
            if not p.name.endswith(("_blocked.json", "_failed.json", "_rejected.json", "_impeded.json"))
        ]

    active_tracker.set_pipeline_stage("qa-tester", "running")
    tester = QATesterAgent(llm, approver, repo=repo, builder=builder, run_build=run_build, tracker=active_tracker)
    qa_res = tester.run(
        QATestInput(
            demand_key=design.demand_key,
            story=story,
            test_plan=flow.test_plan,
            dev_outputs=dev_outputs,
        )
    )
    account(qa_res)
    if qa_res.status != Status.DONE or qa_res.output is None:
        flow.status = f"{qa_res.agent}:{qa_res.status.value}"
        flow.stopped_at = qa_res.agent
        flow.gaps = qa_res.gaps or ([qa_res.feedback] if qa_res.feedback else [])
        flow.artifacts.append(_save(out, f"05_qa-tester_{qa_res.status.value}.json", qa_res))
        active_tracker.set_pipeline_stage("qa-tester", qa_res.status.value)
        active_tracker.finish_workflow(False, flow.status)
        return flow

    flow.qa_report = qa_res.output
    flow.artifacts.append(_save(out, "05_qa_report.json", flow.qa_report))
    active_tracker.set_pipeline_stage("qa-tester", "done" if flow.qa_report.verdict == "approved" else "failed")

    active_tracker.set_pipeline_stage("po-acceptor", "running")
    po_acc = POAcceptorAgent(llm, approver, tracker=active_tracker)
    acc_res = po_acc.run(
        POAcceptInput(
            demand_key=design.demand_key,
            story=story,
            qa_report=flow.qa_report,
            api_contract=design.api_contract,
            breaking_changes=design.breaking_changes,
            assumptions_resolution=design.assumptions_resolution,
        )
    )
    account(acc_res)
    if acc_res.status != Status.DONE or acc_res.output is None:
        flow.status = f"{acc_res.agent}:{acc_res.status.value}"
        flow.stopped_at = acc_res.agent
        flow.gaps = acc_res.gaps or ([acc_res.feedback] if acc_res.feedback else [])
        flow.artifacts.append(_save(out, f"06_po-acceptor_{acc_res.status.value}.json", acc_res))
        active_tracker.set_pipeline_stage("po-acceptor", acc_res.status.value)
        active_tracker.finish_workflow(False, flow.status)
        return flow

    flow.po_acceptance = acc_res.output
    flow.artifacts.append(_save(out, "06_po_acceptance.json", flow.po_acceptance))
    flow.artifacts.append(
        str(generate_po_acceptance_report(repo, design.demand_key, flow.po_acceptance, story=story, design=design, qa_report=flow.qa_report))
    )
    if flow.po_acceptance.decision != "accepted":
        flow.status = "po-acceptor:rejected_delivery"
        flow.stopped_at = "po-acceptor"
        flow.gaps = flow.po_acceptance.rejection_reasons
        active_tracker.set_pipeline_stage("po-acceptor", "rejected")
        active_tracker.finish_workflow(False, flow.status)
        return flow
    active_tracker.set_pipeline_stage("po-acceptor", "done")
    active_tracker.finish_workflow(True)
    return flow
