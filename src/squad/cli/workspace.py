"""Comandos `squad workspace ...`: catálogo híbrido de projetos (auto-scan + registro explícito)."""
from __future__ import annotations

import json
from pathlib import Path

import typer

from squad.models import Demand
from squad.rag.workspace import (
    load_workspace,
    register_project,
    remove_project,
    route_demand,
    scan_and_register,
    workspace_file_path,
)

workspace_app = typer.Typer(help="Gerencia o catálogo híbrido de repositórios/projetos de API (multi-repo e monorepo)")


@workspace_app.command("scan")
def scan_cmd(
    root: Path = typer.Argument(..., exists=True, file_okay=False, help="Diretório raiz (pasta de repos ou monorepo)"),
) -> None:
    """Descobre automaticamente todas as APIs Java/Maven/Gradle dentro do diretório raiz e as registra no catálogo."""
    entries = scan_and_register(root)
    typer.echo(f"{len(entries)} projeto(s) descoberto(s) e indexado(s) em {workspace_file_path()}:")
    for e in entries:
        typer.echo(f"  - {e.name:<22} ({e.path}) | endpoints={len(e.endpoints)} | tags={', '.join(e.tags)}")


@workspace_app.command("add")
def add_cmd(
    repo: Path = typer.Argument(..., exists=True, file_okay=False, help="Caminho do repositório da API"),
    tag: list[str] = typer.Option(None, "--tag", "-t", help="Tags adicionais de negócio/Jira (repetível)"),
) -> None:
    """Registra explicitamente um repositório de API no catálogo."""
    entry = register_project(repo, tags=tag)
    typer.echo(f"Projeto '{entry.name}' registrado em {workspace_file_path()} (tags: {', '.join(entry.tags)})")


@workspace_app.command("remove")
def remove_cmd(name_or_path: str = typer.Argument(..., help="Nome ou caminho do projeto a remover")) -> None:
    """Remove um projeto do catálogo de workspace."""
    if remove_project(name_or_path):
        typer.echo(f"Projeto '{name_or_path}' removido do catálogo.")
    else:
        raise typer.BadParameter(f"Projeto '{name_or_path}' não encontrado no catálogo.")


@workspace_app.command("list")
def list_cmd() -> None:
    """Lista todos os repositórios/projetos registrados no catálogo."""
    cat = load_workspace()
    if not cat.projects:
        typer.echo(f"(catálogo vazio em {workspace_file_path()} — use `squad workspace scan <pasta>` ou `squad workspace add <repo>`)")
        return
    for p in cat.projects:
        status = "ATIVO" if p.enabled else "INATIVO"
        typer.secho(f"[{status}] {p.name} -> {p.path}", bold=True)
        typer.echo(f"  Tags: {', '.join(p.tags)} | Entidades/Classes: {', '.join(p.entities[:6])}")
        typer.echo(f"  Endpoints ({len(p.endpoints)}): {', '.join(p.endpoints[:5])}")


@workspace_app.command("route")
def route_cmd(
    demand_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Arquivo da demanda (.json, .txt, .md ou .xml do Jira)"),
) -> None:
    """Analisa uma demanda e mostra quais projetos do catálogo são afetados (sem gastar tokens de LLM)."""
    from squad.workflow.intake import load_demand_file

    loaded = load_demand_file(demand_file)
    for w in loaded.warnings:
        typer.secho(f"[Aviso Jira/Intake] {w}", fg=typer.colors.YELLOW)
    demand = loaded.demand
    matches = route_demand(demand)
    if not matches:
        typer.secho("Nenhum projeto compatível encontrado para esta demanda.", fg=typer.colors.RED)
        raise typer.Exit(1)
    typer.secho(f"Projetos afetados pela demanda {demand.key} ({demand.title}):", bold=True)
    for m in matches:
        typer.echo(f"  * {m.name:<20} score={m.score:<5} ({m.path})")
        typer.echo(f"    Motivos: {'; '.join(m.reasons)}")
