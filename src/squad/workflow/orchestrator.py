"""Orquestrador ponta a ponta da Squad:
PO (Refinamento) → Tech Lead → [Devs (branches/worktrees paralelas) ‖ QA Explorer] → (Impedimentos: TechLead → PO → Humano → Revisão PO → Reinício) → QA Tester → (Loop Bugfix) → PO (Aceite Final) → PR + Aprendizado RAG.
"""
from __future__ import annotations

import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field

from squad.agents.dev.agent import DevAgent
from squad.agents.po.agent import POAgent
from squad.agents.po_acceptor.agent import POAcceptorAgent
from squad.agents.qa_explorer.agent import QAExplorerAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.agents.techlead.agent import TechLeadAgent, validate_tech_design
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver, Decision
from squad.core.budget import (
    DEFAULT_WORKFLOW_MAX_COST_USD,
    DEFAULT_WORKFLOW_MAX_TOKENS,
    BudgetGuard,
    create_budget_guard,
)
from squad.core.events import DEFAULT_WORKFLOW_WEIGHTS, REVIEW_WORKFLOW_WEIGHTS, ProgressTracker
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.core.security import record_security_event, validate_demand_key
from squad.models import (
    BugReport,
    Demand,
    DevOutput,
    DevTask,
    HumanImpedimentReport,
    ImpedimentReport,
    PendingImpedimentState,
    POAcceptance,
    POAcceptInput,
    POImpedimentInput,
    POReviseStoryInput,
    QAExploreInput,
    QAReport,
    QATestInput,
    RefinedStory,
    TechDesign,
    TechLeadImpedimentInput,
    TechLeadInput,
    TechReviewFinding,
    TechReviewInput,
    TechReviewReport,
    TestPlan,
)
from squad.rag.curator import curate_demand_knowledge
from squad.rag.indexer import index_repo
from squad.workflow.development import execute_dev_waves
from squad.workflow.intake import prepare_skipped_po_story, resolve_effective_tech_lead_mode
from squad.workflow.report import (
    StepExecutionRecord,
    generate_delivery_report,
    generate_po_acceptance_report,
    generate_po_refinement_report,
    generate_tech_design_report,
    generate_tech_review_report,
)


class SquadWorkflowResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agent>:<status>"
    stopped_at: str | None = None
    qa_dev_cycles: int = 0
    po_tl_cycles: int = 0
    impediment_cycles: int = 0
    git_strategy: str = ""
    base_branch: str = ""
    branch_name: str = ""
    pr_url: str = ""
    learned_kb_path: str | None = None
    report_path: str | None = None
    gaps: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    steps: list[StepExecutionRecord] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)


