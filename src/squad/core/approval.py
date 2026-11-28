"""Gate de aprovação humana. Toda atividade de agente passa por aqui antes de iniciar."""
from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from squad.models import HumanImpedimentReport

if TYPE_CHECKING:
    from squad.core.events import ProgressTracker


class Decision(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"
    EDIT = "edit"  # aprova com ajustes/instruções adicionais


class Presentation(BaseModel):
    agent: str
    role: str
    understanding: str
    plan: list[str]
    deliverables: list[str]


class ApprovalResult(BaseModel):
    decision: Decision
    feedback: str = ""


class Approver(ABC):
    @abstractmethod
    def request(self, presentation: Presentation) -> ApprovalResult: ...

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        """Pergunta ao humano se o repositório utiliza Git Flow ou Trunk-Based quando a branch develop não existe."""
        return "gitflow"

    def resolve_impediment(self, report: HumanImpedimentReport) -> str | None:
        """Apresenta o relatório detalhado de impedimento ao humano e aguarda solução (None = pausar)."""
        return None

    def review_report(self, title: str, report_path: str | Path, summary_lines: list[str]) -> ApprovalResult:
        """Gate opcional pós-geração de relatório de um agente. Padrão: aprova automaticamente."""
        return ApprovalResult(decision=Decision.APPROVE)


class AutoApprover(Approver):
    """Aprova tudo. Apenas para testes/CI — nunca como padrão."""

    def __init__(
        self,
        default_git_strategy: Literal["gitflow", "trunk-based"] = "gitflow",
        impediment_answers: list[str] | None = None,
    ):
        self.default_git_strategy: Literal["gitflow", "trunk-based"] = default_git_strategy
        self.git_strategy_asked_count: int = 0
        self.impediment_answers: list[str] = list(impediment_answers or [])
        self.impediment_reports_received: list[HumanImpedimentReport] = []

    def request(self, presentation: Presentation) -> ApprovalResult:
        return ApprovalResult(decision=Decision.APPROVE)

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        self.git_strategy_asked_count += 1
        return self.default_git_strategy

    def resolve_impediment(self, report: HumanImpedimentReport) -> str | None:
        self.impediment_reports_received.append(report)
        if self.impediment_answers:
            return self.impediment_answers.pop(0)
        return None


class CLIApprover(Approver):
    def __init__(self, tracker: "ProgressTracker | None" = None):
        self.tracker = tracker

    def _suspend(self, reason: str):
        return self.tracker.suspend_display(reason) if self.tracker is not None else contextlib.nullcontext()

    def request(self, presentation: Presentation) -> ApprovalResult:
        import typer

        with self._suspend(f"Aprovação humana: {presentation.agent}"):
            typer.secho(f"\n=== {presentation.role} · {presentation.agent} ===", bold=True)
            typer.echo(f"Entendimento: {presentation.understanding}")
            typer.echo("Plano:")
            for i, step in enumerate(presentation.plan, 1):
                typer.echo(f"  {i}. {step}")
            typer.echo("Entregáveis: " + "; ".join(presentation.deliverables))
            while True:
                ans = typer.prompt("Iniciar? [a]provar / [e]ditar / [r]ejeitar").strip().lower()
                if ans in ("a", "aprovar", "y", "s"):
                    return ApprovalResult(decision=Decision.APPROVE)
                if ans in ("r", "rejeitar", "n"):
                    return ApprovalResult(decision=Decision.REJECT, feedback=typer.prompt("Motivo", default=""))
                if ans in ("e", "editar"):
                    return ApprovalResult(decision=Decision.EDIT, feedback=typer.prompt("Instruções adicionais"))

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        import typer

        with self._suspend(f"Estratégia Git ({repo_name})"):
            typer.secho(f"\n=== Configuração de Versionamento Git · {repo_name} ===", bold=True)
            typer.echo(
                f"A branch 'develop' não foi encontrada no repositório '{repo_name}'.\n"
                f"Informe qual estratégia de branches este projeto utiliza:\n"
                f"  [g] Git Flow    -> cria a branch 'develop' a partir de '{main_branch}' e ramifica dela\n"
                f"  [t] Trunk-Based -> NÃO cria 'develop'; ramifica diretamente de '{main_branch}'"
            )
            while True:
                ans = typer.prompt("Estratégia do projeto? [g]itflow / [t]runk-based").strip().lower()
                if ans in ("g", "gitflow", "git-flow"):
                    return "gitflow"
                if ans in ("t", "trunk", "trunk-based", "trunkbased", "trackbased", "track-based"):
                    return "trunk-based"

    def resolve_impediment(self, report: HumanImpedimentReport) -> str | None:
        import typer

        with self._suspend(f"Resolução de impedimento ({report.impediment_id})"):
            typer.secho(
                f"\n=== RELATÓRIO DE IMPEDIMENTO PARA RESOLUÇÃO HUMANA · {report.demand_key} ({report.impediment_id}) ===",
                bold=True,
            )
            typer.echo(f"Título: {report.title}")
            typer.echo(f"Origem: {report.origin_summary}")
            if report.technical_analysis:
                typer.echo(f"Análise do Tech Lead: {report.technical_analysis}")
            typer.echo(f"Impacto de Negócio: {report.business_impact}")
            if report.affected_criteria:
                typer.echo("Critérios afetados: " + ", ".join(report.affected_criteria))
            if report.suggested_options:
                typer.echo("Opções sugeridas:")
                for i, opt in enumerate(report.suggested_options, 1):
                    typer.echo(f"  {i}. {opt}")
            typer.echo("Perguntas para resolução:")
            for i, q in enumerate(report.questions_for_human, 1):
                typer.echo(f"  {i}. {q}")
            typer.echo("Informe a solução de negócio/decisão abaixo (ou digite 'pausar' para responder depois via `squad resolve`).")
            ans = typer.prompt("Solução humana (ou 'pausar')", default="pausar").strip()
            if not ans or ans.lower() in ("p", "pausar", "pause", "sair"):
                return None
            return ans

    def review_report(self, title: str, report_path: str | Path, summary_lines: list[str]) -> ApprovalResult:
        import typer

        with self._suspend(f"Revisão pós-relatório: {title}"):
            typer.secho(f"\n=== Revisão do Relatório · {title} ===", bold=True)
            for line in summary_lines:
                typer.echo(f"  • {line}")
            typer.echo(f"  📄 Relatório salvo em: {report_path}")
            while True:
                ans = typer.prompt("Prosseguir com este entregável? [a]provar / [e]ditar / [r]ejeitar").strip().lower()
                if ans in ("a", "aprovar", "y", "s"):
                    return ApprovalResult(decision=Decision.APPROVE)
                if ans in ("r", "rejeitar", "n"):
                    return ApprovalResult(decision=Decision.REJECT, feedback=typer.prompt("Motivo", default=""))
                if ans in ("e", "editar"):
                    return ApprovalResult(decision=Decision.EDIT, feedback=typer.prompt("Ajustes solicitados"))
