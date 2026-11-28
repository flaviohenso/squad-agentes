"""Fluxo parcial (Fase 2): Demanda → PO → Tech Lead, com artefatos persistidos por demanda.

O orquestrador completo (paralelismo Dev/QA, loops, retomada) chega na Fase 5 com LangGraph;
este runner sequencial usa os mesmos agentes e contratos.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from squad.agents.po.agent import POAgent
from squad.agents.techlead.agent import TechLeadAgent, validate_tech_design
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver, Decision
from squad.core.events import REFINEMENT_WEIGHTS, ProgressTracker
from squad.core.llm import LLMProvider
from squad.models import Demand, TechDesign, TechLeadInput
from squad.rag.indexer import db_path_for, index_repo
from squad.workflow.intake import prepare_skipped_po_story, resolve_effective_tech_lead_mode
from squad.workflow.report import generate_po_refinement_report, generate_tech_design_report


class RefinementResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agente>:<status>" onde parou
    stopped_at: str | None = None
    gaps: list[str] = []
    artifacts: list[str] = []
    usage: Usage = Usage()


def _save(out: Path, name: str, obj: BaseModel | dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    data = obj.model_dump_json(indent=2) if isinstance(obj, BaseModel) else json.dumps(obj, indent=2, ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    return str(path)


def run_refinement(
    demand: Demand,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    out_dir: Path | None = None,
    review_po_output: bool = False,
    tracker: ProgressTracker | None = None,
    skip_po: bool = False,
    tech_lead_mode: Literal["design", "align", "skip"] = "design",
    tech_design_override: TechDesign | None = None,
) -> RefinementResult:
    repo = Path(repo)
    out = out_dir or repo / ".squad" / "demands" / demand.key
    res = RefinementResult(demand_key=demand.key, status="done")
    res.artifacts.append(_save(out, "00_demand.json", demand))
    active_tracker = tracker or ProgressTracker(
        demand_key=demand.key,
        demand_title=demand.title,
        repo_name=repo.name,
        status_file=out / "live_status.json",
        stage_weights=REFINEMENT_WEIGHTS,
    )
    if active_tracker.status_file is None:
        active_tracker.status_file = out / "live_status.json"

    def account(r: AgentResult) -> None:
        res.usage.input_tokens += r.usage.input_tokens
        res.usage.output_tokens += r.usage.output_tokens
        res.usage.cost_usd += r.usage.cost_usd

    def stop(r: AgentResult) -> RefinementResult:
        res.status, res.stopped_at, res.gaps = f"{r.agent}:{r.status.value}", r.agent, r.gaps or ([r.feedback] if r.feedback else [])
        res.artifacts.append(_save(out, f"{r.agent}_{r.status.value}.json", r))
        active_tracker.finish_workflow(False, res.status)
        return res

    if skip_po:
        story_obj, po_arts, po_gaps = prepare_skipped_po_story(demand, repo, out, active_tracker)
        res.artifacts.extend(po_arts)
        if story_obj is None:
            blk = AgentResult(agent="po-refiner", status=Status.BLOCKED, gaps=po_gaps)
            return stop(blk)
    else:
        active_tracker.set_pipeline_stage("po", "running")
        po_agent = POAgent(llm, approver, repo=repo, tracker=active_tracker)
        po = po_agent.run(demand)
        account(po)
        if po.status != Status.DONE:
            po_rep = generate_po_refinement_report(repo, demand.key, story=None, demand=demand, gaps=po.gaps)
            res.artifacts.append(str(po_rep))
            active_tracker.set_pipeline_stage("po", po.status.value)
            return stop(po)

        if review_po_output:
            po_rep = generate_po_refinement_report(repo, demand.key, story=po.output, demand=demand)
            rev = approver.review_report(
                f"PO Refiner · {demand.key}",
                po_rep,
                [
                    f"Resumo: {po.output.summary}",
                    f"Critérios: {len(po.output.acceptance_criteria)} | Perguntas em aberto: {len(po.output.open_questions)}",
                ],
            )
            if rev.decision == Decision.REJECT:
                res.status, res.stopped_at, res.gaps = f"{po.agent}:rejected", po.agent, [rev.feedback or "Rejeitado na revisão pós-PO"]
                active_tracker.set_pipeline_stage("po", "rejected")
                active_tracker.finish_workflow(False, res.status)
                return res
            if rev.decision == Decision.EDIT and rev.feedback:
                po2_out, po2_errs = po_agent.execute(demand, rev.feedback, po.usage)
                if po2_out is None:
                    po.gaps = po2_errs
                    active_tracker.set_pipeline_stage("po", "failed")
                    return stop(po)
                po.output = po2_out

        story_obj = po.output
        res.artifacts.append(_save(out, "01_refined_story.json", story_obj))
        res.artifacts.append(str(generate_po_refinement_report(repo, demand.key, story=story_obj, demand=demand)))
        active_tracker.set_pipeline_stage("po", "done")
        active_tracker.add_event("po-refiner", f"História refinada ({len(story_obj.acceptance_criteria)} ACs).", level="success")

    if not db_path_for(repo).exists():
        index_repo(repo)

    effective_tl_mode = resolve_effective_tech_lead_mode(demand, tech_lead_mode, tech_design_override)
    if effective_tl_mode == "skip":
        if tech_design_override is None:
            blk = AgentResult(
                agent="tech-lead",
                status=Status.BLOCKED,
                gaps=["Modo `--tech-lead-mode skip` exige `--tech-design <arquivo.json>`."],
            )
            active_tracker.set_pipeline_stage("tech-lead", "blocked")
            return stop(blk)
        val_errors, val_warnings = validate_tech_design(tech_design_override, story_obj, repo)
        if val_errors:
            blk = AgentResult(agent="tech-lead", status=Status.BLOCKED, gaps=val_errors)
            active_tracker.set_pipeline_stage("tech-lead", "blocked")
            return stop(blk)
        res.artifacts.append(_save(out, "02_tech_design.json", tech_design_override))
        res.artifacts.append(
            str(generate_tech_design_report(repo, demand.key, tech_design_override, story=story_obj, warnings=val_warnings))
        )
        active_tracker.set_pipeline_stage("tech-lead", "skipped")
        active_tracker.update_agent("tech-lead", role="Tech Lead (desenho técnico)", status="skipped", phase="Especificação fornecida", percent=100)
        active_tracker.finish_workflow(True)
        _save(out, "status.json", res)
        return res

    active_tracker.set_pipeline_stage("tech-lead", "running")
    tl_agent = TechLeadAgent(llm, approver, repo=repo, tracker=active_tracker)
    tl = tl_agent.run(
        TechLeadInput(
            story=story_obj,
            priority=demand.priority,
            human_spec=demand.technical_spec,
            mode=effective_tl_mode,
        )
    )
    account(tl)
    if tl.status != Status.DONE:
        active_tracker.set_pipeline_stage("tech-lead", tl.status.value)
        return stop(tl)
    res.artifacts.append(_save(out, "02_tech_design.json", tl.output))
    res.artifacts.append(
        str(generate_tech_design_report(repo, demand.key, tl.output, story=story_obj, warnings=tl_agent.last_warnings))
    )
    active_tracker.set_pipeline_stage("tech-lead", "done")
    active_tracker.add_event("tech-lead", f"Desenho concluído ({len(tl.output.tasks)} tarefa(s)).", level="success")
    active_tracker.finish_workflow(True)
    _save(out, "status.json", res)
    return res
