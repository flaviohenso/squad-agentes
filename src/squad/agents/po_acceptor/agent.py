"""PO Acceptor: realiza a aprovação final da demanda após a conclusão dos testes pelos QAs."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from squad.core.agent import BaseAgent, Usage
from squad.models import POAcceptance, POAcceptInput


class POAcceptorAgent(BaseAgent[POAcceptInput, POAcceptance]):
    InputModel = POAcceptInput
    OutputModel = POAcceptance
    agent_dir = Path(__file__).parent

    def check_readiness(self, data: BaseModel, usage: Usage) -> list[str]:
        inp: POAcceptInput = data  # type: ignore[assignment]
        if inp.qa_report.verdict != "approved" or not inp.qa_report.build_passed:
            return [
                f"QA reprovou a entrega (verdict={inp.qa_report.verdict}, build_passed={inp.qa_report.build_passed}). "
                "A demanda deve retornar aos desenvolvedores antes do aceite do PO."
            ]
        return super().check_readiness(data, usage)
