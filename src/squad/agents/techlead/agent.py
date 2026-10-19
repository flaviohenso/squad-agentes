"""Tech Lead (desenho): usa o RAG do repositório para produzir desenho técnico e quebra de tarefas."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from squad.core.agent import BaseAgent
from squad.core.approval import Approver
from squad.core.llm import LLMProvider
from squad.models import TechDesign, TechLeadInput
from squad.rag.context import build_context


class TechLeadAgent(BaseAgent[TechLeadInput, TechDesign]):
    InputModel = TechLeadInput
    OutputModel = TechDesign
    agent_dir = Path(__file__).parent

    def __init__(self, llm: LLMProvider, approver: Approver, repo: str | Path, context_chars: int = 12000, **kw):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo)
        self.context_chars = context_chars

    def check_readiness(self, data: BaseModel, usage) -> list[str]:
        story = data.story  # type: ignore[attr-defined]
        gaps = [f"Pergunta em aberto do PO ainda sem resposta: {q}" for q in story.open_questions]
        return gaps or super().check_readiness(data, usage)  # sem custo de LLM se já bloqueado

    def gather_context(self, data: BaseModel) -> str:
        s = data.story  # type: ignore[attr-defined]
        query = " ".join([s.summary, s.business_goal, *s.business_rules,
                          *(f"{a.when} {a.then}" for a in s.acceptance_criteria)])
        return build_context(self.repo, query, max_chars=self.context_chars)