def _save(out: Path, name: str, obj: BaseModel | dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    data = obj.model_dump_json(indent=2) if isinstance(obj, BaseModel) else json.dumps(obj, indent=2, ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    return str(path)


def _bugfix_task_from_bugs(bugs: list[BugReport], cycle: int, all_criteria_ids: list[str]) -> DevTask:
    desc_lines = [
        f"- [{b.id} | {b.severity}] {b.title}: Esperado={b.expected} | Atual={b.actual} (Reprodução: {b.steps_to_reproduce})"
        for b in bugs
    ]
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


def _write_human_impediment_markdown(imp_dir: Path, report: HumanImpedimentReport) -> Path:
    imp_dir.mkdir(parents=True, exist_ok=True)
    md_path = imp_dir / f"{report.impediment_id}_human_report.md"
    lines = [
        f"# Relatório de Impedimento para Resolução Humana — `{report.demand_key}` ({report.impediment_id})",
        "",
        f"## {report.title}",
        "",
        f"- **Origem:** {report.origin_summary}",
    ]
    if report.affected_criteria:
        lines.append(f"- **Critérios afetados:** {', '.join(report.affected_criteria)}")
    lines += [
        "",
        "### Análise Técnica (Tech Lead)",
        report.technical_analysis or "_Não informada._",
        "",
        "### Impacto de Negócio (PO)",
        report.business_impact,
        "",
        "### Perguntas para Resolução Humana",
        *[f"{i}. {q}" for i, q in enumerate(report.questions_for_human, 1)],
        "",
    ]
    if report.suggested_options:
        lines += [
            "### Opções Sugeridas",
            *[f"- {opt}" for opt in report.suggested_options],
            "",
        ]
    if report.impediments:
        lines += ["### Detalhes Técnicos Originais"]
        for imp in report.impediments:
            lines.append(f"- **[{imp.origin_agent or imp.task_id}] ({imp.category})** {imp.summary}: {imp.details}")
        lines.append("")
    lines.append(
        f"> **Como responder:** execute `squad resolve {report.demand_key} \"<sua decisão>\"` "
        f"(ou `squad answer {report.demand_key} \"<sua decisão>\"`) e depois retome com `squad run-workflow`."
    )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path


def _archfix_task_from_findings(findings: list[TechReviewFinding], cycle: int, all_criteria_ids: list[str]) -> DevTask:
    desc_lines = [
        f"- [{f.id} | {f.severity} | {f.category}] {f.title}: {f.description} (Recomendação: {f.recommendation})"
        for f in findings
    ]
    hints = [f.file_hint for f in findings if f.file_hint]
    return DevTask(
        id=f"ARCHFIX-{cycle}",
        title=f"Ajustes arquiteturais apontados pelo Tech Lead (ciclo {cycle})",
        description="Aplicar as seguintes correções apontadas no Code Review do Tech Lead:\n" + "\n".join(desc_lines),
        layer="other",
        depends_on=[],
        parallelizable=False,
        covers_criteria=all_criteria_ids,
        files_hint=hints,
    )


def _invalidate_downstream_checkpoints(out: Path) -> None:
    """Remove artefatos derivados após revisão de história para reiniciar o ciclo limpo a partir do Tech Lead."""
    for name in (
        "02_tech_design.json",
        "02_TECH_DESIGN_REPORT.md",
        "03_dev_summary.json",
        "03_tech_review.json",
        "03_TECH_REVIEW_REPORT.md",
        "04_test_plan.json",
        "05_qa_report.json",
        "06_po_acceptance.json",
        "06_PO_ACCEPTANCE_REPORT.md",
    ):
        p = out / name
        if p.is_file():
            p.unlink()
    for pattern in ("02_tech-lead_*.json", "03_dev-*.json", "03_tech-lead-review_*.json", "04_qa-explorer_*.json", "05_qa-tester_*.json", "06_po-acceptor_*.json"):
        for f in out.glob(pattern):
            if f.is_file():
                f.unlink()
    before_dir = out / "before"
    if before_dir.exists():
        shutil.rmtree(before_dir, ignore_errors=True)


def run_squad_workflow(
    demand: Demand,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    resume: bool = True,
    max_qa_loops: int = 3,
    max_impediment_cycles: int = 3,
    parallel_explore_and_dev: bool = True,
    review_po_output: bool = False,
    enable_tech_review: bool = False,
    max_tech_review_loops: int = 1,
    on_Complete_hook: Callable[[SquadWorkflowResult], None] | None = None,
    out_dir: Path | None = None,
    gitflow: GitFlowManager | None = None,
    tracker: ProgressTracker | None = None,
    skip_po: bool = False,
    tech_lead_mode: Literal["design", "align", "skip"] = "design",
    tech_design_override: TechDesign | None = None,
    targeted_tests: bool = False,
    allow_build_edits: bool = False,
    max_tokens_budget: int | None = None,
    max_cost_usd: float | None = None,
    budget: BudgetGuard | None = None,
) -> SquadWorkflowResult:
    """Executa o grafo completo da Squad com paralelismo em worktrees, escalonamento de impedimentos e loop QA↔Dev."""
    validate_demand_key(demand.key)
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / demand.key
    imp_dir = out / "impediments"
    pending_file = imp_dir / "pending_human.json"
    if not resume and pending_file.exists():
        pending_file.unlink()

    active_budget = budget or create_budget_guard(
        max_tokens_budget,
        max_cost_usd,
        default_max_tokens=DEFAULT_WORKFLOW_MAX_TOKENS,
        default_max_cost_usd=DEFAULT_WORKFLOW_MAX_COST_USD,
    )

    wf = SquadWorkflowResult(demand_key=demand.key, status="done")
    wf.artifacts.append(_save(out, "00_demand.json", demand))
    record_security_event(
        repo,
        demand.key,
        event_type="workflow_start",
        actor="orchestrator",
        status="info",
        details={
            "allow_build_edits": allow_build_edits,
            "sandbox_docker": getattr(builder, "docker_image", None) or "",
            "skip_po": skip_po,
            "tech_lead_mode": tech_lead_mode,
            "max_tokens_budget": active_budget.max_tokens if active_budget else None,
            "max_cost_usd": active_budget.max_cost_usd if active_budget else None,
        },
    )
    gf = gitflow or GitFlowManager(repo)
    weights = REVIEW_WORKFLOW_WEIGHTS if enable_tech_review else DEFAULT_WORKFLOW_WEIGHTS
    active_tracker = tracker or ProgressTracker(
        demand_key=demand.key,
        demand_title=demand.title,
        repo_name=repo.name,
        status_file=out / "live_status.json",
        stage_weights=weights,
    )
    if active_tracker.status_file is None:
        active_tracker.status_file = out / "live_status.json"
    active_tracker.set_meta(demand_title=demand.title, repo_name=repo.name, stage_weights=weights)

    def account(r: AgentResult) -> None:
        wf.usage.merge(r.usage)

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
        if any("Circuit breaker FinOps" in g for g in wf.gaps):
            record_security_event(
                repo,
                demand.key,
                event_type="budget_exceeded",
                actor=r.agent,
                status="blocked",
                details={"reason": wf.gaps[0][:500]},
            )
        art = _save(out, artifact_name, r)
        wf.artifacts.append(art)
        if not any(s.agent == r.agent and s.status in ("failed", "blocked", "rejected", "impeded") for s in wf.steps):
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
        active_tracker.finish_workflow(False, wf.status)
        finalize_report()
        return wf

    # Garante índice RAG alinhado com a branch atual desde o início (incremental por SHA-1)
    index_repo(repo)

    # 1. PO Refinamento (ou conversão determinística com --skip-po)
    story_file = out / "01_refined_story.json"
    if resume and story_file.exists():
        story = RefinedStory.model_validate_json(story_file.read_text(encoding="utf-8"))
        wf.artifacts.append(str(story_file))
        active_tracker.set_pipeline_stage("po", "resumed")
        active_tracker.update_agent("po-refiner", role="Product Owner (refinamento)", status="resumed", phase="Retomado do checkpoint", percent=100)
        wf.steps.append(
            StepExecutionRecord(
                agent="po",
                role="Product Owner (Refinamento)",
                status="resumed",
                summary=f"Retomado do checkpoint ({len(story.acceptance_criteria)} critérios Gherkin).",
                artifact=str(story_file),
            )
        )
    elif skip_po:
        story_obj, po_arts, po_gaps = prepare_skipped_po_story(demand, repo, out, active_tracker)
        for a in po_arts:
            if a not in wf.artifacts:
                wf.artifacts.append(a)
        if story_obj is None:
            blk = AgentResult(agent="po-refiner", status=Status.BLOCKED, gaps=po_gaps)
            wf.steps.append(
                StepExecutionRecord(
                    agent="po-refiner",
                    role="Product Owner (Refinamento)",
                    status="blocked",
                    summary="Entrada insuficiente para --skip-po.",
                    errors=po_gaps,
                )
            )
            return fail(blk, "01_po-refiner_blocked.json", "Product Owner (Refinamento)")
        story = story_obj
        wf.steps.append(
            StepExecutionRecord(
                agent="po",
                role="Product Owner (Refinamento)",
                status="skipped",
                summary=f"Pulado (--skip-po): {len(story.acceptance_criteria)} critério(s) importado(s) da especificação humana.",
                artifact=str(story_file),
            )
        )
    else:
        t0 = time.perf_counter()
        active_tracker.set_pipeline_stage("po", "running")
        po_agent = POAgent(llm, approver, repo=repo, tracker=active_tracker, budget=active_budget)
        po_res = po_agent.run(demand)
        dt = time.perf_counter() - t0
        account(po_res)
        if po_res.status != Status.DONE or po_res.output is None:
            po_rep = generate_po_refinement_report(repo, demand.key, story=None, demand=demand, gaps=po_res.gaps)
            wf.artifacts.append(str(po_rep))
            active_tracker.set_pipeline_stage("po", po_res.status.value)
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
        if review_po_output:
            po_rep = generate_po_refinement_report(repo, demand.key, story=story, demand=demand)
            rev = approver.review_report(
                f"PO Refiner · {demand.key}",
                po_rep,
                [
                    f"Resumo: {story.summary}",
                    f"Critérios Gherkin: {len(story.acceptance_criteria)} | Perguntas em aberto: {len(story.open_questions)}",
                ],
            )
            if rev.decision == Decision.REJECT:
                active_tracker.set_pipeline_stage("po", "rejected")
                rej_res = AgentResult(agent=po_res.agent, status=Status.REJECTED, feedback=rev.feedback or "Rejeitado na revisão pós-PO", usage=po_res.usage)
                return fail(rej_res, f"01_{po_res.agent}_rejected.json", "Product Owner (Refinamento)")
            if rev.decision == Decision.EDIT and rev.feedback:
                extra_usage = Usage()
                edited_story, edit_errs = po_agent.execute(demand, rev.feedback, extra_usage)
                wf.usage.merge(extra_usage)
                if edited_story is None:
                    active_tracker.set_pipeline_stage("po", "failed")
                    err_r = AgentResult(agent=po_res.agent, status=Status.FAILED, gaps=edit_errs, usage=extra_usage)
                    return fail(err_r, f"01_{po_res.agent}_failed.json", "Product Owner (Refinamento)")
                story = edited_story  # type: ignore[assignment]

        art = _save(out, "01_refined_story.json", story)
        po_rep = generate_po_refinement_report(repo, demand.key, story=story, demand=demand)
        wf.artifacts.append(art)
        wf.artifacts.append(str(po_rep))
        active_tracker.set_pipeline_stage("po", "done")
        active_tracker.add_event("po-refiner", f"História refinada ({len(story.acceptance_criteria)} critérios Gherkin).", level="success")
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

    # Loop externo: ciclo TechLead → [Devs ‖ QA Explorer] (reinicia quando o PO revisa a história)
    design: TechDesign | None = None
    branch_info = None
    dev_outputs: list[DevOutput] = []
    test_plan: TestPlan | None = None
    need_branch_reset = False

    while True:
        # Retomada de impedimento humano pendente (quando pausado em execução anterior)
        if resume and pending_file.is_file():
            pending = PendingImpedimentState.model_validate_json(pending_file.read_text(encoding="utf-8"))
            if not pending.resolved:
                ans = approver.resolve_impediment(pending.human_report)
                if not ans:
                    wf.status = "po:waiting_human_impediment"
                    wf.stopped_at = "po"
                    wf.gaps = pending.human_report.questions_for_human
                    finalize_report()
                    return wf
                pending.human_resolution = ans
                pending.resolved = True
                _save(imp_dir, "pending_human.json", pending)

            t0_rev = time.perf_counter()
            rev_res = POAgent(llm, approver, repo=repo, budget=active_budget).revise_story(
                POReviseStoryInput(
                    demand=demand,
                    current_story=story,
                    impediments=pending.impediments,
                    tech_lead_analysis=pending.tech_lead_analysis,
                    human_report=pending.human_report,
                    human_resolution=pending.human_resolution,
                )
            )
            dt_rev = time.perf_counter() - t0_rev
            account(rev_res)
            if rev_res.status != Status.DONE or rev_res.output is None:
                return fail(rev_res, f"01_po_revise_{rev_res.status.value}.json", "Product Owner (Revisão pós-impedimento)")

            _save(imp_dir, f"01_refined_story_before_{pending.impediment_id}.json", story)
            story = rev_res.output
            art_rev = _save(out, "01_refined_story.json", story)
            wf.artifacts.append(art_rev)
            wf.artifacts.append(str(generate_po_refinement_report(repo, demand.key, story=story, demand=demand)))
            _save(imp_dir, f"{pending.impediment_id}_resolved.json", pending)
            pending_file.unlink(missing_ok=True)
            _invalidate_downstream_checkpoints(out)
            wf.impediment_cycles = max(wf.impediment_cycles, pending.cycle)
            wf.po_tl_cycles += 1
            need_branch_reset = True
            wf.steps.append(
                StepExecutionRecord(
                    agent="po",
                    role="Product Owner (Revisão pós-impedimento)",
                    status="done",
                    summary=f"História revisada após solução humana de {pending.impediment_id}; ciclo reiniciado.",
                    duration_seconds=dt_rev,
                    input_tokens=rev_res.usage.input_tokens,
                    output_tokens=rev_res.usage.output_tokens,
                    artifact=art_rev,
                )
            )

        # Garante índice RAG antes da validação/atuação do Tech Lead
        index_repo(repo)

        # 2. Tech Lead (Desenho Técnico, Alinhamento RAG ou Skip c/ TechDesign pronto)
        design_file = out / "02_tech_design.json"
        effective_tl_mode = resolve_effective_tech_lead_mode(demand, tech_lead_mode, tech_design_override)
        if resume and not need_branch_reset and design_file.exists():
            design = TechDesign.model_validate_json(design_file.read_text(encoding="utf-8"))
            wf.artifacts.append(str(design_file))
            active_tracker.set_pipeline_stage("tech-lead", "resumed")
            active_tracker.update_agent("tech-lead", role="Tech Lead (desenho técnico)", status="resumed", phase="Retomado do checkpoint", percent=100)
            wf.steps.append(
                StepExecutionRecord(
                    agent="tech-lead",
                    role="Tech Lead (Arquitetura)",
                    status="resumed",
                    summary=f"Retomado do checkpoint ({len(design.tasks)} tarefas, {len(design.api_contract)} endpoints).",
                    artifact=str(design_file),
                )
            )
        elif effective_tl_mode == "skip":
            if tech_design_override is None:
                blk_tl = AgentResult(
                    agent="tech-lead",
                    status=Status.BLOCKED,
                    gaps=["Modo `--tech-lead-mode skip` exige `--tech-design <arquivo.json>` (ou checkpoint `02_tech_design.json`)."],
                )
                active_tracker.set_pipeline_stage("tech-lead", "blocked")
                return fail(blk_tl, "02_tech-lead_blocked.json", "Tech Lead (Arquitetura)")
            val_errors, val_warnings = validate_tech_design(tech_design_override, story, repo)
            if val_errors:
                blk_tl = AgentResult(agent="tech-lead", status=Status.BLOCKED, gaps=val_errors)
                active_tracker.set_pipeline_stage("tech-lead", "blocked")
                return fail(blk_tl, "02_tech-lead_blocked.json", "Tech Lead (Arquitetura)")
            design = tech_design_override
            art = _save(out, "02_tech_design.json", design)
            tl_rep = generate_tech_design_report(repo, demand.key, design, story=story, warnings=val_warnings)
            wf.artifacts.append(art)
            wf.artifacts.append(str(tl_rep))
            active_tracker.set_pipeline_stage("tech-lead", "skipped")
            active_tracker.update_agent("tech-lead", role="Tech Lead (desenho técnico)", status="skipped", phase="Especificação técnica fornecida", percent=100)
            active_tracker.add_event("tech-lead", f"TechDesign fornecido validado ({len(design.tasks)} tarefa(s)).", level="info")
            wf.steps.append(
                StepExecutionRecord(
                    agent="tech-lead",
                    role="Tech Lead (Arquitetura)",
                    status="skipped",
                    summary=f"Pulado (TechDesign fornecido): {len(design.tasks)} tarefas de Dev.",
                    artifact=art,
                )
            )
        else:
            t0 = time.perf_counter()
            active_tracker.set_pipeline_stage("tech-lead", "running")
            tl_agent = TechLeadAgent(llm, approver, repo=repo, tracker=active_tracker, budget=active_budget)
            tl_res = tl_agent.run(
                TechLeadInput(
                    story=story,
                    priority=demand.priority,
                    human_spec=demand.technical_spec,
                    mode=effective_tl_mode,
                )
            )
            dt = time.perf_counter() - t0
            account(tl_res)
            if tl_res.status != Status.DONE or tl_res.output is None:
                active_tracker.set_pipeline_stage("tech-lead", tl_res.status.value)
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
            tl_rep = generate_tech_design_report(repo, demand.key, design, story=story, warnings=tl_agent.last_warnings)
            wf.artifacts.append(art)
            wf.artifacts.append(str(tl_rep))
            active_tracker.set_pipeline_stage("tech-lead", "done")
            wf.steps.append(
                StepExecutionRecord(
                    agent=tl_res.agent,
                    role="Tech Lead (Arquitetura)" if effective_tl_mode == "design" else "Tech Lead (Alinhamento RAG)",
                    status="done",
                    summary=f"{len(design.api_contract)} endpoint(s) no contrato, {len(design.tasks)} tarefas de Dev e {len(design.adrs)} ADR(s).",
                    duration_seconds=dt,
                    input_tokens=tl_res.usage.input_tokens,
                    output_tokens=tl_res.usage.output_tokens,
                    artifact=art,
                )
            )

        # Preparação da branch principal da demanda (a partir de develop/main)
        if branch_info is None:
            branch_info = gf.prepare_demand_branch(demand, approver)
            if branch_info.enabled:
                wf.git_strategy = branch_info.strategy
                wf.base_branch = branch_info.base_branch
                wf.branch_name = branch_info.branch_name
                active_tracker.set_meta(branch_name=branch_info.branch_name)
        if need_branch_reset and branch_info.enabled:
            gf.reset_demand_branch(demand.key, branch_info.branch_name, branch_info.base_branch)
            need_branch_reset = False

        # Atualiza índice após criação/checkout/reset da branch da demanda
        index_repo(repo)

        # 3. Loop interno: [Devs (worktrees paralelas) ‖ QA Explorer] com resolução de impedimentos pelo TechLead
        restart_from_techlead = False
        inner_resume = resume

        while True:
            assert design is not None
            assert branch_info is not None

            def _run_qa_explorer_branch() -> tuple[AgentResult[TestPlan], float, bool]:
                plan_file = out / "04_test_plan.json"
                if inner_resume and plan_file.exists():
                    plan = TestPlan.model_validate_json(plan_file.read_text(encoding="utf-8"))
                    if plan.execution_status == "completed":
                        active_tracker.set_pipeline_stage("qa-explorer", "resumed")
                        active_tracker.update_agent("qa-explorer", role="QA Explorer", status="resumed", phase="Retomado do checkpoint", percent=100)
                        return AgentResult(agent="qa-explorer", status=Status.DONE, output=plan), 0.0, True
                t0_exp = time.perf_counter()
                active_tracker.set_pipeline_stage("qa-explorer", "running")
                exp = QAExplorerAgent(llm, approver, repo=repo, tracker=active_tracker, budget=active_budget)
                res_exp = exp.run(
                    QAExploreInput(
                        demand_key=design.demand_key,
                        story=story,
                        api_contract=design.api_contract,
                        qa_handoff=design.qa_handoff,
                    )
                )
                return res_exp, time.perf_counter() - t0_exp, False

            def _run_devs_branch():
                return execute_dev_waves(
                    story=story,
                    design=design,
                    repo=repo,
                    llm=llm,
                    approver=approver,
                    branch_info=branch_info,
                    gitflow=gf,
                    out_dir=out,
                    builder=builder,
                    run_build=run_build,
                    targeted_tests=targeted_tests,
                    allow_build_edits=allow_build_edits,
                    resume=inner_resume,
                    tracker=active_tracker,
                    budget=active_budget,
                )

            if parallel_explore_and_dev:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_exp = pool.submit(_run_qa_explorer_branch)
                    fut_dev = pool.submit(_run_devs_branch)
                    exp_res, exp_dt, exp_resumed = fut_exp.result()
                    dev_exec = fut_dev.result()
            else:
                exp_res, exp_dt, exp_resumed = _run_qa_explorer_branch()
                if exp_res.status == Status.IMPEDED:
                    dev_exec = execute_dev_waves(
                        story=story,
                        design=design,
                        repo=repo,
                        llm=llm,
                        approver=approver,
                        branch_info=branch_info,
                        gitflow=gf,
                        out_dir=out,
                        tasks=[],
                        builder=builder,
                        run_build=run_build,
                        resume=inner_resume,
                        budget=active_budget,
                    )
                elif exp_res.status != Status.DONE or exp_res.output is None:
                    account(exp_res)
                    return fail(exp_res, f"04_{exp_res.agent}_{exp_res.status.value}.json", "QA (Exploração de Cenários)")
                else:
                    dev_exec = _run_devs_branch()

            # Contabiliza QA Explorer
            if not exp_resumed:
                account(exp_res)
            if exp_res.status == Status.DONE and exp_res.output is not None:
                if not exp_resumed:
                    art_exp = _save(out, "04_test_plan.json", exp_res.output)
                    wf.artifacts.append(art_exp)
                    active_tracker.set_pipeline_stage("qa-explorer", "done")
                    active_tracker.add_event("qa-explorer", f"{len(exp_res.output.scenarios)} cenários mapeados.", level="success")
                else:
                    art_exp = str(out / "04_test_plan.json")
                wf.steps.append(
                    StepExecutionRecord(
                        agent="qa-explorer",
                        role="QA (Exploração de Cenários)",
                        status="resumed" if exp_resumed else "done",
                        summary=f"{len(exp_res.output.scenarios)} cenários de teste mapeados.",
                        duration_seconds=exp_dt,
                        input_tokens=exp_res.usage.input_tokens,
                        output_tokens=exp_res.usage.output_tokens,
                        artifact=art_exp,
                    )
                )
            elif exp_res.status == Status.IMPEDED:
                art_exp_imp = _save(out, "04_qa-explorer_impeded.json", exp_res)
                wf.artifacts.append(art_exp_imp)
                wf.steps.append(
                    StepExecutionRecord(
                        agent="qa-explorer",
                        role="QA (Exploração de Cenários)",
                        status="impeded",
                        summary=f"Impedimento na exploração: {(exp_res.gaps or ['impedimento'])[0]}",
                        duration_seconds=exp_dt,
                        input_tokens=exp_res.usage.input_tokens,
                        output_tokens=exp_res.usage.output_tokens,
                        artifact=art_exp_imp,
                        errors=exp_res.gaps,
                    )
                )
            else:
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
                gf.cleanup_demand_worktrees(demand.key, delete_branches=True)
                wf.steps.extend(dev_exec.steps)
                wf.usage.merge(dev_exec.usage)
                return fail(exp_res, f"04_{exp_res.agent}_{exp_res.status.value}.json", "QA (Exploração de Cenários)")

            # Contabiliza Devs
            wf.usage.merge(dev_exec.usage)
            wf.steps.extend(dev_exec.steps)
            for a in dev_exec.artifacts:
                if a not in wf.artifacts:
                    wf.artifacts.append(a)

            if dev_exec.error_result is not None:
                gf.cleanup_demand_worktrees(demand.key, delete_branches=True)
                return fail(dev_exec.error_result, f"03_{dev_exec.error_result.agent}_{dev_exec.error_result.status.value}.json", "Engenheiro de Software")

            # Coleta impedimentos (Dev + QA Explorer)
            all_impediments: list[ImpedimentReport] = list(dev_exec.impediments)
            if exp_res.status == Status.IMPEDED:
                qa_imp = exp_res.impediment or ImpedimentReport(
                    origin_agent="qa-explorer",
                    category="business",
                    summary="Impedimento reportado pelo QA Explorer",
                    details="; ".join(exp_res.gaps) or "Inconsistência nos critérios ou contrato.",
                )
                all_impediments.append(qa_imp)

            if not all_impediments:
                dev_outputs = dev_exec.outputs
                test_plan = exp_res.output
                active_tracker.set_pipeline_stage("dev", "done")
                break

            # Fluxo de Impedimentos: Tech Lead -> PO -> Humano -> Revisão PO -> Reinício
            if wf.impediment_cycles >= max_impediment_cycles:
                gf.cleanup_demand_worktrees(demand.key, delete_branches=True)
                wf.status = "impediment:max_cycles"
                wf.stopped_at = all_impediments[0].origin_agent or "dev"
                wf.gaps = [f"[{i.origin_agent}] {i.summary}" for i in all_impediments]
                finalize_report()
                return wf

            wf.impediment_cycles += 1
            imp_id = f"IMP-{wf.impediment_cycles}"
            _save(imp_dir, f"{imp_id}_impediments.json", {"impediments": [i.model_dump() for i in all_impediments]})

            # Nível 1: Tech Lead analisa se consegue resolver tecnicamente
            t0_tl_imp = time.perf_counter()
            tl_imp_res = TechLeadAgent(llm, approver, repo=repo, budget=active_budget).resolve_impediment(
                TechLeadImpedimentInput(
                    demand_key=demand.key,
                    story=story,
                    design=design,
                    impediments=all_impediments,
                )
            )
            dt_tl_imp = time.perf_counter() - t0_tl_imp
            account(tl_imp_res)
            if tl_imp_res.status != Status.DONE or tl_imp_res.output is None:
                return fail(tl_imp_res, f"impediments/{imp_id}_tech-lead_{tl_imp_res.status.value}.json", "Tech Lead (Impedimento)")

            tl_resolution = tl_imp_res.output
            art_tl_imp = _save(imp_dir, f"{imp_id}_techlead_resolution.json", tl_resolution)
            wf.artifacts.append(art_tl_imp)

            if tl_resolution.outcome == "resolved" and tl_resolution.updated_design is not None:
                _save(imp_dir, f"02_tech_design_before_{imp_id}.json", design)
                design = tl_resolution.updated_design
                art_new_design = _save(out, "02_tech_design.json", design)
                wf.artifacts.append(art_new_design)
                wf.artifacts.append(str(generate_tech_design_report(repo, demand.key, design, story=story)))
                wf.steps.append(
                    StepExecutionRecord(
                        agent="tech-lead",
                        role="Tech Lead (Resolução de Impedimento)",
                        status="done",
                        summary=f"{imp_id} resolvido tecnicamente: {tl_resolution.analysis[:180]}",
                        duration_seconds=dt_tl_imp,
                        input_tokens=tl_imp_res.usage.input_tokens,
                        output_tokens=tl_imp_res.usage.output_tokens,
                        artifact=art_tl_imp,
                    )
                )
                # Remove checkpoints das tarefas afetadas/impedidas para reexecução
                rerun_ids = {tid.lower() for tid in tl_resolution.tasks_to_rerun}
                rerun_ids.update(i.task_id.lower() for i in all_impediments if i.task_id)
                for tid in rerun_ids:
                    for p in out.glob(f"03_dev-{tid}*.json"):
                        p.unlink(missing_ok=True)
                if tl_resolution.rerun_qa_explorer or exp_res.status == Status.IMPEDED:
                    (out / "04_test_plan.json").unlink(missing_ok=True)
                    (out / "04_qa-explorer_impeded.json").unlink(missing_ok=True)
                inner_resume = True
                continue

            # Tech Lead não resolveu -> escala ao PO
            wf.steps.append(
                StepExecutionRecord(
                    agent="tech-lead",
                    role="Tech Lead (Escalonamento de Impedimento)",
                    status="done",
                    summary=f"{imp_id} escalado ao PO: {tl_resolution.escalation_reason[:180]}",
                    duration_seconds=dt_tl_imp,
                    input_tokens=tl_imp_res.usage.input_tokens,
                    output_tokens=tl_imp_res.usage.output_tokens,
                    artifact=art_tl_imp,
                )
            )

            # Nível 2: PO analisa se consegue resolver ou precisa de decisão humana
            t0_po_imp = time.perf_counter()
            po_imp_res = POAgent(llm, approver, repo=repo, budget=active_budget).analyze_impediment(
                POImpedimentInput(
                    demand=demand,
                    story=story,
                    impediments=all_impediments,
                    tech_lead_analysis=tl_resolution.analysis,
                    business_questions=tl_resolution.business_questions,
                )
            )
            dt_po_imp = time.perf_counter() - t0_po_imp
            account(po_imp_res)
            if po_imp_res.status != Status.DONE or po_imp_res.output is None:
                return fail(po_imp_res, f"impediments/{imp_id}_po_{po_imp_res.status.value}.json", "Product Owner (Impedimento)")

            po_resolution = po_imp_res.output
            art_po_imp = _save(imp_dir, f"{imp_id}_po_resolution.json", po_resolution)
            wf.artifacts.append(art_po_imp)

            if po_resolution.outcome == "resolved" and po_resolution.revised_story is not None:
                _save(imp_dir, f"01_refined_story_before_{imp_id}.json", story)
                story = po_resolution.revised_story
                art_story_rev = _save(out, "01_refined_story.json", story)
                wf.artifacts.append(art_story_rev)
                wf.artifacts.append(str(generate_po_refinement_report(repo, demand.key, story=story, demand=demand)))
                wf.steps.append(
                    StepExecutionRecord(
                        agent="po",
                        role="Product Owner (Resolução de Impedimento)",
                        status="done",
                        summary=f"{imp_id} resolvido pelo PO; história revisada e ciclo reiniciado.",
                        duration_seconds=dt_po_imp,
                        input_tokens=po_imp_res.usage.input_tokens,
                        output_tokens=po_imp_res.usage.output_tokens,
                        artifact=art_story_rev,
                    )
                )
                _invalidate_downstream_checkpoints(out)
                need_branch_reset = True
                wf.po_tl_cycles += 1
                restart_from_techlead = True
                break

            # PO precisa de resolução humana -> gera relatório detalhado e aguarda humano
            human_report = po_resolution.human_report
            assert human_report is not None
            if human_report.impediment_id != imp_id:
                human_report = human_report.model_copy(update={"impediment_id": imp_id})
            report_md = _write_human_impediment_markdown(imp_dir, human_report)
            _save(imp_dir, f"{imp_id}_human_report.json", human_report)
            wf.artifacts.append(str(report_md))

            pending_state = PendingImpedimentState(
                impediment_id=imp_id,
                demand_key=demand.key,
                cycle=wf.impediment_cycles,
                impediments=all_impediments,
                tech_lead_analysis=tl_resolution.analysis,
                human_report=human_report,
                resolved=False,
            )
            _save(imp_dir, "pending_human.json", pending_state)

            human_answer = approver.resolve_impediment(human_report)
            if not human_answer:
                wf.steps.append(
                    StepExecutionRecord(
                        agent="po",
                        role="Product Owner (Aguardando Solução Humana)",
                        status="impeded",
                        summary=f"{imp_id}: aguardando resolução humana ({human_report.title}).",
                        duration_seconds=dt_po_imp,
                        input_tokens=po_imp_res.usage.input_tokens,
                        output_tokens=po_imp_res.usage.output_tokens,
                        artifact=str(report_md),
                        errors=human_report.questions_for_human,
                    )
                )
                wf.status = "po:waiting_human_impediment"
                wf.stopped_at = "po"
                wf.gaps = human_report.questions_for_human
                finalize_report()
                return wf

            # Humano respondeu sincronamente -> PO revisa história e reinicia ciclo
            pending_state.human_resolution = human_answer
            pending_state.resolved = True
            _save(imp_dir, f"{imp_id}_resolved.json", pending_state)
            pending_file.unlink(missing_ok=True)

            t0_rev = time.perf_counter()
            rev_res = POAgent(llm, approver, repo=repo, budget=active_budget).revise_story(
                POReviseStoryInput(
                    demand=demand,
                    current_story=story,
                    impediments=all_impediments,
                    tech_lead_analysis=tl_resolution.analysis,
                    human_report=human_report,
                    human_resolution=human_answer,
                )
            )
            dt_rev = time.perf_counter() - t0_rev
            account(rev_res)
            if rev_res.status != Status.DONE or rev_res.output is None:
                return fail(rev_res, f"01_po_revise_{rev_res.status.value}.json", "Product Owner (Revisão pós-impedimento)")

            _save(imp_dir, f"01_refined_story_before_{imp_id}.json", story)
            story = rev_res.output
            art_story_rev = _save(out, "01_refined_story.json", story)
            wf.artifacts.append(art_story_rev)
            wf.artifacts.append(str(generate_po_refinement_report(repo, demand.key, story=story, demand=demand)))
            wf.steps.append(
                StepExecutionRecord(
                    agent="po",
                    role="Product Owner (Revisão pós-impedimento)",
                    status="done",
                    summary=f"{imp_id} resolvido pelo humano; história revisada e ciclo reiniciado.",
                    duration_seconds=dt_po_imp + dt_rev,
                    input_tokens=po_imp_res.usage.input_tokens + rev_res.usage.input_tokens,
                    output_tokens=po_imp_res.usage.output_tokens + rev_res.usage.output_tokens,
                    artifact=art_story_rev,
                )
            )
            _invalidate_downstream_checkpoints(out)
            need_branch_reset = True
            wf.po_tl_cycles += 1
            restart_from_techlead = True
            break

        if not restart_from_techlead:
            break

    assert design is not None
    assert branch_info is not None
    assert test_plan is not None
    ac_by_id = {ac.id: ac for ac in story.acceptance_criteria}

    # 3.5 Code Review Arquitetural opcional pelo Tech Lead (antes do QA Tester)
    if enable_tech_review:
        rev_file = out / "03_tech_review.json"
        tech_review: TechReviewReport | None = None
        if resume and rev_file.exists():
            loaded_rev = TechReviewReport.model_validate_json(rev_file.read_text(encoding="utf-8"))
            if loaded_rev.verdict == "approved":
                tech_review = loaded_rev
                wf.artifacts.append(str(rev_file))
                active_tracker.set_pipeline_stage("tech-lead-review", "resumed")
                active_tracker.update_agent("tech-lead-review", role="Tech Lead (Code Review)", status="resumed", phase="Retomado do checkpoint", percent=100)
                wf.steps.append(
                    StepExecutionRecord(
                        agent="tech-lead-review",
                        role="Tech Lead (Code Review)",
                        status="resumed",
                        summary=f"Retomado do checkpoint (Veredito: APPROVED, {len(loaded_rev.findings)} achado(s)).",
                        artifact=str(rev_file),
                    )
                )

        if tech_review is None:
            active_tracker.set_pipeline_stage("tech-lead-review", "running")
            for rev_cycle in range(1, max_tech_review_loops + 2):
                t0_rev = time.perf_counter()
                tl_rev_res = TechLeadAgent(llm, approver, repo=repo, tracker=active_tracker, budget=active_budget).review_code(
                    TechReviewInput(
                        demand_key=design.demand_key,
                        story=story,
                        design=design,
                        dev_outputs=dev_outputs,
                    )
                )
                dt_rev = time.perf_counter() - t0_rev
                account(tl_rev_res)
                if tl_rev_res.status != Status.DONE or tl_rev_res.output is None:
                    return fail(tl_rev_res, f"03_tech-lead-review_{tl_rev_res.status.value}.json", "Tech Lead (Code Review)")
                tech_review = tl_rev_res.output
                art_rev_json = _save(out, "03_tech_review.json", tech_review)
                art_rev_md = generate_tech_review_report(repo, demand.key, tech_review)
                if art_rev_json not in wf.artifacts:
                    wf.artifacts.append(art_rev_json)
                if str(art_rev_md) not in wf.artifacts:
                    wf.artifacts.append(str(art_rev_md))
                wf.steps.append(
                    StepExecutionRecord(
                        agent="tech-lead-review" if rev_cycle == 1 else f"tech-lead-review-c{rev_cycle}",
                        role="Tech Lead (Code Review)",
                        status="done" if tech_review.verdict == "approved" else "failed",
                        summary=f"Veredito: {tech_review.verdict.upper()} | {len(tech_review.findings)} achado(s).",
                        duration_seconds=dt_rev,
                        input_tokens=tl_rev_res.usage.input_tokens,
                        output_tokens=tl_rev_res.usage.output_tokens,
                        artifact=art_rev_json,
                        errors=[f"{f.id} [{f.severity}]: {f.title}" for f in tech_review.findings] if tech_review.verdict != "approved" else [],
                    )
                )
                if tech_review.verdict == "approved":
                    active_tracker.set_pipeline_stage("tech-lead-review", "done")
                    active_tracker.add_event("tech-lead-review", "Code Review aprovado.", level="success")
                    break
                if rev_cycle > max_tech_review_loops:
                    active_tracker.set_pipeline_stage("tech-lead-review", "failed")
                    wf.status = "tech-lead-review:changes_requested"
                    wf.stopped_at = "tech-lead-review"
                    wf.gaps = [f"{f.id} [{f.severity}]: {f.title}" for f in tech_review.findings] or [tech_review.summary]
                    active_tracker.finish_workflow(False, wf.status)
                    finalize_report()
                    return wf

                arch_task = _archfix_task_from_findings(tech_review.findings, rev_cycle, list(ac_by_id.keys()))
                active_tracker.add_event("tech-lead-review", f"Solicitados ajustes ({len(tech_review.findings)} achado(s)) -> {arch_task.id}.", level="warning")
                arch_exec = execute_dev_waves(
                    story=story,
                    design=design,
                    repo=repo,
                    llm=llm,
                    approver=approver,
                    branch_info=branch_info,
                    gitflow=gf,
                    out_dir=out,
                    tasks=[arch_task],
                    builder=builder,
                    run_build=run_build,
                    allow_build_edits=allow_build_edits,
                    resume=False,
                    tracker=active_tracker,
                    budget=active_budget,
                )
                wf.usage.merge(arch_exec.usage)
                for a in arch_exec.artifacts:
                    if a not in wf.artifacts:
                        wf.artifacts.append(a)
                if arch_exec.error_result is not None or not arch_exec.outputs:
                    err_r = arch_exec.error_result or (
                        arch_exec.impeded_results[0]
                        if arch_exec.impeded_results
                        else AgentResult(agent=f"dev-archfix-{rev_cycle}", status=Status.FAILED, gaps=["Falha ao aplicar ajustes do Code Review"])
                    )
                    wf.steps.extend(arch_exec.steps)
                    return fail(err_r, f"03_dev-archfix-{rev_cycle}_{err_r.status.value}.json", f"Engenheiro de Software (Archfix {rev_cycle})")
                dev_outputs.extend(arch_exec.outputs)
                wf.steps.extend(arch_exec.steps)

    # 4. Join → QA Tester (inicia SOMENTE após todas as branches de Dev mergeadas na branch da demanda)
    qa_report: QAReport | None = None
    qa_file = out / "05_qa_report.json"
    if resume and qa_file.exists():
        loaded = QAReport.model_validate_json(qa_file.read_text(encoding="utf-8"))
        if loaded.verdict == "approved":
            qa_report = loaded
            wf.artifacts.append(str(qa_file))
            active_tracker.set_pipeline_stage("qa-tester", "resumed")
            active_tracker.update_agent("qa-tester", role="QA Tester", status="resumed", phase="Retomado do checkpoint", percent=100)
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
        active_tracker.set_pipeline_stage("qa-tester", "running")
        for cycle in range(1, max_qa_loops + 1):
            wf.qa_dev_cycles = cycle
            t0 = time.perf_counter()
            tester = QATesterAgent(llm, approver, repo=repo, builder=builder, run_build=run_build, tracker=active_tracker, budget=active_budget)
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
                active_tracker.set_pipeline_stage("qa-tester", "done")
                active_tracker.add_event("qa-tester", f"Aprovado ({passed_cnt}/{len(qa_report.scenario_results)} cenários).", level="success")
                break

            if cycle >= max_qa_loops:
                active_tracker.set_pipeline_stage("qa-tester", "failed")
                wf.status = "qa-tester:rejected_max_loops"
                wf.stopped_at = "qa-tester"
                wf.gaps = [f"{b.id}: {b.title}" for b in qa_report.bugs] or ["QA reprovou após o limite de ciclos"]
                active_tracker.finish_workflow(False, wf.status)
                finalize_report()
                return wf

            # Loop QA → Dev: cria tarefa de bugfix em worktree/branch própria e faz merge na branch da demanda
            bug_task = _bugfix_task_from_bugs(qa_report.bugs, cycle, list(ac_by_id.keys()))
            active_tracker.add_event("qa-tester", f"Reprovado ({len(qa_report.bugs)} bug(s)) -> {bug_task.id}.", level="warning")
            fix_exec = execute_dev_waves(
                story=story,
                design=design,
                repo=repo,
                llm=llm,
                approver=approver,
                branch_info=branch_info,
                gitflow=gf,
                out_dir=out,
                tasks=[bug_task],
                builder=builder,
                run_build=run_build,
                allow_build_edits=allow_build_edits,
                resume=False,
                tracker=active_tracker,
                budget=active_budget,
            )
            wf.usage.merge(fix_exec.usage)
            for a in fix_exec.artifacts:
                if a not in wf.artifacts:
                    wf.artifacts.append(a)
            if fix_exec.error_result is not None or not fix_exec.outputs:
                err_r = fix_exec.error_result or (
                    fix_exec.impeded_results[0]
                    if fix_exec.impeded_results
                    else AgentResult(agent=f"dev-bugfix-{cycle}", status=Status.FAILED, gaps=["Falha ao corrigir bug"])
                )
                wf.steps.extend(fix_exec.steps)
                return fail(err_r, f"03_dev-bugfix-{cycle}_{err_r.status.value}.json", f"Engenheiro de Software (Bugfix {cycle})")

            dev_outputs.extend(fix_exec.outputs)
            wf.steps.append(
                StepExecutionRecord(
                    agent=f"dev-bugfix-{cycle}",
                    role=f"Engenheiro de Software (Bugfix {cycle})",
                    status="done",
                    summary=f"Corrigidos {len(qa_report.bugs)} bug(s) apontados pelo QA ({len(fix_exec.outputs[0].changes)} arquivo(s)).",
                    duration_seconds=sum(s.duration_seconds for s in fix_exec.steps),
                    input_tokens=fix_exec.usage.input_tokens,
                    output_tokens=fix_exec.usage.output_tokens,
                    artifact=fix_exec.artifacts[-1] if fix_exec.artifacts else None,
                )
            )

    assert qa_report is not None

    # 5. PO Aceite Final (mantém gate humano de aprovação)
    acc_file = out / "06_po_acceptance.json"
    if resume and acc_file.exists():
        acceptance = POAcceptance.model_validate_json(acc_file.read_text(encoding="utf-8"))
        wf.artifacts.append(str(acc_file))
        active_tracker.set_pipeline_stage("po-acceptor", "resumed")
        active_tracker.update_agent("po-acceptor", role="PO Acceptor", status="resumed", phase="Retomado do checkpoint", percent=100)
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
        active_tracker.set_pipeline_stage("po-acceptor", "running")
        acc_res = POAcceptorAgent(llm, approver, tracker=active_tracker, budget=active_budget).run(
            POAcceptInput(
                demand_key=design.demand_key,
                story=story,
                qa_report=qa_report,
                api_contract=design.api_contract,
                breaking_changes=design.breaking_changes,
                assumptions_resolution=design.assumptions_resolution,
            )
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
        acc_rep = generate_po_acceptance_report(repo, demand.key, acceptance, story=story, design=design, qa_report=qa_report)
        wf.artifacts.append(art)
        wf.artifacts.append(str(acc_rep))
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
        active_tracker.set_pipeline_stage("po-acceptor", "rejected")
        wf.status = "po-acceptor:rejected_delivery"
        wf.stopped_at = "po-acceptor"
        wf.gaps = acceptance.rejection_reasons
        active_tracker.finish_workflow(False, wf.status)
        finalize_report()
        return wf
    active_tracker.set_pipeline_stage("po-acceptor", "done")
    active_tracker.add_event("po-acceptor", "Entrega homologada pelo PO.", level="success")

    # 6. Criação do Pull Request para Revisão Humana (SEM merge automático)
    active_tracker.set_meta(current_stage="Abrindo Pull Request")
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
    record_security_event(
        repo,
        demand.key,
        event_type="pr_created",
        actor="orchestrator",
        status="allowed",
        details={"branch": branch_info.branch_name, "base": branch_info.base_branch, "pr_url": pr_url},
    )

    # 7. Aprendizado contínuo do RAG (L2 / L4 / L5)
    t0 = time.perf_counter()
    active_tracker.set_pipeline_stage("rag-curator", "running")
    active_tracker.update_agent("rag-curator", role="Curador RAG", status="running", phase="Atualizando KNOWLEDGE_BASE.md e índice", percent=50)
    curate_demand_knowledge(repo, story, design, dev_outputs, qa_report, acceptance)
    dt = time.perf_counter() - t0
    wf.learned_kb_path = str(repo / ".squad" / "KNOWLEDGE_BASE.md")
    wf.artifacts.append(wf.learned_kb_path)
    active_tracker.update_agent("rag-curator", role="Curador RAG", status="done", phase="Concluído", percent=100)
    active_tracker.set_pipeline_stage("rag-curator", "done")
    active_tracker.add_event("rag-curator", "Memória RAG atualizada.", level="success")
    active_tracker.finish_workflow(True)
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
