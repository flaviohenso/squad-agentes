"""Gate de aprovação humana. Toda atividade de agente passa por aqui antes de iniciar."""
from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum

from typing import Literal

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

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        """Pergunta ao humano se o repositório utiliza Git Flow ou Trunk-Based quando a branch develop não existe."""
        return "gitflow"


class AutoApprover(Approver):
    """Aprova tudo. Apenas para testes/CI — nunca como padrão."""

    def __init__(self, default_git_strategy: Literal["gitflow", "trunk-based"] = "gitflow"):
        self.default_git_strategy: Literal["gitflow", "trunk-based"] = default_git_strategy
        self.git_strategy_asked_count: int = 0

    def request(self, presentation: Presentation) -> ApprovalResult:
        return ApprovalResult(decision=Decision.APPROVE)

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        self.git_strategy_asked_count += 1
        return self.default_git_strategy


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

    def ask_git_strategy(self, repo_name: str, main_branch: str = "main") -> Literal["gitflow", "trunk-based"]:
        import typer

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
