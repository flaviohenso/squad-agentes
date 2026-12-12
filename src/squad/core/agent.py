"""Classe base de agente: readiness → apresentação → aprovação → execução → validação."""
from __future__ import annotations

from dataclasses import dataclass
import json
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError

from squad.models import ImpedimentReport

from .approval import Approver, Decision, Presentation
from .budget import BudgetExceededError, BudgetGuard
from .config import AgentConfig, load_agent_config
from .llm import LLMError, LLMProvider, LLMResponse, call_llm, extract_json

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
    local_cache_hits: int = 0
    cost_usd: float = 0.0
    models_used: list[str] = Field(default_factory=list)

    def add(self, r: LLMResponse) -> None:
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.thinking_tokens += r.thinking_tokens
        self.cache_read_tokens += r.cache_read_tokens
        if r.cache_hit_local:
            self.local_cache_hits += 1
        self.cost_usd += r.cost_usd
        if r.model_used:
            label = f"{r.model_used}({r.effort_used})" if r.effort_used else r.model_used
            if label not in self.models_used:
                self.models_used.append(label)

    def merge(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.thinking_tokens += other.thinking_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.local_cache_hits += other.local_cache_hits
        self.cost_usd += other.cost_usd
        for m in other.models_used:
            if m not in self.models_used:
                self.models_used.append(m)


class AgentResult(BaseModel, Generic[TOut]):
    agent: str
    status: Status
    output: TOut | None = None
    impediment: ImpedimentReport | None = None
    gaps: list[str] = Field(default_factory=list)  # lacunas (BLOCKED), impedimentos (IMPEDED) ou erros (FAILED)
    feedback: str = ""
    usage: Usage = Field(default_factory=Usage)


@dataclass
class PostValidateResult:
    """Resultado do gancho `post_validate` no Template Method de `BaseAgent.execute`."""

    accepted: bool
    output: BaseModel | None = None
    error_msg: str = ""
    delta_prompt: str = ""
    replace_errors: bool = False


class BaseAgent(Generic[TIn, TOut]):
    """Subclasses definem InputModel/OutputModel e `agent_dir` (com agent.yaml, rules.md, skills/)."""

    InputModel: ClassVar[type[BaseModel]]
    OutputModel: ClassVar[type[BaseModel]]
    agent_dir: ClassVar[Path]
    execute_context_phase: ClassVar[str] = "Coletando contexto RAG"
    execute_context_percent: ClassVar[int] = 45
    execute_llm_phase_prefix: ClassVar[str] = "Executando LLM"
    execute_llm_percent: ClassVar[tuple[int, int]] = (65, 55)

    def __init__(
        self,
        llm: LLMProvider,
        approver: Approver,
        config: AgentConfig | None = None,
        tracker: "ProgressTracker | None" = None,
        budget: BudgetGuard | None = None,
    ):
        self.llm = llm
        self.approver = approver
        self.config = config or load_agent_config(self.agent_dir)
        self.tracker = tracker
        self.budget = budget

    def _emit_progress(self, agent_name: str | None = None, **kw) -> None:
        if self.tracker is not None:
            if agent_name is None:
                kw.setdefault("role", self.config.role)
            self.tracker.update_agent(agent_name or self.config.name, **kw)

    def _record_usage(self, usage: Usage, resp: LLMResponse, agent_name: str | None = None) -> None:
        usage.add(resp)
        if self.budget is not None:
            self.budget.record(resp)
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
        parts = [f"Você é o agente '{c.name}' com o papel de {c.role} em {c.domain_context}. {c.description}".strip()]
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

    def _repo_fingerprint(self) -> str:
        from squad.core.cache import compute_repo_fingerprint

        target = getattr(self, "meta_repo", None) or getattr(self, "repo", None)
        return compute_repo_fingerprint(target if isinstance(target, Path) else None)

    def _resolve_route(
        self,
        stage: Literal["execute", "readiness", "present", "review", "retry"] = "execute",
    ) -> tuple[str | None, str | None]:
        c = self.config
        router = getattr(self.llm, "router", None)
        if stage in ("readiness", "present"):
            if router is not None:
                r = router.resolve(
                    c.name,
                    stage=stage,
                    default_tier=c.readiness_tier,
                    agent_model=c.readiness_model,
                    agent_effort=c.readiness_effort,
                )
                return r.model, r.effort
            return c.readiness_model, c.readiness_effort

        if router is not None:
            r = router.resolve(
                c.name,
                stage=stage,
                default_tier=c.tier,
                agent_model=c.model,
                agent_effort=c.effort,
                escalate_on_retry=(stage == "retry" and c.escalate_tier_on_retry),
            )
            return r.model, r.effort
        return c.model, c.effort

    def _complete(
        self,
        prompt: str,
        *,
        system: str | None,
        stage: Literal["execute", "readiness", "present", "review", "retry"] = "execute",
        session_id: str | None = None,
        persist_session: bool = False,
        fallback_prompt: str | None = None,
        bypass_cache: bool = False,
    ) -> LLMResponse:
        if self.budget is not None:
            self.budget.check_before_call(self.config.name)
        model, effort = self._resolve_route(stage)
        repo_fp = self._repo_fingerprint() if getattr(self.llm, "cache", None) is not None else ""
        if session_id:
            try:
                return call_llm(
                    self.llm,
                    prompt,
                    system=system,
                    model=model,
                    effort=effort,
                    session_id=session_id,
                    persist_session=persist_session,
                    repo_fingerprint=repo_fp,
                    bypass_cache=True,
                )
            except BudgetExceededError:
                raise
            except LLMError:
                if fallback_prompt is None:
                    raise
                if self.budget is not None:
                    self.budget.check_before_call(self.config.name)
                return call_llm(
                    self.llm,
                    fallback_prompt,
                    system=system,
                    model=model,
                    effort=effort,
                    session_id=None,
                    persist_session=persist_session,
                    repo_fingerprint=repo_fp,
                    bypass_cache=bypass_cache,
                )
        return call_llm(
            self.llm,
            prompt,
            system=system,
            model=model,
            effort=effort,
            session_id=None,
            persist_session=persist_session,
            repo_fingerprint=repo_fp,
            bypass_cache=bypass_cache,
        )

    def build_task_prompt(self, data: TIn, feedback: str = "") -> str:
        """Monta prompt otimizado para Automatic Prefix Caching com isolamento de dados não confiáveis."""
        from squad.core.security import sanitize_prompt_delimiters, wrap_untrusted_data

        schema = json.dumps(self.OutputModel.model_json_schema(), ensure_ascii=False)
        safe_feedback = sanitize_prompt_delimiters(feedback) if feedback else ""
        extra = f"\n\nInstruções adicionais do aprovador: {safe_feedback}" if safe_feedback else ""
        ctx = self.gather_context(data)
        parts: list[str] = []
        if ctx:
            parts.append(f"## Contexto do repositório (RAG)\n{wrap_untrusted_data('repo_rag', ctx)}")
        parts.append(
            "## Contrato de saída (JSON Schema)\n"
            f"Produza o artefato do seu papel como JSON válido conforme este JSON Schema:\n{schema}"
        )
        parts.append(f"## Entrada\n{wrap_untrusted_data('agent_input', data.model_dump_json(indent=2))}{extra}")
        return "\n\n".join(parts)

    # ---------- etapas ----------
    def check_readiness(self, data: BaseModel, usage: Usage) -> list[str]:
        """Retorna lista de lacunas; vazia = pronto."""
        from squad.core.security import UNTRUSTED_DATA_SYSTEM_NOTICE, wrap_untrusted_data

        checklist = self.config.readiness_checklist
        if not checklist or not self.config.llm_readiness:
            return []
        wrapped_input = wrap_untrusted_data("readiness_input", data.model_dump_json(indent=2))
        prompt = (
            "Avalie se a ENTRADA abaixo atende a TODOS os itens do checklist (Definition of Ready). "
            "Avalie SOMENTE os itens do checklist: não exija informações que o próprio agente deve produzir "
            f"nem detalhes de outros papéis (você avalia a entrada do papel '{self.config.role}'). "
            "Um item só é lacuna se a entrada realmente impedir o início do trabalho; não presuma o que não está escrito.\n\n"
            f"## Checklist\n" + "\n".join(f"- {i}" for i in checklist)
            + f"\n\n## Entrada\n{wrapped_input}\n\n"
            'Responda JSON: {"ready": bool, "gaps": ["pergunta/lacuna objetiva", ...]}'
        )
        resp = self._complete(
            prompt,
            system=f"Você é um verificador de readiness. Responda apenas JSON.\n\n{UNTRUSTED_DATA_SYSTEM_NOTICE}",
            stage="readiness",
        )
        self._record_usage(usage, resp)
        verdict = extract_json(resp.text)
        gaps = [str(g) for g in verdict.get("gaps", [])]
        return [] if verdict.get("ready") and not gaps else (gaps or ["Entrada considerada insuficiente."])

    def present(self, data: BaseModel, usage: Usage) -> Presentation:
        from squad.core.security import wrap_untrusted_data

        self._emit_progress(status="running", phase="Gerando apresentação do plano", percent=25)
        wrapped_input = wrap_untrusted_data("present_input", data.model_dump_json(indent=2))
        prompt = (
            f"## Entrada\n{wrapped_input}\n\n"
            "Apresente-se ao time: resuma seu entendimento da demanda, o plano de atividades e os entregáveis. "
            'Responda JSON: {"understanding": str, "plan": [str], "deliverables": [str]}'
        )
        resp = self._complete(prompt, system=self.system_prompt(data), stage="present")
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
        stage: Literal["execute", "review"] = "execute",
    ) -> tuple[BaseModel | None, list[str]]:
        """Executa uma tarefa JSON tipada auxiliar reutilizando retries, prefix caching e sessão persistente."""
        from squad.core.security import wrap_untrusted_data

        errors: list[str] = []
        schema = json.dumps(output_model.model_json_schema(), ensure_ascii=False)
        parts: list[str] = [f"## Tarefa\n{instruction}"]
        if extra_context:
            parts.append(f"## Contexto do repositório (RAG)\n{wrap_untrusted_data('aux_context', extra_context)}")
        parts.append(
            "## Contrato de saída (JSON Schema)\n"
            f"Produza a resposta como JSON válido conforme este JSON Schema:\n{schema}"
        )
        parts.append(f"## Entrada\n{wrap_untrusted_data('aux_input', input_data.model_dump_json(indent=2))}")
        base_prompt = "\n\n".join(parts)
        prompt = base_prompt
        delta_prompt: str | None = None
        active_session: str | None = None
        last_route: tuple[str | None, str | None] | None = None
        sys_prompt = self.system_prompt(input_data, extra_text=trigger_text)
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            eff_stage: Literal["execute", "review", "retry"] = (
                "retry" if (stage == "execute" and attempt == max_attempts and attempt > 1) else stage
            )
            cur_route = self._resolve_route(eff_stage)
            if last_route is not None and cur_route != last_route:
                active_session = None
            last_route = cur_route
            try:
                self._emit_progress(
                    agent_name=tracker_agent,
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Chamando LLM ({attempt}/{max_attempts})",
                    percent=65 if attempt == 1 else 55,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                use_session = active_session if (attempt > 1 and delta_prompt is not None) else None
                resp = self._complete(
                    delta_prompt if use_session else prompt,
                    system=sys_prompt,
                    stage=eff_stage,
                    session_id=use_session,
                    persist_session=(max_attempts > 1),
                    fallback_prompt=prompt if use_session else None,
                    bypass_cache=(attempt > 1),
                )
                if resp.session_id:
                    active_session = resp.session_id
                self._record_usage(usage, resp, agent_name=tracker_agent)
                return output_model.model_validate(extract_json(resp.text)), []
            except BudgetExceededError:
                raise
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = f"Sua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
                prompt = f"{base_prompt}\n\n{delta_prompt}"
        return None, errors

    def on_execute_start(self, data: BaseModel) -> None:
        """Gancho opcional executado no início de `execute` antes da coleta de contexto."""

    def post_validate(
        self,
        out: BaseModel,
        data: BaseModel,
        attempt: int,
        max_attempts: int,
    ) -> PostValidateResult:
        """Gancho do Template Method após validação Pydantic (ex.: validação arquitetural, SAST, build Maven)."""
        _ = (data, attempt, max_attempts)
        self._emit_progress(status="running", phase="Validando saída estruturada", percent=90)
        return PostValidateResult(accepted=True, output=out)

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        errors: list[str] = []
        self.on_execute_start(data)
        self._emit_progress(status="running", phase=self.execute_context_phase, percent=self.execute_context_percent)
        base_prompt = self.build_task_prompt(data, feedback)
        prompt = base_prompt
        delta_prompt: str | None = None
        active_session: str | None = None
        last_route: tuple[str | None, str | None] | None = None
        sys_prompt = self.system_prompt(data)
        max_attempts = self.config.max_retries + 1
        p1, p_retry = self.execute_llm_percent
        for attempt in range(1, max_attempts + 1):
            stage: Literal["execute", "retry"] = "retry" if (attempt == max_attempts and attempt > 1) else "execute"
            cur_route = self._resolve_route(stage)
            if last_route is not None and cur_route != last_route:
                active_session = None
            last_route = cur_route
            try:
                self._emit_progress(
                    status="running" if attempt == 1 else "retrying",
                    phase=f"{self.execute_llm_phase_prefix} ({attempt}/{max_attempts})",
                    percent=p1 if attempt == 1 else p_retry,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                use_session = active_session if (attempt > 1 and delta_prompt is not None) else None
                resp = self._complete(
                    delta_prompt if use_session else prompt,
                    system=sys_prompt,
                    stage=stage,
                    session_id=use_session,
                    persist_session=(max_attempts > 1),
                    fallback_prompt=prompt if use_session else None,
                    bypass_cache=(attempt > 1),
                )
                if resp.session_id:
                    active_session = resp.session_id
                self._record_usage(usage, resp)
                out = self.OutputModel.model_validate(extract_json(resp.text))
            except BudgetExceededError:
                raise
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = f"Sua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            pv = self.post_validate(out, data, attempt, max_attempts)
            if pv.accepted:
                return pv.output if pv.output is not None else out, []
            if pv.replace_errors:
                errors = [pv.error_msg] if pv.error_msg else []
            elif pv.error_msg and pv.error_msg not in errors:
                errors.append(pv.error_msg)
            delta_prompt = pv.delta_prompt or (
                f"Sua resposta anterior foi inválida: {pv.error_msg}\nCorrija e responda apenas JSON válido."
            )
            prompt = f"{base_prompt}\n\n{delta_prompt}"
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
        except BudgetExceededError as e:
            self._emit_progress(status="failed", phase="Orçamento excedido (FinOps)", percent=100)
            if self.tracker is not None:
                self.tracker.add_event(name, str(e), level="error")
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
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
