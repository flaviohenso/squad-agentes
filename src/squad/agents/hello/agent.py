"""Agente de exemplo (Fase 0): valida o ciclo readiness → aprovação → execução de forma isolada."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from squad.core.agent import BaseAgent


class HelloInput(BaseModel):
    title: str = Field(min_length=3)
    description: str = Field(min_length=10)


class HelloOutput(BaseModel):
    summary: str
    open_questions: list[str] = []


class HelloAgent(BaseAgent[HelloInput, HelloOutput]):
    InputModel = HelloInput
    OutputModel = HelloOutput
    agent_dir = Path(__file__).parent
