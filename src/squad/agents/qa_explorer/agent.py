"""QA Explorer: elabora o plano e os cenários de teste em paralelo ao desenvolvimento."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from squad.core.agent import BaseAgent
from squad.core.approval import Approver
from squad.core.llm import LLMProvider
from squad.models import QAExploreInput, TestPlan
from squad.rag.repomap import build_profile


class QAExplorerAgent(BaseAgent[QAExploreInput, TestPlan]):
    InputModel = QAExploreInput
    OutputModel = TestPlan
    agent_dir = Path(__file__).parent

    def __init__(self, llm: LLMProvider, approver: Approver, repo: str | Path | None = None, **kw):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo).resolve() if repo else None

    def gather_context(self, data: BaseModel) -> str:
        if self.repo and self.repo.exists():
            return "### Perfil do projeto\n" + build_profile(self.repo).strip()
        return ""
