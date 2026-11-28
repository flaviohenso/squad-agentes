"""Testes do Dashboard Live no terminal, ProgressTracker e persistência em live_status.json."""
from __future__ import annotations

import json
import subprocess
import threading
from io import StringIO
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from squad.cli.dashboard import PlainProgressReporter, TerminalDashboard, render_live_dashboard
from squad.cli.main import app
from squad.core.approval import AutoApprover, CLIApprover
from squad.core.events import ProgressTracker, SquadLiveState
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import Demand, DevTask
from squad.workflow.orchestrator import run_squad_workflow

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


def test_progress_tracker_tracks_dev_waves_milestones_and_persists_live_status(tmp_path: Path):
    status_file = tmp_path / "live_status.json"
    tracker = ProgressTracker(
        demand_key="CLI-80",
        demand_title="Processamento em lote",
        repo_name="clientes-api",
        provider="claude",
        model="sonnet",
        status_file=status_file,
    )
    t1 = DevTask(id="T1", title="DTOs", description="d1", parallelizable=True)
    t2 = DevTask(id="T2", title="Service", description="d2", parallelizable=True)
    t3 = DevTask(id="T3", title="Controller", description="d3", depends_on=["T1", "T2"], parallelizable=False)
    tracker.register_dev_plan([t1, t2, t3], [[t1, t2], [t3]])

    snap1 = tracker.snapshot()
    assert snap1.devs_total == 3 and snap1.total_waves == 2 and snap1.devs_running == 0
    assert snap1.agents["dev-t1"].wave == 1 and snap1.agents["dev-t3"].wave == 2

    tracker.set_wave(1, 2)
    tracker.update_agent("dev-t1", status="running", phase="Executando mvn -B test (1/3)", percent=75, add_tokens=(200, 50, 0.01))
    tracker.update_agent("dev-t2", status="running", phase="Gerando código via LLM", percent=45)

    snap2 = tracker.snapshot()
    assert snap2.devs_running == 2 and snap2.devs_done == 0
    assert snap2.overall_percent > 0 and snap2.overall_percent < 100
    assert status_file.is_file()
    persisted = SquadLiveState.model_validate_json(status_file.read_text(encoding="utf-8"))
    assert persisted.agents["dev-t1"].percent == 75
    assert persisted.input_tokens == 200 and persisted.output_tokens == 50

    tracker.finish_workflow(True)
    assert tracker.snapshot().overall_percent == 100
    assert tracker.snapshot().status == "done"


def test_render_live_dashboard_and_terminal_dashboard_suspend(tmp_path: Path):
    tracker = ProgressTracker(
        demand_key="CLI-81",
        demand_title="Dashboard terminal",
        repo_name="clientes-api",
        provider="claude",
        model="sonnet",
    )
    t1 = DevTask(id="T1", title="Criar DTO", description="d1")
    tracker.register_dev_plan([t1], [[t1]])
    tracker.update_agent("dev-t1", status="running", phase="Executando mvn -B test (1/3)", percent=75)

    console = Console(file=StringIO(), width=120, force_terminal=False)
    console.print(render_live_dashboard(tracker.snapshot()))
    rendered = console.file.getvalue()
    assert "SQUAD LIVE · CLI-81" in rendered
    assert "Agentes Dev: 1 criado(s) | Em execução: 1 | Concluídos: 0" in rendered
    assert "dev-t1" in rendered and "75%" in rendered

    events: list[str] = []
    dash = TerminalDashboard(tracker, console=console)
    orig_pause = dash.pause
    orig_resume = dash.resume
    dash.pause = lambda: (events.append("pause"), orig_pause())  # type: ignore[method-assign]
    dash.resume = lambda: (events.append("resume"), orig_resume())  # type: ignore[method-assign]
    tracker._suspend_hooks = [(dash.pause, dash.resume)]

    with dash:
        with tracker.suspend_display("Aprovação humana"):
            assert tracker.snapshot().status == "waiting_human"
            events.append("prompt")
    assert events == ["pause", "prompt", "resume"]


def test_plain_progress_reporter_emits_deduplicated_lines():
    tracker = ProgressTracker(demand_key="CLI-82")
    lines: list[str] = []
    PlainProgressReporter(tracker, emit=lines.append)

    tracker.update_agent("po-refiner", status="running", phase="Consultando RAG", percent=45)
    tracker.update_agent("po-refiner", status="running", phase="Consultando RAG", percent=45)  # duplicado
    tracker.update_agent("po-refiner", status="done", phase="Concluído", percent=100)
    tracker.add_event("po-refiner", "História refinada", level="success")

    assert sum("[po-refiner]  45%" in ln for ln in lines) == 1
    assert any("[po-refiner] 100% (done)" in ln for ln in lines)
    assert any("História refinada" in ln for ln in lines)


