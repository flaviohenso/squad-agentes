"""Dashboard ao vivo no terminal (`rich.Live`) e monitor `squad watch` via `live_status.json`."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from squad.core.events import AgentTaskState, ProgressTracker, SquadLiveState

STAGE_LABELS = {
    "po": "PO",
    "tech-lead": "Tech Lead",
    "qa-explorer": "QA Explorer",
    "dev": "Devs",
    "tech-lead-review": "TL Review",
    "qa-tester": "QA Tester",
    "po-acceptor": "PO Aceite",
    "rag-curator": "RAG",
}

STATUS_STYLE = {
    "waiting": ("⏳ AGUARDANDO", "dim"),
    "running": ("⚙ EXECUTANDO", "bold cyan"),
    "waiting_approval": ("✋ APROVAÇÃO", "bold yellow"),
    "retrying": ("↻ RETRY", "bold yellow"),
    "done": ("✔ CONCLUÍDO", "bold green"),
    "resumed": ("⏭ RETOMADO", "green"),
    "skipped": ("↷ PULADO", "dim"),
    "impeded": ("🚧 IMPEDIDO", "bold yellow"),
    "blocked": ("⚠ BLOQUEADO", "bold red"),
    "rejected": ("🚫 REJEITADO", "bold red"),
    "failed": ("✖ FALHOU", "bold red"),
}

EVENT_STYLE = {
    "info": "white",
    "success": "green",
    "warning": "yellow",
    "error": "bold red",
}


def _bar(percent: int, width: int = 16) -> str:
    pct = max(0, min(100, percent))
    filled = int(round((pct / 100.0) * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    m, s = divmod(secs, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h:02d}h{m:02d}m"
    return f"{m:02d}m{s:02d}s"


def render_live_dashboard(state: SquadLiveState, now: float | None = None) -> Panel:
    """Renderiza o estado atual da Squad como um painel `rich` compacto e informativo."""
    ts_now = now if now is not None else time.time()
    elapsed = _fmt_duration(ts_now - state.started_at)

    # 1. Cabeçalho
    title_part = f" — {state.demand_title[:55]}" if state.demand_title else ""
    meta_parts = [f"Repo: {state.repo_name or 'n/d'}"]
    if state.branch_name:
        meta_parts.append(f"Branch: {state.branch_name}")
    if state.provider or state.model:
        prov = state.provider or "auto"
        mod = state.model or "padrão"
        meta_parts.append(f"LLM: {prov} ({mod})")
    meta_parts.append(f"Tempo: {elapsed}")
    meta_parts.append(f"Tokens: {state.input_tokens:,} in / {state.output_tokens:,} out")

    overall_color = "green" if state.status == "done" else ("red" if state.status == "failed" else "cyan")
    prog_text = Text()
    prog_text.append("Progresso Geral: ", style="bold")
    prog_text.append(f"[{_bar(state.overall_percent, 24)}] {state.overall_percent:>3}%", style=f"bold {overall_color}")
    if state.current_stage:
        prog_text.append(f"   |   Etapa atual: {state.current_stage}", style="dim")

    header_block = Group(
        Text(" | ".join(meta_parts), style="dim"),
        prog_text,
    )

    # 2. Esteira Macro (Pipeline)
    pipe_text = Text("Pipeline: ", style="bold")
    keys = list(state.pipeline.keys())
    for i, k in enumerate(keys):
        st = state.pipeline[k]
        lbl = STAGE_LABELS.get(k, k)
        if st in ("done", "resumed"):
            icon, style = "✔", "green"
        elif st == "skipped":
            icon, style = "↷", "dim"
        elif st == "running":
            if k == "dev" and state.devs_total > 0:
                lbl = f"Devs {state.devs_done}/{state.devs_total}"
            icon, style = "⚙", "bold cyan"
        elif st in ("failed", "blocked", "rejected"):
            icon, style = "✖", "bold red"
        elif st == "impeded":
            icon, style = "🚧", "yellow"
        else:
            icon, style = "⏳", "dim"
        pipe_text.append(f"{icon} {lbl}", style=style)
        if i < len(keys) - 1:
            pipe_text.append(" → ", style="dim")

    # 3. Tabela de Agentes e Tasks Dev
    dev_summary = (
        f"Agentes Dev: {state.devs_total} criado(s) | "
        f"Em execução: {state.devs_running} | "
        f"Concluídos: {state.devs_done}"
    )
    if state.total_waves > 0:
        dev_summary += f" | Onda: {max(1, state.current_wave)}/{state.total_waves}"
    if state.devs_failed > 0:
        dev_summary += f" | Falhas/Impedidos: {state.devs_failed}"

    tbl = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
    tbl.add_column("Agente", style="bold", no_wrap=True, width=17)
    tbl.add_column("Papel / Tarefa", ratio=2)
    tbl.add_column("Onda", justify="center", width=5)
    tbl.add_column("Status", no_wrap=True, width=14)
    tbl.add_column("Executando agora", ratio=2)
    tbl.add_column("Progresso", no_wrap=True, width=18)
    tbl.add_column("Tempo", justify="right", width=7)

    ordered = _sort_agents(list(state.agents.values()))
    for a in ordered:
        lbl, st_style = STATUS_STYLE.get(a.status, (a.status, "white"))
        task_desc = f"{a.task_id}: {a.task_title}" if a.task_id and a.task_title else (a.role or a.agent)
        wave_txt = f"{a.wave}/{a.total_waves}" if a.wave and a.total_waves else "-"
        dur = (
            a.duration_seconds
            if a.finished_at is not None
            else ((ts_now - a.started_at) if a.started_at is not None else 0.0)
        )
        bar_color = "green" if a.percent == 100 else ("yellow" if a.status in ("retrying", "waiting_approval") else "cyan")
        prog_cell = Text(f"{_bar(a.percent, 10)} {a.percent:>3}%", style=bar_color)
        tbl.add_row(
            a.agent,
            task_desc[:42],
            wave_txt,
            Text(lbl, style=st_style),
            (a.phase or "-")[:42],
            prog_cell,
            _fmt_duration(dur) if (a.started_at or a.duration_seconds) else "-",
        )

    if not ordered:
        tbl.add_row("-", "Inicializando agentes...", "-", Text("⏳ AGUARDANDO", style="dim"), "-", "-", "-")

    # 4. Eventos Recentes
    ev_lines: list[Text] = []
    for ev in state.events[-5:]:
        ln = Text()
        ln.append(f"{ev.timestamp} ", style="dim")
        ln.append(f"[{ev.agent}] ", style="bold")
        ln.append(ev.message, style=EVENT_STYLE.get(ev.level, "white"))
        ev_lines.append(ln)
    if not ev_lines:
        ev_lines.append(Text("Aguardando primeiros eventos...", style="dim"))

    body = Group(
        header_block,
        Text(""),
        pipe_text,
        Text(""),
        Text(dev_summary, style="bold white"),
        tbl,
        Text("Eventos recentes:", style="bold dim"),
        *ev_lines,
    )
    border = "green" if state.status == "done" else ("red" if state.status == "failed" else "cyan")
    return Panel(
        body,
        title=f"[bold]SQUAD LIVE · {state.demand_key}{title_part}[/bold]",
        border_style=border,
    )


def _sort_agents(agents: list[AgentTaskState]) -> list[AgentTaskState]:
    order = {
        "po": 1,
        "tech-lead": 2,
        "qa-explorer": 3,
        "dev": 4,
        "tech-lead-review": 5,
        "qa-tester": 6,
        "po-acceptor": 7,
        "rag-curator": 8,
    }
    return sorted(agents, key=lambda a: (order.get(a.stage_key, 99), a.wave or 0, a.agent))


class TerminalDashboard:
    """Gerencia o `rich.Live` no terminal com thread de refresh para tempo decorrido e pausa segura para prompts."""

    def __init__(self, tracker: ProgressTracker, console: Console | None = None, refresh_hz: float = 4.0):
        self.tracker = tracker
        self.console = console or Console()
        self.refresh_hz = refresh_hz
        self._live: Live | None = None
        self._stop_event = threading.Event()
        self._ticker: threading.Thread | None = None
        self._paused = False
        self._lock = threading.Lock()
        self.tracker.add_listener(self._on_update)
        self.tracker.register_suspend_hooks(self.pause, self.resume)

    def _on_update(self, state: SquadLiveState) -> None:
        with self._lock:
            if self._live is not None and not self._paused:
                self._live.update(render_live_dashboard(state), refresh=True)

    def _tick_loop(self) -> None:
        interval = 1.0 / max(1.0, self.refresh_hz)
        while not self._stop_event.wait(interval):
            snap = self.tracker.snapshot()
            with self._lock:
                if self._live is not None and not self._paused:
                    self._live.update(render_live_dashboard(snap), refresh=True)

    def start(self) -> None:
        snap = self.tracker.snapshot()
        with self._lock:
            if self._live is not None:
                return
            self._live = Live(
                render_live_dashboard(snap),
                console=self.console,
                refresh_per_second=self.refresh_hz,
                transient=False,
            )
            self._live.start()
            self._stop_event.clear()
            self._ticker = threading.Thread(target=self._tick_loop, daemon=True)
            self._ticker.start()

    def pause(self) -> None:
        with self._lock:
            self._paused = True
            if self._live is not None:
                self._live.stop()

    def resume(self) -> None:
        snap = self.tracker.snapshot()
        with self._lock:
            self._paused = False
            if self._live is not None:
                self._live.start()
                self._live.update(render_live_dashboard(snap), refresh=True)

    def stop(self) -> None:
        self._stop_event.set()
        if self._ticker is not None:
            self._ticker.join(timeout=1.0)
            self._ticker = None
        snap = self.tracker.snapshot()
        with self._lock:
            self._paused = False
            if self._live is not None:
                self._live.update(render_live_dashboard(snap), refresh=True)
                self._live.stop()
                self._live = None

    def __enter__(self) -> "TerminalDashboard":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


class PlainProgressReporter:
    """Fallback de log linear (sem ANSI/curses) quando `--no-dashboard` ou saída não-interativa."""

    def __init__(self, tracker: ProgressTracker, emit=None):
        self._seen_events = 0
        self._last_sig: dict[str, tuple[str, str, int]] = {}
        self._emit = emit or print
        self._lock = threading.Lock()
        tracker.add_listener(self._on_update)

    def _on_update(self, state: SquadLiveState) -> None:
        with self._lock:
            for ag, st in state.agents.items():
                sig = (st.status, st.phase, st.percent)
                if self._last_sig.get(ag) != sig:
                    self._last_sig[ag] = sig
                    if st.phase or st.status in ("done", "failed", "blocked", "impeded", "rejected"):
                        self._emit(f"[{ag}] {st.percent:>3}% ({st.status}) - {st.phase or st.task_title}")
            if len(state.events) > self._seen_events:
                for ev in state.events[self._seen_events :]:
                    self._emit(f"[{ev.timestamp}] [{ev.agent}] {ev.message}")
                self._seen_events = len(state.events)


def watch_live_status(status_file: Path, poll_interval: float = 0.5, console: Console | None = None, once: bool = False) -> None:
    """Acompanha em tempo real o arquivo `live_status.json` de uma demanda em execução."""
    cons = console or Console()
    while not status_file.is_file():
        if once:
            raise FileNotFoundError(f"Arquivo de status ao vivo não encontrado: {status_file}")
        cons.print(f"[dim]Aguardando início da execução em {status_file}...[/dim]")
        time.sleep(poll_interval)

    def _load() -> SquadLiveState:
        return SquadLiveState.model_validate_json(status_file.read_text(encoding="utf-8"))

    if once:
        cons.print(render_live_dashboard(_load()))
        return

    with Live(render_live_dashboard(_load()), console=cons, refresh_per_second=2) as live:
        try:
            while True:
                try:
                    st = _load()
                    live.update(render_live_dashboard(st), refresh=True)
                    if st.status in ("done", "failed"):
                        break
                except Exception:
                    pass
                time.sleep(poll_interval)
        except KeyboardInterrupt:
            pass
