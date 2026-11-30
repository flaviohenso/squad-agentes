"""Sandbox de build e aplicação de mudanças para agentes Dev (suporta backup/rollback e git worktree)."""
from __future__ import annotations

import difflib
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from squad.core.security import (
    build_sanitized_subprocess_env,
    redact_secrets,
    safe_resolve_in_repo,
    validate_file_access,
    validate_test_class_name,
)
from squad.models import FileChange, TextEdit


class PatchApplyError(ValueError):
    """Erro determinístico ao aplicar blocos `edits` ou `patch` sobre um arquivo existente."""


@dataclass
class BuildResult:
    ok: bool
    returncode: int
    output: str


class BuildRunner:
    """Executa o build/testes do repositório (padrão: `mvn -B test`) com ambiente sanitizado e opcionalmente em Docker."""

    def __init__(
        self,
        cmd: list[str] | None = None,
        timeout: int = 300,
        *,
        sanitize_env: bool = True,
        docker_image: str | None = None,
    ):
        self.cmd = cmd or ["mvn", "-B", "test"]
        self.timeout = timeout
        self.sanitize_env = sanitize_env
        self.docker_image = (docker_image or "").strip() or None

    def _resolve_cmd(self, repo: Path) -> list[str]:
        exe = self.cmd[0]
        resolved = shutil.which(exe)
        if resolved:
            return [resolved, *self.cmd[1:]]
        if exe == "mvn":
            for wrapper in ("mvnw.cmd", "mvnw"):
                w_path = repo / wrapper
                if w_path.is_file():
                    return [str(w_path.resolve()), *self.cmd[1:]]
        return list(self.cmd)

    def build_command(self, repo: Path, *, test_classes: list[str] | None = None) -> list[str]:
        cmd = list(self.cmd) if self.docker_image else self._resolve_cmd(repo)
        if test_classes:
            exe_name = Path(cmd[0]).name.lower()
            if exe_name.startswith("mvn"):
                unique = sorted({validate_test_class_name(c) for c in test_classes if c and c.strip()})
                if unique:
                    cmd = [
                        *cmd,
                        f"-Dtest={','.join(unique)}",
                        "-Dsurefire.failIfNoSpecifiedTests=false",
                    ]
        if self.docker_image:
            repo_resolved = str(Path(repo).resolve())
            m2_dir = Path.home() / ".m2"
            docker_cmd = [
                shutil.which("docker") or "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "-v",
                f"{repo_resolved}:/workspace",
                "-w",
                "/workspace",
            ]
            if m2_dir.is_dir():
                docker_cmd += ["-v", f"{m2_dir}:/root/.m2:ro"]
            docker_cmd.append(self.docker_image)
            docker_cmd.extend(cmd)
            return docker_cmd
        return cmd

    def run(self, repo: Path, *, test_classes: list[str] | None = None) -> BuildResult:
        cmd = self.build_command(repo, test_classes=test_classes)
        run_env = build_sanitized_subprocess_env() if self.sanitize_env else None
        try:
            proc = subprocess.run(cmd, cwd=repo, env=run_env, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            return BuildResult(False, 124, f"Build excedeu {self.timeout}s")
        except FileNotFoundError:
            missing = "docker" if self.docker_image else self.cmd[0]
            return BuildResult(False, 127, f"Executável '{missing}' não encontrado no PATH nem wrapper mvnw no repositório.")
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return BuildResult(proc.returncode == 0, proc.returncode, redact_secrets(_compact_maven_output(out)))


def _compact_maven_output(out: str, max_chars: int = 4500) -> str:
    """Extrai linhas de erro/falha do Maven preservando exceções, Mockito e frames do projeto."""
    tags = (
        "[ERROR]",
        "FAILURE",
        "Failed tests:",
        "Tests run:",
        "Caused by:",
        "Exception",
        "AssertionError",
        "Error:",
        "Expecting",
        "expected:",
        "but was:",
        "Wanted ",
        "Argument(s) are different",
        "Cannot invoke",
        "NullPointerException",
        "Status expected",
        "JSON path",
    )
    kept: list[str] = []
    capture_next = 0
    for ln in out.splitlines():
        stripped = ln.strip()
        if any(tag in ln for tag in tags):
            kept.append(ln)
            if "<<< FAILURE!" in ln or "<<< ERROR!" in ln or "Caused by:" in ln or "Exception" in ln:
                capture_next = 6
        elif capture_next > 0:
            kept.append(ln)
            capture_next -= 1
        elif stripped.startswith("at ") and not any(
            ign in stripped
            for ign in (
                "at java.base/",
                "at org.junit.",
                "at org.apache.maven.",
                "at jdk.internal.",
                "at org.springframework.test.web.servlet.MockMvc.perform",
            )
        ):
            kept.append(ln)
    text = "\n".join(kept) if kept else out[-max_chars:]
    return text[-max_chars:]


def _safe_target(
    repo: Path,
    rel_path: str,
    *,
    scope: Literal["dev", "qa_test", "any"] = "any",
    allow_build_edits: bool = True,
) -> Path:
    if scope == "any":
        resolved, _ = safe_resolve_in_repo(repo, rel_path)
        return validate_file_access(repo, rel_path, scope="any", allow_build_edits=True)
    return validate_file_access(repo, rel_path, scope=scope, allow_build_edits=allow_build_edits)


def snapshot_files(
    repo: Path,
    paths: list[str],
    *,
    scope: Literal["dev", "qa_test", "any"] = "any",
    allow_build_edits: bool = True,
) -> dict[str, bytes | None]:
    snap: dict[str, bytes | None] = {}
    for rel in paths:
        if rel in snap:
            continue
        p = _safe_target(repo, rel, scope=scope, allow_build_edits=allow_build_edits)
        snap[rel] = p.read_bytes() if p.exists() else None
    return snap


def restore_snapshot(repo: Path, snap: dict[str, bytes | None]) -> None:
    for rel, data in snap.items():
        p = _safe_target(repo, rel)
        if data is None:
            if p.exists():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)


