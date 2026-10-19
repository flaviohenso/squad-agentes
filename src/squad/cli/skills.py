"""Comandos `squad skills ...`: gerenciar a biblioteca compartilhada de skills."""
from __future__ import annotations

import shutil
from pathlib import Path

import typer

from squad.core.config import list_library_skills, parse_skill_file, skills_library_dir

skills_app = typer.Typer(help="Gerencia a biblioteca de skills (compartilhada entre agentes)")

TEMPLATE = """---
name: {name}
description: <quando usar esta skill e o que ela faz, em 1-2 frases>
# mode: always | trigger | index   (padrão ao ser referenciada; o agent.yaml pode sobrescrever)
# triggers: [palavra1, palavra2]   (usado quando mode: trigger)
---
# {name}

## Quando aplicar
-

## Instruções
-

## Formato de saída
-
"""


def approx_tokens(text: str) -> int:
    return len(text) // 4


@skills_app.command("list")
def list_skills() -> None:
    """Lista as skills da biblioteca, com tamanho aproximado em tokens."""
    skills = list_library_skills()
    if not skills:
        typer.echo(f"(biblioteca vazia: {skills_library_dir()})")
    for s in skills:
        typer.echo(f"{s.name:<34} ~{approx_tokens(s.body):>5} tok  {s.description[:80]}")


@skills_app.command("show")
def show_skill(name: str) -> None:
    """Mostra o conteúdo de uma skill."""
    from squad.core.config import find_library_skill

    typer.echo(find_library_skill(name).read_text(encoding="utf-8"))


@skills_app.command("import")
def import_skill(
    source: Path = typer.Argument(..., exists=True, help="Pasta da skill (com SKILL.md) ou arquivo .md"),
    force: bool = typer.Option(False, "--force", help="Sobrescrever se já existir"),
) -> None:
    """Importa uma skill existente (ex.: ~/.gemini/skills/<skill>) para a biblioteca do projeto."""
    lib = skills_library_dir()
    lib.mkdir(parents=True, exist_ok=True)
    skill_file = source / "SKILL.md" if source.is_dir() else source
    if not skill_file.exists():
        raise typer.BadParameter(f"SKILL.md não encontrado em {source}")
    skill = parse_skill_file(skill_file)
    dest = lib / skill.name
    if dest.exists() and not force:
        raise typer.BadParameter(f"'{skill.name}' já existe na biblioteca (use --force)")
    if dest.exists():
        shutil.rmtree(dest)
    if source.is_dir():
        shutil.copytree(source, dest, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    else:
        dest.mkdir(parents=True)
        shutil.copy(source, dest / "SKILL.md")
    typer.echo(f"Skill '{skill.name}' importada (~{approx_tokens(skill.body)} tokens) em {dest}")
    if approx_tokens(skill.body) > 4000:
        typer.secho("Aviso: skill grande; prefira mode: trigger/index no agent.yaml para economizar tokens.",
                    fg=typer.colors.YELLOW)


@skills_app.command("new")
def new_skill(name: str) -> None:
    """Cria uma skill nova a partir de um template."""
    dest = skills_library_dir() / name
    if dest.exists():
        raise typer.BadParameter(f"'{name}' já existe")
    dest.mkdir(parents=True)
    (dest / "SKILL.md").write_text(TEMPLATE.format(name=name), encoding="utf-8")
    typer.echo(f"Criada: {dest / 'SKILL.md'}\nPara usar, adicione '{name}' em `skills:` no agent.yaml do agente.")
