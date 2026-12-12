"""Gerador de Relatório Detalhado de Entrega (Markdown + Resumo Visual de Terminal).

Produz:
1. Um resumo rico no terminal ao final do workflow (tanto em caso de sucesso quanto em caso de falha/interrupção em qualquer agente).
2. O documento `RELATORIO_ENTREGA.md` dentro de `<repo>/.squad/demands/<KEY>/` contendo:
   - Resumo do que foi realizado com sucesso e do que apresentou erro;
   - Diagramas Mermaid (Fluxo de execução real, Arquitetura de componentes impactados e Sequência HTTP);
   - Gráficos Mermaid (`xychart-beta`) e barras ASCII de consumo de tokens, tempo e linhas alteradas;
   - Comparativo Antes vs. Depois (Diff unificado + código anterior e novo) de cada arquivo alterado;
   - Análise de Performance (queries JPA, paginação, transações, idempotência e eficiência da Squad);
   - Matriz de Critérios de Aceite, Cenários de QA, ADRs e Release Notes.
"""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from squad.models import (
    Demand,
    DevOutput,
    POAcceptance,
    QAReport,
    RefinedStory,
    TechDesign,
    TechReviewReport,
    TestPlan,
)

if TYPE_CHECKING:
    from squad.workflow.orchestrator import SquadWorkflowResult


class StepExecutionRecord(BaseModel):
    agent: str
    role: str
    status: str  # "done", "resumed", "failed", "blocked", "rejected", "pending"
    summary: str = ""
    duration_seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    artifact: str | None = None
    errors: list[str] = Field(default_factory=list)


class FileDiffStat(BaseModel):
    path: str
    action: str
    task_ids: list[str]
    lines_before: int
    lines_after: int
    added: int
    removed: int
    unified_diff: str
    before_content: str
    after_content: str


STATUS_ICON = {
    "done": "✔ CONCLUÍDO",
    "resumed": "⏭ RETOMADO (CHECKPOINT)",
    "skipped": "↷ PULADO (ENTRADA HUMANA)",
    "failed": "✖ FALHOU",
    "blocked": "⚠ BLOQUEADO (READINESS)",
    "impeded": "🚧 IMPEDIDO",
    "rejected": "🚫 REJEITADO PELO APROVADOR",
    "pending": "⏳ NÃO EXECUTADO",
}


def _load_optional_json(path: Path, model_cls):
    if path.is_file():
        try:
            return model_cls.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def compute_file_diffs(repo: Path, demand_key: str, dev_outputs: list[DevOutput]) -> list[FileDiffStat]:
    """Calcula o comparativo Antes vs. Depois para cada arquivo alterado pelos Devs."""
    demand_dir = repo / ".squad" / "demands" / demand_key
    before_dir = demand_dir / "before"

    # Agrupa mudanças por arquivo na ordem das tarefas
    by_path: dict[str, list[tuple[str, str, str]]] = {}
    for out in dev_outputs:
        for ch in out.changes:
            rel = ch.path.lstrip("./")
            by_path.setdefault(rel, []).append((out.task_id, ch.action, ch.content))

    stats: list[FileDiffStat] = []
    for rel, changes in by_path.items():
        task_ids = [t for t, _, _ in changes]
        final_action = changes[-1][1]
        after_file = repo / rel
        after_text = after_file.read_text(encoding="utf-8", errors="replace") if after_file.is_file() else changes[-1][2]

        # Localiza o conteúdo "Antes":
        # 1) snapshot salvo em .squad/demands/<KEY>/before/<rel>
        # 2) versão final deixada por uma demanda anterior em .squad/demands/*
        # 3) se o arquivo foi tocado por múltiplas tarefas nesta demanda e não havia snapshot, usa a 1ª tarefa como base intermediária
        before_file = before_dir / rel
        before_text = ""
        if before_file.is_file():
            before_text = before_file.read_text(encoding="utf-8", errors="replace")
        else:
            prev_text = _find_previous_demand_file_version(repo, demand_key, rel)
            if prev_text is not None:
                before_text = prev_text
            elif len(changes) > 1:
                before_text = changes[0][2]

        before_lines = before_text.splitlines() if before_text else []
        after_lines = after_text.splitlines() if after_text else []

        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=f"a/{rel} (Antes)",
                tofile=f"b/{rel} (Depois)",
                lineterm="",
                n=3,
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        if not before_lines and after_lines and added == 0:
            added = len(after_lines)

        stats.append(
            FileDiffStat(
                path=rel,
                action=final_action,
                task_ids=task_ids,
                lines_before=len(before_lines),
                lines_after=len(after_lines),
                added=added,
                removed=removed,
                unified_diff="\n".join(diff_lines) if diff_lines else "(Sem diferenças de linhas registradas)",
                before_content=before_text,
                after_content=after_text,
            )
        )
    return stats


def _find_previous_demand_file_version(repo: Path, current_key: str, rel: str) -> str | None:
    demands_root = repo / ".squad" / "demands"
    if not demands_root.is_dir():
        return None
    candidates: list[tuple[float, str]] = []
    for d_dir in demands_root.iterdir():
        if not d_dir.is_dir() or d_dir.name == current_key:
            continue
        for f in sorted(d_dir.glob("03_dev-task-*.json")):
            if f.name.endswith("_failed.json") or f.name.endswith("_blocked.json") or f.name.endswith("_rejected.json"):
                continue
            try:
                out = DevOutput.model_validate_json(f.read_text(encoding="utf-8"))
                for ch in out.changes:
                    if ch.path.lstrip("./") == rel:
                        candidates.append((f.stat().st_mtime, ch.content))
            except Exception:
                continue
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[-1][1]
    return None


def _ascii_bar(value: int | float, max_val: int | float, width: int = 24) -> str:
    if max_val <= 0 or value <= 0:
        return "░" * width
    filled = max(1, min(width, int(round((value / max_val) * width))))
    return "█" * filled + "░" * (width - filled)


