"""Fluxo parcial (Fase 2): Demanda → PO → Tech Lead, com artefatos persistidos por demanda.

O orquestrador completo (paralelismo Dev/QA, loops, retomada) chega na Fase 5 com LangGraph;
este runner sequencial usa os mesmos agentes e contratos.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from squad.agents.po.agent import POAgent
from squad.agents.techlead.agent import TechLeadAgent
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver, Decision
from squad.core.llm import LLMProvider
from squad.models import Demand, TechLeadInput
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
) -> RefinementResult:
    repo = Path(repo)
    out = out_dir or repo / ".squad" / "demands" / demand.key
    res = RefinementResult(demand_key=demand.key, status="done")
    res.artifacts.append(_save(out, "00_demand.json", demand))

    def account(r: AgentResult) -> None:
        res.usage.input_tokens += r.usage.input_tokens
        res.usage.output_tokens += r.usage.output_tokens
        res.usage.cost_usd += r.usage.cost_usd

    def stop(r: AgentResult) -> RefinementResult:
        res.status, res.stopped_at, res.gaps = f"{r.agent}:{r.status.value}", r.agent, r.gaps or ([r.feedback] if r.feedback else [])
        res.artifacts.append(_save(out, f"{r.agent}_{r.status.value}.json", r))
        return res

    po_agent = POAgent(llm, approver, repo=repo)
    po = po_agent.run(demand)
    account(po)
    if po.status != Status.DONE:
        po_rep = generate_po_refinement_report(repo, demand.key, story=None, demand=demand, gaps=po.gaps)
        res.artifacts.append(str(po_rep))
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
            return res
        if rev.decision == Decision.EDIT and rev.feedback:
            po2_out, po2_errs = po_agent.execute(demand, rev.feedback, po.usage)
            if po2_out is None:
                po.gaps = po2_errs
                return stop(po)
            po.output = po2_out

    res.artifacts.append(_save(out, "01_refined_story.json", po.output))
    res.artifacts.append(str(generate_po_refinement_report(repo, demand.key, story=po.output, demand=demand)))

    tl_agent = TechLeadAgent(llm, approver, repo=repo)
    tl = tl_agent.run(TechLeadInput(story=po.output, priority=demand.priority))
    account(tl)
    if tl.status != Status.DONE:
        return stop(tl)
    res.artifacts.append(_save(out, "02_tech_design.json", tl.output))
    res.artifacts.append(
        str(generate_tech_design_report(repo, demand.key, tl.output, story=po.output, warnings=tl_agent.last_warnings))
    )
    _save(out, "status.json", res)
    return res
