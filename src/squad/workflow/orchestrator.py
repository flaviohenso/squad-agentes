"""Orquestrador ponta a ponta da Squad (Fases 5 e 6):
PO (Refinamento) → Tech Lead → [Devs ‖ QA Explorer] → QA Tester → (Loop de correção de Bugs → Devs) → PO (Aceite Final) → Aprendizado RAG (L2/L4/L5).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from pydantic import BaseModel

from squad.agents.dev.agent import DevAgent
from squad.agents.po.agent import POAgent
from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.qa_explorer.agent import QAExplorerAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.agents.techlead.agent import TechLeadAgent
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.models import (
    BugReport,
    Demand,
    DevInput,
    DevOutput,
    DevTask,
    POAcceptance,
    POAcceptInput,
    QAExploreInput,
    QAReport,
    QATestInput,
    RefinedStory,
    TechDesign,
    TechLeadInput,
    TestPlan,
)
from squad.rag.curator import curate_demand_knowledge
import time
from squad.workflow.development import topological_waves
from squad.workflow.report import StepExecutionRecord, generate_delivery_report


class SquadWorkflowResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agent>:<status>"
    stopped_at: str | None = None
    qa_dev_cycles: int = 0
    po_tl_cycles: int = 0
    git_strategy: str = ""
    base_branch: str = ""
    branch_name: str = ""
    pr_url: str = ""
    learned_kb_path: str | None = None
    report_path: str | None = None
    gaps: list[str] = []
    artifacts: list[str] = []
    steps: list[StepExecutionRecord] = []
    usage: Usage = Usage()


def _save(out: Path, name: str, obj: BaseModel | dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    data = obj.model_dump_json(indent=2) if isinstance(obj, BaseModel) else json.dumps(obj, indent=2, ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    return str(path)


def _bugfix_task_from_bugs(bugs: list[BugReport], cycle: int, all_criteria_ids: list[str]) -> DevTask:
    desc_lines = [f"- [{b.id} | {b.severity}] {b.title}: Esperado={b.expected} | Atual={b.actual} (Reprodução: {b.steps_to_reproduce})" for b in bugs]
    hints = [b.file_hint for b in bugs if b.file_hint]
    return DevTask(
        id=f"BUGFIX-{cycle}",
        title=f"Correção de bugs apontados pelo QA (ciclo {cycle})",
        description="Corrigir os seguintes defeitos reportados pelo QA:\n" + "\n".join(desc_lines),
        layer="other",
        depends_on=[],
        parallelizable=False,
        covers_criteria=all_criteria_ids,
        files_hint=hints,
    )


def run_squad_workflow(
    demand: Demand,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    resume: bool = True,
    max_qa_loops: int = 3,
    parallel_explore_and_dev: bool = False,
    on_Complete_hook: Callable[[SquadWorkflowResult], None] | None = None,
    out_dir: Path | None = None,
    gitflow: GitFlowManager | None = None,
) -> SquadWorkflowResult:
    """Executa o grafo completo da Squad com checkpoints em disco e loop QA↔Dev."""
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / demand.key
    wf = SquadWorkflowResult(demand_key=demand.key, status="done")
    wf.artifacts.append(_save(out, "00_demand.json", demand))

    def account(r: AgentResult) -> None:
        wf.usage.input_tokens += r.usage.input_tokens
        wf.usage.output_tokens += r.usage.output_tokens
        wf.usage.cost_usd += r.usage.cost_usd

    def finalize_report() -> None:
        try:
            rep = generate_delivery_report(repo, wf)
            wf.report_path = str(rep)
            if wf.report_path not in wf.artifacts:
                wf.artifacts.append(wf.report_path)
        except Exception:
            pass
        _save(out, "workflow_status.json", wf)

    def fail(r: AgentResult, artifact_name: str, role: str = "") -> SquadWorkflowResult:
        wf.status = f"{r.agent}:{r.status.value}"
        wf.stopped_at = r.agent
        wf.gaps = r.gaps or ([r.feedback] if r.feedback else [])
        art = _save(out, artifact_name, r)
        wf.artifacts.append(art)
        if not any(s.agent == r.agent and s.status in ("failed", "blocked", "rejected") for s in wf.steps):
            wf.steps.append(
                StepExecutionRecord(
                    agent=r.agent,
                    role=role or r.agent,
                    status=r.status.value,
                    summary=f"Interrompido ({r.status.value})",
                    input_tokens=r.usage.input_tokens,
                    output_tokens=r.usage.output_tokens,
                    artifact=art,
                    errors=wf.gaps,
                )
            )
        finalize_report()
        return wf

    # 1. PO Refinamento
    story_file = out / "01_refined_story.json"
    if resume and story_file.exists():
        story = RefinedStory.model_validate_json(story_file.read_text(encoding="utf-8"))
        wf.artifacts.append(str(story_file))
        wf.steps.append(
            StepExecutionRecord(
                agent="po",
                role="Product Owner (Refinamento)",
                status="resumed",
                summary=f"Retomado do checkpoint ({len(story.acceptance_criteria)} critérios Gherkin).",
                artifact=str(story_file),
            )
        )
    else:
        t0 = time.perf_counter()
        po_res = POAgent(llm, approver).run(demand)
        dt = time.perf_counter() - t0
        account(po_res)
        if po_res.status != Status.DONE or po_res.output is None:
            wf.steps.append(
                StepExecutionRecord(
                    agent=po_res.agent,
                    role="Product Owner (Refinamento)",
                    status=po_res.status.value,
                    summary="Falha/bloqueio no refinamento da demanda.",
                    duration_seconds=dt,
                    input_tokens=po_res.usage.input_tokens,
                    output_tokens=po_res.usage.output_tokens,
                    errors=po_res.gaps or ([po_res.feedback] if po_res.feedback else []),
                )
            )
            return fail(po_res, f"01_{po_res.agent}_{po_res.status.value}.json", "Product Owner (Refinamento)")
        story = po_res.output
        art = _save(out, "01_refined_story.json", story)
        wf.artifacts.append(art)
        wf.steps.append(
            StepExecutionRecord(
                agent=po_res.agent,
                role="Product Owner (Refinamento)",
                status="done",
                summary=f"{len(story.acceptance_criteria)} critérios de aceite Gherkin e {len(story.business_rules)} regras de negócio.",
                duration_seconds=dt,
                input_tokens=po_res.usage.input_tokens,
                output_tokens=po_res.usage.output_tokens,
                artifact=art,
            )
        )

    # 2. Tech Lead (Desenho Técnico)
    design_file = out / "02_tech_design.json"
    if resume and design_file.exists():
        design = TechDesign.model_validate_json(design_file.read_text(encoding="utf-8"))
        wf.artifacts.append(str(design_file))
        wf.steps.append(
            StepExecutionRecord(
                agent="tech-lead",
                role="Tech Lead (Arquitetura)",
                status="resumed",
                summary=f"Retomado do checkpoint ({len(design.tasks)} tarefas, {len(design.api_contract)} endpoints).",
                artifact=str(design_file),
            )
        )
    else:
        t0 = time.perf_counter()
        tl_res = TechLeadAgent(llm, approver, repo=repo).run(TechLeadInput(story=story, priority=demand.priority))
        dt = time.perf_counter() - t0
        account(tl_res)
        if tl_res.status != Status.DONE or tl_res.output is None:
            wf.steps.append(
                StepExecutionRecord(
                    agent=tl_res.agent,
                    role="Tech Lead (Arquitetura)",
                    status=tl_res.status.value,
                    summary="Falha/bloqueio na elaboração do TechDesign.",
                    duration_seconds=dt,
                    input_tokens=tl_res.usage.input_tokens,
                    output_tokens=tl_res.usage.output_tokens,
                    errors=tl_res.gaps or ([tl_res.feedback] if tl_res.feedback else []),
                )
            )
            return fail(tl_res, f"02_{tl_res.agent}_{tl_res.status.value}.json", "Tech Lead (Arquitetura)")
        design = tl_res.output
        art = _save(out, "02_tech_design.json", design)
        wf.artifacts.append(art)
        wf.steps.append(
            StepExecutionRecord(
                agent=tl_res.agent,
                role="Tech Lead (Arquitetura)",
                status="done",
                summary=f"{len(design.api_contract)} endpoint(s) no contrato, {len(design.tasks)} tarefas de Dev e {len(design.adrs)} ADR(s).",
                duration_seconds=dt,
                input_tokens=tl_res.usage.input_tokens,
                output_tokens=tl_res.usage.output_tokens,
                artifact=art,
            )
        )

    # Preparação de Git Flow / Trunk-Based antes da execução dos Devs
    gf = gitflow or GitFlowManager(repo)
    branch_info = gf.prepare_demand_branch(demand, approver)
    if branch_info.enabled:
        wf.git_strategy = branch_info.strategy
        wf.base_branch = branch_info.base_branch
        wf.branch_name = branch_info.branch_name

    # 3. Fan-out: Devs (por tarefa) ‖ QA Explorer (elaboração de cenários)
    ac_by_id = {ac.id: ac for ac in story.acceptance_criteria}
    dev_outputs: list[DevOutput] = []

    def _run_qa_explorer_branch() -> tuple[AgentResult[TestPlan], float, bool]:
        plan_file = out / "04_test_plan.json"
        if resume and plan_file.exists():
            plan = TestPlan.model_validate_json(plan_file.read_text(encoding="utf-8"))
            return AgentResult(agent="qa-explorer", status=Status.DONE, output=plan), 0.0, True
        t0 = time.perf_counter()
        exp = QAExplorerAgent(llm, approver, repo=repo)
        res_exp = exp.run(
            QAExploreInput(
                demand_key=design.demand_key,
                story=story,
                api_contract=design.api_contract,
                qa_handoff=design.qa_handoff,
            )
        )
        return res_exp, time.perf_counter() - t0, False

    def _run_devs_branch() -> tuple[list[DevOutput], AgentResult | None, list[StepExecutionRecord]]:
        outputs: list[DevOutput] = []
        dev_steps: list[StepExecutionRecord] = []
        for wave in topological_waves(design.tasks):
            for t in wave:
                agent_name = f"dev-{t.id.lower()}"
                t_file = out / f"03_{agent_name}.json"
                if resume and t_file.exists():
                    loaded_dev = DevOutput.model_validate_json(t_file.read_text(encoding="utf-8"))
                    if gf.ensure_task_committed(
                        demand_key=design.demand_key,
                        task_id=t.id,
                        task_title=t.title,
                        dev_output=loaded_dev,
                        branch_name=branch_info.branch_name,
                    ):
                        _save(out, f"03_{agent_name}.json", loaded_dev)
                    outputs.append(loaded_dev)
                    commit_info = f" | commit `{loaded_dev.commit_hash}`" if loaded_dev.commit_hash else ""
                    dev_steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({t.id})",
                            status="resumed",
                            summary=f"Retomado do checkpoint: {t.title} ({len(loaded_dev.changes)} arquivo(s)){commit_info}.",
                            artifact=str(t_file),
                        )
                    )
                    continue
                t0 = time.perf_counter()
                dev = DevAgent(llm, approver, repo=repo, builder=builder, run_build=run_build, gitflow=gf)
                dev.config.name = agent_name
                covered = [ac_by_id[cid] for cid in t.covers_criteria if cid in ac_by_id] or story.acceptance_criteria
                r = dev.run(
                    DevInput(
                        demand_key=design.demand_key,
                        task=t,
                        design_summary=design.summary,
                        approach=design.approach,
                        api_contract=design.api_contract,
                        acceptance_criteria=covered,
                        branch_name=branch_info.branch_name,
                    )
                )
                dt = time.perf_counter() - t0
                account(r)
                if r.status != Status.DONE or r.output is None:
                    dev_steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({t.id})",
                            status=r.status.value,
                            summary=f"Falha ao implementar {t.id}: {t.title}",
                            duration_seconds=dt,
                            input_tokens=r.usage.input_tokens,
                            output_tokens=r.usage.output_tokens,
                            errors=r.gaps or ([r.feedback] if r.feedback else []),
                        )
                    )
                    return outputs, r, dev_steps
                outputs.append(r.output)
                art = _save(out, f"03_{agent_name}.json", r.output)
                wf.artifacts.append(art)
                commit_info = f" | commit `{r.output.commit_hash}` ({r.output.commit_message})" if r.output.commit_hash else ""
                dev_steps.append(
                    StepExecutionRecord(
                        agent=agent_name,
                        role=f"Engenheiro de Software ({t.id})",
                        status="done",
                        summary=(
                            f"{t.title} — {len(r.output.changes)} arquivo(s) alterado(s), "
                            f"{len(r.output.tests_added_or_updated)} teste(s){commit_info}."
                        ),
                        duration_seconds=dt,
                        input_tokens=r.usage.input_tokens,
                        output_tokens=r.usage.output_tokens,
                        artifact=art,
                    )
                )
        return outputs, None, dev_steps

    if parallel_explore_and_dev:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_exp = pool.submit(_run_qa_explorer_branch)
            fut_dev = pool.submit(_run_devs_branch)
            exp_res, exp_dt, exp_resumed = fut_exp.result()
            dev_outputs, dev_err, dev_steps = fut_dev.result()
    else:
        exp_res, exp_dt, exp_resumed = _run_qa_explorer_branch()
        if exp_res.status == Status.DONE and exp_res.output is not None:
            if not exp_resumed:
                account(exp_res)
                art = _save(out, "04_test_plan.json", exp_res.output)
                wf.artifacts.append(art)
            else:
                art = str(out / "04_test_plan.json")
            wf.steps.append(
                StepExecutionRecord(
                    agent="qa-explorer",
                    role="QA (Exploração de Cenários)",
                    status="resumed" if exp_resumed else "done",
                    summary=f"{len(exp_res.output.scenarios)} cenários de teste mapeados.",
                    duration_seconds=exp_dt,
                    input_tokens=exp_res.usage.input_tokens,
                    output_tokens=exp_res.usage.output_tokens,
                    artifact=art,
                )
            )
        else:
            account(exp_res)
            wf.steps.append(
                StepExecutionRecord(
                    agent=exp_res.agent,
                    role="QA (Exploração de Cenários)",
                    status=exp_res.status.value,
                    summary="Falha na elaboração do plano de testes.",
                    duration_seconds=exp_dt,
                    input_tokens=exp_res.usage.input_tokens,
                    output_tokens=exp_res.usage.output_tokens,
                    errors=exp_res.gaps or ([exp_res.feedback] if exp_res.feedback else []),
                )
            )
            return fail(exp_res, f"04_{exp_res.agent}_{exp_res.status.value}.json", "QA (Exploração de Cenários)")
        dev_outputs, dev_err, dev_steps = _run_devs_branch()

    if parallel_explore_and_dev:
        if exp_res.status != Status.DONE or exp_res.output is None:
            account(exp_res)
            wf.steps.extend(dev_steps)
            return fail(exp_res, f"04_{exp_res.agent}_{exp_res.status.value}.json", "QA (Exploração de Cenários)")
        if not exp_resumed:
            account(exp_res)
            art = _save(out, "04_test_plan.json", exp_res.output)
            wf.artifacts.append(art)
        else:
            art = str(out / "04_test_plan.json")
        wf.steps.append(
            StepExecutionRecord(
                agent="qa-explorer",
                role="QA (Exploração de Cenários)",
                status="resumed" if exp_resumed else "done",
                summary=f"{len(exp_res.output.scenarios)} cenários de teste mapeados.",
                duration_seconds=exp_dt,
                input_tokens=exp_res.usage.input_tokens,
                output_tokens=exp_res.usage.output_tokens,
                artifact=art,
            )
        )

    wf.steps.extend(dev_steps)
    test_plan = exp_res.output
    assert test_plan is not None

    if dev_err is not None:
        return fail(dev_err, f"03_{dev_err.agent}_{dev_err.status.value}.json", "Engenheiro de Software")

    # 4. Join → QA Tester (com loop de correção de bugs pelos Devs, máx. `max_qa_loops`)
    qa_report: QAReport | None = None
    qa_file = out / "05_qa_report.json"
    if resume and qa_file.exists():
        loaded = QAReport.model_validate_json(qa_file.read_text(encoding="utf-8"))
        if loaded.verdict == "approved":
            qa_report = loaded
            wf.artifacts.append(str(qa_file))
            wf.steps.append(
                StepExecutionRecord(
                    agent="qa-tester",
                    role="QA (Execução e Auditoria)",
                    status="resumed",
                    summary=f"Retomado do checkpoint (Veredito: APPROVED, {len(loaded.scenario_results)} cenários).",
                    artifact=str(qa_file),
                )
            )

    if qa_report is None:
        for cycle in range(1, max_qa_loops + 1):
            wf.qa_dev_cycles = cycle
            t0 = time.perf_counter()
            tester = QATesterAgent(llm, approver, repo=repo, builder=builder, run_build=run_build)
            qa_res = tester.run(
                QATestInput(
                    demand_key=design.demand_key,
                    story=story,
                    test_plan=test_plan,
                    dev_outputs=dev_outputs,
                )
            )
            dt = time.perf_counter() - t0
            account(qa_res)
            if qa_res.status != Status.DONE or qa_res.output is None:
                wf.steps.append(
                    StepExecutionRecord(
                        agent="qa-tester",
                        role="QA (Execução e Auditoria)",
                        status=qa_res.status.value,
                        summary=f"Falha na execução do QA Tester (ciclo {cycle}).",
                        duration_seconds=dt,
                        input_tokens=qa_res.usage.input_tokens,
                        output_tokens=qa_res.usage.output_tokens,
                        errors=qa_res.gaps or ([qa_res.feedback] if qa_res.feedback else []),
                    )
                )
                return fail(qa_res, f"05_qa-tester_{qa_res.status.value}.json", "QA (Execução e Auditoria)")
            qa_report = qa_res.output
            art = _save(out, "05_qa_report.json", qa_report)
            wf.artifacts.append(art)
            passed_cnt = sum(1 for s in qa_report.scenario_results if s.status == "passed")
            wf.steps.append(
                StepExecutionRecord(
                    agent="qa-tester" if cycle == 1 else f"qa-tester-c{cycle}",
                    role="QA (Execução e Auditoria)",
                    status="done" if qa_report.verdict == "approved" else "failed",
                    summary=f"Veredito: {qa_report.verdict.upper()} | {passed_cnt}/{len(qa_report.scenario_results)} cenários aprovados | {len(qa_report.bugs)} bug(s).",
                    duration_seconds=dt,
                    input_tokens=qa_res.usage.input_tokens,
                    output_tokens=qa_res.usage.output_tokens,
                    artifact=art,
                    errors=[f"{b.id}: {b.title}" for b in qa_report.bugs],
                )
            )
            if qa_report.verdict == "approved":
                break

            if cycle >= max_qa_loops:
                wf.status = "qa-tester:rejected_max_loops"
                wf.stopped_at = "qa-tester"
                wf.gaps = [f"{b.id}: {b.title}" for b in qa_report.bugs] or ["QA reprovou após o limite de ciclos"]
                finalize_report()
                return wf

            # Loop QA → Dev: cria tarefa de bugfix e executa o DevAgent
            bug_task = _bugfix_task_from_bugs(qa_report.bugs, cycle, list(ac_by_id.keys()))
            t0_fix = time.perf_counter()
            fix_agent = DevAgent(llm, approver, repo=repo, builder=builder, run_build=run_build, gitflow=gf)
            fix_agent.config.name = f"dev-bugfix-{cycle}"
            fix_res = fix_agent.run(
                DevInput(
                    demand_key=design.demand_key,
                    task=bug_task,
                    design_summary=design.summary,
                    approach=design.approach,
                    api_contract=design.api_contract,
                    acceptance_criteria=story.acceptance_criteria,
                    branch_name=branch_info.branch_name,
                )
            )
            dt_fix = time.perf_counter() - t0_fix
            account(fix_res)
            if fix_res.status != Status.DONE or fix_res.output is None:
                wf.steps.append(
                    StepExecutionRecord(
                        agent=fix_agent.config.name,
                        role=f"Engenheiro de Software (Bugfix {cycle})",
                        status=fix_res.status.value,
                        summary=f"Falha ao corrigir bugs do ciclo {cycle}.",
                        duration_seconds=dt_fix,
                        input_tokens=fix_res.usage.input_tokens,
                        output_tokens=fix_res.usage.output_tokens,
                        errors=fix_res.gaps or ([fix_res.feedback] if fix_res.feedback else []),
                    )
                )
                return fail(fix_res, f"03_{fix_agent.config.name}_{fix_res.status.value}.json", f"Engenheiro de Software (Bugfix {cycle})")
            dev_outputs.append(fix_res.output)
            art_fix = _save(out, f"03_{fix_agent.config.name}.json", fix_res.output)
            wf.artifacts.append(art_fix)
            wf.steps.append(
                StepExecutionRecord(
                    agent=fix_agent.config.name,
                    role=f"Engenheiro de Software (Bugfix {cycle})",
                    status="done",
                    summary=f"Corrigidos {len(qa_report.bugs)} bug(s) apontados pelo QA ({len(fix_res.output.changes)} arquivo(s)).",
                    duration_seconds=dt_fix,
                    input_tokens=fix_res.usage.input_tokens,
                    output_tokens=fix_res.usage.output_tokens,
                    artifact=art_fix,
                )
            )

    assert qa_report is not None

    # 5. PO Aceite Final
    acc_file = out / "06_po_acceptance.json"
    if resume and acc_file.exists():
        acceptance = POAcceptance.model_validate_json(acc_file.read_text(encoding="utf-8"))
        wf.artifacts.append(str(acc_file))
        wf.steps.append(
            StepExecutionRecord(
                agent="po-acceptor",
                role="Product Owner (Aceite Final)",
                status="resumed",
                summary=f"Retomado do checkpoint (Decisão: {acceptance.decision.upper()}).",
                artifact=str(acc_file),
            )
        )
    else:
        t0 = time.perf_counter()
        acc_res = POAcceptorAgent(llm, approver).run(
            POAcceptInput(demand_key=design.demand_key, story=story, qa_report=qa_report)
        )
        dt = time.perf_counter() - t0
        account(acc_res)
        if acc_res.status != Status.DONE or acc_res.output is None:
            wf.steps.append(
                StepExecutionRecord(
                    agent="po-acceptor",
                    role="Product Owner (Aceite Final)",
                    status=acc_res.status.value,
                    summary="Falha na etapa de aceite final do PO.",
                    duration_seconds=dt,
                    input_tokens=acc_res.usage.input_tokens,
                    output_tokens=acc_res.usage.output_tokens,
                    errors=acc_res.gaps or ([acc_res.feedback] if acc_res.feedback else []),
                )
            )
            return fail(acc_res, f"06_po-acceptor_{acc_res.status.value}.json", "Product Owner (Aceite Final)")
        acceptance = acc_res.output
        art = _save(out, "06_po_acceptance.json", acceptance)
        wf.artifacts.append(art)
        met_cnt = sum(1 for c in acceptance.criteria_evaluation if c.met)
        wf.steps.append(
            StepExecutionRecord(
                agent="po-acceptor",
                role="Product Owner (Aceite Final)",
                status="done" if acceptance.decision == "accepted" else "failed",
                summary=f"Decisão: {acceptance.decision.upper()} | {met_cnt}/{len(acceptance.criteria_evaluation)} critérios de aceite homologados.",
                duration_seconds=dt,
                input_tokens=acc_res.usage.input_tokens,
                output_tokens=acc_res.usage.output_tokens,
                artifact=art,
                errors=acceptance.rejection_reasons,
            )
        )

    if acceptance.decision != "accepted":
        wf.status = "po-acceptor:rejected_delivery"
        wf.stopped_at = "po-acceptor"
        wf.gaps = acceptance.rejection_reasons
        finalize_report()
        return wf

    # 6. Criação do Pull Request para Revisão Humana (SEM merge automático)
    pr_url, pr_file = gf.create_pull_request(
        demand=demand,
        story=story,
        design=design,
        dev_outputs=dev_outputs,
        qa_report=qa_report,
        acceptance=acceptance,
        branch_info=branch_info,
    )
    wf.pr_url = pr_url
    if str(pr_file) not in wf.artifacts:
        wf.artifacts.append(str(pr_file))

    # 7. Aprendizado contínuo do RAG (L2 / L4 / L5)
    t0 = time.perf_counter()
    curate_demand_knowledge(repo, story, design, dev_outputs, qa_report, acceptance)
    dt = time.perf_counter() - t0
    wf.learned_kb_path = str(repo / ".squad" / "KNOWLEDGE_BASE.md")
    wf.artifacts.append(wf.learned_kb_path)
    wf.steps.append(
        StepExecutionRecord(
            agent="rag-curator",
            role="Curador RAG (Aprendizado Contínuo)",
            status="done",
            summary=f"Memória arquitetural e Golden Example gravados em {wf.learned_kb_path}.",
            duration_seconds=dt,
            artifact=wf.learned_kb_path,
        )
    )
    finalize_report()
    if on_Complete_hook:
        on_Complete_hook(wf)
    return wf
