"""Tech Lead (desenho e revisão arquitetural): usa o RAG para desenho técnico, validação determinística e code review."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from squad.core.agent import AgentResult, BaseAgent, Status, Usage
from squad.core.approval import Approver
from squad.core.llm import LLMError, LLMProvider, extract_json
from squad.models import (
    RefinedStory,
    TechDesign,
    TechLeadImpedimentInput,
    TechLeadImpedimentResolution,
    TechLeadInput,
    TechReviewInput,
    TechReviewReport,
)
from squad.rag.context import build_context
from squad.rag.indexer import db_path_for
from squad.rag.store import Store


def _compute_waves_for_validation(tasks) -> tuple[list[list], bool]:
    """Agrupa tarefas em ondas topológicas; retorna `(waves, has_cycle_or_invalid_dep)`."""
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        if any(dep not in by_id for dep in t.depends_on):
            return [], True

    state: dict[str, int] = {}

    def _has_cycle(tid: str) -> bool:
        st = state.get(tid, 0)
        if st == 1:
            return True
        if st == 2:
            return False
        state[tid] = 1
        for dep in by_id[tid].depends_on:
            if _has_cycle(dep):
                return True
        state[tid] = 2
        return False

    if any(_has_cycle(t.id) for t in tasks):
        return [], True

    done: set[str] = set()
    remaining = list(tasks)
    waves: list[list] = []
    while remaining:
        ready = [t for t in remaining if all(dep in done for dep in t.depends_on)]
        waves.append(ready)
        for t in ready:
            done.add(t.id)
            remaining.remove(t)
    return waves, False


def validate_tech_design(
    design: TechDesign,
    story: RefinedStory,
    repo: str | Path | None = None,
    *,
    strict_parallel_files: bool = False,
) -> tuple[list[str], list[str]]:
    """Validação determinística (0 tokens) do TechDesign antes de iniciar os Devs.

    Retorna `(errors, warnings)`.
    """
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Cobertura integral dos critérios de aceite
    if story.acceptance_criteria:
        covered = {cid for t in design.tasks for cid in t.covers_criteria}
        missing = [ac.id for ac in story.acceptance_criteria if ac.id not in covered]
        if missing:
            errors.append(
                "Critérios de aceite sem cobertura em `tasks[].covers_criteria`: " + ", ".join(missing)
            )

    # 2. Integridade e aciclicidade de `depends_on`
    by_id = {t.id: t for t in design.tasks}
    unknown_deps = [
        f"{t.id}->{dep}"
        for t in design.tasks
        for dep in t.depends_on
        if dep not in by_id
    ]
    if unknown_deps:
        errors.append("Dependências inexistentes em `depends_on`: " + ", ".join(unknown_deps))
        waves: list[list] = []
    else:
        waves, has_cycle = _compute_waves_for_validation(design.tasks)
        if has_cycle:
            errors.append("Ciclo de dependência detectado em `tasks[].depends_on`.")

    # 3. Componentes marcados como `modify` devem existir no índice do repositório
    if repo is not None:
        repo_path = Path(repo).resolve()
        db_file = db_path_for(repo_path)
        if db_file.exists():
            store = Store(db_file)
            try:
                syms = store.symbols(include_tests=True)
                files = store.file_hashes()
            finally:
                store.close()
            if syms:
                known_names = {s["name"] for s in syms} | {s["fqn"] for s in syms}
                known_files = {Path(p).name for p in files} | {Path(p).stem for p in files} | set(files)
                for comp in design.components:
                    if comp.change != "modify":
                        continue
                    short = comp.name.rsplit(".", 1)[-1]
                    if comp.layer in ("controller", "service", "repository", "entity", "dto"):
                        exists = comp.name in known_names or short in known_names
                    else:
                        exists = (
                            comp.name in known_names
                            or short in known_names
                            or comp.name in known_files
                            or short in known_files
                        )
                    if not exists:
                        errors.append(
                            f"Componente marcado como `change: modify` não existe no repositório: '{comp.name}'. "
                            "Use `change: new` ou um nome real do contexto."
                        )

    # 4. Colisão de `files_hint` entre tarefas paralelas da mesma onda
    for wave_idx, wave in enumerate(waves, 1):
        parallel_tasks = [t for t in wave if t.parallelizable]
        if len(parallel_tasks) > 1:
            by_file: dict[str, list[str]] = {}
            for t in parallel_tasks:
                for hint in t.files_hint:
                    norm = hint.lstrip("./")
                    if norm:
                        by_file.setdefault(norm, []).append(t.id)
            for fpath, tids in by_file.items():
                if len(tids) > 1:
                    msg = (
                        f"Onda {wave_idx}: arquivo '{fpath}' aparece em múltiplas tarefas paralelas "
                        f"({', '.join(tids)}); prefira declarar `depends_on` ou consolidar."
                    )
                    if strict_parallel_files:
                        errors.append(msg)
                    else:
                        warnings.append(msg)

    # 5. Aviso sobre suposições do PO não endereçadas
    if story.assumptions and not design.assumptions_resolution:
        warnings.append(
            "Há suposições em `story.assumptions` sem confirmação/ajuste explícito em `assumptions_resolution`."
        )

    # 6. Aviso de granularidade excessivamente sequencial (micro-ondas aumentam tokens/tempo)
    if len(design.tasks) >= 4 and len(waves) == len(design.tasks):
        warnings.append(
            f"Plano possui {len(design.tasks)} tarefas 100% sequenciais ({len(waves)} ondas). "
            "Avalie consolidar micro-tarefas coesas (ex.: DTO+Service, Controller+Testes) para reduzir tokens e tempo de build."
        )

    return errors, warnings


class TechLeadAgent(BaseAgent[TechLeadInput, TechDesign]):
    InputModel = TechLeadInput
    OutputModel = TechDesign
    agent_dir = Path(__file__).parent

    def __init__(
        self,
        llm: LLMProvider,
        approver: Approver,
        repo: str | Path,
        context_chars: int = 12000,
        strict_parallel_files: bool = False,
        **kw,
    ):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo)
        self.context_chars = context_chars
        self.strict_parallel_files = strict_parallel_files
        self.last_warnings: list[str] = []

    def check_readiness(self, data: BaseModel, usage) -> list[str]:
        story = data.story  # type: ignore[attr-defined]
        gaps = [f"Pergunta em aberto do PO ainda sem resposta: {q}" for q in story.open_questions]
        return gaps or super().check_readiness(data, usage)  # sem custo de LLM se já bloqueado

    def gather_context(self, data: BaseModel) -> str:
        inp: TechLeadInput = data  # type: ignore[assignment]
        s = inp.story
        terms = [
            s.summary,
            s.business_goal,
            *s.business_rules,
            *(f"{a.when} {a.then}" for a in s.acceptance_criteria),
            *s.non_functional,
            *s.assumptions,
        ]
        if isinstance(inp.human_spec, str) and inp.human_spec.strip():
            terms.append(inp.human_spec[:1500])
        elif inp.human_spec is not None:
            terms.extend(
                [
                    inp.human_spec.approach,
                    *inp.human_spec.target_components,
                    *inp.human_spec.data_model_changes,
                    *inp.human_spec.constraints,
                    *(f"{ep.method} {ep.path} {ep.summary}" for ep in inp.human_spec.api_contract),
                ]
            )
        query = " ".join(t for t in terms if t)
        return build_context(self.repo, query, max_chars=self.context_chars, include_tests=True)

    def build_task_prompt(self, data: TechLeadInput, feedback: str = "") -> str:  # type: ignore[override]
        prompt = super().build_task_prompt(data, feedback)
        if data.mode == "align" or data.human_spec is not None:
            align_note = (
                "\n\n## Diretriz Obrigatória — Modo Alinhamento com Especificação Humana (`mode='align'`)\n"
                "- A especificação em `human_spec` (e decisões já registradas na entrada) já foi aprovada pelo Tech Lead humano. "
                "NÃO reinvente a arquitetura nem substitua decisões técnicas definidas nela.\n"
                "- Use o contexto do repositório (RAG) para:\n"
                "  1) Verificar se componentes/métodos citados existem no código (`change: 'modify'`) ou devem ser marcados como `change: 'new'`;\n"
                "  2) Resolver caminhos reais em `files_hint` (incluindo classes `*Test.java` impactadas);\n"
                "  3) Fatiar o trabalho em `DevTask`s pequenas, sem colisões paralelas e cobrindo 100% dos critérios de aceite;\n"
                "  4) Preencher `qa_handoff`, `assumptions_resolution` e `security_and_performance_notes`;\n"
                "  5) Registrar em `risks` ou `open_questions` APENAS contradições objetivas detectadas no código real."
            )
            prompt += align_note
        return prompt

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        inp: TechLeadInput = data  # type: ignore[assignment]
        errors: list[str] = []
        self.last_warnings = []
        self._emit_progress(status="running", phase="Consultando RAG e grafo de impacto", percent=45)
        base_prompt = self.build_task_prompt(data, feedback)
        prompt = base_prompt
        delta_prompt: str | None = None
        active_session: str | None = None
        sys_prompt = self.system_prompt(data)
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            try:
                self._emit_progress(
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Projetando arquitetura via LLM ({attempt}/{max_attempts})",
                    percent=65 if attempt == 1 else 55,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                use_session = active_session if (attempt > 1 and delta_prompt is not None) else None
                resp = self._complete(
                    delta_prompt if use_session else prompt,
                    system=sys_prompt,
                    stage="execute",
                    session_id=use_session,
                    persist_session=(max_attempts > 1),
                    fallback_prompt=prompt if use_session else None,
                    bypass_cache=(attempt > 1),
                )
                if resp.session_id:
                    active_session = resp.session_id
                self._record_usage(usage, resp)
                out = self.OutputModel.model_validate(extract_json(resp.text))
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = f"Sua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            self._emit_progress(status="running", phase="Validando desenho técnico", percent=90)
            val_errors, val_warnings = validate_tech_design(
                out,
                inp.story,
                self.repo,
                strict_parallel_files=self.strict_parallel_files,
            )
            if val_errors:
                err_msg = "; ".join(val_errors)
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = (
                    "Seu desenho técnico falhou na validação determinística:\n- "
                    + "\n- ".join(val_errors)
                    + "\nCorrija o JSON e responda apenas com o objeto válido."
                )
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            self.last_warnings = val_warnings
            return out, []
        return None, errors

    def review_code(
        self,
        inp: TechReviewInput,
        file_diffs: list | None = None,
    ) -> AgentResult[TechReviewReport]:
        """Executa revisão arquitetural, de segurança (OWASP), JPA/performance e concorrência sobre o código entregue."""
        from squad.workflow.report import compute_file_diffs

        usage = Usage()
        name = self.config.name
        rev_tracker_name = "tech-lead-review"
        self._emit_progress(
            agent_name=rev_tracker_name,
            role="Tech Lead (Code Review)",
            kind="stage",
            stage_key="tech-lead-review",
            status="running",
            phase="Analisando diffs e RAG",
            percent=35,
        )
        repo_path = Path(self.repo).resolve()
        diffs = file_diffs if file_diffs is not None else compute_file_diffs(repo_path, inp.demand_key, inp.dev_outputs)

        compact_devs = [
            d.model_copy(
                update={
                    "changes": [c.model_copy(update={"content": "", "edits": [], "patch": ""}) for c in d.changes]
                }
            )
            for d in inp.dev_outputs
        ]
        compact_inp = inp.model_copy(update={"dev_outputs": compact_devs})

        diff_blocks: list[str] = []
        used = 0
        diff_budget = max(4000, self.context_chars // 2)
        for stat in diffs:
            block = f"// DIFF {stat.path} (+{stat.added}/-{stat.removed})\n{stat.unified_diff[:3000]}"
            if used + len(block) <= diff_budget or not diff_blocks:
                diff_blocks.append(block)
                used += len(block) + 2

        diff_text = "\n\n".join(diff_blocks)
        rag_ctx = ""
        if db_path_for(repo_path).exists():
            query = " ".join([inp.story.summary, inp.design.summary, inp.design.approach])
            rag_ctx = build_context(repo_path, query, max_chars=max(3000, self.context_chars // 2), include_tests=True)

        ctx_parts = []
        if diff_text:
            ctx_parts.append("### Diff das alterações implementadas pelos Devs\n" + diff_text)
        if rag_ctx:
            ctx_parts.append(rag_ctx)
        extra_context = "\n\n".join(ctx_parts)

        instruction = (
            "Realize a revisão arquitetural (Code Review de Tech Lead) sobre o código entregue pelos Devs "
            "em comparação com a história (`story`) e o desenho técnico (`design`).\n"
            "Avalie rigorosamente:\n"
            "1. Aderência ao `design` e ao `api_contract` (sem expor entidades JPA diretamente, status HTTP e `ProblemDetail` corretos);\n"
            "2. Segurança (OWASP API Top 10: BOLA/IDOR, validação de entrada, limites de lote, proteção de dados sensíveis);\n"
            "3. Performance e JPA (`@Transactional` enxuto sem I/O externo, prevenção de N+1, paginação, desduplicação em lote);\n"
            "4. Concorrência moderna Java 21 (quando aplicável: evitar pinning com `synchronized` + I/O, `ThreadLocal` em virtual threads, pools sobre virtual threads, proteção downstream com `Semaphore`).\n"
            "- Se tudo estiver adequado (ou houver apenas observações menores `low`), defina `verdict: \"approved\"`.\n"
            "- Se houver violação `critical`, `high` ou `medium` que exija correção antes do aceite, defina `verdict: \"changes_requested\"` "
            "e detalhe cada ponto em `findings` com `file_hint` e `recommendation` objetiva."
        )
        try:
            out, errors = self.run_structured_task(
                compact_inp,
                TechReviewReport,
                instruction,
                usage,
                extra_context=extra_context,
                trigger_text=diff_text,
                tracker_agent=rev_tracker_name,
                stage="review",
            )
        except LLMError as e:
            self._emit_progress(agent_name=rev_tracker_name, status="failed", phase=str(e)[:60], percent=100)
            return AgentResult(agent=name, status=Status.FAILED, gaps=[str(e)], usage=usage)
        if out is None:
            self._emit_progress(agent_name=rev_tracker_name, status="failed", phase="Falha no Code Review", percent=100)
            return AgentResult(agent=name, status=Status.FAILED, gaps=errors, usage=usage)
        self._emit_progress(
            agent_name=rev_tracker_name,
            status="done" if out.verdict == "approved" else "retrying",
            phase=f"Veredito: {out.verdict} ({len(out.findings)} achado(s))",
            percent=100 if out.verdict == "approved" else 80,
        )
        return AgentResult(agent=name, status=Status.DONE, output=out, usage=usage)  # type: ignore[arg-type]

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
