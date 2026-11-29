"""Subcomandos CLI para roteamento de modelos e esforço por papel (`squad models ...`)."""
from __future__ import annotations

from pathlib import Path
import os
import shutil

from rich.console import Console
from rich.table import Table
import typer

from squad.core.config import AgentConfig, load_agent_config
from squad.core.routing import (
    ModelRouter,
    load_models_config,
    models_config_path,
    save_default_models_config,
)

models_app = typer.Typer(help="Inspecionar e configurar o roteamento de modelos e esforço por papel/perfil")

_AGENT_DIRS = ("po", "techlead", "dev", "qa_explorer", "qa_tester", "po_acceptor")


def _load_builtin_agent_configs() -> list[AgentConfig]:
    base = Path(__file__).resolve().parents[1] / "agents"
    configs: list[AgentConfig] = []
    for d in _AGENT_DIRS:
        agent_dir = base / d
        if (agent_dir / "agent.yaml").is_file():
            configs.append(load_agent_config(agent_dir))
    return configs


def _resolve_provider_name(provider: str) -> str:
    low = (provider or os.environ.get("SQUAD_PROVIDER") or "auto").strip().lower()
    if low == "auto":
        if shutil.which("agy"):
            return "agy"
        if shutil.which("claude"):
            return "claude"
        return "agy"
    if low in ("antigravity", "agy"):
        return "agy"
    if low in ("claude", "claude-code", "claudecode"):
        return "claude"
    raise typer.BadParameter(f"Provedor inválido: '{provider}'. Use auto, agy ou claude.")


@models_app.command("show")
def show_models_cmd(
    provider: str = typer.Option("auto", "--provider", help="Provedor alvo: auto, agy ou claude"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento: eco, balanced ou quality"),
    model: str | None = typer.Option(None, "--model", help="Simular override global de --model"),
    effort: str | None = typer.Option(None, "--effort", help="Simular override global de --effort"),
    config: Path | None = typer.Option(None, "--config", help="Caminho alternativo para models.yaml"),
) -> None:
    """Exibe a matriz efetiva de (papel, etapa, tier, modelo, esforço e origem)."""
    prov = _resolve_provider_name(provider)
    cfg_path = config or models_config_path()
    cfg = load_models_config(cfg_path)
    try:
        router = ModelRouter(prov, cfg, profile=profile, cli_model=model, cli_effort=effort)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e

    configs = _load_builtin_agent_configs()
    rows = router.describe_matrix(configs)
    for c in configs:
        if c.name == "tech-lead":
            rows.append(
                router.resolve(
                    c.name,
                    stage="review",
                    default_tier=c.tier,
                    agent_model=c.model,
                    agent_effort=c.effort,
                )
            )
            break

    console = Console()
    cfg_status = f"{cfg_path} (ativo)" if cfg_path.is_file() else f"{cfg_path} (padrão interno; use `squad models init`)"
    console.print(
        f"[bold]Roteamento efetivo[/bold] — Provider: [cyan]{router.provider_name}[/cyan] | "
        f"Perfil: [green]{router.profile}[/green]\nConfig: {cfg_status}"
    )

    table = Table(show_header=True, header_style="bold")
    table.add_column("Papel")
    table.add_column("Etapa")
    table.add_column("Tier")
    table.add_column("Modelo")
    table.add_column("Effort")
    table.add_column("Origem")

    for r in rows:
        table.add_row(
            r.role,
            r.stage,
            r.tier,
            r.model or "(padrão CLI)",
            r.effort or "(padrão CLI)",
            r.source,
        )
    console.print(table)


@models_app.command("init")
def init_models_cmd(
    force: bool = typer.Option(False, "--force", help="Sobrescrever models.yaml existente"),
    path: Path | None = typer.Option(None, "--path", help="Caminho de destino (padrão: ~/.squad/models.yaml)"),
) -> None:
    """Cria o arquivo modelo `~/.squad/models.yaml` para customização de tiers e overrides por papel."""
    target = path or models_config_path()
    if target.exists() and not force:
        typer.secho(
            f"Arquivo já existe em {target}. Use --force para sobrescrever ou edite-o diretamente.",
            fg=typer.colors.YELLOW,
        )
        raise typer.Exit(0)
    saved = save_default_models_config(target, overwrite=force)
    typer.secho(f"Configuração de roteamento criada em: {saved}", fg=typer.colors.GREEN)
    typer.echo("Inspecione a matriz efetiva com: squad models show")
