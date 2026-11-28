"""Barramento de eventos em tempo real e persistência de estado (`live_status.json`) da Squad."""
from __future__ import annotations

import contextlib
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Literal

from pydantic import BaseModel, Field


DEFAULT_WORKFLOW_WEIGHTS: dict[str, int] = {
    "po": 12,
    "tech-lead": 13,
    "qa-explorer": 10,
    "dev": 42,
    "qa-tester": 14,
    "po-acceptor": 7,
    "rag-curator": 2,
}

REVIEW_WORKFLOW_WEIGHTS: dict[str, int] = {
    "po": 10,
    "tech-lead": 12,
    "qa-explorer": 10,
    "dev": 40,
    "tech-lead-review": 10,
    "qa-tester": 10,
    "po-acceptor": 6,
    "rag-curator": 2,
}

REFINEMENT_WEIGHTS: dict[str, int] = {"po": 45, "tech-lead": 55}
DEV_ONLY_WEIGHTS: dict[str, int] = {"dev": 100}
QA_ONLY_WEIGHTS: dict[str, int] = {"qa-explorer": 30, "qa-tester": 45, "po-acceptor": 25}


class AgentTaskState(BaseModel):
    agent: str
    role: str = ""
    kind: Literal["stage", "dev", "qa"] = "stage"
    stage_key: str = ""
    task_id: str = ""
    task_title: str = ""
    wave: int | None = None
    total_waves: int | None = None
    parallelizable: bool = True
    status: Literal[
        "waiting",
        "running",
        "waiting_approval",
        "retrying",
        "done",
        "resumed",
        "skipped",
        "impeded",
        "blocked",
        "rejected",
        "failed",
    ] = "waiting"
    phase: str = ""
    percent: int = 0
    attempt: int = 0
    max_attempts: int = 1
    started_at: float | None = None
    finished_at: float | None = None
    duration_seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    detail: str = ""


class EventLogEntry(BaseModel):
    timestamp: str
    agent: str
    level: Literal["info", "success", "warning", "error"] = "info"
    message: str


class SquadLiveState(BaseModel):
    demand_key: str
    demand_title: str = ""
    repo_name: str = ""
    branch_name: str = ""
    provider: str = ""
    model: str = ""
    status: Literal["running", "waiting_human", "done", "failed"] = "running"
    current_stage: str = ""
    overall_percent: int = 0
    devs_total: int = 0
    devs_running: int = 0
    devs_done: int = 0
    devs_failed: int = 0
    current_wave: int = 0
    total_waves: int = 0
    started_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    pipeline: dict[str, str] = Field(default_factory=dict)
    agents: dict[str, AgentTaskState] = Field(default_factory=dict)
    events: list[EventLogEntry] = Field(default_factory=list)


