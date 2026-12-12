"""CLI: `squad run-agent <agente> --input demanda.json`."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import typer

from squad.core.agent import Status
from squad.core.approval import CLIApprover
from squad.core.llm import create_llm_provider

from squad.cli.cache import cache_app  # noqa: E402
from squad.cli.evals import eval_app  # noqa: E402
from squad.cli.models import models_app  # noqa: E402
from squad.cli.skills import skills_app  # noqa: E402
from squad.cli.telegram import telegram_app  # noqa: E402
from squad.cli.workspace import workspace_app  # noqa: E402

app = typer.Typer(help="Squad multi-agente")
app.add_typer(skills_app, name="skills")
app.add_typer(workspace_app, name="workspace")
app.add_typer(telegram_app, name="telegram")
app.add_typer(eval_app, name="eval")
app.add_typer(models_app, name="models")
app.add_typer(cache_app, name="cache")


def _make_llm(
    provider: str,
    model: str | None,
    effort: str | None = None,
    profile: str | None = None,
    enable_cache: bool = False,
):
    kwargs: dict = {"provider": provider, "default_model": model}
    try:
        sig = inspect.signature(create_llm_provider)
        params = sig.parameters
        accepts_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = {}
        accepts_var = False

    if effort is not None and (accepts_var or "effort" in params):
        kwargs["effort"] = effort
    if profile is not None and (accepts_var or "profile" in params):
        kwargs["profile"] = profile
    if enable_cache and (accepts_var or "enable_cache" in params):
        kwargs["enable_cache"] = True

    try:
        return create_llm_provider(**kwargs)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e


def _resolve_repos_for_demand(demand, repo: Path | None) -> list[Path]:
    if repo is not None:
        return [repo.resolve()]
    from squad.rag.workspace import route_demand

    matches = route_demand(demand)
    if not matches:
        raise typer.BadParameter(
            "Nenhum projeto afetado foi identificado no catálogo. "
            "Use `squad workspace scan <pasta>`, `squad workspace add <repo>` ou informe `--repo`."
        )
    typer.secho(f"\n[Workspace Router] Projeto(s) identificado(s) para {demand.key}:", bold=True)
    for m in matches:
        typer.echo(f"  -> {m.name} (score={m.score}) [{'; '.join(m.reasons)}]")
    return [Path(m.path) for m in matches]


def _resolve_repo_for_existing_key(demand_key: str, repo: Path | None) -> Path:
    if repo is not None:
        return repo.resolve()
    from squad.rag.workspace import load_workspace

    cat = load_workspace()
    found = [Path(p.path) for p in cat.projects if (Path(p.path) / ".squad" / "demands" / demand_key).exists()]
    if len(found) == 1:
        typer.secho(f"[Workspace Router] Demanda {demand_key} localizada em {found[0].name} ({found[0]})", bold=True)
        return found[0]
    if len(found) > 1:
        raise typer.BadParameter(f"Demanda {demand_key} existe em múltiplos projetos ({[p.name for p in found]}); informe --repo.")
    raise typer.BadParameter(f"Demanda {demand_key} não encontrada nos projetos do catálogo; informe --repo.")


def _registry() -> dict:
    from squad.agents.dev.agent import DevAgent
    from squad.agents.hello.agent import HelloAgent
    from squad.agents.po.agent import POAgent
    from squad.agents.po_acceptor.agent import POAcceptorAgent
    from squad.agents.qa_explorer.agent import QAExplorerAgent
    from squad.agents.qa_tester.agent import QATesterAgent
    from squad.agents.techlead.agent import TechLeadAgent

    return {
        "hello": HelloAgent,
        "po": POAgent,
        "tech-lead": TechLeadAgent,
        "dev": DevAgent,
        "qa-explorer": QAExplorerAgent,
        "qa-tester": QATesterAgent,
        "po-acceptor": POAcceptorAgent,
    }


@app.command("list-agents")
def list_agents() -> None:
    """Lista agentes disponíveis."""
    for name in _registry():
        typer.echo(name)


@app.command("run-agent")
def run_agent(
    agent: str = typer.Argument(..., help="Nome do agente"),
    input_file: Path = typer.Option(..., "--input", "-i", exists=True, help="JSON de entrada"),
    model: str = typer.Option(None, help="Modelo do LLM (ex.: gemini-3.8-flash-medium no agy ou sonnet/opus no claude)"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
    max_tokens: int | None = typer.Option(None, "--max-tokens", help="Circuit breaker FinOps de tokens (padrão: 300000; 0 = ilimitado)"),
    max_cost_usd: float | None = typer.Option(None, "--max-cost-usd", help="Circuit breaker FinOps de custo USD (padrão: 1.50; 0 = ilimitado)"),
) -> None:
    """Executa um agente isoladamente (readiness → aprovação → execução)."""
    from squad.core.budget import DEFAULT_AGENT_MAX_COST_USD, DEFAULT_AGENT_MAX_TOKENS, create_budget_guard

    reg = _registry()
    if agent not in reg:
        raise typer.BadParameter(f"Agente desconhecido: {agent}. Disponíveis: {', '.join(reg)}")
    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    budget = create_budget_guard(
        max_tokens,
        max_cost_usd,
        default_max_tokens=DEFAULT_AGENT_MAX_TOKENS,
        default_max_cost_usd=DEFAULT_AGENT_MAX_COST_USD,
    )
    instance = reg[agent](llm, CLIApprover(), budget=budget)
    if model:
        instance.config.model = model
    result = instance.run(json.loads(input_file.read_text(encoding="utf-8")))
    typer.echo(result.model_dump_json(indent=2))
    raise typer.Exit(0 if result.status == Status.DONE else 1)


# ---------------- RAG (Fase 1) ----------------
@app.command("index")
def index_cmd(repo: Path = typer.Argument(..., exists=True, file_okay=False, help="Repositório da API")) -> None:
    """Indexa (incremental) o repositório: símbolos, grafo, endpoints e busca; gera o PROJECT_PROFILE."""
    from squad.rag.indexer import index_repo
    from squad.rag.repomap import write_profile

    stats = index_repo(repo)
    profile = write_profile(repo)
    typer.echo(f"Índice atualizado ({stats}). Perfil: {profile}")


@app.command("map")
def map_cmd(repo: Path = typer.Argument(..., exists=True, file_okay=False),
            max_chars: int = typer.Option(6000, help="Orçamento máximo de caracteres")) -> None:
    """Imprime o Repo Map compacto."""
    from squad.rag.repomap import build_repo_map

    typer.echo(build_repo_map(repo.resolve(), max_chars))


@app.command("profile")
def profile_cmd(repo: Path = typer.Argument(..., exists=True, file_okay=False)) -> None:
    """Imprime o PROJECT_PROFILE (stack, camadas, endpoints, convenções)."""
    from squad.rag.repomap import build_profile

    typer.echo(build_profile(repo.resolve()))


@app.command("search")
def search_cmd(repo: Path = typer.Argument(..., exists=True, file_okay=False), query: str = typer.Argument(...),
               k: int = typer.Option(5, "-k", help="Nº de resultados"),
               full: bool = typer.Option(False, help="Mostrar o corpo dos trechos")) -> None:
    """Busca trechos relevantes (BM25 sobre código com tokens camelCase)."""
    from squad.rag.indexer import db_path_for
    from squad.rag.store import Store

    store = Store(db_path_for(repo.resolve()))
    for r in store.search(query, k):
        typer.secho(f"{r['file']}:{r['start_line']}-{r['end_line']}  [{r['kind']}] {r['title']}", bold=True)
        if full:
            typer.echo(r["body"] + "\n")


@app.command("impact")
def impact_cmd(repo: Path = typer.Argument(..., exists=True, file_okay=False), symbol: str = typer.Argument(...),
               depth: int = typer.Option(3, help="Profundidade máxima")) -> None:
    """Análise de impacto determinística: quem depende (direta/indiretamente) do símbolo."""
    from squad.rag.indexer import db_path_for
    from squad.rag.store import Store

    store = Store(db_path_for(repo.resolve()))
    for d, fqn, st in store.impact(symbol, depth):
        typer.echo(f"{'  ' * (d - 1)}{d}. [{st}] {fqn}")


def _run_with_live_ui(tracker, dashboard: bool, json_output: bool, fn):
    from squad.cli.dashboard import PlainProgressReporter, TerminalDashboard

    if json_output:
        return fn()
    if dashboard and sys.stdout.isatty():
        with TerminalDashboard(tracker):
            return fn()
    PlainProgressReporter(tracker, emit=typer.echo)
    return fn()


def _run_tracked_with_channels(
    tracker,
    dashboard: bool,
    json_output: bool,
    telegram: bool | None,
    remote_only: bool,
    fn,
):
    """Inicializa opcionalmente o canal Telegram (fail-safe) e executa com Live UI + cleanup."""
    import html

    from squad.core.remote import (
        DualApprover,
        TelegramBridge,
        load_telegram_config,
        resolve_telegram_enabled,
    )

    cli_approver = CLIApprover(tracker=tracker)
    bridge = None
    approver = cli_approver
    if not json_output:
        cfg = load_telegram_config()
        if resolve_telegram_enabled(telegram, remote_only, cfg):
            candidate = TelegramBridge(tracker, cfg)
            if candidate.start():
                bridge = candidate
                approver = DualApprover(cli_approver, bridge, tracker=tracker, remote_only=remote_only)
            elif remote_only:
                tracker.add_event(
                    "telegram",
                    "--remote-only solicitado mas Telegram indisponível; seguindo no terminal.",
                    level="warning",
                )

    try:
        res = _run_with_live_ui(tracker, dashboard, json_output, lambda: fn(approver))
        if bridge is not None and bridge.is_active:
            status_val = str(getattr(res, "status", "done"))
            dkey = str(getattr(res, "demand_key", None) or tracker.snapshot().demand_key)
            pr_url = getattr(res, "pr_url", None)
            badge = "✅" if status_val == "done" else ("🚧" if status_val in ("blocked", "impeded") else "❌")
            note = f"{badge} <b>{html.escape(dkey)}</b> finalizado (status=<code>{html.escape(status_val)}</code>)"
            if pr_url:
                note += f"\n🔗 PR: {html.escape(str(pr_url))}"
            bridge.notify_milestone(note)
        return res
    finally:
        if bridge is not None:
            bridge.stop()


def _load_demand_with_warnings(
    demand_file: Path,
    *,
    llm=None,
    parse_text: bool = False,
    quiet_warnings: bool = False,
):
    from squad.workflow.intake import load_demand_file

    loaded = load_demand_file(demand_file, llm=llm, parse_text=parse_text)
    if not quiet_warnings and loaded.warnings:
        for w in loaded.warnings:
            typer.secho(f"[Aviso Jira/Intake] {w}", fg=typer.colors.YELLOW)
    return loaded.demand


@app.command("parse-demand")
def parse_demand_cmd(
    demand_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Arquivo .txt, .md, .xml ou .json da demanda"),
    output_file: Path | None = typer.Option(None, "--output", "-o", help="Caminho opcional para salvar o JSON estruturado (ex.: 00_demand.json)"),
    parse_text: bool = typer.Option(False, "--parse-text", help="Usar LLM leve para normalizar texto livre desestruturado"),
    model: str = typer.Option(None, help="Modelo do LLM (quando --parse-text estiver ativo)"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
) -> None:
    """Converte uma história exportada do Jira (.txt, .md, .xml ou .json) para o formato JSON da Squad."""
    llm = create_llm_provider(provider=provider, default_model=model) if parse_text else None
    demand = _load_demand_with_warnings(demand_file, llm=llm, parse_text=parse_text, quiet_warnings=False)
    payload = demand.model_dump_json(indent=2)
    if output_file is not None:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(payload, encoding="utf-8")
        typer.secho(f"Demanda {demand.key} convertida e salva em: {output_file}", fg=typer.colors.GREEN)
    else:
        typer.echo(payload)


def _prepare_human_inputs(demand, tech_spec: Path | None, tech_lead_mode: str, tech_design: Path | None):
    from squad.workflow.intake import load_human_tech_spec, load_tech_design_file

    mode = tech_lead_mode.strip().lower()
    if mode not in ("design", "align", "skip"):
        raise typer.BadParameter(f"`--tech-lead-mode` inválido: '{tech_lead_mode}'. Use design, align ou skip.")

    if tech_spec is not None:
        demand = demand.model_copy(update={"technical_spec": load_human_tech_spec(tech_spec)})
        if mode == "design":
            mode = "align"

    design_override = None
    if tech_design is not None:
        design_override = load_tech_design_file(tech_design)
        if tech_lead_mode == "design":
            mode = "skip"

    return demand, mode, design_override


# ---------------- Fluxo PO → Tech Lead (Fase 2) ----------------
@app.command("run-demand")
def run_demand(
    demand_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Arquivo da demanda (.json, .txt, .md ou .xml do Jira)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional: se omitido, descobre via catálogo)"),
    model: str = typer.Option(None, help="Modelo do LLM para os agentes"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
    review_po: bool = typer.Option(False, "--review-po/--no-review-po", help="Solicitar revisão humana do relatório do PO antes de ir ao Tech Lead"),
    skip_po: bool = typer.Option(False, "--skip-po", help="Pular o agente PO e converter critérios humanos diretamente em história (0 tokens)"),
    parse_text: bool = typer.Option(False, "--parse-text", help="Normalizar arquivo .txt/.md livre via LLM caso falte estrutura explícita"),
    tech_spec: Path | None = typer.Option(None, "--tech-spec", exists=True, dir_okay=False, help="Arquivo .md/.json com especificação técnica do Tech Lead humano"),
    tech_lead_mode: str = typer.Option("design", "--tech-lead-mode", help="Atuação do Tech Lead: design, align (RAG + spec humana) ou skip"),
    tech_design: Path | None = typer.Option(None, "--tech-design", exists=True, dir_okay=False, help="TechDesign JSON pronto para uso com --tech-lead-mode skip"),
    dashboard: bool = typer.Option(True, "--dashboard/--no-dashboard", help="Exibir dashboard ao vivo no terminal"),
    telegram: bool | None = typer.Option(None, "--telegram/--no-telegram", help="Espelhar dashboard e gates no Telegram (opcional, fail-safe)"),
    remote_only: bool = typer.Option(False, "--remote-only", help="Aguardar aprovações prioritariamente pelo Telegram"),
) -> None:
    """Executa Demanda → PO → Tech Lead (descobre automaticamente os projetos afetados se --repo for omitido)."""
    from squad.core.events import REFINEMENT_WEIGHTS, ProgressTracker
    from squad.workflow.refinement import run_refinement

    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    demand = _load_demand_with_warnings(demand_file, llm=llm, parse_text=parse_text)
    demand, tl_mode, tl_override = _prepare_human_inputs(demand, tech_spec, tech_lead_mode, tech_design)
    repos = _resolve_repos_for_demand(demand, repo)
    all_ok = True
    for target_repo in repos:
        tracker = ProgressTracker(
            demand_key=demand.key,
            demand_title=demand.title,
            repo_name=target_repo.name,
            provider=provider,
            model=model or "",
            status_file=target_repo / ".squad" / "demands" / demand.key / "live_status.json",
            stage_weights=REFINEMENT_WEIGHTS,
        )
        res = _run_tracked_with_channels(
            tracker,
            dashboard,
            False,
            telegram,
            remote_only,
            lambda approver: run_refinement(
                demand,
                target_repo,
                llm,
                approver,
                review_po_output=review_po,
                tracker=tracker,
                skip_po=skip_po,
                tech_lead_mode=tl_mode,  # type: ignore[arg-type]
                tech_design_override=tl_override,
            ),
        )
        typer.echo(res.model_dump_json(indent=2))
        if res.status != "done":
            all_ok = False
    raise typer.Exit(0 if all_ok else 1)


# ---------------- Desenvolvimento (Fase 3) ----------------
@app.command("run-dev")
def run_dev(
    demand_key: str = typer.Argument(..., help="Chave da demanda (ex.: CLI-10)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
    task_id: str = typer.Option(None, "--task", help="Executar apenas uma tarefa específica (ex.: TASK-1)"),
    model: str = typer.Option(None, help="Modelo do LLM para os agentes Dev"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
    no_build: bool = typer.Option(False, "--no-build", help="Não executar `mvn test` após cada tarefa"),
    targeted_tests: bool = typer.Option(True, "--targeted-tests/--full-tests", help="Executar testes Maven direcionados (-Dtest=...) por tarefa e suíte completa ao final"),
    allow_build_edits: bool = typer.Option(False, "--allow-build-edits", help="Autorizar explicitamente alterações em pom.xml/build.gradle/application*.yml pelos Devs"),
    sandbox_docker: str | None = typer.Option(None, "--sandbox-docker", help="Imagem Docker opcional para isolar `mvn test` sem rede (ex.: maven:3.9-eclipse-temurin-21)"),
    dashboard: bool = typer.Option(True, "--dashboard/--no-dashboard", help="Exibir dashboard ao vivo no terminal"),
    telegram: bool | None = typer.Option(None, "--telegram/--no-telegram", help="Espelhar dashboard e gates no Telegram (opcional, fail-safe)"),
    remote_only: bool = typer.Option(False, "--remote-only", help="Aguardar aprovações prioritariamente pelo Telegram"),
) -> None:
    """Executa os agentes Engenheiros de Software (Devs) para as tarefas do TechDesign."""
    from squad.core.events import DEV_ONLY_WEIGHTS, ProgressTracker
    from squad.core.sandbox import BuildRunner
    from squad.models import RefinedStory, TechDesign
    from squad.workflow.development import run_development

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    base = target_repo / ".squad" / "demands" / demand_key
    story = RefinedStory.model_validate_json((base / "01_refined_story.json").read_text(encoding="utf-8"))
    design = TechDesign.model_validate_json((base / "02_tech_design.json").read_text(encoding="utf-8"))
    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    builder = BuildRunner(docker_image=sandbox_docker) if sandbox_docker else None
    tracker = ProgressTracker(
        demand_key=demand_key,
        demand_title=story.summary,
        repo_name=target_repo.name,
        provider=provider,
        model=model or "",
        status_file=base / "live_status.json",
        stage_weights=DEV_ONLY_WEIGHTS,
    )
    res = _run_tracked_with_channels(
        tracker,
        dashboard,
        False,
        telegram,
        remote_only,
        lambda approver: run_development(
            story,
            design,
            target_repo,
            llm,
            approver,
            builder=builder,
            run_build=not no_build,
            targeted_tests=targeted_tests,
            allow_build_edits=allow_build_edits,
            task_id=task_id,
            tracker=tracker,
        ),
    )
    typer.echo(res.model_dump_json(indent=2))
    raise typer.Exit(0 if res.status == "done" else 1)


def _handle_answer_or_resolve(
    demand_key: str,
    answer: str | None,
    question: int | None,
    repo: Path | None,
) -> None:
    from squad.models import PendingImpedimentState, RefinedStory

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    demand_dir = target_repo / ".squad" / "demands" / demand_key
    pending_file = demand_dir / "impediments" / "pending_human.json"

    if pending_file.is_file():
        pending = PendingImpedimentState.model_validate_json(pending_file.read_text(encoding="utf-8"))
        if not pending.resolved:
            rep = pending.human_report
            if answer is None:
                typer.secho(f"Impedimento pendente de resolução humana ({demand_key} · {rep.impediment_id}):", bold=True)
                typer.echo(f"Título: {rep.title}")
                typer.echo(f"Origem: {rep.origin_summary}")
                if rep.technical_analysis:
                    typer.echo(f"Análise Tech Lead: {rep.technical_analysis}")
                typer.echo(f"Impacto: {rep.business_impact}")
                for i, q in enumerate(rep.questions_for_human, 1):
                    typer.echo(f"  {i}. {q}")
                typer.echo(f'\nResponda com: squad resolve {demand_key} "sua solução"')
                raise typer.Exit(0)
            pending.human_resolution = answer.strip()
            pending.resolved = True
            pending_file.write_text(pending.model_dump_json(indent=2), encoding="utf-8")
            for stale in list(demand_dir.glob("*_blocked.json")) + list(demand_dir.glob("*_impeded.json")):
                stale.unlink()
            typer.echo(f"Solução humana registrada para {demand_key} ({rep.impediment_id}).")
            typer.echo("Retome com: squad run-workflow <arquivo-da-demanda>.json")
            return

    story_file = demand_dir / "01_refined_story.json"
    if not story_file.is_file():
        raise typer.BadParameter(f"Checkpoint do PO não encontrado em {story_file}.")
    story = RefinedStory.model_validate_json(story_file.read_text(encoding="utf-8"))

    if not story.open_questions:
        typer.echo(f"Demanda {demand_key} não possui perguntas em aberto nem impedimentos pendentes.")
        raise typer.Exit(0)
    if answer is None:
        typer.secho(f"Perguntas em aberto de {demand_key}:", bold=True)
        for i, q in enumerate(story.open_questions, 1):
            typer.echo(f"  {i}. {q}")
        typer.echo(f'\nResponda com: squad answer {demand_key} "sua resposta" [-q N]')
        raise typer.Exit(0)

    if question is not None:
        if not 1 <= question <= len(story.open_questions):
            raise typer.BadParameter(f"--question deve estar entre 1 e {len(story.open_questions)}.")
        idx = [question - 1]
    else:
        idx = list(range(len(story.open_questions)))

    for i in idx:
        story.business_rules.append(f"Decisão de Produto — {story.open_questions[i]} → {answer.strip()}")
    story.open_questions = [q for i, q in enumerate(story.open_questions) if i not in idx]
    story_file.write_text(story.model_dump_json(indent=2), encoding="utf-8")
    from squad.workflow.report import generate_po_refinement_report

    generate_po_refinement_report(target_repo, demand_key, story=story)

    for stale in story_file.parent.glob("*_blocked.json"):
        stale.unlink()
    typer.echo(f"{len(idx)} pergunta(s) respondida(s); restam {len(story.open_questions)} em aberto.")
    if not story.open_questions:
        typer.echo("Retome com: squad run-workflow <arquivo-da-demanda>.json")


# ---------------- Resposta humana às perguntas em aberto do PO / impedimentos ----------------
@app.command("answer")
def answer_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda bloqueada ou impedida (ex.: CLI-27)"),
    answer: str | None = typer.Argument(None, help="Resposta de negócio (omita para apenas listar pendências)"),
    question: int | None = typer.Option(None, "--question", "-q", help="Número (1..N) da pergunta a responder; se omitido, a resposta vale para todas"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
) -> None:
    """Responde `open_questions` do PO ou impedimento pendente no checkpoint. Depois, rode `run-workflow` para retomar."""
    _handle_answer_or_resolve(demand_key, answer, question, repo)


@app.command("resolve")
def resolve_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda com impedimento humano pendente (ex.: CLI-28)"),
    resolution: str | None = typer.Argument(None, help="Decisão/solução humana para o PO revisar a história"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
) -> None:
    """Registra a solução humana de um impedimento para o PO revisar a história e reiniciar o ciclo em `run-workflow`."""
    _handle_answer_or_resolve(demand_key, resolution, None, repo)


# ---------------- QA e Aceite Final do PO (Fase 4) ----------------
@app.command("run-qa")
def run_qa(
    demand_key: str = typer.Argument(..., help="Chave da demanda (ex.: CLI-10)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
    explore_only: bool = typer.Option(False, "--explore-only", help="Executar apenas o QA Explorer (cenários)"),
    model: str = typer.Option(None, help="Modelo do LLM para os agentes QA e PO Acceptor"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
    no_build: bool = typer.Option(False, "--no-build", help="Não executar `mvn test` no QA Tester"),
    dashboard: bool = typer.Option(True, "--dashboard/--no-dashboard", help="Exibir dashboard ao vivo no terminal"),
    telegram: bool | None = typer.Option(None, "--telegram/--no-telegram", help="Espelhar dashboard e gates no Telegram (opcional, fail-safe)"),
    remote_only: bool = typer.Option(False, "--remote-only", help="Aguardar aprovações prioritariamente pelo Telegram"),
) -> None:
    """Executa QA Explorer (cenários) → QA Tester (testes) → PO Acceptor (aprovação final)."""
    from squad.core.events import QA_ONLY_WEIGHTS, ProgressTracker
    from squad.models import RefinedStory, TechDesign
    from squad.workflow.qa_flow import run_qa_and_acceptance, run_qa_exploration

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    base = target_repo / ".squad" / "demands" / demand_key
    story = RefinedStory.model_validate_json((base / "01_refined_story.json").read_text(encoding="utf-8"))
    design = TechDesign.model_validate_json((base / "02_tech_design.json").read_text(encoding="utf-8"))
    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    if explore_only:
        res = run_qa_exploration(story, design, target_repo, llm, CLIApprover())
        typer.echo(res.model_dump_json(indent=2))
        raise typer.Exit(0 if res.status == Status.DONE else 1)
    tracker = ProgressTracker(
        demand_key=demand_key,
        demand_title=story.summary,
        repo_name=target_repo.name,
        provider=provider,
        model=model or "",
        status_file=base / "live_status.json",
        stage_weights=QA_ONLY_WEIGHTS,
    )
    flow = _run_tracked_with_channels(
        tracker,
        dashboard,
        False,
        telegram,
        remote_only,
        lambda approver: run_qa_and_acceptance(
            story,
            design,
            target_repo,
            llm,
            approver,
            run_build=not no_build,
            tracker=tracker,
        ),
    )
    typer.echo(flow.model_dump_json(indent=2))
    raise typer.Exit(0 if flow.status == "done" else 1)


@app.command("run-tech-review")
def run_tech_review_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda (ex.: CLI-25)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
    model: str = typer.Option(None, help="Modelo do LLM para o Tech Lead"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
) -> None:
    """Executa o Code Review arquitetural do Tech Lead sobre as alterações entregues pelos Devs."""
    from squad.agents.techlead.agent import TechLeadAgent
    from squad.models import DevOutput, RefinedStory, TechDesign, TechReviewInput
    from squad.workflow.report import generate_tech_review_report

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    base = target_repo / ".squad" / "demands" / demand_key
    story = RefinedStory.model_validate_json((base / "01_refined_story.json").read_text(encoding="utf-8"))
    design = TechDesign.model_validate_json((base / "02_tech_design.json").read_text(encoding="utf-8"))
    dev_outputs = [
        DevOutput.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(base.glob("03_dev-*.json"))
        if not any(p.name.endswith(s) for s in ("_failed.json", "_blocked.json", "_rejected.json", "_impeded.json", "summary.json"))
    ]
    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    res = TechLeadAgent(llm, CLIApprover(), repo=target_repo).review_code(
        TechReviewInput(demand_key=demand_key, story=story, design=design, dev_outputs=dev_outputs)
    )
    if res.status != Status.DONE or res.output is None:
        typer.echo(res.model_dump_json(indent=2))
        raise typer.Exit(1)
    (base / "03_tech_review.json").write_text(res.output.model_dump_json(indent=2), encoding="utf-8")
    rep_md = generate_tech_review_report(target_repo, demand_key, res.output)
    typer.echo(res.output.model_dump_json(indent=2))
    typer.echo(f"\nRelatório salvo em: {rep_md}")
    raise typer.Exit(0 if res.output.verdict == "approved" else 1)


# ---------------- Orquestração Completa e Aprendizado (Fases 5 e 6) ----------------
@app.command("run-workflow")
def run_workflow_cmd(
    demand_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Arquivo da demanda (.json, .txt, .md ou .xml do Jira)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional: se omitido, descobre via catálogo)"),
    model: str = typer.Option(None, help="Modelo do LLM (ex.: gemini-3.8-flash-medium no agy ou sonnet/opus no claude)"),
    provider: str = typer.Option("auto", "--provider", help="Provedor CLI de LLM: auto, agy ou claude"),
    effort: str | None = typer.Option(None, "--effort", help="Nível de raciocínio/esforço do LLM: low, medium ou high"),
    profile: str | None = typer.Option(None, "--profile", help="Perfil de roteamento de modelos: eco, balanced ou quality"),
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Usar cache local persistente de respostas de LLM (SQLite)"),
    no_resume: bool = typer.Option(False, "--no-resume", help="Reexecutar desde o zero mesmo se houver checkpoint"),
    no_build: bool = typer.Option(False, "--no-build", help="Não executar `mvn test` nos agentes Dev e QA"),
    targeted_tests: bool = typer.Option(True, "--targeted-tests/--full-tests", help="Executar testes Maven direcionados (-Dtest=...) por tarefa Dev e suíte completa no fim das ondas"),
    allow_build_edits: bool = typer.Option(False, "--allow-build-edits", help="Autorizar explicitamente alterações em pom.xml/build.gradle/application*.yml pelos Devs"),
    sandbox_docker: str | None = typer.Option(None, "--sandbox-docker", help="Imagem Docker opcional para isolar `mvn test` sem rede (ex.: maven:3.9-eclipse-temurin-21)"),
    review_po: bool = typer.Option(False, "--review-po/--no-review-po", help="Solicitar revisão humana do relatório do PO antes do Tech Lead"),
    skip_po: bool = typer.Option(False, "--skip-po", help="Pular o agente PO e converter critérios humanos diretamente em história (0 tokens)"),
    parse_text: bool = typer.Option(False, "--parse-text", help="Normalizar arquivo .txt/.md livre via LLM caso falte estrutura explícita"),
    tech_spec: Path | None = typer.Option(None, "--tech-spec", exists=True, dir_okay=False, help="Arquivo .md/.json com especificação técnica do Tech Lead humano"),
    tech_lead_mode: str = typer.Option("design", "--tech-lead-mode", help="Atuação do Tech Lead: design, align (RAG + spec humana) ou skip"),
    tech_design: Path | None = typer.Option(None, "--tech-design", exists=True, dir_okay=False, help="TechDesign JSON pronto para uso com --tech-lead-mode skip"),
    tech_review: bool = typer.Option(True, "--tech-review/--no-tech-review", help="Executar Code Review arquitetural do Tech Lead após os Devs"),
    dashboard: bool = typer.Option(True, "--dashboard/--no-dashboard", help="Exibir dashboard ao vivo no terminal"),
    json_output: bool = typer.Option(False, "--json", help="Exibir saída apenas como JSON bruto"),
    telegram: bool | None = typer.Option(None, "--telegram/--no-telegram", help="Espelhar dashboard e gates no Telegram (opcional, fail-safe)"),
    remote_only: bool = typer.Option(False, "--remote-only", help="Aguardar aprovações prioritariamente pelo Telegram"),
    max_tokens: int | None = typer.Option(None, "--max-tokens", help="Circuit breaker FinOps de tokens do workflow (padrão: 1500000; 0 = ilimitado)"),
    max_cost_usd: float | None = typer.Option(None, "--max-cost-usd", help="Circuit breaker FinOps de custo USD do workflow (padrão: 5.00; 0 = ilimitado)"),
) -> None:
    """Executa o workflow completo: PO → Tech Lead → [Devs ‖ QA Explorer] → Tech Lead Review → QA Tester (loop c/ Dev) → PO Aceite → Aprendizado RAG."""
    from squad.core.events import DEFAULT_WORKFLOW_WEIGHTS, REVIEW_WORKFLOW_WEIGHTS, ProgressTracker
    from squad.core.sandbox import BuildRunner
    from squad.workflow.orchestrator import run_squad_workflow
    from squad.workflow.report import format_terminal_summary

    llm = _make_llm(provider, model, effort, profile=profile, enable_cache=cache)
    builder = BuildRunner(docker_image=sandbox_docker) if sandbox_docker else None
    demand = _load_demand_with_warnings(demand_file, llm=llm, parse_text=parse_text, quiet_warnings=json_output)
    demand, tl_mode, tl_override = _prepare_human_inputs(demand, tech_spec, tech_lead_mode, tech_design)
    repos = _resolve_repos_for_demand(demand, repo)
    all_ok = True
    weights = REVIEW_WORKFLOW_WEIGHTS if tech_review else DEFAULT_WORKFLOW_WEIGHTS
    for target_repo in repos:
        tracker = ProgressTracker(
            demand_key=demand.key,
            demand_title=demand.title,
            repo_name=target_repo.name,
            provider=provider,
            model=model or "",
            status_file=target_repo / ".squad" / "demands" / demand.key / "live_status.json",
            stage_weights=weights,
        )
        wf = _run_tracked_with_channels(
            tracker,
            dashboard,
            json_output,
            telegram,
            remote_only,
            lambda approver: run_squad_workflow(
                demand,
                target_repo,
                llm,
                approver,
                builder=builder,
                run_build=not no_build,
                resume=not no_resume,
                review_po_output=review_po,
                enable_tech_review=tech_review,
                tracker=tracker,
                skip_po=skip_po,
                tech_lead_mode=tl_mode,  # type: ignore[arg-type]
                tech_design_override=tl_override,
                targeted_tests=targeted_tests,
                allow_build_edits=allow_build_edits,
                max_tokens_budget=max_tokens,
                max_cost_usd=max_cost_usd,
            ),
        )
        if json_output:
            typer.echo(wf.model_dump_json(indent=2))
        else:
            rep_path = Path(wf.report_path) if wf.report_path else None
            typer.echo(format_terminal_summary(target_repo, wf, rep_path))
        if wf.status != "done":
            all_ok = False
    raise typer.Exit(0 if all_ok else 1)


@app.command("watch")
def watch_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda (ex.: CLI-25)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
    interval: float = typer.Option(0.5, "--interval", "-n", help="Intervalo de atualização em segundos"),
    once: bool = typer.Option(False, "--once", help="Imprime o snapshot atual do dashboard e encerra"),
) -> None:
    """Acompanha em tempo real o `live_status.json` de uma demanda em outro terminal."""
    from squad.cli.dashboard import watch_live_status

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    status_file = target_repo / ".squad" / "demands" / demand_key / "live_status.json"
    try:
        watch_live_status(status_file, poll_interval=interval, once=once)
    except FileNotFoundError as e:
        raise typer.BadParameter(str(e)) from e


@app.command("report")
def report_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda (ex.: CLI-25)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
    markdown: bool = typer.Option(False, "--markdown", "-m", help="Imprimir o conteúdo completo do RELATORIO_ENTREGA.md"),
) -> None:
    """Gera e exibe o Relatório Detalhado de Entrega e Execução (Antes/Depois, Diagramas, Gráficos e Performance)."""
    from squad.workflow.orchestrator import SquadWorkflowResult
    from squad.workflow.report import format_terminal_summary, generate_delivery_report

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    base = target_repo / ".squad" / "demands" / demand_key
    status_file = base / "workflow_status.json"
    if status_file.is_file():
        wf = SquadWorkflowResult.model_validate_json(status_file.read_text(encoding="utf-8"))
    else:
        wf = SquadWorkflowResult(
            demand_key=demand_key,
            status="done" if (base / "06_po_acceptance.json").exists() else "partial",
            learned_kb_path=str(target_repo / ".squad" / "KNOWLEDGE_BASE.md")
            if (target_repo / ".squad" / "KNOWLEDGE_BASE.md").exists()
            else None,
        )
    rep_path = generate_delivery_report(target_repo, wf)
    wf.report_path = str(rep_path)
    if markdown:
        typer.echo(rep_path.read_text(encoding="utf-8"))
    else:
        typer.echo(format_terminal_summary(target_repo, wf, rep_path))


@app.command("learn")
def learn_cmd(
    demand_key: str = typer.Argument(..., help="Chave da demanda aprovada (ex.: CLI-10)"),
    repo: Path | None = typer.Option(None, "--repo", exists=True, file_okay=False, help="Repositório da API alvo (opcional)"),
) -> None:
    """Consolida o aprendizado (L2/L4/L5) de uma demanda concluída no RAG (.squad/KNOWLEDGE_BASE.md)."""
    from squad.models import DevOutput, POAcceptance, QAReport, RefinedStory, TechDesign
    from squad.rag.curator import curate_demand_knowledge

    target_repo = _resolve_repo_for_existing_key(demand_key, repo)
    base = target_repo / ".squad" / "demands" / demand_key
    story = RefinedStory.model_validate_json((base / "01_refined_story.json").read_text(encoding="utf-8"))
    design = TechDesign.model_validate_json((base / "02_tech_design.json").read_text(encoding="utf-8"))
    dev_outputs = [
        DevOutput.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(base.glob("03_dev-task-*.json"))
        if not any(p.name.endswith(s) for s in ("_failed.json", "_blocked.json", "_rejected.json", "_impeded.json", "summary.json"))
    ]
    qa_report = QAReport.model_validate_json((base / "05_qa_report.json").read_text(encoding="utf-8"))
    acceptance = POAcceptance.model_validate_json((base / "06_po_acceptance.json").read_text(encoding="utf-8"))
    rec = curate_demand_knowledge(target_repo, story, design, dev_outputs, qa_report, acceptance)
    typer.echo(f"Conhecimento da demanda {rec.demand_key} registrado e indexado em {target_repo / '.squad' / 'KNOWLEDGE_BASE.md'}")
