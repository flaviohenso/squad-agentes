"""Subcomandos CLI para gerenciamento do cache local persistente de LLM (`squad cache ...`)."""
from __future__ import annotations

from pathlib import Path

import typer

from squad.core.cache import LLMCache

cache_app = typer.Typer(help="Inspecionar e limpar o cache local persistente de respostas de LLM (SQLite)")


@cache_app.command("stats")
def cache_stats_cmd(
    db: Path | None = typer.Option(None, "--db", help="Caminho do banco SQLite de cache (padrão: ~/.squad/llm_cache.db)"),
) -> None:
    """Exibe estatísticas do cache local (entradas, hits, tokens economizados e tamanho)."""
    cache = LLMCache(db_path=db)
    s = cache.stats()
    typer.secho("Estatísticas do Cache Local de LLM (SQLite)", bold=True)
    typer.echo(f"  Arquivo           : {s['db_path']}")
    typer.echo(f"  Entradas          : {s['entries']}")
    typer.echo(f"  Total de Hits     : {s['total_hits']}")
    typer.echo(f"  Tokens Economizados: {s['tokens_saved']:,}")
    if s["cost_saved_usd"] > 0:
        typer.echo(f"  Custo Economizado : US$ {s['cost_saved_usd']:.4f}")
    typer.echo(f"  Tamanho em Disco  : {s['size_kb']:.1f} KB")
    typer.echo(f"  TTL Configurado   : {s['ttl_hours']:.1f}h")


@cache_app.command("clear")
def cache_clear_cmd(
    db: Path | None = typer.Option(None, "--db", help="Caminho do banco SQLite de cache (padrão: ~/.squad/llm_cache.db)"),
) -> None:
    """Remove todas as entradas do cache local persistente."""
    cache = LLMCache(db_path=db)
    removed = cache.clear()
    typer.secho(f"Cache limpo: {removed} entrada(s) removida(s) de {cache.db_path}.", fg=typer.colors.GREEN)
