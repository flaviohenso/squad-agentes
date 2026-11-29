"""Testes offline e determinísticos para o canal remoto fail-safe (Telegram Bot API)."""
from __future__ import annotations

import json
import queue
import stat
import threading
import time
from pathlib import Path

from typer.testing import CliRunner

import squad.cli.main as cli_main
import squad.cli.telegram as cli_telegram
from squad.core.approval import ApprovalResult, CLIApprover, Decision, Presentation
from squad.core.events import ProgressTracker
from squad.core.remote import (
    DualApprover,
    RemoteChannelError,
    TelegramBridge,
    TelegramConfig,
    UrllibTelegramTransport,
    discover_chat_candidates,
    format_telegram_dashboard,
    format_telegram_logs,
    format_telegram_tasks,
    load_telegram_config,
    resolve_telegram_enabled,
    save_telegram_config,
)
from squad.models import HumanImpedimentReport

from conftest import create_sample_java_repo


class FakeTelegramTransport:
    """Simulador offline da API Telegram Bot sem tráfego de rede."""

    def __init__(self, *, fail_methods: set[str] | None = None, fail_all: bool = False):
        self.fail_methods = fail_methods or set()
        self.fail_all = fail_all
        self._lock = threading.Lock()
        self._msg_seq = 100
        self._upd_seq = 1
        self._incoming: queue.Queue[dict] = queue.Queue()
        self.calls: list[tuple[str, dict | None]] = []
        self.sent_messages: list[dict] = []
        self.edited_messages: list[dict] = []
        self.cleared_markups: list[dict] = []
        self.answered_callbacks: list[dict] = []
        self.pending_discovery_updates: list[dict] = []

    def push_callback(self, chat_id: str | int, data: str, message_id: int = 101) -> None:
        with self._lock:
            uid = self._upd_seq
            self._upd_seq += 1
        self._incoming.put(
            {
                "update_id": uid,
                "callback_query": {
                    "id": f"cb-{uid}",
                    "data": data,
                    "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}},
                },
            }
        )

    def push_text(self, chat_id: str | int, text: str) -> None:
        with self._lock:
            uid = self._upd_seq
            self._upd_seq += 1
        self._incoming.put(
            {
                "update_id": uid,
                "message": {"message_id": 500 + uid, "text": text, "chat": {"id": chat_id, "type": "private"}},
            }
        )

    def call(self, bot_token: str, method: str, payload: dict | None = None, *, timeout: float = 5.0):
        with self._lock:
            self.calls.append((method, dict(payload) if payload else {}))
        if self.fail_all or method in self.fail_methods:
            raise RemoteChannelError(f"Bloqueio simulado de firewall corporativo em {method}")

        if method == "getMe":
            return {"id": 999, "is_bot": True, "username": "squad_corp_bot"}

        if method == "getUpdates":
            if payload and int(payload.get("timeout", 0)) == 0:
                if self.pending_discovery_updates:
                    batch = list(self.pending_discovery_updates)
                    self.pending_discovery_updates.clear()
                    return batch
                return []
            items: list[dict] = []
            try:
                items.append(self._incoming.get(timeout=0.05))
                while True:
                    items.append(self._incoming.get_nowait())
            except queue.Empty:
                pass
            return items

        if method == "sendMessage":
            with self._lock:
                self._msg_seq += 1
                mid = self._msg_seq
                rec = {"message_id": mid, **(payload or {})}
                self.sent_messages.append(rec)
            return {"message_id": mid, "text": (payload or {}).get("text", "")}

        if method == "editMessageText":
            with self._lock:
                self.edited_messages.append(dict(payload or {}))
            return {"message_id": (payload or {}).get("message_id")}

        if method == "editMessageReplyMarkup":
            with self._lock:
                self.cleared_markups.append(dict(payload or {}))
            return {"message_id": (payload or {}).get("message_id")}

        if method == "answerCallbackQuery":
            with self._lock:
                self.answered_callbacks.append(dict(payload or {}))
            return True

        return {}


