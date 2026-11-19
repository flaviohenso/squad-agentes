"""Tech Lead (desenho): usa o RAG do repositório para produzir desenho técnico e quebra de tarefas."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from squad.core.agent import AgentResult, BaseAgent, Status, Usage
from squad.core.approval import Approver
from squad.core.llm import LLMError, LLMProvider
from squad.models import (
    TechDesign,
    TechLeadImpedimentInput,
    TechLeadImpedimentResolution,
    TechLeadInput,
)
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

    def resolve_impediment(self, inp: TechLeadImpedimentInput) -> AgentResult[TechLeadImpedimentResolution]:
        """Analisa impedimentos técnicos/de contrato reportados por Dev ou QA-Explorer.

        Se resolver tecnicamente, retorna `outcome='resolved'` com `updated_design`.
        Se for impedimento de negócio ou exigir decisão do PO, retorna `outcome='escalate_to_po'`.
        """
        usage = Usage()
        name = self.config.name
        query = " ".join(
            [
                inp.story.summary,
                inp.design.summary,
                *(f"{i.summary} {i.details} {' '.join(i.affected_files)}" for i in inp.impediments),
            ]
        )
        ctx = build_context(self.repo, query, max_chars=self.context_chars)
        instruction = (
            "Um ou mais agentes (Dev e/ou QA-Explorer) paralisaram a execução devido a impedimentos.\n"
            "Analise se você consegue resolver o impedimento tecnicamente (ajustando abordagem, contrato, "
            "componentes ou tarefas no `updated_design`, sem inventar regras de negócio).\n"
            "- Se conseguir resolver tecnicamente: defina `outcome: \"resolved\"`, preencha `updated_design` completo "
            "(preservando `demand_key` e tarefas já válidas), informe `tasks_to_rerun` com os IDs das tarefas que devem "
            "ser (re)executadas e `rerun_qa_explorer: true` se contrato/handoff mudou.\n"
            "- Se o impedimento envolver regra de negócio, escopo ou decisão de produto ausente/contraditória: "
            "defina `outcome: \"escalate_to_po\"`, deixe `updated_design: null`, explique em `escalation_reason` e "
            "liste perguntas objetivas de negócio em `business_questions`."
        )
        try:
            out, errors = self.run_structured_task(
                inp,
                TechLeadImpedimentResolution,
                instruction,
                usage,
                extra_context=ctx,
            )
        except LLMError as e:
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
        if out is None:
            return AgentResult(agent=name, status=Status.FAILED, gaps=errors, usage=usage)
        return AgentResult(agent=name, status=Status.DONE, output=out, usage=usage)  # type: ignore[arg-type]
