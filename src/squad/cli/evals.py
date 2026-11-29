"""Subcomandos CLI para execução e comparação de AI Evals (`squad eval ...`)."""
from __future__ import annotations

from pathlib import Path

import typer

from squad.core.llm import create_llm_provider
from squad.evals.runner import (
    DEFAULT_SUITE_PATH,
    EvalRunReport,
    compare_eval_reports,
    format_eval_markdown,
    load_eval_suite,
    run_eval_suite,
)

eval_app = typer.Typer(help="Executar e comparar baterias de AI Evals (pass@1, tokens, tempo e regressões)")


@eval_app.command("list")
def list_evals_cmd(
    suite: Path = typer.Option(DEFAULT_SUITE_PATH, "--suite", exists=True, dir_okay=False, help="Arquivo YAML da suíte de evals"),
) -> None:
    """Lista os casos configurados na suíte de AI Evals."""
    s = load_eval_suite(suite)
    typer.secho(f"Suíte: {s.name} ({len(s.cases)} caso(s))", bold=True)
    if s.description:
        typer.echo(f"  {s.description}\n")
    for c in s.cases:
        tags = ", ".join(c.tags) if c.tags else "-"
        typer.echo(
            f"• {c.id} [{tags}]\n"
            f"    {c.name} | demand={c.demand_file}\n"
            f"    skip_po={c.skip_po} | review={c.enable_tech_review} | "
            f"budget={c.max_tokens_budget:,} tok | max_waves={c.max_dev_waves} | max_s={c.max_duration_seconds:.0f}s"
        )


@eval_app.command("run")
def run_eval_cmd(
    repo: Path = typer.Option(..., "--repo", exists=True, file_okay=False, help="Repositório Java de referência (será copiado de forma isolada)"),
    suite: Path = typer.Option(DEFAULT_SUITE_PATH, "--suite", exists=True, dir_okay=False, help="Arquivo YAML da suíte de evals"),
    case: list[str] | None = typer.Option(None, "--case", "-c", help="Executar apenas caso(s) específico(s) por ID"),
    tag: str | None = typer.Option(None, "--tag", help="Filtrar casos por tag (ex.: smoke, crud, full)"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    model: str | None = typer.Option(None, "--model", help="Modelo do LLM"),
    effort: str | None = typer.Option(None, "--effort", help="Esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(False, "--cache/--no-cache", help="Habilitar cache local de LLM durante o eval (padrão: desabilitado para medição real)"),
    no_build: bool = typer.Option(False, "--no-build", help="Não executar Maven nos casos de eval"),
    baseline: Path | None = typer.Option(None, "--baseline", exists=True, dir_okay=False, help="Arquivo JSON de run anterior para comparar regressões"),
    out_dir: Path | None = typer.Option(None, "--out-dir", help="Diretório para salvar os relatórios .json/.md (padrão: .squad/evals)"),
) -> None:
    """Executa casos de AI Evals em cópia isolada do repositório e gera relatório quantitativo."""
    s = load_eval_suite(suite)
    try:
        llm = create_llm_provider(
            provider=provider,
            default_model=model,
            effort=effort,
            profile=profile,
            enable_cache=cache,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    target_out = out_dir or (Path.cwd() / ".squad" / "evals")
    report, saved = run_eval_suite(
        s,
        repo,
        llm,
        suite_path=suite,
        case_ids=case,
        tag=tag,
        run_build=not no_build,
        provider_label=provider,
        model_label=model or "",
        effort_label=effort or "",
        profile_label=profile or (llm.router.profile if getattr(llm, "router", None) else ""),
        out_dir=target_out,
    )
    comp = None
    if baseline is not None:
        base_rep = EvalRunReport.model_validate_json(baseline.read_text(encoding="utf-8"))
        comp = compare_eval_reports(base_rep, report)
        if saved is not None:
            (saved.with_suffix(".md")).write_text(format_eval_markdown(report, comp), encoding="utf-8")

    typer.echo(format_eval_markdown(report, comp))
    if saved is not None:
        typer.secho(f"Relatórios salvos em: {saved} e {saved.with_suffix('.md')}", bold=True)

    has_regression = bool(comp and comp.regressions)
    raise typer.Exit(0 if (report.passed_count == report.total_count and not has_regression) else 1)


@eval_app.command("compare")
def compare_eval_cmd(
    baseline: Path = typer.Argument(..., exists=True, dir_okay=False, help="Relatório JSON de baseline"),
    current: Path = typer.Argument(..., exists=True, dir_okay=False, help="Relatório JSON do run atual"),
) -> None:
    """Compara dois relatórios de eval salvos (0 tokens) destacando deltas de pass rate, tokens e tempo."""
    b = EvalRunReport.model_validate_json(baseline.read_text(encoding="utf-8"))
    c = EvalRunReport.model_validate_json(current.read_text(encoding="utf-8"))
    comp = compare_eval_reports(b, c)
    typer.echo(format_eval_markdown(c, comp))
    raise typer.Exit(1 if comp.regressions else 0)
