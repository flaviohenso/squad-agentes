"""Fluxo de desenvolvimento (Fase 3): executa as tarefas do TechDesign em ondas paralelas com branches/worktrees isoladas."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, Field

from squad.agents.dev.agent import DevAgent
from squad.core.agent import AgentResult, Status, Usage
from squad.core.approval import Approver
from squad.core.budget import BudgetGuard
from squad.core.events import DEV_ONLY_WEIGHTS, ProgressTracker
from squad.core.gitflow import GitBranchInfo, GitFlowManager
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.models import (
    Demand,
    DevInput,
    DevOutput,
    DevTask,
    ImpedimentReport,
    RefinedStory,
    TechDesign,
)
from squad.rag.indexer import index_repo
from squad.workflow.report import StepExecutionRecord


class DevelopmentResult(BaseModel):
    demand_key: str
    status: str  # "done" ou "<agent>:<status>"
    stopped_at: str | None = None
    git_strategy: str = ""
    base_branch: str = ""
    branch_name: str = ""
    completed_tasks: list[str] = Field(default_factory=list)
    outputs: list[DevOutput] = Field(default_factory=list)
    impediments: list[ImpedimentReport] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)


class DevWavesExecution(BaseModel):
    outputs: list[DevOutput] = Field(default_factory=list)
    steps: list[StepExecutionRecord] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    impediments: list[ImpedimentReport] = Field(default_factory=list)
    impeded_results: list[AgentResult] = Field(default_factory=list)
    error_result: AgentResult | None = None
    usage: Usage = Field(default_factory=Usage)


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


def _split_wave_batches(wave: list[DevTask]) -> list[list[DevTask]]:
    """Separa tarefas paralelizáveis em lote paralelo e tarefas não paralelizáveis em lotes unitários."""
    parallel = [t for t in wave if t.parallelizable]
    sequential = [t for t in wave if not t.parallelizable]
    batches: list[list[DevTask]] = []
    if parallel:
        batches.append(parallel)
    for t in sequential:
        batches.append([t])
    return batches


def execute_dev_waves(
    story: RefinedStory,
    design: TechDesign,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    branch_info: GitBranchInfo,
    gitflow: GitFlowManager,
    out_dir: Path,
    tasks: list[DevTask] | None = None,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    targeted_tests: bool = False,
    allow_build_edits: bool = False,
    resume: bool = False,
    extra_feedback_by_task: dict[str, str] | None = None,
    tracker: ProgressTracker | None = None,
    budget: BudgetGuard | None = None,
) -> DevWavesExecution:
    """Executa tarefas em ondas topológicas; tarefas paralelas usam branch e worktree próprias e são mergeadas na branch da demanda."""
    repo = Path(repo).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    exec_res = DevWavesExecution()
    ac_by_id = {ac.id: ac for ac in story.acceptance_criteria}
    target_tasks = list(tasks) if tasks is not None else list(design.tasks)
    feedback_map = extra_feedback_by_task or {}

    index_repo(repo)
    before_lock = threading.Lock()
    use_worktrees = gitflow.is_git_repo() and bool(branch_info.branch_name)
    waves = topological_waves(target_tasks)
    total_waves = len(waves)
    ran_full_regression = False
    if tracker is not None and target_tasks:
        tracker.register_dev_plan(target_tasks, waves)

    def _run_one(task: DevTask, conflict_feedback: str = "", wave_num: int = 1) -> tuple[DevTask, str, AgentResult, float, str]:
        agent_name = f"dev-{task.id.lower()}"
        t0 = time.perf_counter()
        if tracker is not None:
            tracker.update_agent(
                agent_name,
                role=f"Dev ({task.id})",
                kind="dev",
                stage_key="dev",
                task_id=task.id,
                task_title=task.title,
                wave=wave_num,
                total_waves=total_waves,
                status="running",
                phase="Criando git worktree" if use_worktrees else "Preparando workspace",
                percent=10,
            )
        if use_worktrees:
            wt_path, task_branch = gitflow.create_task_worktree(design.demand_key, task.id, branch_info.branch_name)
        else:
            wt_path, task_branch = repo, ""

        extra_notes = [feedback_map.get(task.id, ""), conflict_feedback]
        extra_text = "\n\n".join(x for x in extra_notes if x.strip())
        task_payload = (
            task.model_copy(update={"description": f"{task.description}\n\n[Orientações adicionais]\n{extra_text}"})
            if extra_text
            else task
        )
        dev = DevAgent(
            llm,
            approver,
            repo=repo,
            workdir=wt_path,
            builder=builder,
            run_build=run_build,
            targeted_tests=targeted_tests,
            allow_build_edits=allow_build_edits,
            reindex_on_success=False,
            before_lock=before_lock,
            tracker=tracker,
            budget=budget,
        )
        dev.config.name = agent_name
        covered = [ac_by_id[cid] for cid in task.covers_criteria if cid in ac_by_id] or story.acceptance_criteria
        r = dev.run(
            DevInput(
                demand_key=design.demand_key,
                task=task_payload,
                design_summary=design.summary,
                approach=design.approach,
                api_contract=design.api_contract,
                acceptance_criteria=covered,
                branch_name=branch_info.branch_name,
            )
        )
        return task, agent_name, r, time.perf_counter() - t0, task_branch

    def _account(r: AgentResult) -> None:
        exec_res.usage.merge(r.usage)

    for wave_idx, wave in enumerate(waves, 1):
        if tracker is not None:
            tracker.set_wave(wave_idx, total_waves)
        to_run: list[DevTask] = []
        for t in wave:
            agent_name = f"dev-{t.id.lower()}"
            t_file = out_dir / f"03_{agent_name}.json"
            if resume and t_file.exists():
                loaded_dev = DevOutput.model_validate_json(t_file.read_text(encoding="utf-8"))
                if loaded_dev.execution_status == "completed":
                    if gitflow.ensure_task_committed(
                        demand_key=design.demand_key,
                        task_id=t.id,
                        task_title=t.title,
                        dev_output=loaded_dev,
                        branch_name=branch_info.branch_name,
                    ):
                        _save(out_dir, f"03_{agent_name}.json", loaded_dev)
                    exec_res.outputs.append(loaded_dev)
                    exec_res.artifacts.append(str(t_file))
                    commit_info = f" | commit `{loaded_dev.commit_hash}`" if loaded_dev.commit_hash else ""
                    if tracker is not None:
                        tracker.update_agent(
                            agent_name,
                            role=f"Dev ({t.id})",
                            kind="dev",
                            stage_key="dev",
                            task_id=t.id,
                            task_title=t.title,
                            wave=wave_idx,
                            total_waves=total_waves,
                            status="resumed",
                            phase="Retomado do checkpoint",
                            percent=100,
                        )
                    exec_res.steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({t.id})",
                            status="resumed",
                            summary=f"Retomado do checkpoint: {t.title} ({len(loaded_dev.changes)} arquivo(s)){commit_info}.",
                            artifact=str(t_file),
                        )
                    )
                    continue
            to_run.append(t)

        if not to_run:
            continue

        merged_in_wave = 0
        for batch in _split_wave_batches(to_run):
            batch_results: list[tuple[DevTask, str, AgentResult, float, str]] = []
            if len(batch) > 1 and use_worktrees:
                with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                    futures = [pool.submit(_run_one, t, "", wave_idx) for t in batch]
                    for fut in futures:
                        batch_results.append(fut.result())
            else:
                for t in batch:
                    batch_results.append(_run_one(t, "", wave_idx))

            for task, agent_name, r, dt, task_branch in batch_results:
                _account(r)
                if r.status == Status.IMPEDED:
                    if use_worktrees:
                        gitflow.cleanup_task_worktree(design.demand_key, task.id, delete_branch=True)
                    imp = r.impediment or ImpedimentReport(
                        origin_agent=agent_name,
                        task_id=task.id,
                        category="business",
                        summary=f"Impedimento na tarefa {task.id}: {task.title}",
                        details="; ".join(r.gaps) or "Agente sinalizou impedimento sem detalhes adicionais.",
                        affected_criteria=list(task.covers_criteria),
                    )
                    art_imp = _save(out_dir, f"03_{agent_name}_impeded.json", r)
                    exec_res.artifacts.append(art_imp)
                    exec_res.impediments.append(imp)
                    exec_res.impeded_results.append(r)
                    exec_res.steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({task.id})",
                            status="impeded",
                            summary=f"Impedimento em {task.id}: {imp.summary}",
                            duration_seconds=dt,
                            input_tokens=r.usage.input_tokens,
                            output_tokens=r.usage.output_tokens,
                            artifact=art_imp,
                            errors=r.gaps or [imp.summary],
                        )
                    )
                    continue

                if r.status != Status.DONE or r.output is None:
                    if use_worktrees:
                        gitflow.cleanup_task_worktree(design.demand_key, task.id, delete_branch=True)
                    art_err = _save(out_dir, f"03_{agent_name}_{r.status.value}.json", r)
                    exec_res.artifacts.append(art_err)
                    exec_res.steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({task.id})",
                            status=r.status.value,
                            summary=f"Falha ao implementar {task.id}: {task.title}",
                            duration_seconds=dt,
                            input_tokens=r.usage.input_tokens,
                            output_tokens=r.usage.output_tokens,
                            artifact=art_err,
                            errors=r.gaps or ([r.feedback] if r.feedback else []),
                        )
                    )
                    if exec_res.error_result is None:
                        exec_res.error_result = r
                    continue

                # Task concluída: realiza merge na branch principal da demanda
                merge_ok = True
                merge_detail = ""
                if use_worktrees and task_branch:
                    if tracker is not None:
                        tracker.update_agent(agent_name, status="running", phase="Mergeando na branch da demanda", percent=95)
                    merge_ok, merge_detail = gitflow.merge_task_branch(
                        branch_info.branch_name,
                        task_branch,
                        design.demand_key,
                        task.id,
                        delete_task_branch=True,
                    )
                    if not merge_ok:
                        if tracker is not None:
                            tracker.update_agent(agent_name, status="retrying", phase="Conflito de merge; reconciliando", percent=50)
                            tracker.add_event(agent_name, f"Conflito ao mergear {task.id}; reexecutando sobre branch atualizada.", level="warning")
                        # Conflito de merge com outra task paralela: re-executa 1x sobre a branch da demanda atualizada
                        _, _, r_retry, dt_retry, tb_retry = _run_one(
                            task,
                            conflict_feedback=(
                                f"Houve conflito de merge ao integrar sua branch '{task_branch}' na branch "
                                f"'{branch_info.branch_name}'. Reaplique a tarefa sobre os arquivos atualizados.\n"
                                f"Conflito:\n{merge_detail}"
                            ),
                            wave_num=wave_idx,
                        )
                        _account(r_retry)
                        dt += dt_retry
                        if r_retry.status == Status.DONE and r_retry.output is not None:
                            r = r_retry
                            merge_ok, merge_detail = gitflow.merge_task_branch(
                                branch_info.branch_name,
                                tb_retry,
                                design.demand_key,
                                task.id,
                                delete_task_branch=True,
                            )
                        else:
                            gitflow.cleanup_task_worktree(design.demand_key, task.id, delete_branch=True)
                            r = r_retry
                            merge_ok = False

                if not merge_ok or r.status == Status.IMPEDED:
                    imp = r.impediment or ImpedimentReport(
                        origin_agent=agent_name,
                        task_id=task.id,
                        category="technical",
                        summary=f"Conflito de integração ao mergear {task.id} na branch da demanda",
                        details=merge_detail or "; ".join(r.gaps) or "Falha de integração pós-paralelismo.",
                        affected_files=[c.path for c in (r.output.changes if r.output else [])],
                        affected_criteria=list(task.covers_criteria),
                    )
                    impeded_res = AgentResult(
                        agent=agent_name,
                        status=Status.IMPEDED,
                        output=r.output,
                        impediment=imp,
                        gaps=[imp.summary],
                        usage=r.usage,
                    )
                    art_imp = _save(out_dir, f"03_{agent_name}_impeded.json", impeded_res)
                    exec_res.artifacts.append(art_imp)
                    exec_res.impediments.append(imp)
                    exec_res.impeded_results.append(impeded_res)
                    exec_res.steps.append(
                        StepExecutionRecord(
                            agent=agent_name,
                            role=f"Engenheiro de Software ({task.id})",
                            status="impeded",
                            summary=f"Impedimento na integração de {task.id}: {imp.summary}",
                            duration_seconds=dt,
                            input_tokens=r.usage.input_tokens,
                            output_tokens=r.usage.output_tokens,
                            artifact=art_imp,
                            errors=[imp.summary],
                        )
                    )
                    continue

                if r.status != Status.DONE or r.output is None:
                    art_err = _save(out_dir, f"03_{agent_name}_{r.status.value}.json", r)
                    exec_res.artifacts.append(art_err)
                    if exec_res.error_result is None:
                        exec_res.error_result = r
                    continue

                if branch_info.branch_name:
                    r.output.branch_name = branch_info.branch_name
                if task_branch and not r.output.task_branch:
                    r.output.task_branch = task_branch

                exec_res.outputs.append(r.output)
                merged_in_wave += 1
                art = _save(out_dir, f"03_{agent_name}.json", r.output)
                exec_res.artifacts.append(art)
                if tracker is not None:
                    tracker.update_agent(agent_name, status="done", phase="Concluído e integrado", percent=100)
                    tracker.add_event(agent_name, f"{task.id} concluída ({len(r.output.changes)} arquivo(s)).", level="success")
                commit_info = f" | commit `{r.output.commit_hash}` ({r.output.commit_message})" if r.output.commit_hash else ""
                exec_res.steps.append(
                    StepExecutionRecord(
                        agent=agent_name,
                        role=f"Engenheiro de Software ({task.id})",
                        status="done",
                        summary=(
                            f"{task.title} — {len(r.output.changes)} arquivo(s) alterado(s), "
                            f"{len(r.output.tests_added_or_updated)} teste(s){commit_info}."
                        ),
                        duration_seconds=dt,
                        input_tokens=r.usage.input_tokens,
                        output_tokens=r.usage.output_tokens,
                        thinking_tokens=r.usage.thinking_tokens,
                        cache_read_tokens=r.usage.cache_read_tokens,
                        artifact=art,
                    )
                )

        if merged_in_wave > 0:
            ran_full_regression = False
            if gitflow.is_git_repo():
                index_repo(repo)

        if exec_res.error_result is not None or exec_res.impediments:
            return exec_res

        if run_build and merged_in_wave > 1:
            int_build = (builder or BuildRunner()).run(repo)
            ran_full_regression = True
            if not int_build.ok:
                imp = ImpedimentReport(
                    origin_agent="wave-integration",
                    task_id="",
                    category="technical",
                    summary="Falha no build/test integrado após merge de tarefas paralelas na branch da demanda",
                    details=int_build.output,
                    blocking_questions=["Como conciliar os contratos entre as tarefas paralelas desta onda?"],
                )
                exec_res.impediments.append(imp)
                exec_res.impeded_results.append(
                    AgentResult(
                        agent="wave-integration",
                        status=Status.IMPEDED,
                        impediment=imp,
                        gaps=[imp.summary],
                    )
                )
                return exec_res

    if run_build and not ran_full_regression and exec_res.outputs:
        if tracker is not None:
            tracker.add_event("dev", "Executando regressão integral (mvn -B test) pós-ondas.", level="info")
        full_build = (builder or BuildRunner()).run(repo)
        if not full_build.ok:
            imp = ImpedimentReport(
                origin_agent="wave-regression",
                task_id="",
                category="technical",
                summary="Falha na regressão integral (`mvn -B test`) ao final das ondas de desenvolvimento",
                details=full_build.output,
                blocking_questions=["Qual teste de regressão quebrou após a integração das tarefas de desenvolvimento?"],
            )
            exec_res.impediments.append(imp)
            exec_res.impeded_results.append(
                AgentResult(
                    agent="wave-regression",
                    status=Status.IMPEDED,
                    impediment=imp,
                    gaps=[imp.summary],
                )
            )
            return exec_res

    return exec_res


def run_development(
    story: RefinedStory,
    design: TechDesign,
    repo: Path,
    llm: LLMProvider,
    approver: Approver,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    targeted_tests: bool = False,
    allow_build_edits: bool = False,
    task_id: str | None = None,
    out_dir: Path | None = None,
    demand: Demand | None = None,
    gitflow: GitFlowManager | None = None,
    tracker: ProgressTracker | None = None,
) -> DevelopmentResult:
    repo = Path(repo).resolve()
    out = out_dir or repo / ".squad" / "demands" / design.demand_key
    res = DevelopmentResult(demand_key=design.demand_key, status="done")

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

    active_tracker = tracker or ProgressTracker(
        demand_key=design.demand_key,
        demand_title=demand_obj.title,
        repo_name=repo.name,
        status_file=out / "live_status.json",
        stage_weights=DEV_ONLY_WEIGHTS,
    )
    if active_tracker.status_file is None:
        active_tracker.status_file = out / "live_status.json"

    branch_info = gf.prepare_demand_branch(demand_obj, approver)
    res.git_strategy = branch_info.strategy
    res.base_branch = branch_info.base_branch
    res.branch_name = branch_info.branch_name
    if branch_info.branch_name:
        active_tracker.set_meta(branch_name=branch_info.branch_name)

    waves_exec = execute_dev_waves(
        story=story,
        design=design,
        repo=repo,
        llm=llm,
        approver=approver,
        branch_info=branch_info,
        gitflow=gf,
        out_dir=out,
        tasks=tasks,
        builder=builder,
        run_build=run_build,
        targeted_tests=targeted_tests,
        allow_build_edits=allow_build_edits,
        resume=False,
        tracker=active_tracker,
    )
    res.usage = waves_exec.usage
    res.outputs = waves_exec.outputs
    res.completed_tasks = [o.task_id for o in waves_exec.outputs]
    res.artifacts.extend(waves_exec.artifacts)
    res.impediments = waves_exec.impediments

    if waves_exec.error_result is not None:
        err = waves_exec.error_result
        res.status = f"{err.agent}:{err.status.value}"
        res.stopped_at = err.agent
        res.gaps = err.gaps or ([err.feedback] if err.feedback else [])
        active_tracker.set_pipeline_stage("dev", "failed")
        active_tracker.finish_workflow(False, res.status)
        return res

    if waves_exec.impediments:
        first_imp = waves_exec.impediments[0]
        res.status = f"{first_imp.origin_agent or 'dev'}:impeded"
        res.stopped_at = first_imp.origin_agent or "dev"
        res.gaps = [i.summary for i in waves_exec.impediments]
        active_tracker.set_pipeline_stage("dev", "impeded")
        active_tracker.finish_workflow(False, res.status)
        return res

    active_tracker.set_pipeline_stage("dev", "done")
    active_tracker.finish_workflow(True)
    _save(out, "03_dev_summary.json", res)
    return res
