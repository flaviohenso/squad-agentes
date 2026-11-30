"""Canal remoto assíncrono (Telegram Bot API) fail-safe para acompanhamento live e aprovação remota."""
from __future__ import annotations

from dataclasses import dataclass, field
import html
import json
import os
from pathlib import Path
import select
import ssl
import sys
import threading
import time
from typing import Any, Callable, Literal, Protocol
import urllib.error
import urllib.request

import yaml
from pydantic import BaseModel, Field

from squad.core.approval import ApprovalResult, Approver, Decision, Presentation
from squad.core.events import ProgressTracker, SquadLiveState
from squad.core.security import redact_secrets, restrict_file_permissions
from squad.models import HumanImpedimentReport

TELEGRAM_API_BASE = "https://api.telegram.org"


class RemoteChannelError(RuntimeError):
    """Erro de transporte/rede ao comunicar com o canal remoto."""


class TelegramConfig(BaseModel):
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    allowed_user_ids: list[str] = Field(default_factory=list)
    min_edit_interval_seconds: float = 3.0
    poll_timeout_seconds: int = 20
    request_timeout_seconds: float = 5.0


def telegram_config_path() -> Path:
    custom = os.environ.get("SQUAD_TELEGRAM_CONFIG")
    return Path(custom) if custom else Path.home() / ".squad" / "telegram.yaml"


def load_telegram_config(cfg_path: Path | None = None) -> TelegramConfig:
    path = cfg_path or telegram_config_path()
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    cfg = TelegramConfig.model_validate(data) if data else TelegramConfig()
    env_tok = os.environ.get("SQUAD_TELEGRAM_BOT_TOKEN", "").strip()
    env_chat = os.environ.get("SQUAD_TELEGRAM_CHAT_ID", "").strip()
    env_users = os.environ.get("SQUAD_TELEGRAM_ALLOWED_USER_IDS", "").strip()
    env_enabled = os.environ.get("SQUAD_TELEGRAM_ENABLED", "").strip().lower()
    updates: dict[str, Any] = {}
    if env_tok:
        updates["bot_token"] = env_tok
    if env_chat:
        updates["chat_id"] = env_chat
    if env_users:
        updates["allowed_user_ids"] = [u.strip() for u in env_users.split(",") if u.strip()]
    if env_enabled in ("1", "true", "sim", "yes", "on"):
        updates["enabled"] = True
    elif env_enabled in ("0", "false", "nao", "não", "no", "off"):
        updates["enabled"] = False
    return cfg.model_copy(update=updates) if updates else cfg


def save_telegram_config(cfg: TelegramConfig, cfg_path: Path | None = None) -> Path:
    path = cfg_path or telegram_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    restrict_file_permissions(path.parent, is_dir=True)
    payload = yaml.safe_dump(cfg.model_dump(), sort_keys=False, allow_unicode=True)
    path.write_text(payload, encoding="utf-8")
    restrict_file_permissions(path, is_dir=False)
    return path


class TelegramTransport(Protocol):
    def call(self, bot_token: str, method: str, payload: dict[str, Any] | None = None, *, timeout: float = 5.0) -> Any: ...