def _detect_eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _to_lf(text: str) -> str:
    return text.replace("\r\n", "\n")


def _restore_eol(text: str, eol: str) -> str:
    return text.replace("\n", "\r\n") if eol == "\r\n" else text


def _find_unique_rstrip_span(current: str, search: str, replace: str, rel_path: str) -> str | None:
    cur_lines = current.split("\n")
    src_lines = search.split("\n")
    n = len(src_lines)
    if n == 0 or n > len(cur_lines):
        return None
    norm_src = [ln.rstrip() for ln in src_lines]
    matches = [
        i
        for i in range(len(cur_lines) - n + 1)
        if [ln.rstrip() for ln in cur_lines[i : i + n]] == norm_src
    ]
    if len(matches) > 1:
        raise PatchApplyError(
            f"{rel_path}: trecho `search` ambíguo ({len(matches)} ocorrências); inclua mais linhas de contexto ao redor."
        )
    if len(matches) == 1:
        idx = matches[0]
        new_lines = cur_lines[:idx] + replace.split("\n") + cur_lines[idx + n :]
        return "\n".join(new_lines)
    return None


def _closest_snippet_hint(current: str, search: str) -> str:
    anchors = [ln.strip() for ln in search.splitlines() if ln.strip()]
    if not anchors:
        return ""
    cur_lines = current.splitlines()
    candidates = [ln for ln in cur_lines if ln.strip()]
    best = difflib.get_close_matches(anchors[0], [c.strip() for c in candidates], n=1, cutoff=0.45)
    if not best:
        return ""
    target_stripped = best[0]
    for idx, ln in enumerate(cur_lines):
        if ln.strip() == target_stripped:
            lo = max(0, idx - 2)
            hi = min(len(cur_lines), idx + max(4, len(anchors) + 1))
            snippet = "\n".join(f"{i + 1}: {cur_lines[i]}" for i in range(lo, hi))
            return f"Trecho mais próximo no arquivo (linhas {lo + 1}-{hi}):\n{snippet}"
    return ""


def _apply_single_search_replace(current: str, search: str, replace: str, rel_path: str) -> str:
    cnt = current.count(search)
    if cnt == 1:
        return current.replace(search, replace, 1)
    if cnt > 1:
        raise PatchApplyError(
            f"{rel_path}: trecho `search` ambíguo ({cnt} ocorrências); inclua mais linhas de contexto ao redor."
        )
    fallback = _find_unique_rstrip_span(current, search, replace, rel_path)
    if fallback is not None:
        return fallback
    hint = _closest_snippet_hint(current, search)
    raise PatchApplyError(
        f"{rel_path}: trecho `search` não encontrado exatamente no arquivo atual."
        + (f" {hint}" if hint else "")
    )


def _parse_unified_diff_hunks(patch_text: str, rel_path: str) -> list[tuple[str, str]]:
    lines = _to_lf(patch_text).rstrip("\n").split("\n")
    hunks: list[tuple[str, str]] = []
    search_buf: list[str] = []
    replace_buf: list[str] = []
    in_hunk = False

    def _flush() -> None:
        nonlocal search_buf, replace_buf
        if not search_buf and not replace_buf:
            return
        if not search_buf:
            raise PatchApplyError(f"{rel_path}: hunk de patch sem linhas de contexto/remoção.")
        hunks.append(("\n".join(search_buf), "\n".join(replace_buf)))
        search_buf = []
        replace_buf = []

    for ln in lines:
        if ln.startswith(("diff --git ", "index ", "--- ", "+++ ")) and not in_hunk:
            continue
        if ln.startswith("@@"):
            _flush()
            in_hunk = True
            continue
        if ln.startswith("\\ No newline at end of file"):
            continue
        if not in_hunk and ln.startswith((" ", "-", "+")):
            in_hunk = True
        if not in_hunk:
            continue
        if ln.startswith("--- ") or ln.startswith("+++ ") or ln.startswith("diff --git "):
            _flush()
            in_hunk = False
            continue
        if ln.startswith(" "):
            body = ln[1:]
            search_buf.append(body)
            replace_buf.append(body)
        elif ln.startswith("-"):
            search_buf.append(ln[1:])
        elif ln.startswith("+"):
            replace_buf.append(ln[1:])
        elif ln == "":
            search_buf.append("")
            replace_buf.append("")
        else:
            raise PatchApplyError(f"{rel_path}: linha inválida dentro de hunk no patch: {ln!r}")

    _flush()
    if not hunks:
        raise PatchApplyError(f"{rel_path}: patch unificado sem hunks válidos.")
    return hunks


