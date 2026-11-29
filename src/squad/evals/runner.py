"""Motor de AI Evals: executa golden demands em cópia isolada e compara regressões entre runs."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from squad.core.approval import AutoApprover
from squad.core.llm import LLMProvider
from squad.core.sandbox import BuildRunner
from squad.models import TechDesign
from squad.rag.indexer import db_path_for
from squad.rag.store import Store
from squad.workflow.development import topological_waves
from squad.workflow.intake import load_demand_file
from squad.workflow.orchestrator import SquadWorkflowResult, run_squad_workflow

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SUITE_PATH = PROJECT_ROOT / "evals" / "suite.yaml"


class EvalCase(BaseModel):
    id: str
    name: str
    demand_file: str
    skip_po: bool = False
    tech_lead_mode: Literal["design", "align", "skip"] = "design"
    enable_tech_review: bool = True
    targeted_tests: bool = True
    max_tokens_budget: int = 500_000
    max_duration_seconds: float = 900.0
    max_qa_loops: int = 2
    max_dev_waves: int = 3
    expected_endpoints: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class EvalSuite(BaseModel):
    name: str = "squad-evals"
    description: str = ""
    cases: list[EvalCase] = Field(default_factory=list)


class EvalCaseResult(BaseModel):
    case_id: str
    name: str
    demand_key: str
    passed: bool
    workflow_status: str
    duration_seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    local_cache_hits: int = 0
    models_used: list[str] = Field(default_factory=list)
    total_tokens: int = 0
    cost_usd: float = 0.0
    qa_dev_cycles: int = 0
    dev_tasks_count: int = 0
    dev_waves_count: int = 0
    checks: dict[str, bool] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class EvalRunReport(BaseModel):
    run_id: str
    timestamp: str
    suite_name: str
    provider: str = "auto"
    model: str = ""
    effort: str = ""
    profile: str = ""
    passed_count: int = 0
    total_count: int = 0
    pass_rate: float = 0.0
    total_tokens: int = 0
    total_thinking_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_local_cache_hits: int = 0
    avg_tokens_per_case: float = 0.0
    total_duration_seconds: float = 0.0
    avg_duration_seconds: float = 0.0
    results: list[EvalCaseResult] = Field(default_factory=list)


class EvalCaseDelta(BaseModel):
    case_id: str
    baseline_passed: bool
    current_passed: bool
    status_change: Literal["regressed", "improved", "unchanged"]
    tokens_delta: int
    tokens_delta_pct: float
    duration_delta_seconds: float
    waves_delta: int


class EvalComparison(BaseModel):
    baseline_run_id: str
    current_run_id: str
    pass_rate_delta: float
    total_tokens_delta: int
    total_tokens_delta_pct: float
    total_duration_delta_seconds: float
    regressions: list[str] = Field(default_factory=list)
    case_deltas: list[EvalCaseDelta] = Field(default_factory=list)


def load_eval_suite(suite_path: Path | None = None) -> EvalSuite:
    path = (suite_path or DEFAULT_SUITE_PATH).resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return EvalSuite.model_validate(raw)


def _resolve_demand_path(demand_file: str, suite_path: Path | None) -> Path:
    p = Path(demand_file)
    if p.is_absolute() and p.is_file():
        return p
    if suite_path is not None:
        rel_suite = (suite_path.resolve().parent / demand_file).resolve()
        if rel_suite.is_file():
            return rel_suite
    rel_root = (PROJECT_ROOT / demand_file).resolve()
    if rel_root.is_file():
        return rel_root
    return p.resolve()


def _clone_isolated_repo(source_repo: Path, dst_repo: Path) -> Path:
    """Cria cópia isolada do repositório alvo sem sujar o repositório original."""
    ignore = shutil.ignore_patterns(".git", ".squad", "target", "build", ".idea", ".vscode")
    shutil.copytree(source_repo, dst_repo, ignore=ignore)
    if shutil.which("git"):
        subprocess.run(["git", "init", "-b", "main"], cwd=dst_repo, capture_output=True, check=False)
        subprocess.run(["git", "config", "user.email", "eval@squad.local"], cwd=dst_repo, capture_output=True, check=False)
        subprocess.run(["git", "config", "user.name", "Squad Eval"], cwd=dst_repo, capture_output=True, check=False)
        subprocess.run(["git", "add", "."], cwd=dst_repo, capture_output=True, check=False)
        subprocess.run(["git", "commit", "-m", "chore: eval baseline"], cwd=dst_repo, capture_output=True, check=False)
    return dst_repo


def _inspect_delivered_endpoints(repo: Path, demand_key: str) -> set[str]:
    found: set[str] = set()
    design_file = repo / ".squad" / "demands" / demand_key / "02_tech_design.json"
    if design_file.is_file():
        try:
            td = TechDesign.model_validate_json(design_file.read_text(encoding="utf-8"))
            for ep in td.api_contract:
                found.add(f"{ep.method.upper()} {ep.path.strip()}")
        except Exception:
            pass
    db_file = db_path_for(repo)
    if db_file.is_file():
        store = Store(db_file)
        try:
            for e in store.endpoints():
                found.add(f"{str(e['http']).upper()} {str(e['path']).strip()}")
        finally:
            store.close()
    return found


def _inspect_dev_plan_metrics(repo: Path, demand_key: str) -> tuple[int, int]:
    design_file = repo / ".squad" / "demands" / demand_key / "02_tech_design.json"
    if not design_file.is_file():
        return 0, 0
    try:
        td = TechDesign.model_validate_json(design_file.read_text(encoding="utf-8"))
        waves = topological_waves(td.tasks) if td.tasks else []
        return len(td.tasks), len(waves)
    except Exception:
        return 0, 0


def evaluate_workflow_result(
    case: EvalCase,
    wf: SquadWorkflowResult,
    repo: Path,
    duration_seconds: float,
) -> EvalCaseResult:
    """Avalia deterministicamente um SquadWorkflowResult contra os critérios do EvalCase."""
    total_tokens = wf.usage.input_tokens + wf.usage.output_tokens
    tasks_cnt, waves_cnt = _inspect_dev_plan_metrics(repo, wf.demand_key)
    delivered_eps = _inspect_delivered_endpoints(repo, wf.demand_key)

    checks: dict[str, bool] = {
        "workflow_done": wf.status == "done",
        "within_token_budget": total_tokens <= case.max_tokens_budget,
        "within_duration": duration_seconds <= case.max_duration_seconds,
        "within_qa_loops": wf.qa_dev_cycles <= case.max_qa_loops,
        "within_dev_waves": waves_cnt <= case.max_dev_waves if waves_cnt > 0 else True,
    }
    notes: list[str] = []
    if case.expected_endpoints:
        missing = [ep for ep in case.expected_endpoints if ep.upper() not in {d.upper() for d in delivered_eps}]
        checks["expected_endpoints"] = len(missing) == 0
        if missing:
            notes.append("Endpoints esperados ausentes: " + ", ".join(missing))

    if not checks["workflow_done"]:
        gap_detail = ""
        if wf.gaps:
            gap_detail = " | Lacunas: " + "; ".join(g.replace("\n", " ")[:140] for g in wf.gaps[:3])
        notes.append(f"Workflow encerrou com status '{wf.status}' (stopped_at={wf.stopped_at}).{gap_detail}")
    if not checks["within_token_budget"]:
        notes.append(f"Tokens ({total_tokens:,}) excederam budget ({case.max_tokens_budget:,}).")
    if not checks["within_duration"]:
        notes.append(f"Tempo ({duration_seconds:.1f}s) excedeu limite ({case.max_duration_seconds:.1f}s).")
    if not checks["within_qa_loops"]:
        notes.append(f"Ciclos QA↔Dev ({wf.qa_dev_cycles}) excederam limite ({case.max_qa_loops}).")
    if not checks["within_dev_waves"]:
        notes.append(f"Ondas Dev ({waves_cnt}) excederam limite ({case.max_dev_waves}).")

    passed = all(checks.values())
    return EvalCaseResult(
        case_id=case.id,
        name=case.name,
        demand_key=wf.demand_key,
        passed=passed,
        workflow_status=wf.status,
        duration_seconds=round(duration_seconds, 2),
        input_tokens=wf.usage.input_tokens,
        output_tokens=wf.usage.output_tokens,
        thinking_tokens=wf.usage.thinking_tokens,
        cache_read_tokens=wf.usage.cache_read_tokens,
        local_cache_hits=wf.usage.local_cache_hits,
        models_used=list(wf.usage.models_used),
        total_tokens=total_tokens,
        cost_usd=wf.usage.cost_usd,
        qa_dev_cycles=wf.qa_dev_cycles,
        dev_tasks_count=tasks_cnt,
        dev_waves_count=waves_cnt,
        checks=checks,
        notes=notes,
    )


def run_eval_suite(
    suite: EvalSuite,
    source_repo: Path,
    llm: LLMProvider,
    *,
    suite_path: Path | None = None,
    case_ids: list[str] | None = None,
    tag: str | None = None,
    builder: BuildRunner | None = None,
    run_build: bool = True,
    provider_label: str = "auto",
    model_label: str = "",
    effort_label: str = "",
    profile_label: str = "",
    out_dir: Path | None = None,
) -> tuple[EvalRunReport, Path | None]:
    """Executa casos selecionados da suíte em cópias isoladas e persiste relatório JSON + Markdown."""
    source_repo = Path(source_repo).resolve()
    selected = list(suite.cases)
    if case_ids:
        wanted = set(case_ids)
        selected = [c for c in selected if c.id in wanted]
    if tag:
        selected = [c for c in selected if tag in c.tags]

    run_id = datetime.now().strftime("eval-%Y%m%d-%H%M%S")
    results: list[EvalCaseResult] = []
    for case in selected:
        demand_path = _resolve_demand_path(case.demand_file, suite_path)
        demand = load_demand_file(demand_path).demand
        with tempfile.TemporaryDirectory(prefix=f"squad-{case.id}-") as tmp:
            isolated = _clone_isolated_repo(source_repo, Path(tmp) / source_repo.name)
            t0 = time.perf_counter()
            wf = run_squad_workflow(
                demand=demand,
                repo=isolated,
                llm=llm,
                approver=AutoApprover(),
                builder=builder,
                run_build=run_build,
                resume=False,
                enable_tech_review=case.enable_tech_review,
                skip_po=case.skip_po,
                tech_lead_mode=case.tech_lead_mode,
                targeted_tests=case.targeted_tests,
            )
            dt = time.perf_counter() - t0
            results.append(evaluate_workflow_result(case, wf, isolated, dt))

    total = len(results)
    passed = sum(1 for r in results if r.passed)
    tot_tok = sum(r.total_tokens for r in results)
    tot_think = sum(r.thinking_tokens for r in results)
    tot_cache = sum(r.cache_read_tokens for r in results)
    tot_local_hits = sum(r.local_cache_hits for r in results)
    tot_dur = round(sum(r.duration_seconds for r in results), 2)

    report = EvalRunReport(
        run_id=run_id,
        timestamp=datetime.now().isoformat(timespec="seconds"),
        suite_name=suite.name,
        provider=provider_label,
        model=model_label,
        effort=effort_label,
        profile=profile_label,
        passed_count=passed,
        total_count=total,
        pass_rate=round((passed / total) * 100.0, 1) if total else 0.0,
        total_tokens=tot_tok,
        total_thinking_tokens=tot_think,
        total_cache_read_tokens=tot_cache,
        total_local_cache_hits=tot_local_hits,
        avg_tokens_per_case=round(tot_tok / total, 1) if total else 0.0,
        total_duration_seconds=tot_dur,
        avg_duration_seconds=round(tot_dur / total, 2) if total else 0.0,
        results=results,
    )

    saved_json: Path | None = None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        saved_json = out_dir / f"{run_id}.json"
        saved_json.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        (out_dir / f"{run_id}.md").write_text(format_eval_markdown(report), encoding="utf-8")
    return report, saved_json


def compare_eval_reports(baseline: EvalRunReport, current: EvalRunReport) -> EvalComparison:
    """Compara um run atual contra um baseline para detectar regressões de qualidade ou custo."""
    base_by_id = {r.case_id: r for r in baseline.results}
    deltas: list[EvalCaseDelta] = []
    regressions: list[str] = []

    for cur in current.results:
        base = base_by_id.get(cur.case_id)
        if base is None:
            continue
        if base.passed and not cur.passed:
            st_chg: Literal["regressed", "improved", "unchanged"] = "regressed"
            regressions.append(f"{cur.case_id}: PASS -> FAIL ({cur.workflow_status})")
        elif not base.passed and cur.passed:
            st_chg = "improved"
        else:
            st_chg = "unchanged"

        tok_d = cur.total_tokens - base.total_tokens
        tok_pct = round((tok_d / base.total_tokens) * 100.0, 1) if base.total_tokens > 0 else 0.0
        if base.passed and cur.passed and tok_pct > 20.0:
            regressions.append(f"{cur.case_id}: consumo de tokens subiu +{tok_pct:.1f}% ({base.total_tokens:,} -> {cur.total_tokens:,})")

        deltas.append(
            EvalCaseDelta(
                case_id=cur.case_id,
                baseline_passed=base.passed,
                current_passed=cur.passed,
                status_change=st_chg,
                tokens_delta=tok_d,
                tokens_delta_pct=tok_pct,
                duration_delta_seconds=round(cur.duration_seconds - base.duration_seconds, 2),
                waves_delta=cur.dev_waves_count - base.dev_waves_count,
            )
        )

    tot_d = current.total_tokens - baseline.total_tokens
    tot_pct = round((tot_d / baseline.total_tokens) * 100.0, 1) if baseline.total_tokens > 0 else 0.0
    return EvalComparison(
        baseline_run_id=baseline.run_id,
        current_run_id=current.run_id,
        pass_rate_delta=round(current.pass_rate - baseline.pass_rate, 1),
        total_tokens_delta=tot_d,
        total_tokens_delta_pct=tot_pct,
        total_duration_delta_seconds=round(current.total_duration_seconds - baseline.total_duration_seconds, 2),
        regressions=regressions,
        case_deltas=deltas,
    )


def format_eval_markdown(report: EvalRunReport, comparison: EvalComparison | None = None) -> str:
    profile_part = f" | **Profile:** `{report.profile}`" if report.profile else ""
    local_cache_part = f" | Local Cache Hits: `{report.total_local_cache_hits}`" if report.total_local_cache_hits else ""
    lines = [
        f"# Relatório AI Evals — `{report.suite_name}` (`{report.run_id}`)",
        "",
        f"- **Data:** `{report.timestamp}` | **Provider:** `{report.provider}` | **Model:** `{report.model or 'default'}` | **Effort:** `{report.effort or 'default'}`{profile_part}",
        f"- **Pass Rate:** **{report.passed_count}/{report.total_count} ({report.pass_rate:.1f}%)**",
        f"- **Tokens Totais:** `{report.total_tokens:,}` (Thinking: `{report.total_thinking_tokens:,}` | Cache: `{report.total_cache_read_tokens:,}`{local_cache_part} | Média/caso: `{report.avg_tokens_per_case:,.1f}`)",
        f"- **Tempo Total:** `{report.total_duration_seconds:.1f}s` (Média/caso: `{report.avg_duration_seconds:.1f}s`)",
        "",
        "| Caso | Status | Workflow | Tokens | Thinking | Ondas | QA Loops | Tempo | Notas |",
        "| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in report.results:
        badge = "✅ PASS" if r.passed else "❌ FAIL"
        note = "; ".join(r.notes) if r.notes else "OK"
        lines.append(
            f"| `{r.case_id}` | {badge} | `{r.workflow_status}` | `{r.total_tokens:,}` | "
            f"`{r.thinking_tokens:,}` | `{r.dev_waves_count}` | `{r.qa_dev_cycles}` | `{r.duration_seconds:.1f}s` | {note} |"
        )

    if comparison is not None:
        lines += [
            "",
            f"## Comparativo vs Baseline (`{comparison.baseline_run_id}` → `{comparison.current_run_id}`)",
            f"- **Delta Pass Rate:** `{comparison.pass_rate_delta:+.1f}%`",
            f"- **Delta Tokens:** `{comparison.total_tokens_delta:+,}` (`{comparison.total_tokens_delta_pct:+.1f}%`)",
            f"- **Delta Tempo:** `{comparison.total_duration_delta_seconds:+.1f}s`",
        ]
        if comparison.regressions:
            lines.append("- **Regressões detectadas:**")
            for reg in comparison.regressions:
                lines.append(f"  - ⚠️ {reg}")
        else:
            lines.append("- **Regressões detectadas:** Nenhuma.")
    return "\n".join(lines) + "\n"
