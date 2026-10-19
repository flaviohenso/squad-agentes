"""QA Tester: executa os testes no repositório após a entrega dos Devs e emite o QAReport."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from squad.core.agent import BaseAgent, Usage
from squad.core.approval import Approver
from squad.core.llm import LLMError, LLMProvider, extract_json
from squad.core.sandbox import BuildRunner, apply_changes, restore_snapshot, snapshot_files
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
        context_chars: int = 18000,
        **kw,
    ):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo).resolve()
        self.builder = builder or BuildRunner()
        self.run_build = run_build
        self.context_chars = context_chars

    def check_readiness(self, data: BaseModel, usage: Usage) -> list[str]:
        if self.run_build:
            pre = self.builder.run(self.repo)
            if not pre.ok:
                return [f"Build/testes dos Devs falharam antes do início do QA:\n{pre.output}"]
        return super().check_readiness(data, usage)

    def gather_context(self, data: BaseModel) -> str:
        parts = ["### Perfil do projeto\n" + build_profile(self.repo).strip()]
        if self.run_build:
            b = self.builder.run(self.repo)
            parts.append(f"### Resultado atual da suíte Maven (`mvn test`)\nStatus: {'PASSOU' if b.ok else 'FALHOU'}\n{b.output}")
        files = []
        for rel, path, kind in iter_files(self.repo):
            if kind == "java":
                files.append(f"// FILE: {rel}\n{path.read_text(encoding='utf-8', errors='replace')}")
        if files:
            parts.append("### Código-fonte e testes atuais do repositório\n" + "\n\n".join(files))
        text = "\n\n".join(parts)
        return text if len(text) <= self.context_chars else text[: self.context_chars] + "\n... (truncado)"

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        errors: list[str] = []
        base_prompt = self.build_task_prompt(data, feedback)  # type: ignore[arg-type]
        prompt = base_prompt
        for _ in range(self.config.max_retries + 1):
            try:
                resp = self.llm.complete(prompt, system=self.system_prompt(data), model=self.config.model)
                usage.add(resp)
                out = self.OutputModel.model_validate(extract_json(resp.text))
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                prompt = f"{base_prompt}\n\nSua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
                continue

            if not out.additional_test_changes or not self.run_build:
                return out, []

            bad_paths = [c.path for c in out.additional_test_changes if not c.path.startswith("src/test/")]
            if bad_paths:
                err_msg = f"QA só pode criar/alterar arquivos em src/test/: {bad_paths}"
                errors = [err_msg]
                prompt = f"{base_prompt}\n\n{err_msg}. Remova alterações fora de src/test/ e responda apenas JSON válido."
                continue

            paths = [c.path for c in out.additional_test_changes]
            snap = snapshot_files(self.repo, paths)
            apply_changes(self.repo, out.additional_test_changes)
            build = self.builder.run(self.repo)
            if build.ok:
                index_repo(self.repo)
                return out, []

            restore_snapshot(self.repo, snap)
            errors = [f"Testes adicionais de QA falharam ao compilar/rodar:\n{build.output}"]
            prompt = (
                f"{base_prompt}\n\nSeus `additional_test_changes` causaram falha no Maven:\n{build.output}\n"
                "Corrija os testes ou deixe `additional_test_changes: []` se for um bug do código de produção "
                "(nesse caso, reporte o bug em `bugs` e marque `verdict: \"rejected\"`). Responda apenas JSON."
            )
        return None, errors
