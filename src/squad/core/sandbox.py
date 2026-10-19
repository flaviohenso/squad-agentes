"""Sandbox de build e aplicação de mudanças para agentes Dev (suporta backup/rollback e git worktree)."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from squad.models import FileChange


@dataclass
class BuildResult:
    ok: bool
    returncode: int
    output: str


class BuildRunner:
    """Executa o build/testes do repositório (padrão: `mvn -B test`)."""

    def __init__(self, cmd: list[str] | None = None, timeout: int = 300):
        self.cmd = cmd or ["mvn", "-B", "test"]
        self.timeout = timeout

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

    def run(self, repo: Path) -> BuildResult:
        cmd = self._resolve_cmd(repo)
        try:
            proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            return BuildResult(False, 124, f"Build excedeu {self.timeout}s")
        except FileNotFoundError:
            return BuildResult(False, 127, f"Executável '{self.cmd[0]}' não encontrado no PATH nem wrapper mvnw no repositório.")
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return BuildResult(proc.returncode == 0, proc.returncode, _compact_maven_output(out))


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


def _safe_target(repo: Path, rel_path: str) -> Path:
    repo = repo.resolve()
    target = (repo / rel_path).resolve()
    if repo not in target.parents and target != repo:
        raise ValueError(f"Caminho fora do repositório recusado: {rel_path}")
    return target


def snapshot_files(repo: Path, paths: list[str]) -> dict[str, bytes | None]:
    snap: dict[str, bytes | None] = {}
    for rel in paths:
        if rel in snap:
            continue
        p = _safe_target(repo, rel)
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


def apply_changes(repo: Path, changes: list[FileChange]) -> list[str]:
    touched: list[str] = []
    for ch in changes:
        p = _safe_target(repo, ch.path)
        touched.append(ch.path)
        if ch.action == "delete":
            if p.exists():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(ch.content, encoding="utf-8")
    return touched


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
