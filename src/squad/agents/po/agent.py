"""PO (refinamento): transforma a demanda em histórias, critérios de aceite e regras de negócio."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from squad.core.agent import AgentResult, BaseAgent, Status, Usage
from squad.core.approval import Approver
from squad.core.llm import LLMError, LLMProvider
from squad.models import (
    Demand,
    POImpedimentInput,
    POImpedimentResolution,
    POReviseStoryInput,
    RefinedStory,
)
from squad.rag.curator import read_knowledge_summary
from squad.rag.indexer import db_path_for
from squad.rag.store import Store


class POAgent(BaseAgent[Demand, RefinedStory]):
    InputModel = Demand
    OutputModel = RefinedStory
    agent_dir = Path(__file__).parent

    def __init__(self, llm: LLMProvider, approver: Approver, repo: str | Path | None = None, **kw):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo).resolve() if repo else None

    def gather_context(self, data: BaseModel) -> str:
        """Fornece visão de produto sem expor código interno: endpoints públicos e decisões passadas."""
        if not self.repo or not self.repo.is_dir() or not db_path_for(self.repo).exists():
            return ""
        parts: list[str] = []
        store = Store(db_path_for(self.repo))
        try:
            eps = store.endpoints()
        finally:
            store.close()
        if eps:
            ep_lines = [f"- `{e['http']} {e['path']}`" for e in eps[:40]]
            parts.append("### Endpoints já publicados na API\n" + "\n".join(ep_lines))
        kb = read_knowledge_summary(self.repo, max_chars=1200)
        if kb:
            parts.append("### Histórico de decisões de produto/entregas anteriores\n" + kb)
        return "\n\n".join(parts)

    def analyze_impediment(self, inp: POImpedimentInput) -> AgentResult[POImpedimentResolution]:
        """Analisa impedimento escalado pelo Tech Lead.

        Se conseguir resolver com base na demanda original sem inventar regras, retorna `outcome='resolved'`
        com `revised_story`. Caso contrário, retorna `outcome='needs_human'` com `human_report` detalhado.
        """
        usage = Usage()
        name = self.config.name
        instruction = (
            "Um impedimento escalou do desenvolvimento/QA através do Tech Lead porque envolve dúvida de negócio ou escopo.\n"
            "Analise a demanda original (`demand`), a história atual (`story`), os impedimentos e a análise do Tech Lead:\n"
            "- Se a resposta estiver claramente presente na `demand` original e não exigir inventar regras novas: "
            "defina `outcome: \"resolved\"` e produza `revised_story` completa e atualizada (com `open_questions: []`).\n"
            "- Se realmente exigir decisão humana/de negócio que não está definida na demanda: "
            "defina `outcome: \"needs_human\"`, deixe `revised_story: null` e preencha `human_report` com um relatório "
            "detalhado para resolução humana (título, resumo da origem, análise técnica recebida, impacto no negócio, "
            "critérios afetados, opções sugeridas e perguntas objetivas em `questions_for_human`)."
        )
        try:
            out, errors = self.run_structured_task(inp, POImpedimentResolution, instruction, usage)
        except LLMError as e:
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
        if out is None:
            return AgentResult(agent=name, status=Status.FAILED, gaps=errors, usage=usage)
        return AgentResult(agent=name, status=Status.DONE, output=out, usage=usage)  # type: ignore[arg-type]

    def revise_story(self, inp: POReviseStoryInput) -> AgentResult[RefinedStory]:
        """Revisa e atualiza a história refinada (`RefinedStory`) incorporando a solução humana."""
        usage = Usage()
        name = self.config.name
        instruction = (
            "O humano respondeu ao relatório de impedimento em `human_resolution`.\n"
            "Revise `current_story` para incorporar integralmente a decisão humana em `business_rules`, "
            "`acceptance_criteria`, `out_of_scope` e `assumptions` conforme aplicável, garantindo coerência com "
            "`demand`, critérios Gherkin testáveis (`AC-1`, `AC-2`...) e `open_questions: []`, para que o ciclo "
            "possa ser reiniciado no Tech Lead."
        )
        try:
            out, errors = self.run_structured_task(inp, RefinedStory, instruction, usage)
        except LLMError as e:
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
        if out is None:
            return AgentResult(agent=name, status=Status.FAILED, gaps=errors, usage=usage)
        return AgentResult(agent=name, status=Status.DONE, output=out, usage=usage)  # type: ignore[arg-type]
