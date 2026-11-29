"""Subcomandos CLI para configuração e diagnóstico do canal remoto Telegram."""
from __future__ import annotations

import typer

from squad.core.events import ProgressTracker
from squad.core.remote import (
    TelegramBridge,
    UrllibTelegramTransport,
    discover_chat_candidates,
    format_telegram_dashboard,
    load_telegram_config,
    save_telegram_config,
    telegram_config_path,
)

telegram_app = typer.Typer(help="Configurar e testar integração opcional e fail-safe via Telegram")


@telegram_app.command("chat-id")
def chat_id_cmd(
    token: str | None = typer.Option(None, "--token", "-t", help="Token do bot gerado no @BotFather"),
    save: bool = typer.Option(False, "--save", help="Salvar token + chat_id detectado em ~/.squad/telegram.yaml"),
    enable: bool = typer.Option(True, "--enable/--no-enable", help="Ativar Telegram por padrão ao salvar"),
) -> None:
    """Descobre seu chat_id a partir da última mensagem enviada ao bot e opcionalmente salva a config."""
    cfg = load_telegram_config()
    bot_token = (token or cfg.bot_token).strip()
    if not bot_token:
        raise typer.BadParameter("Informe --token <BOT_TOKEN> ou configure SQUAD_TELEGRAM_BOT_TOKEN.")

    try:
        candidates = discover_chat_candidates(bot_token, UrllibTelegramTransport())
    except Exception as exc:
        typer.secho(f"Falha ao consultar api.telegram.org: {exc}", err=True)
        raise typer.Exit(1) from exc

    if not candidates:
        typer.echo("Nenhuma mensagem encontrada ainda. Abra seu bot no Telegram, toque em Start/envie 'oi' e rode novamente.")
        raise typer.Exit(1)

    typer.secho("Chats detectados nas últimas atualizações:", bold=True)
    for c in candidates:
        typer.echo(f"  • chat_id={c['chat_id']} ({c['type']}) | nome={c['title']} | msg='{c['last_text']}'")

    if save:
        chosen = candidates[-1]["chat_id"]
        new_cfg = cfg.model_copy(update={"bot_token": bot_token, "chat_id": chosen, "enabled": enable})
        path = save_telegram_config(new_cfg)
        typer.secho(f"\nConfiguração salva em {path} (chat_id={chosen}, enabled={enable}).", bold=True)


@telegram_app.command("check")
def check_cmd(
    token: str | None = typer.Option(None, "--token", "-t", help="Token do bot para validar"),
    chat_id: str | None = typer.Option(None, "--chat-id", "-c", help="Chat ID para validar"),
) -> None:
    """Valida token, chat_id e conectividade HTTPS com api.telegram.org (respeita proxy do sistema)."""
    cfg = load_telegram_config()
    eff = cfg.model_copy(
        update={
            "bot_token": (token or cfg.bot_token).strip(),
            "chat_id": (chat_id or cfg.chat_id).strip(),
        }
    )
    typer.echo(f"Arquivo de config: {telegram_config_path()} (enabled={cfg.enabled})")
    if not eff.bot_token:
        typer.secho("✖ Token não configurado (use `squad telegram chat-id --token ... --save`).", err=True)
        raise typer.Exit(1)
    if not eff.chat_id:
        typer.secho("✖ Chat ID não configurado (use `squad telegram chat-id --save`).", err=True)
        raise typer.Exit(1)

    tracker = ProgressTracker(demand_key="CHECK", demand_title="Verificação Telegram", repo_name="local")
    bridge = TelegramBridge(tracker, eff, transport=UrllibTelegramTransport())
    ok, info = bridge.probe()
    if ok:
        typer.secho(f"✔ Conectado ao Telegram Bot API como {info} (chat_id={eff.chat_id}).", bold=True)
        return
    typer.secho(f"✖ Sem conectividade/credencial válida no Telegram: {info}", err=True)
    typer.echo("Obs.: Na rede corporativa, execuções `squad run-workflow` continuarão normalmente no terminal.")
    raise typer.Exit(1)


@telegram_app.command("test")
def test_cmd() -> None:
    """Envia um card de dashboard de teste para o chat configurado."""
    cfg = load_telegram_config()
    if not cfg.bot_token or not cfg.chat_id:
        raise typer.BadParameter("Configure token e chat_id primeiro via `squad telegram chat-id --token ... --save`.")
    tracker = ProgressTracker(
        demand_key="TEST-TG",
        demand_title="Teste de conectividade Squad ↔ Telegram",
        repo_name="demo-api",
        provider="auto",
        model="demo",
    )
    tracker.set_pipeline_stage("po", "done")
    tracker.set_pipeline_stage("dev", "running")
    tracker.add_event("telegram", "Mensagem de teste enviada com sucesso.")
    transport = UrllibTelegramTransport()
    try:
        res = transport.call(
            cfg.bot_token,
            "sendMessage",
            {
                "chat_id": cfg.chat_id,
                "text": format_telegram_dashboard(tracker.snapshot()),
                "parse_mode": "HTML",
            },
            timeout=cfg.request_timeout_seconds,
        )
    except Exception as exc:
        typer.secho(f"✖ Falha ao enviar mensagem de teste: {exc}", err=True)
        raise typer.Exit(1) from exc
    msg_id = (res or {}).get("message_id")
    typer.secho(f"✔ Mensagem de teste entregue (message_id={msg_id}).", bold=True)


@telegram_app.command("enable")
def enable_cmd() -> None:
    """Ativa o envio automático do Telegram nas execuções (`enabled: true`)."""
    cfg = load_telegram_config()
    if not cfg.bot_token or not cfg.chat_id:
        raise typer.BadParameter("Configure token e chat_id primeiro via `squad telegram chat-id --token ... --save`.")
    path = save_telegram_config(cfg.model_copy(update={"enabled": True}))
    typer.echo(f"Telegram ativado em {path}.")


@telegram_app.command("disable")
def disable_cmd() -> None:
    """Desativa o envio automático do Telegram mantendo suas credenciais salvas."""
    cfg = load_telegram_config()
    path = save_telegram_config(cfg.model_copy(update={"enabled": False}))
    typer.echo(f"Telegram desativado em {path}.")
