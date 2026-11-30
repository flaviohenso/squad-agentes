"""Indexador incremental: varre o repositório, faz parse e atualiza o índice só do que mudou (hash)."""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from squad.core.security import is_sensitive_config_file, redact_secrets, restrict_file_permissions

from .java_parser import TypeDecl, parse_java
from .store import Store

SKIP_DIRS = {".git", ".squad", "target", "build", ".idea", ".vscode", "node_modules", ".mvn", ".gradle"}
MAX_CHUNK_CHARS = 4000
INDEX_DIR = ".squad"

_LOCK_GUARD = threading.Lock()
_INDEX_LOCKS: dict[Path, threading.Lock] = {}


def _lock_for_db(target_db: Path) -> threading.Lock:
    resolved = target_db.resolve()
    with _LOCK_GUARD:
        lock = _INDEX_LOCKS.get(resolved)
        if lock is None:
            lock = threading.Lock()
            _INDEX_LOCKS[resolved] = lock
        return lock


@dataclass
class IndexStats:
    added: int = 0
    changed: int = 0
    removed: int = 0
    unchanged: int = 0

    def __str__(self) -> str:
        return f"+{self.added} ~{self.changed} -{self.removed} ={self.unchanged}"


def db_path_for(repo: Path) -> Path:
    return repo / INDEX_DIR / "index.db"


def classify(rel: str) -> str | None:
    if is_sensitive_config_file(rel):
        return None
    name = rel.rsplit("/", 1)[-1]
    if name.endswith(".java"):
        return "java"
    if name in ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle"):
        return "build"
    if "db/migration" in rel and name.endswith(".sql"):
        return "migration"
    if name.endswith((".yml", ".yaml", ".properties")) and "src/main/resources" in rel:
        return "config"
    if name.endswith(".md") and not name.startswith("PROJECT_PROFILE"):
        return "doc"
    return None


def iter_files(repo: Path):
    for p in sorted(repo.rglob("*")):
        if not p.is_file() or any(part in SKIP_DIRS for part in p.relative_to(repo).parts):
            continue
        rel = p.relative_to(repo).as_posix()
        kind = classify(rel)
        if kind:
            yield rel, p, kind


def _type_summary(t: TypeDecl) -> str:
    lines = [" ".join(f"@{a.name}{a.args}" for a in t.annotations) or "",
             f"{t.kind} {t.fqn}"
             + (f" extends {', '.join(t.extends)}" if t.extends else "")
             + (f" implements {', '.join(t.implements)}" if t.implements else "")]
    if t.fields:
        lines.append("fields: " + "; ".join(f"{f.type} {f.name}" for f in t.fields))
    for e in t.endpoints:
        lines.append(f"endpoint: {e.http} {e.path} -> {e.method_name}")
    for m in t.methods:
        if m.visibility == "public" or m.is_ctor:
            lines.append(m.signature)
    return "\n".join(x for x in lines if x)


def _is_trivial_accessor(m, t: TypeDecl) -> bool:
    return (not m.is_ctor and (m.name.startswith(("get", "is")) or m.name == t.name)
            and m.end_line - m.start_line <= 2 and not m.params)


def _index_java(store: Store, rel: str, text: str, is_test: bool) -> None:
    jf = parse_java(text)
    for t in jf.types:
        store.add_symbol(t.fqn, t.name, t.kind, t.stereotype, rel, t.start_line, t.end_line, is_test, jf.package)
        store.add_chunk(f"{t.name} [{t.stereotype}]", _type_summary(t)[:MAX_CHUNK_CHARS], rel, t.fqn,
                        "test_class" if is_test else "type", t.start_line, t.end_line)
        for dst in t.extends:
            store.add_edge(t.fqn, dst, "extends", rel)
        for dst in t.implements:
            store.add_edge(t.fqn, dst, "implements", rel)
        for a in t.annotations:
            for cls_ref in re.findall(r"\b([A-Z]\w+)\.class\b", a.args):
                store.add_edge(t.fqn, cls_ref, "uses", rel)
        for f in t.fields:
            for dst in f.refs:
                store.add_edge(t.fqn, dst, "depends_on", rel)
        for m in t.methods:
            for dst in m.refs:
                store.add_edge(t.fqn, dst, "depends_on" if m.is_ctor else "uses", rel)
            if _is_trivial_accessor(m, t):
                continue
            store.add_chunk(f"{t.name}.{m.name}", m.source[:MAX_CHUNK_CHARS], rel, f"{t.fqn}#{m.name}",
                            "test_method" if is_test else "method", m.start_line, m.end_line)
        if not is_test:
            for e in t.endpoints:
                store.add_endpoint(e.http, e.path, t.fqn, e.method_name, rel, e.line)


def index_repo(repo_path: str | Path, db_path: str | Path | None = None) -> IndexStats:
    repo = Path(repo_path).resolve()
    target_db = Path(db_path) if db_path is not None else db_path_for(repo)
    stats = IndexStats()
    with _lock_for_db(target_db):
        store = Store(target_db)
        try:
            known = store.file_hashes()
            seen: set[str] = set()
            for rel, path, kind in iter_files(repo):
                try:
                    raw = path.read_bytes()
                except FileNotFoundError:
                    continue
                seen.add(rel)
                digest = hashlib.sha1(raw).hexdigest()
                if known.get(rel) == digest:
                    stats.unchanged += 1
                    continue
                if rel in known:
                    store.delete_file(rel)
                    stats.changed += 1
                else:
                    stats.added += 1
                text = raw.decode("utf-8", errors="replace")
                if kind == "java":
                    _index_java(store, rel, text, "src/test/" in rel)
                else:
                    safe_text = redact_secrets(text)
                    store.add_chunk(rel.rsplit("/", 1)[-1], safe_text[:MAX_CHUNK_CHARS], rel, rel, kind, 1, safe_text.count("\n") + 1)
                store.add_file(rel, digest, kind)
            for rel in set(known) - seen:
                store.delete_file(rel)
                stats.removed += 1
            store.commit()
        finally:
            store.close()
        restrict_file_permissions(target_db, is_dir=False)
    return stats
