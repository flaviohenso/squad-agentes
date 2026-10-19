"""PO (refinamento): transforma a demanda em histórias, critérios de aceite e regras de negócio."""
from __future__ import annotations

from pathlib import Path

from squad.core.agent import BaseAgent
from squad.models import Demand, RefinedStory


class POAgent(BaseAgent[Demand, RefinedStory]):
    InputModel = Demand
    OutputModel = RefinedStory
    agent_dir = Path(__file__).parent