def _apply_edits_to_text(original: str, edits: list[TextEdit], patch_text: str, rel_path: str) -> str:
    eol = _detect_eol(original)
    working = _to_lf(original)
    if edits:
        for ed in edits:
            working = _apply_single_search_replace(working, _to_lf(ed.search), _to_lf(ed.replace), rel_path)
    elif patch_text and patch_text.strip():
        for s_blk, r_blk in _parse_unified_diff_hunks(patch_text, rel_path):
            working = _apply_single_search_replace(working, s_blk, r_blk, rel_path)
    return _restore_eol(working, eol)


def apply_changes_materialized(
    repo: Path,
    changes: list[FileChange],
    *,
    scope: Literal["dev", "qa_test", "any"] = "any",
    allow_build_edits: bool = True,
) -> list[FileChange]:
    """Valida e aplica mudanças (create/delete/modify por `edits`, `patch` ou `content`) atomicamente.

    Retorna cópias dos `FileChange` com `content` materializado pós-edição para preservação em checkpoints,
    diffs de relatório e aprendizado RAG.
    """
    virtual: dict[Path, str | None] = {}
    ops: list[tuple[Path, str, str | None]] = []
    materialized: list[FileChange] = []

    def _read_virtual(p: Path) -> str | None:
        if p in virtual:
            return virtual[p]
        val = p.read_bytes().decode("utf-8") if p.is_file() else None
        virtual[p] = val
        return val

    for ch in changes:
        p = _safe_target(repo, ch.path, scope=scope, allow_build_edits=allow_build_edits)
        has_edits = bool(ch.edits)
        has_patch = bool(ch.patch and ch.patch.strip())
        has_content = bool(ch.content)

        if ch.action == "delete":
            virtual[p] = None
            ops.append((p, "delete", None))
            materialized.append(ch.model_copy(update={"content": ""}))
            continue

        if ch.action == "create":
            new_text = ch.content
            virtual[p] = new_text
            ops.append((p, "write", new_text))
            materialized.append(ch.model_copy(update={"content": new_text}))
            continue

        # action == "modify"
        current = _read_virtual(p)
        if has_edits or has_patch:
            if has_content:
                # Reaplicação idempotente de checkpoint já materializado (ex.: ensure_task_committed)
                if current is not None and _to_lf(current) == _to_lf(ch.content):
                    new_text = current
                elif current is not None:
                    try:
                        new_text = _apply_edits_to_text(current, ch.edits, ch.patch, ch.path)
                    except PatchApplyError:
                        new_text = ch.content
                else:
                    new_text = ch.content
            else:
                if current is None:
                    raise PatchApplyError(f"{ch.path}: arquivo não existe para aplicar patch/edits.")
                new_text = _apply_edits_to_text(current, ch.edits, ch.patch, ch.path)
        else:
            eol = _detect_eol(current) if current is not None else "\n"
            new_text = _restore_eol(_to_lf(ch.content), eol) if current is not None else ch.content

        virtual[p] = new_text
        ops.append((p, "write", new_text))
        materialized.append(ch.model_copy(update={"content": new_text}))

    for p, kind, text in ops:
        if kind == "delete":
            if p.exists():
                p.unlink()
        else:
            assert text is not None
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text.encode("utf-8"))

    return materialized


def apply_changes(repo: Path, changes: list[FileChange]) -> list[str]:
    return [ch.path for ch in apply_changes_materialized(repo, changes)]


def create_git_worktree(repo: Path, branch: str, dest: Path) -> Path:
    """Cria uma git worktree isolada se o repositório tiver commits Git; caso contrário, copia a árvore."""
    repo = repo.resolve()
    dest = dest.resolve()
    if dest.exists():
        shutil.rmtree(dest)
    has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=repo, capture_output=True).returncode == 0
    if has_head:
        subprocess.run(["git", "worktree", "add", "-B", branch, str(dest)], cwd=repo, check=True, capture_output=True)
    else:
        shutil.copytree(repo, dest, ignore=shutil.ignore_patterns("target", ".squad", ".git"))
    return dest