def test_config_save_load_and_env_precedence(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "telegram.yaml"
    monkeypatch.setenv("SQUAD_TELEGRAM_CONFIG", str(cfg_path))
    monkeypatch.delenv("SQUAD_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("SQUAD_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("SQUAD_TELEGRAM_ENABLED", raising=False)

    saved = save_telegram_config(TelegramConfig(enabled=True, bot_token="tok-yaml", chat_id="111"))
    assert saved == cfg_path
    mode = stat.S_IMODE(cfg_path.stat().st_mode)
    assert mode == 0o600

    loaded = load_telegram_config()
    assert loaded.enabled is True
    assert loaded.bot_token == "tok-yaml"
    assert loaded.chat_id == "111"

    monkeypatch.setenv("SQUAD_TELEGRAM_BOT_TOKEN", "tok-env")
    monkeypatch.setenv("SQUAD_TELEGRAM_ENABLED", "0")
    overridden = load_telegram_config()
    assert overridden.bot_token == "tok-env"
    assert overridden.chat_id == "111"
    assert overridden.enabled is False

    assert resolve_telegram_enabled(True, False, overridden) is True
    assert resolve_telegram_enabled(False, True, loaded) is False
    assert resolve_telegram_enabled(None, True, overridden) is True
    assert resolve_telegram_enabled(None, False, overridden) is False


def test_failsafe_when_corporate_firewall_blocks_telegram(monkeypatch):
    tracker = ProgressTracker(demand_key="CLI-900", demand_title="Endereços <v2>", repo_name="clientes-api")
    transport = FakeTelegramTransport(fail_all=True)
    cfg = TelegramConfig(enabled=True, bot_token="tok", chat_id="12345", poll_timeout_seconds=1)
    bridge = TelegramBridge(tracker, cfg, transport=transport)

    # Nunca lança exceção; apenas degrada graciosamente
    assert bridge.start() is False
    assert bridge.is_active is False
    snap = tracker.snapshot()
    assert any(ev.agent == "telegram" and ev.level == "warning" for ev in snap.events)

    # DualApprover com remote_only=True deve cair no fallback CLIApprover quando bridge está offline
    cli = CLIApprover(tracker=tracker)
    monkeypatch.setattr("typer.prompt", lambda *args, **kwargs: "a")
    dual = DualApprover(cli, bridge, tracker=tracker, remote_only=True)
    res = dual.request(Presentation(agent="po", role="PO", understanding="u", plan=["p"], deliverables=["d"]))
    assert res.decision == Decision.APPROVE
    assert any("--remote-only fallback" in ev.message for ev in tracker.snapshot().events)


def test_dashboard_formatting_escapes_html_and_hides_source():
    tracker = ProgressTracker(
        demand_key="CLI-12",
        demand_title="Criar <Customer> & Saldo",
        repo_name="clientes-api",
        provider="agy",
        model="gemini-3",
    )
    tracker.set_pipeline_stage("po", "done")
    tracker.set_pipeline_stage("dev", "running")
    tracker.update_agent(
        "dev:TASK-1",
        kind="dev",
        task_id="TASK-1",
        task_title="CustomerDTO",
        wave=1,
        total_waves=2,
        status="running",
        phase="IMPLEMENTING",
        percent=45,
        add_tokens=(1200, 300, 0.0),
    )
    tracker.add_event("dev:TASK-1", "Alterado pacote <customer>")

    snap = tracker.snapshot()
    dash = format_telegram_dashboard(snap, now=snap.started_at + 65)
    assert "SQUAD LIVE · CLI-12" in dash
    assert "Criar &lt;Customer&gt; &amp; Saldo" in dash
    assert "<script>" not in dash
    assert "public class" not in dash

    tasks_html = format_telegram_tasks(snap)
    assert "TASK-1" in tasks_html and "45%" in tasks_html

    logs_html = format_telegram_logs(snap)
    assert "Alterado pacote &lt;customer&gt;" in logs_html


def test_bridge_live_dashboard_whitelist_and_commands():
    tracker = ProgressTracker(demand_key="CLI-20", demand_title="Pix Lote", repo_name="pix-api")
    transport = FakeTelegramTransport()
    cfg = TelegramConfig(enabled=True, bot_token="tok", chat_id="777", min_edit_interval_seconds=0.05, poll_timeout_seconds=1)
    bridge = TelegramBridge(tracker, cfg, transport=transport)
    assert bridge.start() is True
    try:
        # Aguarda primeiro envio do card dashboard
        deadline = time.monotonic() + 2.0
        while not transport.sent_messages and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(transport.sent_messages) >= 1
        assert "CLI-20" in transport.sent_messages[0]["text"]

        # Atualiza estado -> deve usar editMessageText no mesmo card
        tracker.set_pipeline_stage("po", "done")
        tracker.set_pipeline_stage("dev", "running")
        tracker.update_agent(
            "dev:TASK-1",
            kind="dev",
            task_id="TASK-1",
            task_title="Service",
            wave=1,
            total_waves=1,
            status="running",
            phase="IMPLEMENTING",
            percent=25,
        )
        deadline = time.monotonic() + 2.0
        while not transport.edited_messages and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(transport.edited_messages) >= 1

        # Remetente não autorizado precisa ser 100% ignorado
        before_count = len(transport.sent_messages)
        transport.push_text("999999", "/status")
        time.sleep(0.15)
        assert len(transport.sent_messages) == before_count

        # Comandos válidos do dono autorizado respondem corretamente
        transport.push_text("777", "/tasks")
        transport.push_text("777", "/logs")
        transport.push_text("777", "/ajuda")
        deadline = time.monotonic() + 2.0
        while len(transport.sent_messages) < before_count + 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        texts = [m["text"] for m in transport.sent_messages[before_count:]]
        assert any("Tarefas Dev" in t for t in texts)
        assert any("Eventos Recentes" in t for t in texts)
        assert any("Comandos Squad Bot" in t for t in texts)
    finally:
        bridge.stop()


def test_dual_approver_gates_via_telegram_and_stale_callback():
    tracker = ProgressTracker(demand_key="CLI-30", demand_title="Estorno", repo_name="pagamentos-api")
    transport = FakeTelegramTransport()
    cfg = TelegramConfig(enabled=True, bot_token="tok", chat_id="555", poll_timeout_seconds=1)
    bridge = TelegramBridge(tracker, cfg, transport=transport)
    assert bridge.start() is True
    try:
        dual = DualApprover(CLIApprover(tracker=tracker), bridge, tracker=tracker, remote_only=True)

        # Gate 1: Aprovação via botão inline
        def _approve_g1():
            time.sleep(0.08)
            transport.push_callback("555", "gate:G1:approve", message_id=transport.sent_messages[-1]["message_id"])

        threading.Thread(target=_approve_g1, daemon=True).start()
        res1 = dual.request(Presentation(agent="po", role="PO", understanding="u1", plan=["p1"], deliverables=["d1"]))
        assert res1.decision == Decision.APPROVE
        assert len(transport.cleared_markups) >= 1

        # Gate 2: Callback obsoleto de G1 deve ser ignorado; clique Editar + texto resolvem G2
        def _stale_then_edit_g2():
            time.sleep(0.08)
            transport.push_callback("555", "gate:G1:reject", message_id=101)
            time.sleep(0.08)
            transport.push_callback("555", "gate:G2:edit", message_id=102)
            time.sleep(0.08)
            transport.push_text("555", "Incluir validação de estorno parcial")

        threading.Thread(target=_stale_then_edit_g2, daemon=True).start()
        res2 = dual.review_report("PO", Path("/tmp/01_po_report.md"), ["Resumo OK"])
        assert res2.decision == Decision.EDIT
        assert "estorno parcial" in res2.feedback
        assert any("já foi encerrado" in cb["text"] for cb in transport.answered_callbacks)

        # Gate 3: Git strategy via botão
        threading.Thread(
            target=lambda: (time.sleep(0.08), transport.push_callback("555", "git:G3:trunk-based")),
            daemon=True,
        ).start()
        assert dual.ask_git_strategy("pagamentos-api") == "trunk-based"

        # Gate 4: Impedimento resolvido remotamente
        threading.Thread(
            target=lambda: (time.sleep(0.08), transport.push_text("555", "/resolver Aplicar taxa fixa de 2%")),
            daemon=True,
        ).start()
        imp = HumanImpedimentReport(
            impediment_id="IMP-1",
            demand_key="CLI-30",
            title="Regra de taxa ambígua",
            origin_summary="PO",
            business_impact="Alto",
            questions_for_human=["Qual percentual?"],
        )
        assert dual.resolve_impediment(imp) == "Aplicar taxa fixa de 2%"
    finally:
        bridge.stop()


def test_terminal_wins_race_and_closes_telegram_buttons():
    tracker = ProgressTracker(demand_key="CLI-40", demand_title="Race Test", repo_name="api")
    transport = FakeTelegramTransport()
    cfg = TelegramConfig(enabled=True, bot_token="tok", chat_id="888", poll_timeout_seconds=1)
    bridge = TelegramBridge(tracker, cfg, transport=transport)
    assert bridge.start() is True
    try:
        polled = False

        def _fake_poller_factory():
            def _poll(_wait_s: float):
                nonlocal polled
                if not polled:
                    polled = True
                    return "a"
                return None

            return _poll

        dual = DualApprover(
            CLIApprover(tracker=tracker),
            bridge,
            tracker=tracker,
            remote_only=False,
            terminal_poller_factory=_fake_poller_factory,
        )
        res = dual.request(Presentation(agent="tech-lead", role="Tech Lead", understanding="u", plan=["p"], deliverables=["d"]))
        assert res.decision == Decision.APPROVE
        assert len(transport.cleared_markups) == 1
        assert any("Respondido no terminal local" in m["text"] for m in transport.sent_messages)
    finally:
        bridge.stop()


def test_cli_telegram_commands_and_failsafe_run_workflow(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "tg.yaml"
    monkeypatch.setenv("SQUAD_TELEGRAM_CONFIG", str(cfg_path))
    monkeypatch.delenv("SQUAD_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("SQUAD_TELEGRAM_CHAT_ID", raising=False)

    fake = FakeTelegramTransport()
    fake.pending_discovery_updates = [
        {"update_id": 10, "message": {"chat": {"id": 424242, "type": "private", "first_name": "Flavio"}, "text": "/start"}}
    ]
    cands = discover_chat_candidates("fake-tok", fake)
    assert len(cands) == 1 and cands[0]["chat_id"] == "424242"

    fake.pending_discovery_updates = [
        {"update_id": 11, "message": {"chat": {"id": 424242, "type": "private", "first_name": "Flavio"}, "text": "/start"}}
    ]
    monkeypatch.setattr(cli_telegram, "UrllibTelegramTransport", lambda: fake)

    runner = CliRunner()
    res = runner.invoke(cli_main.app, ["telegram", "chat-id", "--token", "fake-tok", "--save"])
    assert res.exit_code == 0, res.output
    assert "424242" in res.output
    saved = load_telegram_config()
    assert saved.chat_id == "424242" and saved.enabled is True

    chk = runner.invoke(cli_main.app, ["telegram", "check"])
    assert chk.exit_code == 0, chk.output
    assert "@squad_corp_bot" in chk.output

    tst = runner.invoke(cli_main.app, ["telegram", "test"])
    assert tst.exit_code == 0, tst.output
    assert any("TEST-TG" in m["text"] for m in fake.sent_messages)

    # Desabilitar mantém credencial salva
    dis = runner.invoke(cli_main.app, ["telegram", "disable"])
    assert dis.exit_code == 0
    assert load_telegram_config().enabled is False

    # Se firewall corporativo bloquear Telegram durante run-workflow, workflow termina OK
    repo = create_sample_java_repo(tmp_path / "repo")
    demand_file = tmp_path / "CLI-55.json"
    demand_file.write_text(
        json.dumps({"key": "CLI-55", "title": "Teste Fail-safe", "description": "Validar fallback"}),
        encoding="utf-8",
    )

    def _blocked_call(self, bot_token, method, payload=None, *, timeout=5.0):
        raise RemoteChannelError("Proxy corporativo bloqueou api.telegram.org")

    monkeypatch.setattr(UrllibTelegramTransport, "call", _blocked_call)

    from squad.workflow.orchestrator import SquadWorkflowResult

    monkeypatch.setattr(
        "squad.workflow.orchestrator.run_squad_workflow",
        lambda *args, **kwargs: SquadWorkflowResult(demand_key="CLI-55", status="done", pr_url="https://git/pr/55"),
    )
    monkeypatch.setattr(
        "squad.workflow.report.format_terminal_summary",
        lambda repo_p, wf, rep_p: f"RESUMO {wf.demand_key} status={wf.status}",
    )

    wf_res = runner.invoke(
        cli_main.app,
        ["run-workflow", str(demand_file), "--repo", str(repo), "--telegram", "--no-dashboard"],
    )
    assert wf_res.exit_code == 0, wf_res.output
    assert "RESUMO CLI-55 status=done" in wf_res.output
    live_data = json.loads((repo / ".squad" / "demands" / "CLI-55" / "live_status.json").read_text(encoding="utf-8"))
    assert any(ev["agent"] == "telegram" and ev["level"] == "warning" for ev in live_data["events"])
