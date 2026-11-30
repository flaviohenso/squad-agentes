"""QA Tester: executa os testes no repositório após a entrega dos Devs e emite o QAReport."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from squad.core.agent import BaseAgent, Usage
from squad.core.approval import Approver
from squad.core.llm import LLMError, LLMProvider, extract_json
from squad.core.sandbox import BuildRunner, apply_changes_materialized, restore_snapshot, snapshot_files
from squad.core.security import (
    SecurityViolationError,
    find_secrets,
    record_security_event,
    scan_changes_sast,
    validate_file_access,
)
from squad.models import QAReport, QATestInput
from squad.rag.indexer import db_path_for, index_repo, iter_files
from squad.rag.repomap import build_profile


class QATesterAgent(BaseAgent[QATestInput, QAReport]):
    InputModel = QATestInput
    OutputModel = QAReport
    agent_dir = Path(__file__).parent

    def __init__(
        self,
        llm: LLMProvider,
        approver: Approver,
        repo: str | Path,
        builder: BuildRunner | None = None,
        run_build: bool = True,
        context_chars: int = 36000,
        **kw,
    ):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo).resolve()
        self.builder = builder or BuildRunner()
        self.run_build = run_build
        self.context_chars = context_chars

    @staticmethod
    def _compact_input(data: BaseModel) -> BaseModel:
        """Remove o código-fonte bruto duplicado de `dev_outputs.changes[].content`,
        pois `gather_context` já injeta os arquivos consolidados do repositório."""
        if not isinstance(data, QATestInput):
            return data
        compact_devs = [
            d.model_copy(
                update={
                    "changes": [c.model_copy(update={"content": "", "edits": [], "patch": ""}) for c in d.changes]
                }
            )
            for d in data.dev_outputs
        ]
        return data.model_copy(update={"dev_outputs": compact_devs})

    def check_readiness(self, data: BaseModel, usage: Usage) -> list[str]:
        if self.run_build:
            self._emit_progress(status="running", phase="Executando build inicial (mvn test)", percent=15)
            pre = self.builder.run(self.repo)
            if not pre.ok:
                return [f"Build/testes dos Devs falharam antes do início do QA:\n{pre.output}"]
        return super().check_readiness(self._compact_input(data), usage)

    def present(self, data: BaseModel, usage: Usage):
        return super().present(self._compact_input(data), usage)

    def build_task_prompt(self, data: QATestInput, feedback: str = "") -> str:
        return super().build_task_prompt(self._compact_input(data), feedback)  # type: ignore[arg-type]

    def gather_context(self, data: BaseModel) -> str:
        parts = ["### Perfil do projeto\n" + build_profile(self.repo).strip()]
        if self.run_build:
            b = self.builder.run(self.repo)
            parts.append(f"### Resultado atual da suíte Maven (`mvn test`)\nStatus: {'PASSOU' if b.ok else 'FALHOU'}\n{b.output}")
        touched: set[str] = set()
        if isinstance(data, QATestInput):
            for d in data.dev_outputs:
                for c in d.changes:
                    touched.add(c.path.lstrip("./"))
        java_files = [(rel, path) for rel, path, kind in iter_files(self.repo) if kind == "java"]
        java_files.sort(key=lambda item: (0 if item[0] in touched else 1, item[0]))
        files = [f"// FILE: {rel}\n{path.read_text(encoding='utf-8', errors='replace')}" for rel, path in java_files]
        if files:
            parts.append("### Código-fonte e testes atuais do repositório\n" + "\n\n".join(files))
        text = "\n\n".join(parts)
        return text if len(text) <= self.context_chars else text[: self.context_chars] + "\n... (truncado)"

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        errors: list[str] = []
        self._emit_progress(status="running", phase="Coletando código-fonte e suíte Maven", percent=45)
        base_prompt = self.build_task_prompt(data, feedback)  # type: ignore[arg-type]
        prompt = base_prompt
        delta_prompt: str | None = None
        active_session: str | None = None
        sys_prompt = self.system_prompt(data)
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            try:
                self._emit_progress(
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Auditando cenários via LLM ({attempt}/{max_attempts})",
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

            if not out.additional_test_changes or not self.run_build:
                return out, []

            demand_key = str(getattr(data, "demand_key", "QA"))
            bad_paths: list[str] = []
            for c in out.additional_test_changes:
                try:
                    validate_file_access(self.repo, c.path, scope="qa_test")
                except SecurityViolationError:
                    bad_paths.append(c.path)
            if bad_paths:
                err_msg = f"QA só pode criar/alterar arquivos em src/test/: {bad_paths}"
                record_security_event(
                    self.repo,
                    demand_key,
                    event_type="qa_security_block",
                    actor=self.config.name,
                    status="blocked",
                    details={"reason": err_msg},
                )
                errors = [err_msg]
                delta_prompt = f"{err_msg}. Remova alterações fora de src/test/ e responda apenas JSON válido."
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            self._emit_progress(status="running", phase="Executando testes adicionais do QA (mvn test)", percent=85)
            paths = [c.path for c in out.additional_test_changes]
            try:
                for c in out.additional_test_changes:
                    payload_parts = [c.content, c.patch, *(ed.replace for ed in c.edits)]
                    leaked = find_secrets("\n".join(p for p in payload_parts if p))
                    if leaked:
                        raise SecurityViolationError(
                            f"Possível segredo/credencial hardcoded bloqueado em '{c.path}': {', '.join(leaked)}."
                        )
                sast_blocks = [f for f in scan_changes_sast(out.additional_test_changes) if f.severity == "block"]
                if sast_blocks:
                    detail = "; ".join(f"[{b.rule_id}] {b.file_path}: {b.message}" for b in sast_blocks)
                    raise SecurityViolationError(f"SAST determinístico bloqueou teste inseguro: {detail}")
                snap = snapshot_files(self.repo, paths, scope="qa_test")
                materialized = apply_changes_materialized(self.repo, out.additional_test_changes, scope="qa_test")
                out = out.model_copy(update={"additional_test_changes": materialized})
            except ValueError as e:
                if isinstance(e, SecurityViolationError):
                    record_security_event(
                        self.repo,
                        demand_key,
                        event_type="qa_security_block",
                        actor=self.config.name,
                        status="blocked",
                        details={"reason": str(e)[:500]},
                    )
                err_msg = str(e)
                errors = [err_msg]
                delta_prompt = (
                    f"Falha ao aplicar `additional_test_changes`: {err_msg}\n"
                    "Corrija `path` ou `edits`/`content` e responda apenas JSON válido."
                )
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue
            build = self.builder.run(self.repo)
            if build.ok:
                from squad.core.gitflow import GitFlowManager

                gf = GitFlowManager(self.repo, init_if_missing=False)
                if gf.is_git_repo():
                    demand_key = getattr(data, "demand_key", "QA")
                    gf.commit_task_changes(
                        demand_key=demand_key,
                        task_id="QA",
                        task_title="adicionar testes complementares de QA",
                        changes=out.additional_test_changes,
                        raw_commit_message=f"test({demand_key}): [QA] adicionar testes complementares de cobertura",
                    )
                index_repo(self.repo)
                return out, []

            restore_snapshot(self.repo, snap)
            errors = [f"Testes adicionais de QA falharam ao compilar/rodar:\n{build.output}"]
            delta_prompt = (
                f"Seus `additional_test_changes` causaram falha no Maven:\n{build.output}\n"
                "Corrija os testes ou deixe `additional_test_changes: []` se for um bug do código de produção "
                "(nesse caso, reporte o bug em `bugs` e marque `verdict: \"rejected\"`). Responda apenas JSON."
            )
            prompt = f"{base_prompt}\n\n{delta_prompt}"
        return None, errors