class UrllibTelegramTransport:
    """Cliente HTTPS puro em stdlib (respeita HTTP(S)_PROXY / SSL_CERT_FILE do usuário, zero dependências extras)."""

    def __init__(self) -> None:
        self._ssl_ctx = ssl.create_default_context()

    def call(
        self,
        bot_token: str,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 5.0,
    ) -> Any:
        url = f"{TELEGRAM_API_BASE}/bot{bot_token}/{method}"
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._ssl_ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = redact_secrets(exc.read().decode("utf-8", errors="replace")[:300], extra_secrets=(bot_token,))
            raise RemoteChannelError(f"Telegram HTTP {exc.code} em {method}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            safe_exc = redact_secrets(str(exc), extra_secrets=(bot_token,))
            raise RemoteChannelError(f"Falha de rede no Telegram ({method}): {safe_exc}") from exc

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RemoteChannelError(f"Resposta JSON inválida do Telegram ({method})") from exc
        if not parsed.get("ok"):
            desc = redact_secrets(str(parsed.get("description", parsed)), extra_secrets=(bot_token,))
            raise RemoteChannelError(f"Erro Telegram ({method}): {desc}")
        return parsed.get("result")


# ---------------- Formatação segura (sem vazar código-fonte) ----------------
def _bar(percent: int, width: int = 12) -> str:
    pct = max(0, min(100, int(percent)))
    filled = int(round((pct / 100.0) * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_dur(seconds: float) -> str:
    secs = max(0, int(seconds))
    m, s = divmod(secs, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h:02d}h{m:02d}m"
    return f"{m:02d}m{s:02d}s"


_STAGE_NAMES = {
    "po": "PO",
    "tech-lead": "Tech Lead",
    "qa-explorer": "QA Explorer",
    "dev": "Devs",
    "tech-lead-review": "TL Review",
    "qa-tester": "QA Tester",
    "po-acceptor": "PO Aceite",
    "rag-curator": "RAG",
}

_STAGE_ICON = {
    "pending": "⏳",
    "running": "⚙",
    "waiting_approval": "✋",
    "done": "✔",
    "resumed": "⏭",
    "skipped": "↷",
    "failed": "✖",
    "blocked": "⚠",
    "rejected": "🚫",
    "impeded": "🚧",
}


def format_telegram_dashboard(state: SquadLiveState, now: float | None = None) -> str:
    ts_now = now if now is not None else time.time()
    elapsed = _fmt_dur(ts_now - state.started_at)
    e = html.escape
    status_badge = {
        "running": "⚙ EXECUTANDO",
        "waiting_human": "✋ AGUARDANDO APROVAÇÃO",
        "done": "✅ CONCLUÍDO",
        "failed": "❌ INTERROMPIDO / FALHOU",
    }.get(state.status, state.status)

    lines = [
        f"<b>SQUAD LIVE · {e(state.demand_key)}</b> — {e(status_badge)}",
    ]
    if state.demand_title:
        lines.append(f"<i>{e(state.demand_title[:90])}</i>")
    lines.append(
        f"Repo: <code>{e(state.repo_name or 'n/d')}</code> | Tempo: <code>{elapsed}</code> | "
        f"Tokens: <code>{state.input_tokens + state.output_tokens:,}</code>"
    )
    if state.branch_name:
        lines.append(f"Branch: <code>{e(state.branch_name)}</code>")
    lines.append(
        f"<b>Geral:</b> <code>[{_bar(state.overall_percent)}] {state.overall_percent}%</code>"
        + (f" ({e(state.current_stage)})" if state.current_stage else "")
    )

    pipe_items = []
    for k, st in state.pipeline.items():
        lbl = _STAGE_NAMES.get(k, k)
        if k == "dev" and st == "running" and state.devs_total > 0:
            lbl = f"Devs {state.devs_done}/{state.devs_total}"
        pipe_items.append(f"{_STAGE_ICON.get(st, '•')} {e(lbl)}")
    if pipe_items:
        lines.append("<b>Pipeline:</b> " + " → ".join(pipe_items))

    if state.devs_total > 0:
        lines.append(
            f"<b>Devs:</b> {state.devs_done}/{state.devs_total} concluído(s)"
            + (f" | {state.devs_running} ativo(s)" if state.devs_running else "")
            + (f" | Onda {max(1, state.current_wave)}/{state.total_waves}" if state.total_waves else "")
        )

    running_agents = [a for a in state.agents.values() if a.status in ("running", "retrying", "waiting_approval")]
    if running_agents:
        lines.append("<b>Ativos agora:</b>")
        for a in running_agents[:5]:
            title = f"{a.task_id}: {a.task_title}" if a.task_id else a.agent
            lines.append(f"• <code>{e(title[:48])}</code> — {a.percent}% ({e(a.phase or a.status)})")

    if state.events:
        lines.append("<b>Últimos eventos:</b>")
        for ev in state.events[-3:]:
            lines.append(f"<code>{e(ev.timestamp)}</code> [{e(ev.agent)}] {e(ev.message[:90])}")

    lines.append("<i>Comandos: /status | /tasks | /logs | /ajuda</i>")
    return "\n".join(lines)[:4000]


def format_telegram_tasks(state: SquadLiveState) -> str:
    e = html.escape
    devs = [a for a in state.agents.values() if a.kind == "dev"]
    if not devs:
        return f"<b>{e(state.demand_key)}</b>: Nenhuma tarefa Dev planejada ainda."
    devs.sort(key=lambda a: (a.wave or 0, a.agent))
    lines = [f"<b>Tarefas Dev · {e(state.demand_key)} ({state.devs_done}/{state.devs_total})</b>"]
    for d in devs:
        ic = _STAGE_ICON.get(d.status, "•")
        lines.append(
            f"{ic} <code>{e(d.task_id or d.agent)}</code> (Onda {d.wave or '-'}/{d.total_waves or '-'}) "
            f"<b>{d.percent}%</b> — {e(d.task_title[:45])}\n"
            f"   <i>{e(d.phase or d.status)}</i>"
        )
    return "\n".join(lines)[:4000]


def format_telegram_logs(state: SquadLiveState) -> str:
    e = html.escape
    if not state.events:
        return f"<b>{e(state.demand_key)}</b>: Sem eventos registrados ainda."
    lines = [f"<b>Eventos Recentes · {e(state.demand_key)}</b>"]
    for ev in state.events[-10:]:
        lines.append(f"• <code>{e(ev.timestamp)}</code> <b>[{e(ev.agent)}]</b> {e(ev.message)}")
    return "\n".join(lines)[:4000]


@dataclass
class _PendingGate:
    gate_id: str
    kind: Literal["approval", "git", "impediment"]
    event: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    waiting_text_for: Literal["edit", "reject"] | None = None
    message_id: int | None = None
    summary_title: str = ""
    closed: bool = False


class TelegramBridge:
    """Ponte bidirecional fail-safe para monitoramento live e aprovação via Telegram Bot API."""

    def __init__(
        self,
        tracker: ProgressTracker,
        cfg: TelegramConfig,
        transport: TelegramTransport | None = None,
    ):
        self.tracker = tracker
        self.cfg = cfg
        self.transport: TelegramTransport = transport or UrllibTelegramTransport()
        self.chat_id = str(cfg.chat_id).strip()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._dirty = threading.Event()
        self._latest_state: SquadLiveState | None = None
        self._dashboard_msg_id: int | None = None
        self._last_dashboard_text: str = ""
        self._last_edit_ts: float = 0.0
        self._active = False
        self._degraded_warned = False
        self._gate_seq = 0
        self._pending: _PendingGate | None = None
        self._sender_thread: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None
        self._poll_offset = 0

    @property
    def is_active(self) -> bool:
        return self._active and not self._stop.is_set()

    def probe(self) -> tuple[bool, str]:
        """Verifica rapidamente se token e conectividade HTTPS estão acessíveis."""
        if not self.cfg.bot_token or not self.chat_id:
            return False, "SQUAD_TELEGRAM_BOT_TOKEN ou SQUAD_TELEGRAM_CHAT_ID não configurado."
        try:
            me = self.transport.call(
                self.cfg.bot_token,
                "getMe",
                timeout=min(3.5, self.cfg.request_timeout_seconds),
            )
            username = (me or {}).get("username") or "bot"
            return True, f"@{username}"
        except Exception as exc:
            return False, str(exc)

    def start(self) -> bool:
        ok, info = self.probe()
        if not ok:
            self._warn_degraded(info)
            return False
        self._active = True
        self._stop.clear()
        self._drain_stale_updates()
        self.tracker.add_listener(self._on_state_update)
        self._latest_state = self.tracker.snapshot()
        self._dirty.set()
        self._sender_thread = threading.Thread(target=self._sender_loop, name="squad-tg-sender", daemon=True)
        self._poll_thread = threading.Thread(target=self._poll_loop, name="squad-tg-poll", daemon=True)
        self._sender_thread.start()
        self._poll_thread.start()
        self.tracker.add_event("telegram", f"Canal remoto conectado ({info}).", level="info")
        return True

    def stop(self) -> None:
        if not self._active:
            return
        self._latest_state = self.tracker.snapshot()
        self._dirty.set()
        self._flush_dashboard_now()
        self._stop.set()
        self._dirty.set()
        if self._sender_thread is not None:
            self._sender_thread.join(timeout=2.0)
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=1.5)
        self._active = False

    def _warn_degraded(self, reason: str) -> None:
        with self._lock:
            if self._degraded_warned:
                return
            self._degraded_warned = True
        self.tracker.add_event(
            "telegram",
            f"Indisponível ({reason[:90]}); seguindo normalmente no terminal.",
            level="warning",
        )

    def _drain_stale_updates(self) -> None:
        try:
            updates = self.transport.call(
                self.cfg.bot_token,
                "getUpdates",
                {"timeout": 0, "limit": 50},
                timeout=min(3.0, self.cfg.request_timeout_seconds),
            )
            if isinstance(updates, list) and updates:
                self._poll_offset = max(int(u.get("update_id", 0)) for u in updates) + 1
        except Exception:
            pass

    def _on_state_update(self, state: SquadLiveState) -> None:
        with self._lock:
            self._latest_state = state
        self._dirty.set()

    def _safe_call(self, method: str, payload: dict[str, Any], *, timeout: float | None = None) -> Any:
        try:
            return self.transport.call(
                self.cfg.bot_token,
                method,
                payload,
                timeout=timeout or self.cfg.request_timeout_seconds,
            )
        except Exception as exc:
            if "message is not modified" not in str(exc).lower():
                self._warn_degraded(str(exc))
            return None

    def _flush_dashboard_now(self) -> None:
        with self._lock:
            state = self._latest_state
            msg_id = self._dashboard_msg_id
            last_txt = self._last_dashboard_text
        if state is None:
            return
        text = format_telegram_dashboard(state)
        if text == last_txt and msg_id is not None:
            return
        if msg_id is None:
            res = self._safe_call(
                "sendMessage",
                {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_notification": True},
            )
            if isinstance(res, dict) and res.get("message_id"):
                with self._lock:
                    self._dashboard_msg_id = int(res["message_id"])
                    self._last_dashboard_text = text
                    self._last_edit_ts = time.monotonic()
        else:
            res = self._safe_call(
                "editMessageText",
                {"chat_id": self.chat_id, "message_id": msg_id, "text": text, "parse_mode": "HTML"},
            )
            if res is not None:
                with self._lock:
                    self._last_dashboard_text = text
                    self._last_edit_ts = time.monotonic()

    def _sender_loop(self) -> None:
        while not self._stop.is_set():
            # Atualiza card live do dashboard respeitando throttle mínimo
            if self._dirty.is_set():
                now_mono = time.monotonic()
                with self._lock:
                    st = self._latest_state
                    elapsed = now_mono - self._last_edit_ts
                force = st is not None and st.status in ("done", "failed", "waiting_human")
                if force or elapsed >= self.cfg.min_edit_interval_seconds:
                    self._dirty.clear()
                    self._flush_dashboard_now()

            self._dirty.wait(timeout=0.4)

    def _poll_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                updates = self.transport.call(
                    self.cfg.bot_token,
                    "getUpdates",
                    {
                        "offset": self._poll_offset,
                        "timeout": self.cfg.poll_timeout_seconds,
                        "allowed_updates": ["message", "callback_query"],
                    },
                    timeout=float(self.cfg.poll_timeout_seconds) + 5.0,
                )
                backoff = 1.0
                if isinstance(updates, list):
                    for upd in updates:
                        uid = int(upd.get("update_id", 0))
                        if uid >= self._poll_offset:
                            self._poll_offset = uid + 1
                        self._handle_update(upd)
            except Exception as exc:
                self._warn_degraded(str(exc))
                if self._stop.wait(timeout=backoff):
                    break
                backoff = min(15.0, backoff * 2)

    def _is_authorized_sender(self, sender_obj: dict[str, Any] | None) -> bool:
        allowed = [str(u).strip() for u in (self.cfg.allowed_user_ids or []) if str(u).strip()]
        if not allowed:
            return True
        uid = str((sender_obj or {}).get("id", "")).strip()
        return bool(uid and uid in allowed)

    def _handle_update(self, upd: dict[str, Any]) -> None:
        if "callback_query" in upd and isinstance(upd["callback_query"], dict):
            cq = upd["callback_query"]
            msg = cq.get("message") or {}
            sender_chat = str((msg.get("chat") or {}).get("id", ""))
            if sender_chat != self.chat_id or not self._is_authorized_sender(cq.get("from")):
                return
            self._handle_callback(str(cq.get("id", "")), str(cq.get("data", "")))
            return

        msg = upd.get("message")
        if not isinstance(msg, dict):
            return
        sender_chat = str((msg.get("chat") or {}).get("id", ""))
        if sender_chat != self.chat_id or not self._is_authorized_sender(msg.get("from")):
            return
        text = str(msg.get("text") or "").strip()[:2000]
        if text:
            self._handle_text_command(text)

    def _answer_callback(self, callback_id: str, text: str) -> None:
        if callback_id:
            self._safe_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    def _handle_callback(self, callback_id: str, data: str) -> None:
        parts = data.split(":", 2)
        if len(parts) != 3:
            return
        prefix, gate_id, action = parts
        cb_note: str | None = None
        follow_msg: str | None = None
        clear_msg_id: int | None = None
        with self._lock:
            p = self._pending
            if p is None or p.closed or p.gate_id != gate_id:
                cb_note = f"Gate {gate_id} já foi encerrado."
            elif prefix == "gate" and p.kind == "approval":
                if action == "approve":
                    p.result = ApprovalResult(decision=Decision.APPROVE)
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    cb_note = f"✔ {gate_id} aprovado."
                elif action == "reject":
                    p.result = ApprovalResult(decision=Decision.REJECT, feedback="Rejeitado remotamente via Telegram.")
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    cb_note = f"❌ {gate_id} rejeitado."
                elif action == "edit":
                    p.waiting_text_for = "edit"
                    cb_note = "Envie as instruções no chat."
                    follow_msg = f"✏️ <b>[{gate_id}]</b> Envie agora as instruções de ajuste como mensagem de texto (ou <code>/cancelar</code>)."
            elif prefix == "git" and p.kind == "git":
                if action in ("gitflow", "trunk-based"):
                    p.result = action
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    cb_note = f"✔ Estratégia {action} selecionada."
            elif prefix == "imp" and p.kind == "impediment":
                if action == "pause":
                    p.result = None
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    cb_note = "⏸ Execução pausada; use `squad resolve` depois."

        if cb_note is not None:
            self._answer_callback(callback_id, cb_note)
        if clear_msg_id is not None:
            self._safe_call(
                "editMessageReplyMarkup",
                {"chat_id": self.chat_id, "message_id": clear_msg_id, "reply_markup": {"inline_keyboard": []}},
            )
            if cb_note:
                self._send_text(f"{html.escape(cb_note)}", disable_notification=True)
        if follow_msg is not None:
            self._send_text(follow_msg)

    def _handle_text_command(self, text: str) -> None:
        low = text.strip().lower()
        cmd = low.split()[0]

        if cmd in ("/status", "status"):
            self._send_text(format_telegram_dashboard(self.tracker.snapshot()))
            return
        if cmd in ("/tasks", "tasks", "/tarefas", "tarefas"):
            self._send_text(format_telegram_tasks(self.tracker.snapshot()))
            return
        if cmd in ("/logs", "logs", "/eventos", "eventos"):
            self._send_text(format_telegram_logs(self.tracker.snapshot()))
            return
        if cmd in ("/ajuda", "ajuda", "/help", "help", "/start"):
            self._send_text(
                "<b>Comandos Squad Bot:</b>\n"
                "• <code>/status</code> — dashboard ao vivo atual\n"
                "• <code>/tasks</code> — status por tarefa Dev\n"
                "• <code>/logs</code> — últimos 10 eventos\n"
                "• <code>/a</code> ou <code>a</code> — aprovar gate aberto\n"
                "• <code>/e &lt;instrução&gt;</code> — editar com feedback\n"
                "• <code>/r &lt;motivo&gt;</code> — rejeitar gate aberto\n"
                "• <code>g</code> / <code>t</code> — escolher Git Flow ou Trunk-Based\n"
                "• <code>/resolver &lt;decisão&gt;</code> — responder impedimento"
            )
            return

        reply_msg: str | None = None
        clear_msg_id: int | None = None
        with self._lock:
            p = self._pending
            if p is None or p.closed:
                reply_msg = "Nenhum gate aguardando resposta no momento. Use <code>/status</code> para acompanhar."
            elif p.waiting_text_for == "edit":
                if low in ("/cancelar", "cancelar"):
                    p.waiting_text_for = None
                    reply_msg = f"Edição cancelada para <b>{p.gate_id}</b>. Use os botões ou <code>/a</code> / <code>/r</code>."
                else:
                    p.result = ApprovalResult(decision=Decision.EDIT, feedback=text.strip())
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"✏️ <b>[{p.gate_id}]</b> Instruções recebidas e aplicadas."
            elif p.kind == "approval":
                # Suporta prefixo opcional #G1 ou G1
                cleaned = text.strip()
                if cleaned.upper().startswith((f"#{p.gate_id}", p.gate_id)):
                    parts = cleaned.split(None, 1)
                    cleaned = parts[1].strip() if len(parts) > 1 else ""
                clow = cleaned.lower()
                ccmd = clow.split()[0] if clow else ""
                rest = cleaned[len(cleaned.split()[0]) :].strip() if cleaned else ""
                if ccmd in ("/a", "a", "aprovar", "ok", "sim"):
                    p.result = ApprovalResult(decision=Decision.APPROVE)
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"✔ <b>[{p.gate_id}]</b> Aprovado via Telegram."
                elif ccmd in ("/r", "r", "rejeitar", "nao", "não"):
                    p.result = ApprovalResult(decision=Decision.REJECT, feedback=rest or "Rejeitado via Telegram.")
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"❌ <b>[{p.gate_id}]</b> Rejeitado via Telegram."
                elif ccmd in ("/e", "e", "editar"):
                    if rest:
                        p.result = ApprovalResult(decision=Decision.EDIT, feedback=rest)
                        p.closed = True
                        clear_msg_id = p.message_id
                        if self._pending is p:
                            self._pending = None
                        p.event.set()
                        reply_msg = f"✏️ <b>[{p.gate_id}]</b> Edição aplicada."
                    else:
                        p.waiting_text_for = "edit"
                        reply_msg = f"✏️ <b>[{p.gate_id}]</b> Envie agora as instruções de ajuste."
            elif p.kind == "git":
                if low in ("g", "/g", "gitflow", "/gitflow", "git-flow"):
                    p.result = "gitflow"
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"✔ <b>[{p.gate_id}]</b> Estratégia Git Flow selecionada."
                elif low in ("t", "/t", "trunk", "/trunk", "trunk-based", "trunkbased"):
                    p.result = "trunk-based"
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"✔ <b>[{p.gate_id}]</b> Estratégia Trunk-Based selecionada."
            elif p.kind == "impediment":
                if low in ("p", "/p", "pausar", "pause", "/pausar"):
                    p.result = None
                    p.closed = True
                    clear_msg_id = p.message_id
                    if self._pending is p:
                        self._pending = None
                    p.event.set()
                    reply_msg = f"⏸ <b>[{p.gate_id}]</b> Execução pausada; use <code>squad resolve</code> depois."
                else:
                    sol = text[len("/resolver") :].strip() if low.startswith("/resolver") else text.strip()
                    if sol:
                        p.result = sol
                        p.closed = True
                        clear_msg_id = p.message_id
                        if self._pending is p:
                            self._pending = None
                        p.event.set()
                        reply_msg = f"✔ <b>[{p.gate_id}]</b> Resolução humana registrada via Telegram."

        if clear_msg_id is not None:
            self._safe_call(
                "editMessageReplyMarkup",
                {"chat_id": self.chat_id, "message_id": clear_msg_id, "reply_markup": {"inline_keyboard": []}},
            )
        if reply_msg is not None:
            self._send_text(reply_msg, disable_notification=True)

    def _send_text(self, html_text: str, reply_markup: dict[str, Any] | None = None, *, disable_notification: bool = False) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": html_text[:4000],
            "parse_mode": "HTML",
            "disable_notification": disable_notification,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._safe_call("sendMessage", payload)
        return int(res["message_id"]) if isinstance(res, dict) and res.get("message_id") else None

    def open_gate(
        self,
        kind: Literal["approval", "git", "impediment"],
        title: str,
        body_html: str,
        buttons: list[list[dict[str, str]]] | Callable[[str], list[list[dict[str, str]]]],
    ) -> _PendingGate:
        with self._lock:
            self._gate_seq += 1
            gid = f"G{self._gate_seq}"
            gate = _PendingGate(gate_id=gid, kind=kind, summary_title=title)
            self._pending = gate
        resolved_buttons = (
            buttons(gid)
            if callable(buttons)
            else [
                [{**btn, "callback_data": btn["callback_data"].replace("{gate_id}", gid)} for btn in row]
                for row in buttons
            ]
        )
        msg = f"✋ <b>[{gid}] {html.escape(title)}</b>\n{body_html}"
        msg_id = self._send_text(msg, reply_markup={"inline_keyboard": resolved_buttons}, disable_notification=False)
        with self._lock:
            if self._pending is gate and msg_id is not None:
                gate.message_id = msg_id
        return gate

    def close_gate(self, gate: _PendingGate, resolution_note: str) -> None:
        with self._lock:
            gate.closed = True
            gate.event.set()
            if self._pending is gate:
                self._pending = None
            msg_id = gate.message_id
        if msg_id is not None:
            self._safe_call(
                "editMessageReplyMarkup",
                {"chat_id": self.chat_id, "message_id": msg_id, "reply_markup": {"inline_keyboard": []}},
            )
            self._send_text(f"✔ <b>[{gate.gate_id}]</b> {html.escape(resolution_note)}", disable_notification=True)
        elif self.is_active:
            self._send_text(f"✔ <b>[{gate.gate_id}]</b> {html.escape(resolution_note)}", disable_notification=True)

    def try_claim_terminal(self, gate: _PendingGate) -> bool:
        """Tenta reivindicar o gate pelo terminal antes que o Telegram responda."""
        with self._lock:
            if gate.closed:
                return False
            gate.closed = True
            gate.event.set()
            if self._pending is gate:
                self._pending = None
            return True

    def notify_milestone(self, text_html: str) -> None:
        if self.is_active:
            self._send_text(text_html, disable_notification=False)


# ---------------- Descoberta de chat_id e resolução de flag ----------------
def resolve_telegram_enabled(flag: bool | None, remote_only: bool, cfg: TelegramConfig) -> bool:
    if flag is False:
        return False
    if flag is True or remote_only:
        return True
    return bool(cfg.enabled)


def discover_chat_candidates(
    bot_token: str,
    transport: TelegramTransport | None = None,
    *,
    timeout: float = 5.0,
) -> list[dict[str, str]]:
    """Consulta `getUpdates` e lista os chats que enviaram mensagem recentemente ao bot."""
    client = transport or UrllibTelegramTransport()
    updates = client.call(bot_token, "getUpdates", {"timeout": 0, "limit": 50}, timeout=timeout)
    seen: dict[str, dict[str, str]] = {}
    if not isinstance(updates, list):
        return []
    for upd in updates:
        if not isinstance(upd, dict):
            continue
        msg = upd.get("message") or (upd.get("callback_query") or {}).get("message") or {}
        chat = msg.get("chat") or {}
        cid = str(chat.get("id") or "").strip()
        if not cid:
            continue
        seen[cid] = {
            "chat_id": cid,
            "type": str(chat.get("type") or "private"),
            "title": str(chat.get("title") or chat.get("username") or chat.get("first_name") or ""),
            "last_text": str(msg.get("text") or "")[:60],
        }
    return list(seen.values())


# ---------------- Approver Híbrido (Terminal + Telegram simultâneos) ----------------
def _default_terminal_poller() -> Callable[[float], str | None] | None:
    """Retorna leitor não-bloqueante de uma linha do terminal (POSIX/Windows), ou None se não for TTY."""
    try:
        is_tty = sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return None
    if not is_tty:
        return None

    if os.name == "nt":
        try:
            import msvcrt  # type: ignore[import-not-found]
        except ImportError:
            return None
        buf: list[str] = []

        def _poll_win(wait_s: float) -> str | None:
            deadline = time.monotonic() + wait_s
            while True:
                while msvcrt.kbhit():
                    ch = msvcrt.getwche()
                    if ch in ("\r", "\n"):
                        sys.stdout.write("\n")
                        sys.stdout.flush()
                        line = "".join(buf)
                        buf.clear()
                        return line
                    if ch in ("\x08", "\b"):
                        if buf:
                            buf.pop()
                    elif ch == "\x03":
                        raise KeyboardInterrupt
                    else:
                        buf.append(ch)
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.05)

        return _poll_win

    def _poll_posix(wait_s: float) -> str | None:
        try:
            ready, _, _ = select.select([sys.stdin], [], [], wait_s)
        except (OSError, ValueError):
            return None
        if not ready:
            return None
        line = sys.stdin.readline()
        if line == "":
            return None
        return line.rstrip("\r\n")

    return _poll_posix


class DualApprover(Approver):
    """Coordena aprovações no terminal local e no Telegram simultaneamente (com fallback seguro)."""

    def __init__(
        self,
        cli: Any,
        bridge: TelegramBridge | None,
        tracker: ProgressTracker | None = None,
        *,
        remote_only: bool = False,
        terminal_poller_factory: Callable[[], Callable[[float], str | None] | None] | None = None,
    ):
        self.cli = cli
        self.bridge = bridge
        self.tracker = tracker or getattr(cli, "tracker", None)
        self.remote_only = remote_only
        self._poller_factory = terminal_poller_factory or _default_terminal_poller

    def _suspend(self, reason: str):
        if self.tracker is not None:
            return self.tracker.suspend_display(reason)
        return self.cli._suspend(reason)

    def _bridge_ready(self) -> bool:
        ready = self.bridge is not None and self.bridge.is_active
        if not ready and self.remote_only and self.tracker is not None:
            self.tracker.add_event(
                "telegram",
                "--remote-only fallback para terminal (canal Telegram indisponível).",
                level="warning",
            )
        return ready

    def _wait_gate(
        self,
        gate: _PendingGate,
        parse_terminal_line: Callable[[str], tuple[str, Any] | None],
        terminal_invalid_msg: str,
        follow_up_terminal: Callable[[str, Any], Any] | None = None,
    ) -> Any:
        poller = None if self.remote_only else self._poller_factory()
        while not gate.event.is_set():
            if poller is None:
                gate.event.wait(timeout=0.25)
                continue
            line = poller(0.15)
            if line is None:
                continue
            parsed = parse_terminal_line(line)
            if parsed is None:
                import typer

                if terminal_invalid_msg:
                    typer.echo(terminal_invalid_msg)
                continue
            action, value = parsed
            assert self.bridge is not None
            if not self.bridge.try_claim_terminal(gate):
                break
            self.bridge.close_gate(gate, "Respondido no terminal local.")
            if follow_up_terminal is not None:
                return follow_up_terminal(action, value)
            return value

        import typer

        typer.echo(f"\n✔ [{gate.gate_id}] Respondido via Telegram.")
        return gate.result

    @staticmethod
    def _approval_buttons(gid: str) -> list[list[dict[str, str]]]:
        return [
            [
                {"text": "✅ Aprovar", "callback_data": f"gate:{gid}:approve"},
                {"text": "✏️ Editar", "callback_data": f"gate:{gid}:edit"},
            ],
            [
                {"text": "❌ Rejeitar", "callback_data": f"gate:{gid}:reject"},
            ],
        ]

    @staticmethod
    def _parse_approval_choice(line: str) -> tuple[str, Any] | None:
        ans = line.strip().lower()
        if ans in ("a", "aprovar", "y", "s"):
            return ("approve", ApprovalResult(decision=Decision.APPROVE))
        if ans in ("r", "rejeitar", "n"):
            return ("reject", None)
        if ans in ("e", "editar"):
            return ("edit", None)
        return None

    @staticmethod
    def _follow_up_approval(action: str, value: Any, *, edit_prompt: str = "Instruções adicionais") -> ApprovalResult:
        if action == "approve" and isinstance(value, ApprovalResult):
            return value
        import typer

        if action == "reject":
            return ApprovalResult(decision=Decision.REJECT, feedback=typer.prompt("Motivo", default=""))
        return ApprovalResult(decision=Decision.EDIT, feedback=typer.prompt(edit_prompt))

    def request(self, presentation: Presentation) -> ApprovalResult:
        if not self._bridge_ready():
            return self.cli.request(presentation)

        import typer

        assert self.bridge is not None
        e = html.escape
        plan_lines = "\n".join(f"{i}. {e(s)}" for i, s in enumerate(presentation.plan[:6], 1))
        if len(presentation.plan) > 6:
            plan_lines += f"\n<i>... +{len(presentation.plan) - 6} etapa(s)</i>"
        deliv = ", ".join(e(d) for d in presentation.deliverables[:5])
        body = (
            f"<b>Papel:</b> {e(presentation.role)} · <code>{e(presentation.agent)}</code>\n"
            f"<b>Entendimento:</b> {e(presentation.understanding[:500])}\n"
            f"<b>Plano:</b>\n{plan_lines}\n"
            f"<b>Entregáveis:</b> {deliv}"
        )
        with self._suspend(f"Aprovação humana: {presentation.agent}"):
            typer.secho(f"\n=== {presentation.role} · {presentation.agent} ===", bold=True)
            typer.echo(f"Entendimento: {presentation.understanding}")
            typer.echo("Plano:")
            for i, step in enumerate(presentation.plan, 1):
                typer.echo(f"  {i}. {step}")
            typer.echo("Entregáveis: " + "; ".join(presentation.deliverables))

            gate = self.bridge.open_gate(
                "approval",
                f"{presentation.role} ({presentation.agent})",
                body,
                buttons=self._approval_buttons,
            )
            if self.remote_only:
                typer.echo(f"[Telegram] Aguardando resposta remota para [{gate.gate_id}]...")
            else:
                typer.echo("Iniciar? [a]provar / [e]ditar / [r]ejeitar (ou responda via Telegram):")
            return self._wait_gate(
                gate,
                self._parse_approval_choice,
                "Opção inválida. Use [a]provar / [e]ditar / [r]ejeitar:",
                follow_up_terminal=self._follow_up_approval,
            )

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        if not self._bridge_ready():
            return self.cli.ask_git_strategy(repo_name, main_branch=main_branch)

        import typer

        assert self.bridge is not None
        e = html.escape
        body = (
            f"A branch <code>develop</code> não foi encontrada em <code>{e(repo_name)}</code>.\n"
            f"Escolha a estratégia de branches a partir de <code>{e(main_branch)}</code>:\n"
            f"• <b>Git Flow</b>: cria <code>develop</code> e ramifica dela\n"
            f"• <b>Trunk-Based</b>: ramifica direto de <code>{e(main_branch)}</code>"
        )
        with self._suspend(f"Estratégia Git ({repo_name})"):
            typer.secho(f"\n=== Configuração de Versionamento Git · {repo_name} ===", bold=True)
            typer.echo(
                f"A branch 'develop' não foi encontrada no repositório '{repo_name}'.\n"
                f"  [g] Git Flow    -> cria 'develop' a partir de '{main_branch}'\n"
                f"  [t] Trunk-Based -> ramifica diretamente de '{main_branch}'"
            )
            gate = self.bridge.open_gate(
                "git",
                f"Estratégia Git · {repo_name}",
                body,
                buttons=lambda gid: [
                    [
                        {"text": "🌿 Git Flow", "callback_data": f"git:{gid}:gitflow"},
                        {"text": "🚀 Trunk-Based", "callback_data": f"git:{gid}:trunk-based"},
                    ]
                ],
            )
            if self.remote_only:
                typer.echo(f"[Telegram] Aguardando estratégia Git para [{gate.gate_id}]...")
            else:
                typer.echo("Estratégia do projeto? [g]itflow / [t]runk-based (ou via Telegram):")

            def _parse_git(line: str) -> tuple[str, str] | None:
                ans = line.strip().lower()
                if ans in ("g", "gitflow", "git-flow"):
                    return ("gitflow", "gitflow")
                if ans in ("t", "trunk", "trunk-based", "trunkbased", "trackbased", "track-based"):
                    return ("trunk-based", "trunk-based")
                return None

            return self._wait_gate(gate, _parse_git, "Opção inválida. Use [g]itflow / [t]runk-based:")

    def resolve_impediment(self, report: HumanImpedimentReport) -> str | None:
        if not self._bridge_ready():
            return self.cli.resolve_impediment(report)

        import typer

        assert self.bridge is not None
        e = html.escape
        q_lines = "\n".join(f"{i}. {e(q)}" for i, q in enumerate(report.questions_for_human[:6], 1))
        body = (
            f"<b>Demanda:</b> <code>{e(report.demand_key)}</code> ({e(report.impediment_id)})\n"
            f"<b>Título:</b> {e(report.title)}\n"
            f"<b>Impacto:</b> {e(report.business_impact[:400])}\n"
            f"<b>Perguntas:</b>\n{q_lines}\n\n"
            f"<i>Responda com <code>/resolver sua decisão</code> ou clique em Pausar.</i>"
        )
        with self._suspend(f"Resolução de impedimento ({report.impediment_id})"):
            typer.secho(
                f"\n=== RELATÓRIO DE IMPEDIMENTO PARA RESOLUÇÃO HUMANA · {report.demand_key} ({report.impediment_id}) ===",
                bold=True,
            )
            typer.echo(f"Título: {report.title}")
            typer.echo(f"Origem: {report.origin_summary}")
            typer.echo(f"Impacto de Negócio: {report.business_impact}")
            for i, q in enumerate(report.questions_for_human, 1):
                typer.echo(f"  {i}. {q}")

            gate = self.bridge.open_gate(
                "impediment",
                f"Impedimento · {report.demand_key}",
                body,
                buttons=lambda gid: [[{"text": "⏸ Pausar (resolver depois)", "callback_data": f"imp:{gid}:pause"}]],
            )
            if self.remote_only:
                typer.echo(f"[Telegram] Aguardando resolução remota para [{gate.gate_id}]...")
            else:
                typer.echo("Digite a solução humana (ou 'pausar', ou responda via Telegram):")

            def _parse_imp(line: str) -> tuple[str, str | None]:
                ans = line.strip()
                if not ans or ans.lower() in ("p", "pausar", "pause", "sair"):
                    return ("pause", None)
                return ("resolve", ans)

            return self._wait_gate(gate, _parse_imp, "")

    def review_report(self, title: str, report_path: str | Path, summary_lines: list[str]) -> ApprovalResult:
        if not self._bridge_ready():
            return self.cli.review_report(title, report_path, summary_lines)

        import typer

        assert self.bridge is not None
        e = html.escape
        bullets = "\n".join(f"• {e(line[:220])}" for line in summary_lines[:8])
        rep_name = Path(report_path).name
        body = f"{bullets}\n📄 <code>{e(rep_name)}</code>"
        with self._suspend(f"Revisão pós-relatório: {title}"):
            typer.secho(f"\n=== Revisão do Relatório · {title} ===", bold=True)
            for line in summary_lines:
                typer.echo(f"  • {line}")
            typer.echo(f"  📄 Relatório salvo em: {report_path}")

            gate = self.bridge.open_gate("approval", f"Revisão · {title}", body, buttons=self._approval_buttons)
            if self.remote_only:
                typer.echo(f"[Telegram] Aguardando revisão remota para [{gate.gate_id}]...")
            else:
                typer.echo("Prosseguir? [a]provar / [e]ditar / [r]ejeitar (ou via Telegram):")
            return self._wait_gate(
                gate,
                self._parse_approval_choice,
                "Opção inválida. Use [a]provar / [e]ditar / [r]ejeitar:",
                follow_up_terminal=lambda act, val: self._follow_up_approval(act, val, edit_prompt="Ajustes solicitados"),
            )


TelegramApprover = DualApprover

