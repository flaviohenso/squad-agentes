"""Classe base de agente: readiness → apresentação → aprovação → execução → validação."""
from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from squad.models import ImpedimentReport

from .approval import Approver, Decision, Presentation
from .config import AgentConfig, load_agent_config
from .llm import LLMError, LLMProvider, LLMResponse, extract_json

if TYPE_CHECKING:
    from .events import ProgressTracker

TIn = TypeVar("TIn", bound=BaseModel)
TOut = TypeVar("TOut", bound=BaseModel)


class Status(str, Enum):
    DONE = "done"
    BLOCKED = "blocked"  # entrada não atende a Definition of Ready
    IMPEDED = "impeded"  # impedimento identificado durante a execução/implementação
    REJECTED = "rejected"  # humano não aprovou o início
    FAILED = "failed"  # saída inválida / erro de LLM


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, r: LLMResponse) -> None:
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.thinking_tokens += r.thinking_tokens
        self.cache_read_tokens += r.cache_read_tokens
        self.cost_usd += r.cost_usd

    def merge(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.thinking_tokens += other.thinking_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cost_usd += other.cost_usd


class AgentResult(BaseModel, Generic[TOut]):
    agent: str
    status: Status
    output: TOut | None = None
    impediment: ImpedimentReport | None = None
    gaps: list[str] = []  # lacunas (BLOCKED), impedimentos (IMPEDED) ou erros (FAILED)
    feedback: str = ""
    usage: Usage = Usage()


class BaseAgent(Generic[TIn, TOut]):
    """Subclasses definem InputModel/OutputModel e `agent_dir` (com agent.yaml, rules.md, skills/)."""

    InputModel: ClassVar[type[BaseModel]]
    OutputModel: ClassVar[type[BaseModel]]
    agent_dir: ClassVar[Path]

    def __init__(
        self,
        llm: LLMProvider,
        approver: Approver,
        config: AgentConfig | None = None,
        tracker: "ProgressTracker | None" = None,
    ):
        self.llm = llm
        self.approver = approver
        self.config = config or load_agent_config(self.agent_dir)
        self.tracker = tracker

    def _emit_progress(self, agent_name: str | None = None, **kw) -> None:
        if self.tracker is not None:
            if agent_name is None:
                kw.setdefault("role", self.config.role)
            self.tracker.update_agent(agent_name or self.config.name, **kw)

    def _record_usage(self, usage: Usage, resp: LLMResponse, agent_name: str | None = None) -> None:
        usage.add(resp)
        if self.tracker is not None:
            extra = {"role": self.config.role} if agent_name is None else {}
            self.tracker.update_agent(
                agent_name or self.config.name,
                add_tokens=(resp.input_tokens, resp.output_tokens, resp.cost_usd),
                **extra,
            )

    # ---------- prompts ----------
    def system_prompt(self, data: BaseModel | None = None, extra_text: str = "") -> str:
        c = self.config
        text = data.model_dump_json() if data is not None else ""
        if extra_text:
            text = f"{text}\n{extra_text}"
        parts = [f"Você é o agente '{c.name}' com o papel de {c.role} em uma squad de desenvolvimento de APIs "
                 f"Java 21 / Spring Boot 4. {c.description}".strip()]
        if c.rules:
            parts.append(f"## Regras\n{c.rules}")
        active = [s for s in c.skills if s.is_active_for(text)]
        if active:
            parts.append("## Skills\n" + "\n\n".join(f"### {s.name}\n{s.body}" for s in active))
        others = [s for s in c.skills if s not in active]
        if others:
            parts.append("## Skills disponíveis (apenas índice)\n" + "\n".join(f"- {s.name}: {s.description[:200]}" for s in others))
        if c.definition_of_done:
            parts.append("## Definition of Done\n" + "\n".join(f"- {d}" for d in c.definition_of_done))
        parts.append("Responda SEMPRE apenas com um objeto JSON, sem texto fora dele.")
        return "\n\n".join(parts)

    def gather_context(self, data: BaseModel) -> str:
        """Gancho: contexto extra (ex.: RAG) injetado no prompt de execução. Padrão: nenhum."""
        return ""

    def build_task_prompt(self, data: TIn, feedback: str = "") -> str:
        schema = json.dumps(self.OutputModel.model_json_schema(), ensure_ascii=False)
        extra = f"\n\nInstruções adicionais do aprovador: {feedback}" if feedback else ""
        ctx = self.gather_context(data)
        ctx = f"\n\n## Contexto do repositório (RAG)\n{ctx}" if ctx else ""
        return (f"## Entrada\n{data.model_dump_json(indent=2)}{ctx}{extra}\n\n"
                f"Produza o artefato do seu papel como JSON válido conforme este JSON Schema:\n{schema}")

    # ---------- etapas ----------
    def check_readiness(self, data: BaseModel, usage: Usage) -> list[str]:
        """Retorna lista de lacunas; vazia = pronto."""
        checklist = self.config.readiness_checklist
        if not checklist or not self.config.llm_readiness:
            return []
        prompt = (
            "Avalie se a ENTRADA abaixo atende a TODOS os itens do checklist (Definition of Ready). "
            "Avalie SOMENTE os itens do checklist: não exija informações que o próprio agente deve produzir "
            f"nem detalhes de outros papéis (você avalia a entrada do papel '{self.config.role}'). "
            "Um item só é lacuna se a entrada realmente impedir o início do trabalho; não presuma o que não está escrito.\n\n"
            f"## Checklist\n" + "\n".join(f"- {i}" for i in checklist)
            + f"\n\n## Entrada\n{data.model_dump_json(indent=2)}\n\n"
            'Responda JSON: {"ready": bool, "gaps": ["pergunta/lacuna objetiva", ...]}'
        )
        resp = self.llm.complete(prompt, system="Você é um verificador de readiness. Responda apenas JSON.",
                                 model=self.config.readiness_model)
        self._record_usage(usage, resp)
        verdict = extract_json(resp.text)
        gaps = [str(g) for g in verdict.get("gaps", [])]
        return [] if verdict.get("ready") and not gaps else (gaps or ["Entrada considerada insuficiente."])

    def present(self, data: BaseModel, usage: Usage) -> Presentation:
        self._emit_progress(status="running", phase="Gerando apresentação do plano", percent=25)
        prompt = (
            f"## Entrada\n{data.model_dump_json(indent=2)}\n\n"
            "Apresente-se ao time: resuma seu entendimento da demanda, o plano de atividades e os entregáveis. "
            'Responda JSON: {"understanding": str, "plan": [str], "deliverables": [str]}'
        )
        resp = self.llm.complete(prompt, system=self.system_prompt(data), model=self.config.readiness_model)
        self._record_usage(usage, resp)
        p = extract_json(resp.text)
        return Presentation(agent=self.config.name, role=self.config.role,
                            understanding=p.get("understanding", ""), plan=p.get("plan", []),
                            deliverables=p.get("deliverables", []))

    def run_structured_task(
        self,
        input_data: BaseModel,
        output_model: type[BaseModel],
        instruction: str,
        usage: Usage,
        extra_context: str = "",
        trigger_text: str = "",
        tracker_agent: str | None = None,
    ) -> tuple[BaseModel | None, list[str]]:
        """Executa uma tarefa JSON tipada auxiliar reutilizando retries e validação Pydantic."""
        errors: list[str] = []
        schema = json.dumps(output_model.model_json_schema(), ensure_ascii=False)
        ctx = f"\n\n## Contexto do repositório (RAG)\n{extra_context}" if extra_context else ""
        base_prompt = (
            f"## Tarefa\n{instruction}\n\n"
            f"## Entrada\n{input_data.model_dump_json(indent=2)}{ctx}\n\n"
            f"Produza a resposta como JSON válido conforme este JSON Schema:\n{schema}"
        )
        prompt = base_prompt
        sys_prompt = self.system_prompt(input_data, extra_text=trigger_text)
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            try:
                self._emit_progress(
                    agent_name=tracker_agent,
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Chamando LLM ({attempt}/{max_attempts})",
                    percent=65 if attempt == 1 else 55,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                resp = self.llm.complete(prompt, system=sys_prompt, model=self.config.model)
                self._record_usage(usage, resp, agent_name=tracker_agent)
                return output_model.model_validate(extract_json(resp.text)), []
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                prompt = f"{base_prompt}\n\nSua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
        return None, errors

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        errors: list[str] = []
        self._emit_progress(status="running", phase="Coletando contexto RAG", percent=45)
        base_prompt = self.build_task_prompt(data, feedback)
        prompt = base_prompt
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            try:
                self._emit_progress(
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Executando LLM ({attempt}/{max_attempts})",
                    percent=65 if attempt == 1 else 55,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                resp = self.llm.complete(prompt, system=self.system_prompt(data), model=self.config.model)
                self._record_usage(usage, resp)
                self._emit_progress(status="running", phase="Validando saída estruturada", percent=90)
                return self.OutputModel.model_validate(extract_json(resp.text)), []
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                prompt = f"{base_prompt}\n\nSua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
        return None, errors

    # ---------- orquestração do agente ----------
    def run(self, raw_input: dict | BaseModel) -> AgentResult:
        usage = Usage()
        name = self.config.name
        self._emit_progress(status="running", phase="Validando schema de entrada", percent=5)
        try:
            data = raw_input if isinstance(raw_input, self.InputModel) else self.InputModel.model_validate(raw_input)
        except ValidationError as e:  # 1) readiness determinístico (sem custo de LLM)
            gaps = [f"{'.'.join(map(str, err['loc'])) or 'entrada'}: {err['msg']}" for err in e.errors()]
            self._emit_progress(status="blocked", phase="Bloqueado na validação de entrada", percent=100)
            return AgentResult(agent=name, status=Status.BLOCKED, gaps=gaps, usage=usage)
        try:
            self._emit_progress(status="running", phase="Verificando Definition of Ready", percent=15)
            gaps = self.check_readiness(data, usage)  # 2) readiness semântico
            if gaps:
                self._emit_progress(status="blocked", phase="Bloqueado no readiness check", percent=100)
                return AgentResult(agent=name, status=Status.BLOCKED, gaps=gaps, usage=usage)
            feedback = ""
            if self.config.require_approval:  # 3) apresentação + 4) aprovação
                pres = self.present(data, usage)
                self._emit_progress(status="waiting_approval", phase="Aguardando aprovação humana", percent=30)
                approval = self.approver.request(pres)
                if approval.decision == Decision.REJECT:
                    self._emit_progress(status="rejected", phase="Rejeitado pelo aprovador", percent=100)
                    return AgentResult(agent=name, status=Status.REJECTED, feedback=approval.feedback, usage=usage)
                feedback = approval.feedback if approval.decision == Decision.EDIT else ""
            output, errors = self.execute(data, feedback, usage)  # 5) execução + 6) validação
        except LLMError as e:
            self._emit_progress(status="failed", phase=f"Erro de LLM: {str(e)[:60]}", percent=100)
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
        if output is None:
            self._emit_progress(status="failed", phase="Falha após retentativas", percent=100)
            return AgentResult(agent=name, status=Status.FAILED, gaps=errors, usage=usage)
        if getattr(output, "execution_status", "completed") == "impeded":
            imp = getattr(output, "impediment", None)
            if imp is not None and not imp.origin_agent:
                imp = imp.model_copy(update={"origin_agent": name})
                if hasattr(output, "impediment"):
                    output = output.model_copy(update={"impediment": imp})
            imp_gaps = [f"[{imp.category}] {imp.summary}"] + list(imp.blocking_questions) if imp else [getattr(output, "summary", "Impedimento identificado.")]
            self._emit_progress(status="impeded", phase="Impedimento reportado", percent=100)
            return AgentResult(
                agent=name,
                status=Status.IMPEDED,
                output=output,
                impediment=imp,
                gaps=imp_gaps,
                feedback=feedback,
                usage=usage,
            )
        self._emit_progress(status="done", phase="Concluído", percent=100)
        return AgentResult(agent=name, status=Status.DONE, output=output, feedback=feedback, usage=usage)