def test_orchestrator_updates_live_status_and_watch_command(tmp_path: Path):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = GitFlowManager(repo, init_if_missing=True)
    gf.ensure_repo()
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(repo)).returncode != 0:
        subprocess.run(["git", "commit", "-m", "chore: seed"], cwd=str(repo), check=True)
    subprocess.run(["git", "branch", "develop", "main"], cwd=str(repo), check=True)

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    rel_ctrl = "src/main/java/com/example/clientes/controller/ClienteController.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
    orig_ctrl = (repo / rel_ctrl).read_text(encoding="utf-8")

    class OkBuilder(BuildRunner):
        def run(self, repo: Path) -> BuildResult:
            return BuildResult(True, 0, "BUILD SUCCESS")

    class LiveFakeLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY, input_tokens=10, output_tokens=5)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT, input_tokens=10, output_tokens=5)
            if "agente 'po-refiner'" in sys_txt:
                return LLMResponse(text=json.dumps({
                    "demand_key": "CLI-83",
                    "summary": "s",
                    "business_goal": "g",
                    "user_stories": [{"persona": "P", "want": "w", "benefit": "b"}],
                    "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
                }), input_tokens=20, output_tokens=10)
            if "agente 'tech-lead'" in sys_txt:
                return LLMResponse(text=json.dumps({
                    "demand_key": "CLI-83",
                    "summary": "Design",
                    "approach": "Spring",
                    "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "d"}],
                    "tasks": [
                        {"id": "T1", "title": "Repo", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                        {"id": "T2", "title": "Service", "description": "d2", "parallelizable": True, "covers_criteria": ["AC-1"]},
                        {"id": "T3", "title": "Controller", "description": "d3", "depends_on": ["T1", "T2"], "parallelizable": False, "covers_criteria": ["AC-1"]},
                    ],
                    "qa_handoff": {"scope": "ok"},
                }), input_tokens=20, output_tokens=10)
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=json.dumps({
                    "demand_key": "CLI-83",
                    "exploration_summary": "ok",
                    "scenarios": [{"id": "SC-1", "title": "t", "category": "positive", "covers_criteria": ["AC-1"], "given": "g", "when": "w", "then": "t"}],
                }), input_tokens=20, output_tokens=10)
            if "agente 'dev-t1'" in sys_txt:
                return LLMResponse(text=json.dumps({"task_id": "T1", "summary": "ok", "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + "\n// t1\n"}]}), input_tokens=20, output_tokens=10)
            if "agente 'dev-t2'" in sys_txt:
                return LLMResponse(text=json.dumps({"task_id": "T2", "summary": "ok", "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t2\n"}]}), input_tokens=20, output_tokens=10)
            if "agente 'dev-t3'" in sys_txt:
                return LLMResponse(text=json.dumps({"task_id": "T3", "summary": "ok", "changes": [{"path": rel_ctrl, "action": "modify", "content": orig_ctrl + "\n// t3\n"}]}), input_tokens=20, output_tokens=10)
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=json.dumps({"demand_key": "CLI-83", "verdict": "approved", "summary": "ok", "build_passed": True, "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}]}), input_tokens=20, output_tokens=10)
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=json.dumps({"demand_key": "CLI-83", "decision": "accepted", "summary": "ok", "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}], "release_notes": "ok"}), input_tokens=20, output_tokens=10)
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    snapshots: list[SquadLiveState] = []
    lock = threading.Lock()
    tracker = ProgressTracker(demand_key="CLI-83")

    def _on_snap(st: SquadLiveState) -> None:
        with lock:
            snapshots.append(st)

    tracker.add_listener(_on_snap)

    demand = Demand(key="CLI-83", title="Teste dashboard", description="Demanda para validar telemetria em ondas.")
    wf = run_squad_workflow(demand, repo, LiveFakeLLM(), AutoApprover(), builder=OkBuilder(), run_build=True, resume=False, gitflow=gf, tracker=tracker)
    assert wf.status == "done"

    assert any(s.devs_total == 3 and s.total_waves == 2 for s in snapshots)
    assert any(0 < s.overall_percent < 100 for s in snapshots)
    assert any("dev-t1" in s.agents and s.agents["dev-t1"].percent == 75 for s in snapshots)

    live_file = repo / ".squad" / "demands" / "CLI-83" / "live_status.json"
    assert live_file.is_file()
    final_state = SquadLiveState.model_validate_json(live_file.read_text(encoding="utf-8"))
    assert final_state.overall_percent == 100 and final_state.devs_done == 3 and final_state.status == "done"

    watch_res = CliRunner().invoke(app, ["watch", "CLI-83", "--repo", str(repo), "--once"])
    assert watch_res.exit_code == 0 and "CLI-83" in watch_res.output and "100%" in watch_res.output


def test_cli_approver_accepts_optional_tracker():
    tracker = ProgressTracker(demand_key="CLI-84")
    app_cli = CLIApprover(tracker=tracker)
    assert app_cli.tracker is tracker


def test_terminal_dashboard_high_concurrency_no_deadlock(tmp_path: Path):
    """Regressão de deadlock ABBA entre TerminalDashboard._tick_loop e ProgressTracker.update_agent."""
    tracker = ProgressTracker(
        demand_key="CLI-85",
        demand_title="Stress concorrência",
        status_file=tmp_path / "live_status.json",
    )
    tasks = [DevTask(id=f"T{i}", title=f"Task {i}", description="d") for i in range(1, 6)]
    tracker.register_dev_plan(tasks, [tasks])

    console = Console(file=StringIO(), width=120, force_terminal=False)
    dash = TerminalDashboard(tracker, console=console, refresh_hz=60.0)
    errors: list[Exception] = []

    def _worker(tid: int) -> None:
        try:
            for pct in range(5, 101, 5):
                tracker.update_agent(
                    f"dev-t{tid}",
                    status="running" if pct < 100 else "done",
                    phase=f"Etapa {pct}%",
                    percent=pct,
                )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    with dash:
        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(1, 6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
            assert not t.is_alive(), "Deadlock detectado entre ProgressTracker e TerminalDashboard"

    assert not errors
    snap = tracker.snapshot()
    assert snap.devs_done == 5
    assert snap.devs_running == 0