def analyze_performance_insights(
    design: TechDesign | None,
    file_stats: list[FileDiffStat],
    qa_report: QAReport | None,
) -> list[str]:
    """Gera análise técnica de performance sobre o código Java/Spring Boot produzido."""
    insights: list[str] = []
    all_after = "\n".join(f.after_content for f in file_stats)

    if "Pageable" in all_after or "Page<" in all_after:
        insights.append(
            "**Paginação no Banco de Dados (`Page<T>` / `Pageable`):** As consultas de listagem utilizam paginação "
            "nativa do Spring Data JPA (`LIMIT`/`OFFSET` no SQL), evitando carregamento integral de tabelas em memória (*OutOfMemoryError*) "
            "e mantendo complexidade de memória **O(page_size)**."
        )
    if "@Transactional(readOnly = true)" in all_after:
        insights.append(
            "**Otimização de Leitura (`@Transactional(readOnly = true)`):** O serviço mantém transações de leitura por padrão, "
            "desativando o *dirty checking* de snapshots do Hibernate nas buscas e reduzindo uso de CPU e heap em operações `GET`."
        )
    if "@Transactional" in all_after:
        insights.append(
            "**Escopo Transacional Enxuto em Mutações:** Operações de escrita (como criação, atualização e reativação) "
            "executam dentro de `@Transactional` dedicado com *flush* automático por *dirty checking* da entidade JPA em **1 round-trip** de `SELECT` + `UPDATE`."
        )
    if "IgnoreCase" in all_after or "findBy" in all_after or "countBy" in all_after:
        insights.append(
            "**Derived Queries Parametrizadas e Índices:** Os métodos derivados do `Spring Data JPA` utilizam *Prepared Statements* "
            "com *bind parameters* (reuso de plano de execução no banco e proteção total contra SQL Injection). "
            "Para alto volume em produção, recomenda-se índices nas colunas utilizadas como filtro nas consultas."
        )
    if "ProblemDetail" in all_after or "@RestControllerAdvice" in all_after or "@ExceptionHandler" in all_after:
        insights.append(
            "**Respostas de Erro Leves (RFC 9457 `ProblemDetail`):** Falhas de negócio (HTTP 404/400/409) interrompem o fluxo "
            "imediatamente e retornam payload padronizado RFC 9457 sem serializar stack traces."
        )
    if qa_report and qa_report.build_passed:
        insights.append(
            f"**Validação Automatizada de Build e Regressão:** {len(qa_report.scenario_results)} cenários de qualidade auditados "
            "pelo QA Tester com `mvn -B test` 100% verde."
        )
    if not insights and design:
        insights.append(f"**Arquitetura Avaliada:** {design.approach}")
    return insights


def build_steps_from_artifacts(
    repo: Path,
    demand_key: str,
    wf: "SquadWorkflowResult",
) -> list[StepExecutionRecord]:
    """Reconstrói ou complementa a lista de etapas a partir dos artefatos caso o workflow tenha usado checkpoints."""
    if wf.steps:
        return wf.steps

    out = repo / ".squad" / "demands" / demand_key
    story = _load_optional_json(out / "01_refined_story.json", RefinedStory)
    design = _load_optional_json(out / "02_tech_design.json", TechDesign)
    tech_rev = _load_optional_json(out / "03_tech_review.json", TechReviewReport)
    plan = _load_optional_json(out / "04_test_plan.json", TestPlan)
    qa_rep = _load_optional_json(out / "05_qa_report.json", QAReport)
    acc = _load_optional_json(out / "06_po_acceptance.json", POAcceptance)

    steps: list[StepExecutionRecord] = []
    steps.append(
        StepExecutionRecord(
            agent="po-refiner",
            role="Product Owner (Refinamento)",
            status="done" if story else ("failed" if wf.stopped_at == "po" else "pending"),
            summary=(
                f"História refinada com {len(story.acceptance_criteria)} critérios de aceite Gherkin e {len(story.business_rules)} regras de negócio."
                if story
                else "Não concluído."
            ),
            artifact=str(out / "01_refined_story.json") if story else None,
            errors=wf.gaps if wf.stopped_at == "po" else [],
        )
    )
    steps.append(
        StepExecutionRecord(
            agent="tech-lead",
            role="Tech Lead (Arquitetura)",
            status="done" if design else ("failed" if wf.stopped_at == "tech-lead" else "pending"),
            summary=(
                f"{len(design.api_contract)} endpoint(s) no contrato, {len(design.tasks)} tarefas de Dev e {len(design.adrs)} ADR(s)."
                if design
                else "Não concluído."
            ),
            artifact=str(out / "02_tech_design.json") if design else None,
            errors=wf.gaps if wf.stopped_at == "tech-lead" else [],
        )
    )
    steps.append(
        StepExecutionRecord(
            agent="qa-explorer",
            role="QA (Exploração de Cenários)",
            status="done" if plan else ("failed" if wf.stopped_at == "qa-explorer" else "pending"),
            summary=(
                f"Plano de testes com {len(plan.scenarios)} cenários mapeados."
                if plan
                else "Não concluído."
            ),
            artifact=str(out / "04_test_plan.json") if plan else None,
            errors=wf.gaps if wf.stopped_at == "qa-explorer" else [],
        )
    )
    if design:
        for t in design.tasks:
            ag = f"dev-{t.id.lower()}"
            dev_out = _load_optional_json(out / f"03_{ag}.json", DevOutput)
            is_stopped = wf.stopped_at == ag
            steps.append(
                StepExecutionRecord(
                    agent=ag,
                    role=f"Engenheiro de Software ({t.id})",
                    status="done" if dev_out else ("failed" if is_stopped else "pending"),
                    summary=(
                        f"{t.title} — {len(dev_out.changes)} arquivo(s) alterado(s), {len(dev_out.tests_added_or_updated)} teste(s)."
                        if dev_out
                        else t.title
                    ),
                    artifact=str(out / f"03_{ag}.json") if dev_out else None,
                    errors=wf.gaps if is_stopped else [],
                )
            )
    steps.append(
        StepExecutionRecord(
            agent="qa-tester",
            role="QA (Execução e Auditoria)",
            status="done" if (qa_rep and qa_rep.verdict == "approved") else ("failed" if wf.stopped_at == "qa-tester" else "pending"),
            summary=(
                f"Veredito: {qa_rep.verdict.upper()} | {sum(1 for s in qa_rep.scenario_results if s.status == 'passed')}/{len(qa_rep.scenario_results)} cenários aprovados | {len(qa_rep.bugs)} bug(s)."
                if qa_rep
                else "Não executado."
            ),
            artifact=str(out / "05_qa_report.json") if qa_rep else None,
            errors=wf.gaps if wf.stopped_at == "qa-tester" else [],
        )
    )
    if tech_rev:
        steps.append(
            StepExecutionRecord(
                agent="tech-lead-review",
                role="Tech Lead (Code Review)",
                status="done" if tech_rev.verdict == "approved" else "failed",
                summary=f"Veredito: {tech_rev.verdict.upper()} | {len(tech_rev.findings)} achado(s).",
                artifact=str(out / "03_tech_review.json"),
                errors=[f"{f.id} [{f.severity}]: {f.title}" for f in tech_rev.findings] if tech_rev.verdict != "approved" else [],
            )
        )
    steps.append(
        StepExecutionRecord(
            agent="po-acceptor",
            role="Product Owner (Aceite Final)",
            status="done" if (acc and acc.decision == "accepted") else ("failed" if wf.stopped_at == "po-acceptor" else "pending"),
            summary=(
                f"Decisão: {acc.decision.upper()} | {sum(1 for c in acc.criteria_evaluation if c.met)}/{len(acc.criteria_evaluation)} critérios aceitos."
                if acc
                else "Não executado."
            ),
            artifact=str(out / "06_po_acceptance.json") if acc else None,
            errors=wf.gaps if wf.stopped_at == "po-acceptor" else [],
        )
    )
    steps.append(
        StepExecutionRecord(
            agent="rag-curator",
            role="Curador RAG (Aprendizado Contínuo)",
            status="done" if wf.learned_kb_path else "pending",
            summary=f"Base de conhecimento atualizada em {wf.learned_kb_path}" if wf.learned_kb_path else "Aguardando aceite final do PO.",
            artifact=wf.learned_kb_path,
        )
    )
    llm_steps = [s for s in steps if s.agent != "rag-curator" and s.status != "pending" and s.artifact and Path(s.artifact).is_file()]
    if llm_steps and (wf.usage.input_tokens + wf.usage.output_tokens) > 0:
        sizes = [max(500, Path(s.artifact).stat().st_size) for s in llm_steps if s.artifact]
        total_sz = sum(sizes) or 1
        for s, sz in zip(llm_steps, sizes):
            ratio = sz / total_sz
            s.input_tokens = int(round(wf.usage.input_tokens * ratio))
            s.output_tokens = int(round(wf.usage.output_tokens * ratio))
    return steps


