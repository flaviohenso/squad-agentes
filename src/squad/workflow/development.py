"""Fluxo de desenvolvimento (Fase 3): executa as tarefas do TechDesign respeitando dependências."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from squad.agents.dev.agent import DevAgent
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.models import Demand, DevInput, DevOutput, DevTask, RefinedStory, TechDesign


class DevelopmentResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agent>:<status>"
    stopped_at: str | None = None
    git_strategy: str = ""
    base_branch: str = ""
    branch_name: str = ""
    completed_tasks: list[str] = []
    outputs: list[DevOutput] = []
    gaps: list[str] = []
    artifacts: list[str] = []
    usage: Usage = Usage()


def topological_waves(tasks: list[DevTask]) -> list[list[DevTask]]:
    """Agrupa tarefas em ondas respeitando `depends_on`."""
    by_id = {t.id: t for t in tasks}
    done: set[str] = set()
    remaining = list(tasks)
    waves: list[list[DevTask]] = []
    while remaining:
        ready = [t for t in remaining if all(dep in done or dep not in by_id for dep in t.depends_on)]
        if not ready:
            ready = [remaining[0]]
        waves.append(ready)
        for t in ready:
            done.add(t.id)
            remaining.remove(t)
    return waves


def _save(out: Path, name: str, obj: BaseModel | dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    data = obj.model_dump_json(indent=2) if isinstance(obj, BaseModel) else json.dumps(obj, indent=2, ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    return str(path)


def run_development(
    story: RefinedStory,
    design: TechDesign,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    task_id: str | None = None,
    out_dir: Path | None = None,
    demand: Demand | None = None,
    gitflow: GitFlowManager | None = None,
) -> DevelopmentResult:
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / design.demand_key
    res = DevelopmentResult(demand_key=design.demand_key, status="done")
    ac_by_id = {ac.id: ac for ac in story.acceptance_criteria}

    tasks = [t for t in design.tasks if t.id == task_id] if task_id else design.tasks
    if not tasks:
        res.status = "dev:blocked"
        res.gaps = [f"Tarefa '{task_id}' não encontrada no TechDesign"]
        return res

    gf = gitflow or GitFlowManager(repo)
    demand_obj = demand
    if demand_obj is None:
        demand_file = out / "00_demand.json"
        if demand_file.is_file():
            try:
                demand_obj = Demand.model_validate_json(demand_file.read_text(encoding="utf-8"))
            except Exception:
                demand_obj = None
    if demand_obj is None:
        fallback_title = story.summary if len(story.summary) >= 3 else f"Demanda {design.demand_key}"
        fallback_desc = story.business_goal if len(story.business_goal) >= 10 else f"Implementação técnica da demanda {design.demand_key}"
        demand_obj = Demand(key=design.demand_key, title=fallback_title, description=fallback_desc)

    branch_info = gf.prepare_demand_branch(demand_obj, approver)
    res.git_strategy = branch_info.strategy
    res.base_branch = branch_info.base_branch
    res.branch_name = branch_info.branch_name

    for idx, wave in enumerate(topological_waves(tasks), 1):
        for t in wave:
            agent = DevAgent(llm, approver, repo=repo, builder=builder, run_build=run_build, gitflow=gf)
            agent.config.name = f"dev-{t.id.lower()}"
            covered = [ac_by_id[cid] for cid in t.covers_criteria if cid in ac_by_id] or story.acceptance_criteria
            inp = DevInput(
                demand_key=design.demand_key,
                task=t,
                design_summary=design.summary,
                approach=design.approach,
                api_contract=design.api_contract,
                acceptance_criteria=covered,
                branch_name=branch_info.branch_name,
            )
            r: AgentResult = agent.run(inp)
            res.usage.input_tokens += r.usage.input_tokens
            res.usage.output_tokens += r.usage.output_tokens
            res.usage.cost_usd += r.usage.cost_usd
            if r.status != Status.DONE or r.output is None:
                res.status = f"{agent.config.name}:{r.status.value}"
                res.stopped_at = agent.config.name
                res.gaps = r.gaps or ([r.feedback] if r.feedback else [])
                res.artifacts.append(_save(out, f"03_{agent.config.name}_{r.status.value}.json", r))
                return res
            res.completed_tasks.append(t.id)
            res.outputs.append(r.output)
            res.artifacts.append(_save(out, f"03_{agent.config.name}.json", r.output))

    _save(out, "03_dev_summary.json", res)
    return res