class ProgressTracker:
    """Rastreia em tempo real (thread-safe) o progresso de agentes, tarefas Dev e etapas da Squad."""

    def __init__(
        self,
        demand_key: str,
        *,
        demand_title: str = "",
        repo_name: str = "",
        provider: str = "",
        model: str = "",
        status_file: str | Path | None = None,
        stage_weights: dict[str, int] | None = None,
    ):
        self._lock = threading.RLock()
        self._emit_lock = threading.Lock()
        self._seq = 0
        self._emitted_seq = -1
        self.status_file = Path(status_file) if status_file is not None else None
        self.stage_weights = dict(stage_weights or DEFAULT_WORKFLOW_WEIGHTS)
        now = time.time()
        self.state = SquadLiveState(
            demand_key=demand_key,
            demand_title=demand_title,
            repo_name=repo_name,
            provider=provider,
            model=model,
            started_at=now,
            updated_at=now,
            pipeline={k: "pending" for k in self.stage_weights},
        )
        self._listeners: list[Callable[[SquadLiveState], None]] = []
        self._suspend_hooks: list[tuple[Callable[[], None], Callable[[], None]]] = []
        emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def add_listener(self, cb: Callable[[SquadLiveState], None]) -> None:
        with self._lock:
            self._listeners.append(cb)

    def register_suspend_hooks(self, on_pause: Callable[[], None], on_resume: Callable[[], None]) -> None:
        with self._lock:
            self._suspend_hooks.append((on_pause, on_resume))

    @contextlib.contextmanager
    def suspend_display(self, reason: str = "Aguardando resposta humana") -> Iterator[None]:
        """Pausa renderização live no terminal antes de prompts interativos de stdin."""
        with self._lock:
            prev_status = self.state.status
            if self.state.status == "running":
                self.state.status = "waiting_human"
            self.state.current_stage = reason
            emit_pause = self._prepare_emit_locked()
            hooks = list(self._suspend_hooks)
        self._flush_emit(*emit_pause)
        for on_pause, _ in hooks:
            try:
                on_pause()
            except Exception:
                pass
        try:
            yield
        finally:
            with self._lock:
                if self.state.status == "waiting_human":
                    self.state.status = prev_status
                emit_resume = self._prepare_emit_locked()
            self._flush_emit(*emit_resume)
            for _, on_resume in hooks:
                try:
                    on_resume()
                except Exception:
                    pass

    def snapshot(self) -> SquadLiveState:
        with self._lock:
            return self.state.model_copy(deep=True)

    def set_meta(
        self,
        *,
        demand_title: str | None = None,
        repo_name: str | None = None,
        branch_name: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        current_stage: str | None = None,
        stage_weights: dict[str, int] | None = None,
    ) -> None:
        with self._lock:
            if stage_weights is not None:
                self.stage_weights = dict(stage_weights)
                for k in self.stage_weights:
                    self.state.pipeline.setdefault(k, "pending")
            if demand_title is not None:
                self.state.demand_title = demand_title
            if repo_name is not None:
                self.state.repo_name = repo_name
            if branch_name is not None:
                self.state.branch_name = branch_name
            if provider is not None:
                self.state.provider = provider
            if model is not None:
                self.state.model = model
            if current_stage is not None:
                self.state.current_stage = current_stage
            self._recompute_locked()
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def set_pipeline_stage(self, stage: str, status: str) -> None:
        with self._lock:
            self.state.pipeline[stage] = status
            if status == "running":
                self.state.current_stage = stage
            self._recompute_locked()
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def register_dev_plan(self, tasks: list, waves: list[list]) -> None:
        """Pré-registra todas as tarefas Dev e suas ondas topológicas para visibilidade imediata."""
        wave_by_id: dict[str, int] = {}
        for idx, wave in enumerate(waves, 1):
            for t in wave:
                wave_by_id[t.id] = idx
        total_w = len(waves)
        with self._lock:
            self.state.total_waves = max(self.state.total_waves, total_w)
            self.state.pipeline["dev"] = "running"
            for t in tasks:
                ag = f"dev-{t.id.lower()}"
                existing = self.state.agents.get(ag)
                if existing and existing.status in ("done", "resumed"):
                    continue
                self.state.agents[ag] = AgentTaskState(
                    agent=ag,
                    role=f"Dev ({t.id})",
                    kind="dev",
                    stage_key="dev",
                    task_id=t.id,
                    task_title=t.title,
                    wave=wave_by_id.get(t.id, 1),
                    total_waves=total_w,
                    parallelizable=bool(getattr(t, "parallelizable", True)),
                    status="waiting",
                    phase=f"Na fila (onda {wave_by_id.get(t.id, 1)}/{total_w})",
                    percent=0,
                )
            self._recompute_locked()
            self._append_event_locked(
                "tech-lead",
                f"{len(tasks)} tarefa(s) Dev planejada(s) em {total_w} onda(s).",
                level="info",
            )
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def set_wave(self, wave_num: int, total_waves: int) -> None:
        with self._lock:
            self.state.current_wave = wave_num
            self.state.total_waves = max(self.state.total_waves, total_waves)
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def update_agent(
        self,
        agent: str,
        *,
        role: str | None = None,
        kind: Literal["stage", "dev", "qa"] | None = None,
        stage_key: str | None = None,
        task_id: str | None = None,
        task_title: str | None = None,
        wave: int | None = None,
        total_waves: int | None = None,
        status: str | None = None,
        phase: str | None = None,
        percent: int | None = None,
        attempt: int | None = None,
        max_attempts: int | None = None,
        detail: str | None = None,
        add_tokens: tuple[int, int, float] | None = None,
    ) -> None:
        with self._lock:
            now = time.time()
            st = self.state.agents.get(agent)
            if st is None:
                inferred_kind = kind or ("dev" if agent.startswith("dev-") else ("qa" if agent.startswith("qa-") else "stage"))
                inferred_stage = stage_key or self._infer_stage_key(agent)
                st = AgentTaskState(
                    agent=agent,
                    role=role or agent,
                    kind=inferred_kind,
                    stage_key=inferred_stage,
                )
                self.state.agents[agent] = st
            if role is not None:
                st.role = role
            if kind is not None:
                st.kind = kind
            if stage_key is not None:
                st.stage_key = stage_key
            if task_id is not None:
                st.task_id = task_id
            if task_title is not None:
                st.task_title = task_title
            if wave is not None:
                st.wave = wave
            if total_waves is not None:
                st.total_waves = total_waves
            if status is not None:
                st.status = status  # type: ignore[assignment]
                if status in ("running", "retrying") and st.started_at is None:
                    st.started_at = now
                if status in ("done", "resumed", "failed", "blocked", "rejected", "impeded"):
                    st.finished_at = now
                    if st.started_at is not None:
                        st.duration_seconds = round(now - st.started_at, 2)
            if phase is not None:
                st.phase = phase
            if percent is not None:
                st.percent = max(0, min(100, int(percent)))
            if attempt is not None:
                st.attempt = attempt
            if max_attempts is not None:
                st.max_attempts = max_attempts
            if detail is not None:
                st.detail = detail
            if add_tokens is not None:
                tin, tout, cost = add_tokens
                st.input_tokens += tin
                st.output_tokens += tout
                self.state.input_tokens += tin
                self.state.output_tokens += tout
                self.state.cost_usd += cost
            self._recompute_locked()
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def _append_event_locked(
        self,
        agent: str,
        message: str,
        level: Literal["info", "success", "warning", "error"] = "info",
    ) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.state.events.append(EventLogEntry(timestamp=ts, agent=agent, level=level, message=message))
        if len(self.state.events) > 25:
            self.state.events = self.state.events[-25:]

    def add_event(
        self,
        agent: str,
        message: str,
        level: Literal["info", "success", "warning", "error"] = "info",
    ) -> None:
        with self._lock:
            self._append_event_locked(agent, message, level)
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    def finish_workflow(self, ok: bool, summary: str = "") -> None:
        with self._lock:
            self.state.status = "done" if ok else "failed"
            if ok:
                self.state.overall_percent = 100
                self.state.current_stage = "Concluído"
            elif summary:
                self.state.current_stage = summary
            self._recompute_locked(force_done=ok)
            emit_args = self._prepare_emit_locked()
        self._flush_emit(*emit_args)

    @staticmethod
    def _infer_stage_key(agent: str) -> str:
        if agent in ("po", "po-refiner"):
            return "po"
        if agent == "tech-lead":
            return "tech-lead"
        if agent.startswith("tech-lead-review"):
            return "tech-lead-review"
        if agent == "qa-explorer":
            return "qa-explorer"
        if agent.startswith("qa-tester"):
            return "qa-tester"
        if agent == "po-acceptor":
            return "po-acceptor"
        if agent == "rag-curator":
            return "rag-curator"
        if agent.startswith("dev-"):
            return "dev"
        return agent

    def _recompute_locked(self, force_done: bool = False) -> None:
        devs = [a for a in self.state.agents.values() if a.kind == "dev"]
        self.state.devs_total = len(devs)
        self.state.devs_running = sum(1 for a in devs if a.status in ("running", "retrying", "waiting_approval"))
        self.state.devs_done = sum(1 for a in devs if a.status in ("done", "resumed"))
        self.state.devs_failed = sum(1 for a in devs if a.status in ("failed", "blocked", "rejected", "impeded"))

        if force_done:
            self.state.overall_percent = 100
            self.state.updated_at = time.time()
            return

        total_weight = sum(self.stage_weights.values()) or 100
        weighted = 0.0
        for stage, weight in self.stage_weights.items():
            pipe_st = self.state.pipeline.get(stage, "pending")
            if pipe_st in ("done", "resumed", "skipped"):
                pct = 100.0
            elif stage == "dev" and devs:
                pct = sum(d.percent for d in devs) / len(devs)
            else:
                matching = [a for a in self.state.agents.values() if a.stage_key == stage]
                pct = max((a.percent for a in matching), default=0.0)
            weighted += weight * (pct / 100.0)
        self.state.overall_percent = max(0, min(100, int(round((weighted / total_weight) * 100))))
        self.state.updated_at = time.time()

    def _prepare_emit_locked(self) -> tuple[int, Path | None, SquadLiveState, list[Callable[[SquadLiveState], None]]]:
        self._seq += 1
        return (
            self._seq,
            self.status_file,
            self.state.model_copy(deep=True),
            list(self._listeners),
        )

    def _flush_emit(
        self,
        seq: int,
        status_file: Path | None,
        snap: SquadLiveState,
        listeners: list[Callable[[SquadLiveState], None]],
    ) -> None:
        # Persiste e notifica fora de `self._lock` (serializado por `_emit_lock`) para evitar deadlock ABBA
        # quando listeners com lock próprio (ex.: TerminalDashboard) chamam snapshot().
        with self._emit_lock:
            if seq <= self._emitted_seq:
                return
            self._emitted_seq = seq
            if status_file is not None:
                try:
                    status_file.parent.mkdir(parents=True, exist_ok=True)
                    payload = snap.model_dump_json(indent=2)
                    tmp = status_file.with_suffix(".tmp")
                    tmp.write_text(payload, encoding="utf-8")
                    try:
                        tmp.replace(status_file)
                    except OSError:
                        status_file.write_text(payload, encoding="utf-8")
                except Exception:
                    pass
            for cb in listeners:
                try:
                    cb(snap)
                except Exception:
                    pass