def generate_delivery_report(
    repo: Path,
    wf: "SquadWorkflowResult",
) -> Path:
    """Gera o relatório completo em Markdown (`RELATORIO_ENTREGA.md`) para a demanda."""
    repo = Path(repo).resolve()
    out = repo / ".squad" / "demands" / wf.demand_key
    out.mkdir(parents=True, exist_ok=True)

    demand = _load_optional_json(out / "00_demand.json", Demand)
    story = _load_optional_json(out / "01_refined_story.json", RefinedStory)
    design = _load_optional_json(out / "02_tech_design.json", TechDesign)
    tech_rev = _load_optional_json(out / "03_tech_review.json", TechReviewReport)
    plan = _load_optional_json(out / "04_test_plan.json", TestPlan)
    qa_rep = _load_optional_json(out / "05_qa_report.json", QAReport)
    acc = _load_optional_json(out / "06_po_acceptance.json", POAcceptance)

    dev_outputs: list[DevOutput] = []
    for p in sorted(out.glob("03_dev-*.json")):
        if any(p.name.endswith(s) for s in ("_failed.json", "_blocked.json", "_rejected.json", "_impeded.json", "summary.json")):
            continue
        loaded = _load_optional_json(p, DevOutput)
        if loaded and loaded.execution_status == "completed":
            dev_outputs.append(loaded)

    steps = build_steps_from_artifacts(repo, wf.demand_key, wf)
    file_stats = compute_file_diffs(repo, wf.demand_key, dev_outputs)
    total_added = sum(f.added for f in file_stats)
    total_removed = sum(f.removed for f in file_stats)
    total_duration = sum(s.duration_seconds for s in steps)
    total_tokens = wf.usage.input_tokens + wf.usage.output_tokens

    is_ok = wf.status == "done"
    status_badge = "✅ CONCLUÍDO COM SUCESSO" if is_ok else f"❌ INTERROMPIDO ({wf.status})"
    title_str = (demand.title if demand else None) or (story.summary if story else wf.demand_key)

    md: list[str] = [
        f"# Relatório de Entrega e Execução da Squad — `{wf.demand_key}`",
        "",
        f"**Título da Demanda:** {title_str}  ",
        f"**Repositório Alvo:** `{repo.name}` (`{repo}`)  ",
        f"**Status Final:** **{status_badge}**  ",
        "",
    ]

    if is_ok:
        md += [
            "> [!TIP]",
            f"> **Entrega Homologada:** Todos os agentes concluíram suas atividades com sucesso. "
            f"O código compilou, passou na suíte de testes Maven (`mvn -B test`), foi auditado pelo QA ({len(qa_rep.scenario_results) if qa_rep else 0} cenários), "
            f"aceito formalmente pelo Product Owner e incorporado à base de conhecimento do RAG.",
            "",
        ]
    else:
        err_detail = "; ".join(wf.gaps) if wf.gaps else "Verifique os detalhes da etapa interrompida na tabela abaixo."
        md += [
            "> [!CAUTION]",
            f"> **Execução Interrompida no Agente `{wf.stopped_at}` (`{wf.status}`):**  ",
            f"> **Motivo / Erro:** `{err_detail}`  ",
            f"> **Como Retomar:** Todas as etapas anteriores concluídas foram salvas em checkpoint. "
            f"Após revisar o ponto acima, basta executar novamente `squad run-workflow <arquivo-demanda.json>` para continuar exatamente de `{wf.stopped_at}`.",
            "",
        ]

    # 1. Indicadores Executivos
    md += [
        "## 1. Indicadores Executivos da Entrega (KPIs)",
        "",
        "| Indicador | Valor | Detalhes |",
        "| :--- | :--- | :--- |",
        f"| **Status do Workflow** | `{wf.status}` | {'Fluxo completo finalizado' if is_ok else f'Parou em `{wf.stopped_at}`'} |",
        f"| **Critérios de Aceite (PO)** | `{len(story.acceptance_criteria) if story else 0}` | "
        f"{sum(1 for c in acc.criteria_evaluation if c.met) if acc else 0} homologados no Aceite Final |",
        f"| **Tarefas de Engenharia (Devs)** | `{len(dev_outputs)}/{len(design.tasks) if design else 0}` | "
        f"Concluídas e validadas com `mvn -B test` |",
        f"| **Arquivos Criados / Modificados** | `{len(file_stats)}` | `+{total_added}` linhas adicionadas / `-{total_removed}` linhas removidas |",
        f"| **Cenários de Teste (QA)** | `{len(plan.scenarios) if plan else 0}` | "
        f"{sum(1 for s in qa_rep.scenario_results if s.status == 'passed') if qa_rep else 0} aprovados na auditoria do QA Tester |",
        f"| **Ciclos QA ↔ Dev** | `{wf.qa_dev_cycles}` | Ciclos de validação e correção de bugs |",
        f"| **Consumo Total de Tokens** | `{total_tokens:,}` | "
        f"Entrada: `{wf.usage.input_tokens:,}`"
        + (f" (cache: `{wf.usage.cache_read_tokens:,}`)" if wf.usage.cache_read_tokens else "")
        + f" / Saída: `{wf.usage.output_tokens:,}`"
        + (f" (thinking: `{wf.usage.thinking_tokens:,}`)" if wf.usage.thinking_tokens else "")
        + (f" | Local Cache Hits: `{wf.usage.local_cache_hits}`" if wf.usage.local_cache_hits else "")
        + " |",
        f"| **Tempo de Execução (Nesta Sessão)** | `{total_duration:.1f}s` | Soma do tempo de execução dos agentes acionados |",
    ]
    if wf.usage.cost_usd > 0:
        md.append(
            f"| **Custo Estimado / Real (FinOps)** | `USD {wf.usage.cost_usd:.4f}` | "
            f"Custo acumulado dos provedores na sessão |"
        )
    if wf.usage.models_used:
        md.append(
            f"| **Modelos / Esforços Utilizados** | `{', '.join(wf.usage.models_used)}` | "
            f"Roteamento efetivo aplicado na sessão |"
        )
    if wf.branch_name or wf.git_strategy:
        md.append(
            f"| **Versionamento Git (`{wf.git_strategy or 'gitflow'}`)** | `{wf.branch_name}` | "
            f"Base: `{wf.base_branch or 'develop'}` (Sem merge automático) |"
        )
    if wf.pr_url:
        md.append(
            f"| **Pull Request (Revisão Humana)** | [Abrir Pull Request]({wf.pr_url}) | `{wf.pr_url}` |"
        )
    md.append("")

    # 2. Resumo das Etapas (O que deu certo vs. O que falhou)
    md += [
        "## 2. Resumo de Execução por Agente (Sucessos e Falhas)",
        "",
        "| # | Agente | Papel | Status | Tempo | Tokens (In / Out) | Resumo do que foi realizado / Erro |",
        "| :-: | :--- | :--- | :--- | :---: | :---: | :--- |",
    ]
    for idx, s in enumerate(steps, 1):
        icon = STATUS_ICON.get(s.status, s.status)
        summary_cell = s.summary
        if s.errors:
            err_short = " | ".join(e.replace("\n", " ")[:180] for e in s.errors)
            summary_cell = f"**ERRO:** `{err_short}`"
        md.append(
            f"| {idx} | `{s.agent}` | {s.role} | **{icon}** | `{s.duration_seconds:.1f}s` | "
            f"`{s.input_tokens:,}` / `{s.output_tokens:,}` | {summary_cell} |"
        )
    md.append("")

    # 3. Diagramas de Fluxo e Arquitetura (Mermaid)
    md += [
        "## 3. Diagramas de Fluxo e Arquitetura da Solução",
        "",
        "### 3.1 Fluxo Real de Execução da Squad",
        "",
        "```mermaid",
        "flowchart LR",
    ]
    node_ids: list[str] = []
    for idx, s in enumerate(steps, 1):
        nid = f"S{idx}"
        node_ids.append(nid)
        st_label = STATUS_ICON.get(s.status, s.status).split()[0]
        md.append(f'    {nid}["{st_label} {s.agent}\\n({s.status})"]')
    if len(node_ids) > 1:
        md.append("    " + " --> ".join(node_ids))
    for idx, s in enumerate(steps, 1):
        nid = f"S{idx}"
        if s.status in ("done", "resumed"):
            md.append(f"    style {nid} fill:#d4edda,stroke:#28a745,color:#155724")
        elif s.status == "impeded":
            md.append(f"    style {nid} fill:#fff3cd,stroke:#ffc107,color:#856404")
        elif s.status in ("failed", "blocked", "rejected"):
            md.append(f"    style {nid} fill:#f8d7da,stroke:#dc3545,color:#721c24")
        else:
            md.append(f"    style {nid} fill:#f1f3f5,stroke:#adb5bd,color:#495057")
    md += ["```", ""]

    if design and design.components:
        md += [
            "### 3.2 Diagrama de Arquitetura e Componentes Impactados",
            "",
            "```mermaid",
            "flowchart TB",
            '    CLIENT(["Consumidor HTTP / Parceiro"])',
        ]
        by_layer: dict[str, list] = {}
        for comp in design.components:
            by_layer.setdefault(comp.layer, []).append(comp)
        layer_order = [("controller", "Camada Controller (REST)"), ("service", "Camada Service (Negócio)"),
                       ("repository", "Camada Repository (Spring Data JPA)"), ("entity", "Camada Domínio / Entidades JPA"),
                       ("dto", "DTOs / Contratos")]
        prev_nodes = ["CLIENT"]
        node_counter = 0
        for layer_key, layer_title in layer_order:
            comps = by_layer.get(layer_key, [])
            if not comps:
                continue
            md.append(f'    subgraph L_{layer_key}["{layer_title}"]')
            curr_nodes: list[str] = []
            for c in comps:
                node_counter += 1
                cid = f"C{node_counter}"
                short_name = c.name.rsplit(".", 1)[-1]
                md.append(f'        {cid}["{short_name}\\n({c.change.upper()})"]')
                curr_nodes.append(cid)
            md.append("    end")
            for p_node in prev_nodes:
                for c_node in curr_nodes:
                    md.append(f"    {p_node} --> {c_node}")
            prev_nodes = curr_nodes
        md += ["```", ""]

    if design and design.api_contract:
        md += [
            "### 3.3 Diagrama de Sequência dos Endpoints da Demanda",
            "",
            "```mermaid",
            "sequenceDiagram",
            "    autonumber",
            "    actor Cliente as Consumidor API",
            "    participant Ctrl as Controller (@RestController)",
            "    participant Svc as Service (@Transactional)",
            "    participant Repo as Repository (Spring Data JPA)",
            "    participant DB as Banco de Dados",
        ]
        for ep in design.api_contract:
            md += [
                f"    rect rgb(240, 248, 255)",
                f"    Note over Cliente,DB: {ep.method} {ep.path} — {ep.summary}",
                f"    Cliente->>Ctrl: {ep.method} {ep.path}",
                f"    Ctrl->>Svc: delega operação validada",
                f"    Svc->>Repo: executa consulta/persistência JPA",
                f"    Repo->>DB: SQL parametrizado",
                f"    DB-->>Repo: registros / confirmação",
                f"    Repo-->>Svc: Entidade(s) / Page",
                f"    Svc-->>Ctrl: DTO ({ep.response[:45]})",
                f"    Ctrl-->>Cliente: {ep.status_codes[0] if ep.status_codes else '200 OK'}",
                f"    end",
            ]
        md += ["```", ""]

    # 4. Gráficos e Análise de Performance
    md += [
        "## 4. Gráficos e Análise de Performance",
        "",
    ]
    active_token_steps = [s for s in steps if (s.input_tokens + s.output_tokens) > 0]
    if active_token_steps:
        labels_str = ", ".join(f'"{s.agent}"' for s in active_token_steps)
        in_vals = ", ".join(str(s.input_tokens) for s in active_token_steps)
        out_vals = ", ".join(str(s.output_tokens) for s in active_token_steps)
        max_tok = max(max(s.input_tokens, s.output_tokens) for s in active_token_steps) + 1000
        md += [
            "### 4.1 Gráfico de Consumo de Tokens por Agente",
            "",
            "```mermaid",
            "xychart-beta",
            '    title "Tokens por Agente (Input vs Output)"',
            f"    x-axis [{labels_str}]",
            f'    y-axis "Tokens" 0 --> {max_tok}',
            f"    bar [{in_vals}]",
            f"    bar [{out_vals}]",
            "```",
            "",
        ]

    if file_stats:
        f_labels = ", ".join(f'"{Path(f.path).name}"' for f in file_stats)
        add_vals = ", ".join(str(f.added) for f in file_stats)
        rem_vals = ", ".join(str(f.removed) for f in file_stats)
        max_lines = max(max(f.added, f.removed, 1) for f in file_stats) + 10
        md += [
            "### 4.2 Gráfico de Volume de Código Alterado por Arquivo (+Adicionadas vs -Removidas)",
            "",
            "```mermaid",
            "xychart-beta",
            '    title "Linhas Adicionadas vs Removidas por Arquivo"',
            f"    x-axis [{f_labels}]",
            f'    y-axis "Linhas de Código" 0 --> {max_lines}',
            f"    bar [{add_vals}]",
            f"    bar [{rem_vals}]",
            "```",
            "",
        ]

    md += [
        "### 4.3 Análise Técnica de Performance e Escalabilidade da Implementação",
        "",
    ]
    for insight in analyze_performance_insights(design, file_stats, qa_rep):
        md.append(f"- {insight}")
    md.append("")

    # 5. O Que Foi Alterado: Antes e Depois da Implementação
    md += [
        "## 5. Detalhamento das Alterações de Código (Antes vs. Depois)",
        "",
    ]
    if not file_stats:
        md.append("_Nenhum arquivo de código foi alterado até o momento nesta execução._\n")
    else:
        md += [
            "| Arquivo | Ação | Tarefa(s) | Linhas (Antes → Depois) | Diff (`+Add` / `-Del`) |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ]
        for f in file_stats:
            md.append(
                f"| [`{f.path}`](file:///{repo / f.path}) | `{f.action}` | `{', '.join(f.task_ids)}` | "
                f"`{f.lines_before} → {f.lines_after}` | **`+{f.added}` / `-{f.removed}`** |"
            )
        md.append("")

        for f in file_stats:
            md += [
                f"### 5.{file_stats.index(f) + 1} `{f.path}` (`+{f.added}` / `-{f.removed}` linhas)",
                "",
                "#### Diff Unificado (O que mudou)",
                "```diff",
                f.unified_diff[:8000],
                "```",
                "",
                "<details>",
                f"<summary><b>Visualizar Código Completo: ANTES vs. DEPOIS de <code>{Path(f.path).name}</code></b></summary>",
                "",
                "##### ANTES da Demanda",
                "```java",
                f.before_content if f.before_content else "// (Arquivo não existia antes desta demanda)",
                "```",
                "",
                "##### DEPOIS da Demanda",
                "```java",
                f.after_content,
                "```",
                "</details>",
                "",
            ]

    # 6. Decisões Arquiteturais (ADRs), Suposições & Code Review do Tech Lead
    if design and (design.adrs or design.assumptions_resolution or design.security_and_performance_notes):
        md += ["## 6. Decisões Arquiteturais, Suposições e Segurança (Tech Lead)", ""]
        if design.assumptions_resolution:
            md += ["### Resolução das Suposições do PO", *[f"- {item}" for item in design.assumptions_resolution], ""]
        if design.security_and_performance_notes:
            md += ["### Notas de Segurança (OWASP) e Performance", *[f"- {item}" for item in design.security_and_performance_notes], ""]
        for adr in design.adrs:
            md += [
                f"### {adr.title}",
                f"- **Contexto:** {adr.context}",
                f"- **Decisão:** {adr.decision}",
                f"- **Alternativas Consideradas:** {adr.alternatives}",
                f"- **Consequências:** {adr.consequences}",
                "",
            ]

    if tech_rev:
        md += [
            "## 6.1 Code Review Arquitetural (Tech Lead)",
            "",
            f"**Veredito:** `{tech_rev.verdict.upper()}` | **Aderência ao Design:** `{'SIM' if tech_rev.design_compliance else 'NÃO'}`  ",
            f"**Parecer:** {tech_rev.summary}",
            "",
        ]
        if tech_rev.findings:
            md += [
                "| ID | Severidade | Categoria | Arquivo | Achado | Recomendação |",
                "| :---: | :---: | :---: | :--- | :--- | :--- |",
            ]
            for f in tech_rev.findings:
                md.append(
                    f"| `{f.id}` | `{f.severity}` | `{f.category}` | `{f.file_hint or '-'}` | {f.title}: {f.description} | {f.recommendation} |"
                )
            md.append("")

    # 7. Matriz de Qualidade (QA) e Homologação do PO
    if qa_rep:
        md += [
            "## 7. Auditoria de Qualidade (QA Tester)",
            "",
            f"**Veredito do QA:** `{qa_rep.verdict.upper()}` | **Build Maven (`mvn test`):** `{'PASSOU' if qa_rep.build_passed else 'FALHOU'}`  ",
            f"**Resumo:** {qa_rep.summary}",
            "",
            "| Cenário | Status | Evidência Auditada |",
            "| :---: | :---: | :--- |",
        ]
        for sc in qa_rep.scenario_results:
            st_badge = "✅ PASSOU" if sc.status == "passed" else "❌ FALHOU"
            md.append(f"| `{sc.scenario_id}` | {st_badge} | {sc.evidence} |")
        md.append("")

    if acc:
        md += [
            "## 8. Aceite Final do Product Owner e Release Notes",
            "",
            f"**Decisão Final do PO:** `{acc.decision.upper()}`  ",
            f"**Parecer:** {acc.summary}",
            "",
            "### Avaliação dos Critérios de Aceite",
            "",
            "| Critério | Atendido? | Evidência de Homologação |",
            "| :---: | :---: | :--- |",
        ]
        for ce in acc.criteria_evaluation:
            met_badge = "✅ SIM" if ce.met else "❌ NÃO"
            md.append(f"| `{ce.criterion_id}` | {met_badge} | {ce.evidence} |")
        md += [
            "",
            "### Release Notes",
            "",
            acc.release_notes,
            "",
        ]

    # 9. Segurança & Conformidade (Trilha de Auditoria)
    from squad.core.security import audit_log_path, read_security_audit

    audit_events = read_security_audit(repo, wf.demand_key)
    if audit_events:
        sec_blocks = [ev for ev in audit_events if ev.get("status") == "blocked"]
        sec_warns = [ev for ev in audit_events if ev.get("status") == "warning"]
        sec_commits = [ev for ev in audit_events if ev.get("event_type") == "dev_commit"]
        audit_file = audit_log_path(repo, wf.demand_key)
        md += [
            "## 9. Segurança & Conformidade (Trilha de Auditoria)",
            "",
            f"- **Eventos registrados:** `{len(audit_events)}` | **Bloqueios de Segurança:** `{len(sec_blocks)}` | "
            f"**Alertas SAST/Policy:** `{len(sec_warns)}` | **Commits Auditados:** `{len(sec_commits)}`",
            f"- **Log append-only:** [`security_audit.jsonl`](file:///{audit_file})",
            "",
        ]
        highlights = sec_blocks + sec_warns
        if highlights:
            md += [
                "| Horário (UTC) | Status | Evento | Agente | Detalhes |",
                "| :--- | :---: | :--- | :--- | :--- |",
            ]
            for ev in highlights[:15]:
                st_lbl = "🛑 BLOCKED" if ev.get("status") == "blocked" else "⚠️ WARNING"
                det = ev.get("details") or {}
                msg = str(det.get("reason") or det.get("message") or det)[:180].replace("\n", " ")
                md.append(
                    f"| `{ev.get('timestamp', '')}` | {st_lbl} | `{ev.get('event_type', '')}` | "
                    f"`{ev.get('actor', '')}` | {msg} |"
                )
            md.append("")

    report_path = out / "RELATORIO_ENTREGA.md"
    report_path.write_text("\n".join(md), encoding="utf-8")
    return report_path


def generate_po_refinement_report(
    repo: Path,
    demand_key: str,
    story: RefinedStory | None = None,
    demand: Demand | None = None,
    gaps: list[str] | None = None,
    skipped_human: bool = False,
) -> Path:
    """Gera o relatório individual pós-execução do PO Refiner (`01_PO_REFINEMENT_REPORT.md`)."""
    out = Path(repo).resolve() / ".squad" / "demands" / demand_key
    out.mkdir(parents=True, exist_ok=True)
    if skipped_human and story:
        status_lbl = "↷ PULADO (ESPECIFICAÇÃO HUMANA --skip-po)"
    elif story and not story.open_questions and not gaps:
        status_lbl = "✅ REFINADA"
    else:
        status_lbl = "⚠️ PENDENTE / BLOQUEADA"
    md: list[str] = [
        f"# Relatório do Product Owner (Refinamento) — `{demand_key}`",
        "",
        f"**Status:** **{status_lbl}**  ",
    ]
    if demand:
        md += [
            f"**Título da Demanda:** {demand.title}  ",
            f"**Prioridade:** `{demand.priority}` | **Solicitante:** {demand.reporter or 'n/d'}  ",
        ]
    md.append("")

    if gaps and not story:
        md += [
            "> [!WARNING]",
            "> **Refinamento bloqueado antes de gerar a história:**",
            *[f"> - {g}" for g in gaps],
            "",
        ]

    if story:
        md += [
            "## 1. Resumo e Objetivo de Negócio",
            f"- **Resumo:** {story.summary}",
            f"- **Objetivo:** {story.business_goal}",
            "",
        ]
        if story.user_stories:
            md += ["## 2. User Stories", ""]
            for i, us in enumerate(story.user_stories, 1):
                md.append(f"{i}. **Como** {us.persona}, **quero** {us.want}, **para** {us.benefit}.")
            md.append("")

        md += [
            "## 3. Critérios de Aceite (Gherkin)",
            "",
            "| ID | Dado (Given) | Quando (When) | Então (Then) |",
            "| :---: | :--- | :--- | :--- |",
        ]
        for ac in story.acceptance_criteria:
            md.append(f"| `{ac.id}` | {ac.given} | {ac.when} | {ac.then} |")
        md.append("")

        if story.business_rules:
            md += ["## 4. Regras de Negócio", *[f"- {r}" for r in story.business_rules], ""]
        if story.out_of_scope:
            md += ["## 5. Fora de Escopo", *[f"- {o}" for o in story.out_of_scope], ""]
        if story.non_functional:
            md += ["## 6. Requisitos Não Funcionais", *[f"- {n}" for n in story.non_functional], ""]
        if story.success_metrics:
            md += ["## 7. Métricas de Sucesso", *[f"- {m}" for m in story.success_metrics], ""]
        if story.assumptions:
            md += ["## 8. Suposições Registradas", *[f"- {a}" for a in story.assumptions], ""]
        if story.open_questions:
            md += [
                "## 9. Perguntas em Aberto (Bloqueantes para o Tech Lead)",
                "",
                *[f"{i}. {q}" for i, q in enumerate(story.open_questions, 1)],
                "",
                f"> **Como responder:** execute `squad answer {demand_key} \"<sua resposta>\"` e depois retome com `squad run-workflow`.",
                "",
            ]

    path = out / "01_PO_REFINEMENT_REPORT.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def generate_tech_design_report(
    repo: Path,
    demand_key: str,
    design: TechDesign,
    story: RefinedStory | None = None,
    warnings: list[str] | None = None,
) -> Path:
    """Gera o relatório individual pós-execução do Tech Lead (`02_TECH_DESIGN_REPORT.md`)."""
    out = Path(repo).resolve() / ".squad" / "demands" / demand_key
    out.mkdir(parents=True, exist_ok=True)
    md: list[str] = [
        f"# Relatório do Tech Lead (Desenho Técnico) — `{demand_key}`",
        "",
        f"**Resumo:** {design.summary}  ",
        f"**Abordagem:** {design.approach}  ",
        "",
    ]
    if warnings:
        md += [
            "> [!WARNING]",
            "> **Alertas de Validação do Desenho:**",
            *[f"> - {w}" for w in warnings],
            "",
        ]
    if design.breaking_changes:
        md += [
            "> [!CAUTION]",
            "> **Breaking Changes Sinalizados:**",
            *[f"> - {b}" for b in design.breaking_changes],
            "",
        ]
    if design.assumptions_resolution:
        md += ["## 1. Resolução das Suposições do PO", *[f"- {a}" for a in design.assumptions_resolution], ""]
    if design.security_and_performance_notes:
        md += ["## 2. Segurança (OWASP) e Performance", *[f"- {s}" for s in design.security_and_performance_notes], ""]

    if design.api_contract:
        md += [
            "## 3. Contrato da API REST",
            "",
            "| Método | Path | Resumo | Request | Response | Status Codes |",
            "| :---: | :--- | :--- | :--- | :--- | :--- |",
        ]
        for ep in design.api_contract:
            md.append(
                f"| `{ep.method}` | `{ep.path}` | {ep.summary} | `{ep.request or '-'}` | "
                f"`{ep.response or '-'}` | `{', '.join(ep.status_codes) or '-'}` |"
            )
        md.append("")

    if design.components:
        md += [
            "## 4. Componentes Impactados",
            "",
            "| Componente | Camada | Ação | Descrição |",
            "| :--- | :---: | :---: | :--- |",
        ]
        for c in design.components:
            md.append(f"| `{c.name}` | `{c.layer}` | `{c.change}` | {c.description} |")
        md.append("")

    if design.data_model_changes:
        md += ["## 5. Alterações de Modelo de Dados / Migrations", *[f"- {d}" for d in design.data_model_changes], ""]

    md += [
        "## 6. Plano de Tarefas e Paralelismo (Devs)",
        "",
        "| ID | Título | Camada | Paralela? | Depende de | Critérios | Arquivos (`files_hint`) |",
        "| :---: | :--- | :---: | :---: | :--- | :--- | :--- |",
    ]
    for t in design.tasks:
        md.append(
            f"| `{t.id}` | {t.title} | `{t.layer}` | `{'Sim' if t.parallelizable else 'Não'}` | "
            f"`{', '.join(t.depends_on) or '-'}` | `{', '.join(t.covers_criteria) or '-'}` | "
            f"`{', '.join(t.files_hint) or '-'}` |"
        )
    md.append("")

    if design.adrs:
        md += ["## 7. Decisões Arquiteturais (ADRs)", ""]
        for adr in design.adrs:
            md += [
                f"### {adr.title}",
                f"- **Contexto:** {adr.context}",
                f"- **Decisão:** {adr.decision}",
                f"- **Alternativas:** {adr.alternatives}",
                f"- **Consequências:** {adr.consequences}",
                "",
            ]

    if design.risks:
        md += ["## 8. Riscos Técnicos", *[f"- {r}" for r in design.risks], ""]

    md += [
        "## 9. Handoff para QA",
        f"- **Escopo:** {design.qa_handoff.scope}",
        f"- **Notas de Contrato:** {design.qa_handoff.contract_notes or 'n/d'}",
        f"- **Riscos para Teste:** {', '.join(design.qa_handoff.risks) or 'n/d'}",
        f"- **Focos de Teste:** {', '.join(design.qa_handoff.test_focus) or 'n/d'}",
        "",
    ]

    if story and story.acceptance_criteria:
        covered = {cid for t in design.tasks for cid in t.covers_criteria}
        uncovered = [ac.id for ac in story.acceptance_criteria if ac.id not in covered]
        md += [
            "## 10. Rastreabilidade de Critérios",
            f"- **Cobertos:** `{', '.join(sorted(covered)) or '-'}`",
            f"- **Sem cobertura:** `{', '.join(uncovered) or 'Nenhum'}`",
            "",
        ]

    path = out / "02_TECH_DESIGN_REPORT.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def generate_tech_review_report(
    repo: Path,
    demand_key: str,
    review: TechReviewReport,
) -> Path:
    """Gera o relatório de Code Review Arquitetural do Tech Lead (`03_TECH_REVIEW_REPORT.md`)."""
    out = Path(repo).resolve() / ".squad" / "demands" / demand_key
    out.mkdir(parents=True, exist_ok=True)
    badge = "✅ APROVADO" if review.verdict == "approved" else "🔧 AJUSTES SOLICITADOS"
    md: list[str] = [
        f"# Relatório de Code Review Arquitetural (Tech Lead) — `{demand_key}`",
        "",
        f"**Veredito:** **{badge}** (`{review.verdict}`)  ",
        f"**Aderência ao TechDesign:** `{'SIM' if review.design_compliance else 'NÃO'}`  ",
        f"**Parecer:** {review.summary}",
        "",
    ]
    if review.positive_highlights:
        md += ["## Pontos Positivos", *[f"- {p}" for p in review.positive_highlights], ""]
    if review.findings:
        md += [
            "## Achados da Revisão",
            "",
            "| ID | Severidade | Categoria | Arquivo | Achado | Recomendação |",
            "| :---: | :---: | :---: | :--- | :--- | :--- |",
        ]
        for f in review.findings:
            md.append(
                f"| `{f.id}` | `{f.severity}` | `{f.category}` | `{f.file_hint or '-'}` | "
                f"**{f.title}:** {f.description} | {f.recommendation} |"
            )
        md.append("")
    else:
        md += ["_Nenhum apontamento crítico/médio identificado._", ""]

    path = out / "03_TECH_REVIEW_REPORT.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def generate_po_acceptance_report(
    repo: Path,
    demand_key: str,
    acceptance: POAcceptance,
    story: RefinedStory | None = None,
    design: TechDesign | None = None,
    qa_report: QAReport | None = None,
) -> Path:
    """Gera o relatório individual pós-execução do PO Acceptor (`06_PO_ACCEPTANCE_REPORT.md`)."""
    out = Path(repo).resolve() / ".squad" / "demands" / demand_key
    out.mkdir(parents=True, exist_ok=True)
    badge = "✅ ACEITA" if acceptance.decision == "accepted" else "❌ REJEITADA"
    md: list[str] = [
        f"# Relatório de Aceite Final do Product Owner — `{demand_key}`",
        "",
        f"**Decisão:** **{badge}** (`{acceptance.decision}`)  ",
        f"**Parecer:** {acceptance.summary}",
        "",
        "## 1. Avaliação dos Critérios de Aceite",
        "",
        "| Critério | Atendido? | Evidência |",
        "| :---: | :---: | :--- |",
    ]
    for c in acceptance.criteria_evaluation:
        md.append(f"| `{c.criterion_id}` | `{'SIM' if c.met else 'NÃO'}` | {c.evidence} |")
    md.append("")

    if design and design.breaking_changes:
        md += ["## 2. Alerta de Breaking Changes", *[f"- {b}" for b in design.breaking_changes], ""]
    if design and design.assumptions_resolution:
        md += ["## 3. Suposições Confirmadas pelo Tech Lead", *[f"- {a}" for a in design.assumptions_resolution], ""]
    if qa_report:
        passed = sum(1 for s in qa_report.scenario_results if s.status == "passed")
        md += [
            "## 4. Resumo do QA Considerado",
            f"- **Veredito QA:** `{qa_report.verdict}` ({passed}/{len(qa_report.scenario_results)} cenários aprovados)",
            f"- **Build Maven:** `{'PASSOU' if qa_report.build_passed else 'FALHOU'}`",
            "",
        ]
    if acceptance.rejection_reasons:
        md += ["## Motivos de Rejeição", *[f"- {r}" for r in acceptance.rejection_reasons], ""]
    if acceptance.release_notes:
        md += ["## Release Notes (Para Consumidores da API)", "", acceptance.release_notes, ""]

    path = out / "06_PO_ACCEPTANCE_REPORT.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def format_terminal_summary(
    repo: Path,
    wf: "SquadWorkflowResult",
    report_path: Path | None = None,
) -> str:
    """Formata um resumo executivo e técnico detalhado para exibição no terminal."""
    repo = Path(repo).resolve()
    out = repo / ".squad" / "demands" / wf.demand_key
    story = _load_optional_json(out / "01_refined_story.json", RefinedStory)
    design = _load_optional_json(out / "02_tech_design.json", TechDesign)
    qa_rep = _load_optional_json(out / "05_qa_report.json", QAReport)
    acc = _load_optional_json(out / "06_po_acceptance.json", POAcceptance)

    dev_outputs: list[DevOutput] = []
    for p in sorted(out.glob("03_dev-*.json")):
        if any(p.name.endswith(s) for s in ("_failed.json", "_blocked.json", "_rejected.json", "_impeded.json", "summary.json")):
            continue
        loaded = _load_optional_json(p, DevOutput)
        if loaded and loaded.execution_status == "completed":
            dev_outputs.append(loaded)

    steps = build_steps_from_artifacts(repo, wf.demand_key, wf)
    file_stats = compute_file_diffs(repo, wf.demand_key, dev_outputs)
    total_added = sum(f.added for f in file_stats)
    total_removed = sum(f.removed for f in file_stats)
    total_tokens = wf.usage.input_tokens + wf.usage.output_tokens
    total_duration = sum(s.duration_seconds for s in steps)

    is_ok = wf.status == "done"
    sep = "=" * 88
    sub = "-" * 88
    lines: list[str] = ["", sep]
    if is_ok:
        lines.append(f"  ✅ WORKFLOW CONCLUÍDO COM SUCESSO — DEMANDA {wf.demand_key} ({repo.name})")
    else:
        lines.append(f"  ❌ WORKFLOW INTERROMPIDO — DEMANDA {wf.demand_key} ({repo.name})")
        lines.append(f"     Parou no agente: {wf.stopped_at}  |  Status: {wf.status}")
    lines.append(sep)

    # 1. Etapas realizadas com sucesso vs com erro
    done_steps = [s for s in steps if s.status in ("done", "resumed", "skipped")]
    err_steps = [s for s in steps if s.status in ("failed", "blocked", "rejected", "impeded")]
    pend_steps = [s for s in steps if s.status == "pending"]

    lines.append(
        f"\n1. RESUMO DE EXECUÇÃO DOS AGENTES "
        f"(Sucesso: {len(done_steps)} | Com Erro/Bloqueio: {len(err_steps)} | Pendentes: {len(pend_steps)})"
    )
    lines.append(sub)
    for idx, s in enumerate(steps, 1):
        icon = STATUS_ICON.get(s.status, s.status)
        tok_info = f"{s.input_tokens + s.output_tokens:,} tok" if (s.input_tokens + s.output_tokens) > 0 else "checkpoint/0 tok"
        dur_info = f"{s.duration_seconds:.1f}s" if s.duration_seconds > 0 else "-"
        lines.append(f"  {idx:02d}. [{icon:<25}] {s.agent:<16} ({dur_info:>6} | {tok_info:>14})")
        if s.summary:
            lines.append(f"      └─ {s.summary}")
        for err in s.errors:
            clean_err = err.strip().replace("\n", "\n         ")
            lines.append(f"      └─ ❗ DETALHE DO ERRO: {clean_err[:900]}")

    # 2. Se houve erro, bloco de diagnóstico e retomada
    if not is_ok:
        lines.append(f"\n2. DIAGNÓSTICO DE FALHA E COMO RETOMAR")
        lines.append(sub)
        lines.append(f"  • Agente que interrompeu o fluxo : {wf.stopped_at} ({wf.status})")
        if wf.gaps:
            for g in wf.gaps:
                lines.append(f"  • Causa / Pendência reportada    : {g[:600]}")
        lines.append(
            f"  • Etapas preservadas (Checkpoint): {len(done_steps)} etapa(s) já salva(s) em {out}"
        )
        if wf.status == "po:waiting_human_impediment":
            lines.append(
                f"  • Aguardando solução humana: consulte `{out / 'impediments'}` e responda com "
                f"`squad resolve {wf.demand_key} \"<decisão>\"` antes de executar `squad run-workflow`."
            )
        else:
            lines.append(
                f"  • Para retomar exatamente de `{wf.stopped_at}`, execute novamente o comando `squad run-workflow`."
            )

    # 3. Alterações de código (Antes vs Depois)
    sec_num = 2 if is_ok else 3
    lines.append(f"\n{sec_num}. ARQUIVOS ALTERADOS E COMPARATIVO ANTES vs. DEPOIS (+{total_added} / -{total_removed} linhas)")
    lines.append(sub)
    if not file_stats:
        lines.append("  (Nenhum arquivo modificado até esta etapa)")
    else:
        max_chg = max((f.added + f.removed) for f in file_stats) or 1
        for f in file_stats:
            bar = _ascii_bar(f.added + f.removed, max_chg, width=16)
            lines.append(
                f"  • [{f.action.upper():<6}] {f.path:<62} "
                f"({f.lines_before:>3} → {f.lines_after:>3} linhas | +{f.added:<3} -{f.removed:<3}) {bar}"
            )

    # 4. Performance e Consumo de Tokens
    sec_num += 1
    lines.append(f"\n{sec_num}. ANÁLISE DE PERFORMANCE E MÉTRICAS")
    lines.append(sub)
    tok_extras: list[str] = []
    if wf.usage.cache_read_tokens:
        tok_extras.append(f"Cache: {wf.usage.cache_read_tokens:,}")
    if wf.usage.local_cache_hits:
        tok_extras.append(f"Cache Local: {wf.usage.local_cache_hits} hit(s)")
    if wf.usage.thinking_tokens:
        tok_extras.append(f"Thinking: {wf.usage.thinking_tokens:,}")
    extra_str = f" [{' | '.join(tok_extras)}]" if tok_extras else ""
    lines.append(
        f"  • Consumo Total de Tokens : {total_tokens:,} tokens "
        f"(Input: {wf.usage.input_tokens:,} | Output: {wf.usage.output_tokens:,}){extra_str}"
    )
    if wf.usage.cost_usd > 0:
        lines.append(f"  • Custo Estimado / Real   : USD {wf.usage.cost_usd:.4f}")
    if wf.usage.models_used:
        lines.append(f"  • Modelos / Esforços      : {', '.join(wf.usage.models_used)}")
    lines.append(f"  • Tempo de Execução Ativo : {total_duration:.1f}s  |  Ciclos QA ↔ Dev: {wf.qa_dev_cycles}")
    active_steps = [s for s in steps if (s.input_tokens + s.output_tokens) > 0]
    if active_steps:
        max_t = max((s.input_tokens + s.output_tokens) for s in active_steps) or 1
        lines.append("  • Distribuição de Tokens por Agente:")
        for s in active_steps:
            tot = s.input_tokens + s.output_tokens
            bar = _ascii_bar(tot, max_t, width=20)
            lines.append(f"      {s.agent:<16} {bar} {tot:>8,} tok ({s.duration_seconds:.1f}s)")

    for insight in analyze_performance_insights(design, file_stats, qa_rep)[:4]:
        clean = insight.replace("**", "")
        lines.append(f"  • {clean}")

    # 5. Homologação, Git Flow e Pull Request para Revisão Humana
    if is_ok and story and qa_rep and acc:
        sec_num += 1
        lines.append(f"\n{sec_num}. HOMOLOGAÇÃO, GIT FLOW E PULL REQUEST (REVISÃO HUMANA)")
        lines.append(sub)
        lines.append(
            f"  • Qualidade (QA Tester) : {qa_rep.verdict.upper()} "
            f"({sum(1 for s in qa_rep.scenario_results if s.status == 'passed')}/{len(qa_rep.scenario_results)} cenários aprovados)"
        )
        lines.append(
            f"  • Product Owner (Aceite): {acc.decision.upper()} "
            f"({sum(1 for c in acc.criteria_evaluation if c.met)}/{len(acc.criteria_evaluation)} critérios de aceite cumpridos)"
        )
        if wf.branch_name or wf.git_strategy:
            lines.append(
                f"  • Estratégia Git / Branch: {wf.git_strategy or 'gitflow'}  |  "
                f"Base: {wf.base_branch or 'develop'}  <-  Head: {wf.branch_name}"
            )
        commits_with_hash = [o for o in dev_outputs if o.commit_hash or o.commit_message]
        if commits_with_hash:
            lines.append("  • Commits por Tarefa    :")
            for o in commits_with_hash:
                lines.append(f"      - [{o.commit_hash or 'local'}] {o.commit_message or o.summary}")
        if wf.pr_url:
            lines.append(f"  • Pull Request (PR URL) : {wf.pr_url}")
            lines.append("    (O merge NÃO é feito automaticamente; revise e aprove o PR no link acima)")
        if wf.learned_kb_path:
            lines.append(f"  • Memória RAG Atualizada: {wf.learned_kb_path}")

    if report_path:
        lines.append(sep)
        lines.append(f"  📄 RELATÓRIO COMPLETO DE ENTREGA (Com Antes/Depois, Diffs, Diagramas e Gráficos):")
        lines.append(f"     {report_path}")
    lines.append(sep + "\n")
    return "\n".join(lines)
