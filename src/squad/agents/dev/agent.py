"""Agente Engenheiro de Software (Dev): implementa uma tarefa, aplica no repo e valida com build/test."""
from __future__ import annotations

from pathlib import Path
import difflib
import inspect
import threading

from pydantic import BaseModel, ValidationError

from squad.core.agent import BaseAgent, Usage
from squad.core.approval import Approver
from squad.core.gitflow import GitFlowManager, format_conventional_commit
from squad.core.llm import LLMError, LLMProvider, extract_json
from squad.core.sandbox import BuildRunner, apply_changes_materialized, restore_snapshot, snapshot_files
from squad.core.security import (
    SecurityViolationError,
    compute_changes_sha256,
    find_secrets,
    record_security_event,
    scan_changes_sast,
)
from squad.models import DevInput, DevOutput, DevTask, FileChange
from squad.rag.indexer import db_path_for, index_repo
from squad.rag.java_parser import parse_java
from squad.rag.repomap import build_profile, build_repo_map
from squad.rag.store import Store, split_terms


_TEST_SUFFIXES = ("Test", "Tests", "IT", "Spec")


def _is_test_class_name(stem: str) -> bool:
    return any(stem.endswith(suf) for suf in _TEST_SUFFIXES)


def select_targeted_tests(
    repo: Path,
    meta_repo: Path,
    task: DevTask,
    changes: list[FileChange],
) -> list[str]:
    """Seleciona deterministicamente classes de teste impactadas para execução rápida `-Dtest=...`."""
    selected: set[str] = set()
    prod_stems: set[str] = set()

    for ch in changes:
        norm = ch.path.lstrip("./")
        if not norm.endswith(".java"):
            continue
        stem = Path(norm).stem
        if norm.startswith("src/test/") and ch.action != "delete" and _is_test_class_name(stem):
            selected.add(stem)
        elif norm.startswith("src/main/"):
            prod_stems.add(stem)

    for hint in task.files_hint:
        norm = hint.lstrip("./")
        if norm.startswith("src/test/") and norm.endswith(".java") and (repo / norm).is_file():
            stem = Path(norm).stem
            if _is_test_class_name(stem):
                selected.add(stem)

    db_file = db_path_for(meta_repo)
    if prod_stems and db_file.exists():
        store = Store(db_file)
        try:
            all_syms = store.symbols(include_tests=True)
            test_syms = [s for s in all_syms if s["is_test"] and (repo / s["path"]).is_file()]
            test_fqns = {s["fqn"]: s["name"] for s in test_syms}
            for stem in prod_stems:
                for _, fqn, _ in store.impact(stem, max_depth=2, include_tests=True):
                    if fqn in test_fqns and _is_test_class_name(test_fqns[fqn]):
                        selected.add(test_fqns[fqn])
                for s in test_syms:
                    if s["name"].startswith(stem) and _is_test_class_name(s["name"]):
                        selected.add(s["name"])
        finally:
            store.close()

    test_root = repo / "src" / "test"
    if prod_stems and test_root.is_dir():
        for p in test_root.rglob("*.java"):
            stem = p.stem
            if _is_test_class_name(stem) and any(stem.startswith(ps) for ps in prod_stems):
                selected.add(stem)

    return sorted(selected)


