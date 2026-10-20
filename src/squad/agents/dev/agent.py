"""Agente Engenheiro de Software (Dev): implementa uma tarefa, aplica no repo e valida com build/test."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from squad.core.agent import BaseAgent, Usage
from squad.core.approval import Approver
from squad.core.gitflow import GitFlowManager, format_conventional_commit
from squad.core.llm import LLMError, LLMProvider, extract_json
from squad.core.sandbox import BuildRunner, apply_changes, restore_snapshot, snapshot_files
from squad.models import DevInput, DevOutput
from squad.rag.indexer import db_path_for, index_repo
from squad.rag.repomap import build_profile, build_repo_map
from squad.rag.store import Store


class DevAgent(BaseAgent[DevInput, DevOutput]):
    InputModel = DevInput
    OutputModel = DevOutput
    agent_dir = Path(__file__).parent

    def __init__(
        self,
        llm: LLMProvider,
        approver: Approver,
        repo: str | Path,
        builder: BuildRunner | None = None,
        run_build: bool = True,
        context_chars: int = 40000,
        gitflow: GitFlowManager | None = None,
        **kw,
    ):
        super().__init__(llm, approver, **kw)
        self.repo = Path(repo).resolve()
        self.builder = builder or BuildRunner()
        self.run_build = run_build
        self.context_chars = context_chars
        self.gitflow = gitflow or GitFlowManager(self.repo)

    def gather_context(self, data: BaseModel) -> str:
        inp: DevInput = data  # type: ignore[assignment]
        if not db_path_for(self.repo).exists():
            index_repo(self.repo)
        parts = [
            "### Perfil do projeto\n" + build_profile(self.repo).strip(),
            "### Mapa do repositório\n" + build_repo_map(self.repo, max_chars=3000),
        ]
        hint_set = {h.lstrip("./") for h in inp.task.files_hint if h.lstrip("./")}
        files = self._resolve_relevant_files(inp)
        file_blocks: list[str] = []
        base_len = sum(len(p) for p in parts) + 60
        used_len = base_len
        for rel in files:
            full_path = self.repo / rel
            if full_path.is_file():
                content = full_path.read_text(encoding="utf-8", errors="replace")
                block = f"// FILE: {rel}\n{content}"
                if rel in hint_set or used_len + len(block) <= self.context_chars:
                    file_blocks.append(block)
                    used_len += len(block) + 2
        if file_blocks:
            parts.append("### Conteúdo completo dos arquivos relevantes\n" + "\n\n".join(file_blocks))
        text = "\n\n".join(parts)
        effective_limit = max(self.context_chars, used_len) if hint_set else self.context_chars
        return text if len(text) <= effective_limit else text[:effective_limit] + "\n... (truncado)"

    def _resolve_relevant_files(self, inp: DevInput) -> list[str]:
        seen: list[str] = []

        def add(rel: str) -> None:
            rel_norm = rel.lstrip("./")
            if rel_norm and rel_norm not in seen and (self.repo / rel_norm).is_file():
                seen.append(rel_norm)

        for hint in inp.task.files_hint:
            add(hint)

        store = Store(db_path_for(self.repo))
        try:
            query = f"{inp.task.title} {inp.task.description}"
            for row in store.search(query, k=8):
                add(row["file"])
            for sym in store.symbols(include_tests=True):
                if sym["name"].lower() in query.lower():
                    add(sym["path"])
                    for _, fqn, _ in store.impact(sym["name"], max_depth=1, include_tests=True):
                        for s2 in store.symbols(include_tests=True):
                            if s2["fqn"] == fqn:
                                add(s2["path"])
        finally:
            store.close()
        return seen[:10]

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        inp_model: DevInput = data  # type: ignore[assignment]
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

            if not self.run_build:
                out.commit_message = format_conventional_commit(
                    inp_model.demand_key, inp_model.task.id, out.summary, out.commit_message
                )
                out.branch_name = inp_model.branch_name or self.gitflow.current_branch()
                return out, []

            paths = [ch.path for ch in out.changes]
            try:
                snap = snapshot_files(self.repo, paths)
                apply_changes(self.repo, out.changes)
            except ValueError as e:
                err_msg = str(e)
                if err_msg not in errors:
                    errors.append(err_msg)
                prompt = f"{base_prompt}\n\nCaminho inválido em changes: {err_msg}. Corrija e responda apenas JSON válido."
                continue

            build = self.builder.run(self.repo)
            if build.ok:
                before_root = self.repo / ".squad" / "demands" / inp_model.demand_key / "before"
                for rel, raw in snap.items():
                    b_file = before_root / rel
                    if raw is not None and not b_file.exists():
                        b_file.parent.mkdir(parents=True, exist_ok=True)
                        b_file.write_bytes(raw)
                index_repo(self.repo)
                commit_msg, commit_hash = self.gitflow.commit_task_changes(
                    demand_key=inp_model.demand_key,
                    task_id=inp_model.task.id,
                    task_title=inp_model.task.title,
                    changes=out.changes,
                    raw_commit_message=out.commit_message,
                    branch_name=inp_model.branch_name,
                )
                out.commit_message = commit_msg
                out.commit_hash = commit_hash
                out.branch_name = inp_model.branch_name or self.gitflow.current_branch()
                return out, []

            restore_snapshot(self.repo, snap)
            build_err = f"Falha no build/test (código {build.returncode}):\n{build.output}"
            errors = [build_err]
            prev_files = "\n\n".join(
                f"// SUA VERSÃO ANTERIOR DE {ch.path}:\n"
                + "\n".join(f"{i}: {ln}" for i, ln in enumerate(ch.content.splitlines(), 1))
                for ch in out.changes
            )
            prompt = (
                f"{base_prompt}\n\n"
                f"## Tentativa anterior que falhou no build/testes\n{prev_files[:12000]}\n\n"
                f"## Saída de erro do Maven (`mvn test`)\n{build.output}\n\n"
                "Corrija os arquivos em `changes` (envie o conteúdo completo de cada arquivo, sem números de linha, "
                "e lembre-se de atualizar os mocks `when(...)`/`verify(...)` de testes existentes caso tenha alterado "
                "a assinatura ou sobrecarga chamada no Controller/Service). Responda imediatamente apenas com o JSON válido."
            )
        return None, errors
