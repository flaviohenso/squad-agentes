"""Gate de aprovação humana. Toda atividade de agente passa por aqui antes de iniciar."""
from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum

from pydantic import BaseModel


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


class AutoApprover(Approver):
    """Aprova tudo. Apenas para testes/CI — nunca como padrão."""

    def request(self, presentation: Presentation) -> ApprovalResult:
        return ApprovalResult(decision=Decision.APPROVE)


class CLIApprover(Approver):
    def request(self, presentation: Presentation) -> ApprovalResult:
        import typer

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