def _supports_test_classes_kw(builder: BuildRunner) -> bool:
    try:
        sig = inspect.signature(builder.run)
        return "test_classes" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        return False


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
        targeted_tests: bool = False,
        allow_build_edits: bool = False,
        context_chars: int = 40000,
        gitflow: GitFlowManager | None = None,
        workdir: str | Path | None = None,
        reindex_on_success: bool = True,
        before_lock: threading.Lock | None = None,
        **kw,
    ):
        super().__init__(llm, approver, **kw)
        self.meta_repo = Path(repo).resolve()
        self.allow_build_edits = allow_build_edits
        self.repo = Path(workdir).resolve() if workdir is not None else self.meta_repo
        self.builder = builder or BuildRunner()
        self.run_build = run_build
        self.targeted_tests = targeted_tests
        self.last_build_targeted = False
        self.context_chars = context_chars
        self.reindex_on_success = reindex_on_success
        self.before_lock = before_lock
        self.gitflow = gitflow or GitFlowManager(self.repo, init_if_missing=(self.repo == self.meta_repo))

    def gather_context(self, data: BaseModel) -> str:
        inp: DevInput = data  # type: ignore[assignment]
        index_repo(self.meta_repo)
        parts = [
            "### Perfil do projeto\n" + build_profile(self.meta_repo).strip(),
            "### Mapa do repositório\n" + build_repo_map(self.meta_repo, max_chars=3000),
        ]
        hint_set = {h.lstrip("./") for h in inp.task.files_hint if h.lstrip("./")}
        files = self._resolve_relevant_files(inp)
        query_terms = set(split_terms(f"{inp.task.title} {inp.task.description}"))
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
                elif rel.endswith(".java") and self.context_chars - used_len >= 1200:
                    excerpt = _ast_excerpt_for_java(content, query_terms, self.context_chars - used_len - 40)
                    if excerpt:
                        ex_block = f"// FILE (excerto AST): {rel}\n{excerpt}"
                        file_blocks.append(ex_block)
                        used_len += len(ex_block) + 2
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

        store = Store(db_path_for(self.meta_repo))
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

    def _save_before_snapshot(self, demand_key: str, snap: dict[str, bytes | None]) -> None:
        before_root = self.meta_repo / ".squad" / "demands" / demand_key / "before"

        def _write() -> None:
            for rel, raw in snap.items():
                b_file = before_root / rel
                if raw is not None and not b_file.exists():
                    b_file.parent.mkdir(parents=True, exist_ok=True)
                    b_file.write_bytes(raw)

        if self.before_lock is not None:
            with self.before_lock:
                _write()
        else:
            _write()

    def execute(self, data: BaseModel, feedback: str, usage: Usage) -> tuple[BaseModel | None, list[str]]:
        inp_model: DevInput = data  # type: ignore[assignment]
        errors: list[str] = []
        self._emit_progress(status="running", phase="Coletando contexto e arquivos-alvo", percent=25)
        base_prompt = self.build_task_prompt(data, feedback)  # type: ignore[arg-type]
        prompt = base_prompt
        delta_prompt: str | None = None
        active_session: str | None = None
        last_route: tuple[str | None, str | None] | None = None
        sys_prompt = self.system_prompt(data)
        in_worktree = self.repo != self.meta_repo
        max_attempts = self.config.max_retries + 1
        for attempt in range(1, max_attempts + 1):
            stage = "retry" if (attempt == max_attempts and attempt > 1) else "execute"
            cur_route = self._resolve_route(stage)
            if last_route is not None and cur_route != last_route:
                active_session = None
            last_route = cur_route
            try:
                self._emit_progress(
                    status="running" if attempt == 1 else "retrying",
                    phase=f"Gerando código via LLM ({attempt}/{max_attempts})",
                    percent=45 if attempt == 1 else 50,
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
            except (ValidationError, LLMError) as e:
                err_msg = str(e)[:800]
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = f"Sua resposta anterior foi inválida: {err_msg}\nCorrija e responda apenas JSON válido."
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            if out.execution_status == "impeded":
                if out.impediment is not None:
                    updates = {}
                    if not out.impediment.origin_agent:
                        updates["origin_agent"] = self.config.name
                    if not out.impediment.task_id:
                        updates["task_id"] = inp_model.task.id
                    if updates:
                        out.impediment = out.impediment.model_copy(update=updates)
                self._emit_progress(status="impeded", phase="Impedimento identificado", percent=100)
                return out, []

            current_wt_branch = self.gitflow.current_branch() if in_worktree else ""
            if not self.run_build:
                out.commit_message = format_conventional_commit(
                    inp_model.demand_key, inp_model.task.id, out.summary, out.commit_message
                )
                out.task_branch = current_wt_branch
                out.branch_name = inp_model.branch_name or current_wt_branch or self.gitflow.current_branch()
                self._emit_progress(status="running", phase="Código gerado (sem build)", percent=90)
                return out, []

            paths = [ch.path for ch in out.changes]
            try:
                self._emit_progress(status="running", phase=f"Aplicando {len(paths)} arquivo(s)", percent=68)
                for ch in out.changes:
                    payload_parts = [ch.content, ch.patch, *(ed.replace for ed in ch.edits)]
                    leaked = find_secrets("\n".join(p for p in payload_parts if p))
                    if leaked:
                        raise SecurityViolationError(
                            f"Possível segredo/credencial hardcoded bloqueado em '{ch.path}': {', '.join(leaked)}. "
                            "Use variáveis de ambiente ou placeholders `${...}`."
                        )
                sast_findings = scan_changes_sast(out.changes)
                sast_blocks = [f for f in sast_findings if f.severity == "block"]
                sast_warnings = [f for f in sast_findings if f.severity == "warning"]
                for w in sast_warnings:
                    record_security_event(
                        self.meta_repo,
                        inp_model.demand_key,
                        event_type="sast_warning",
                        actor=self.config.name,
                        status="warning",
                        details={"rule_id": w.rule_id, "file": w.file_path, "message": w.message},
                    )
                if sast_blocks:
                    detail = "; ".join(f"[{b.rule_id}] {b.file_path}: {b.message}" for b in sast_blocks)
                    raise SecurityViolationError(f"SAST determinístico bloqueou alterações inseguras: {detail}")
                snap = snapshot_files(self.repo, paths, scope="dev", allow_build_edits=self.allow_build_edits)
                materialized = apply_changes_materialized(
                    self.repo,
                    out.changes,
                    scope="dev",
                    allow_build_edits=self.allow_build_edits,
                )
                out = out.model_copy(update={"changes": materialized})
            except ValueError as e:
                if isinstance(e, SecurityViolationError):
                    record_security_event(
                        self.meta_repo,
                        inp_model.demand_key,
                        event_type="dev_security_block",
                        actor=self.config.name,
                        status="blocked",
                        details={"task_id": inp_model.task.id, "reason": str(e)[:500]},
                    )
                err_msg = str(e)
                if err_msg not in errors:
                    errors.append(err_msg)
                delta_prompt = (
                    f"Falha ao aplicar `changes`: {err_msg}\n"
                    "Corrija `path` ou os blocos `edits` (use texto literal exato do arquivo atual com 2-3 linhas de contexto) "
                    "e responda apenas JSON válido."
                )
                prompt = f"{base_prompt}\n\n{delta_prompt}"
                continue

            target_tests = (
                select_targeted_tests(self.repo, self.meta_repo, inp_model.task, out.changes)
                if self.targeted_tests and _supports_test_classes_kw(self.builder)
                else []
            )
            self.last_build_targeted = bool(target_tests)
            build_label = (
                f"mvn -B test -Dtest={','.join(target_tests[:3])}{'...' if len(target_tests) > 3 else ''}"
                if target_tests
                else "mvn -B test"
            )
            self._emit_progress(
                status="running",
                phase=f"Executando {build_label} ({attempt}/{max_attempts})",
                percent=75,
            )
            build = (
                self.builder.run(self.repo, test_classes=target_tests)
                if target_tests
                else self.builder.run(self.repo)
            )
            if build.ok:
                self._emit_progress(status="running", phase="Build verde; criando commit atômico", percent=90)
                self._save_before_snapshot(inp_model.demand_key, snap)
                if self.reindex_on_success:
                    index_repo(self.meta_repo)
                commit_branch = current_wt_branch if in_worktree else inp_model.branch_name
                commit_msg, commit_hash = self.gitflow.commit_task_changes(
                    demand_key=inp_model.demand_key,
                    task_id=inp_model.task.id,
                    task_title=inp_model.task.title,
                    changes=out.changes,
                    raw_commit_message=out.commit_message,
                    branch_name=commit_branch,
                )
                out.commit_message = commit_msg
                out.commit_hash = commit_hash
                out.task_branch = current_wt_branch
                out.branch_name = inp_model.branch_name or current_wt_branch or self.gitflow.current_branch()
                record_security_event(
                    self.meta_repo,
                    inp_model.demand_key,
                    event_type="dev_commit",
                    actor=self.config.name,
                    status="allowed",
                    details={
                        "task_id": inp_model.task.id,
                        "commit": commit_hash or "local",
                        "files_sha256": compute_changes_sha256(out.changes),
                    },
                )
                if self.tracker is not None:
                    self.tracker.add_event(
                        self.config.name,
                        f"Build Maven verde ({len(out.changes)} arquivo(s), commit {commit_hash or 'local'}).",
                        level="success",
                    )
                return out, []

            restore_snapshot(self.repo, snap)
            if self.tracker is not None:
                self.tracker.add_event(
                    self.config.name,
                    f"mvn -B test falhou na tentativa {attempt}/{max_attempts}; preparando correção.",
                    level="warning",
                )
            build_err = f"Falha no build/test (código {build.returncode}):\n{build.output}"
            errors = [build_err]
            prev_files = _format_failed_attempt_changes(snap, out.changes)
            delta_prompt = (
                f"## Tentativa anterior que falhou no build/testes\n{prev_files[:12000]}\n\n"
                f"## Saída de erro do Maven (`mvn test`)\n{build.output}\n\n"
                "Os arquivos no workspace foram restaurados ao estado original antes desta tentativa; "
                "se usar `edits`, referencie o texto original do contexto. "
                "Corrija os arquivos em `changes` (lembrando de atualizar mocks `when(...)`/`verify(...)` de testes existentes "
                "se alterou assinatura/sobrecarga chamada no Controller/Service). Responda imediatamente apenas com o JSON válido."
            )
            prompt = f"{base_prompt}\n\n{delta_prompt}"
        return None, errors


def _ast_excerpt_for_java(content: str, query_terms: set[str], budget: int) -> str:
    """Extrai cabeçalho/imports + métodos completos relevantes de arquivo Java grande sem cortar blocos ao meio."""
    try:
        jf = parse_java(content)
    except Exception:
        return ""
    lines = content.splitlines()
    if not jf.types:
        return ""
    first_type = jf.types[0]
    header_end = first_type.methods[0].start_line - 1 if first_type.methods else min(len(lines), first_type.start_line + 15)
    header = "\n".join(lines[: max(1, header_end)])
    chunks = [header]
    used = len(header)
    scored: list[tuple[int, int, str]] = []
    for t in jf.types:
        for m in t.methods:
            terms = set(split_terms(f"{m.name} {m.source}"))
            overlap = len(query_terms & terms)
            scored.append((overlap, m.start_line, m.source))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = [(ln, src) for ov, ln, src in scored if ov > 0] or [(ln, src) for _, ln, src in scored]
    selected_blocks: list[tuple[int, str]] = []
    for ln, src in chosen:
        if used + len(src) + 4 > budget:
            continue
        selected_blocks.append((ln, src))
        used += len(src) + 4
    selected_blocks.sort(key=lambda item: item[0])
    chunks.extend(src for _, src in selected_blocks)
    return "\n\n".join(chunks)


def _format_failed_attempt_changes(snap: dict[str, bytes | None], changes) -> str:
    blocks: list[str] = []
    for ch in changes:
        raw_orig = snap.get(ch.path)
        if raw_orig is not None:
            orig_lines = raw_orig.decode("utf-8", errors="replace").splitlines()
            new_lines = ch.content.splitlines()
            diff = "\n".join(
                difflib.unified_diff(orig_lines, new_lines, fromfile=f"a/{ch.path}", tofile=f"b/{ch.path}", lineterm="", n=3)
            )
            blocks.append(f"// DIFF DA TENTATIVA ANTERIOR EM {ch.path}:\n{diff or '(sem alterações)'}")
        else:
            numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(ch.content.splitlines(), 1))
            blocks.append(f"// SUA VERSÃO ANTERIOR DE {ch.path}:\n{numbered}")
    return "\n\n".join(blocks)
