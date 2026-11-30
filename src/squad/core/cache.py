"""Cache local persistente (SQLite) para respostas determinísticas de LLM com invalidação por fingerprint do repo."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from squad.core.security import restrict_file_permissions
from squad.rag.indexer import db_path_for
from squad.rag.store import Store

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    effort TEXT NOT NULL,
    repo_fp TEXT NOT NULL,
    response_text TEXT NOT NULL,
    input_tokens INT NOT NULL DEFAULT 0,
    output_tokens INT NOT NULL DEFAULT 0,
    thinking_tokens INT NOT NULL DEFAULT 0,
    cache_read_tokens INT NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL,
    last_hit_at REAL NOT NULL,
    hits INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_llm_cache_created ON llm_cache(created_at);
"""


def default_cache_path() -> Path:
    custom = os.environ.get("SQUAD_CACHE_DB")
    return Path(custom) if custom else Path.home() / ".squad" / "llm_cache.db"


def default_cache_ttl_seconds() -> float:
    raw = os.environ.get("SQUAD_CACHE_TTL_HOURS", "").strip()
    if raw:
        try:
            return max(0.0, float(raw) * 3600.0)
        except ValueError:
            pass
    return 24.0 * 3600.0


def compute_repo_fingerprint(repo: Path | None) -> str:
    """Computa hash rápido do estado indexado do repositório (invalida cache se qualquer arquivo mudar)."""
    if repo is None:
        return "no-repo"
    db_file = db_path_for(Path(repo).resolve())
    if not db_file.is_file():
        return "unindexed"
    store = Store(db_file)
    try:
        hashes = store.file_hashes()
    except Exception:
        return "err"
    finally:
        store.close()
    h = hashlib.sha1()
    for rel in sorted(hashes):
        h.update(f"{rel}={hashes[rel]}\n".encode("utf-8"))
    return h.hexdigest()[:16]


class LLMCache:
    """Cache SQLite thread-safe indexado por SHA-256(provider, model, effort, repo_fp, system, prompt)."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        ttl_seconds: float | None = None,
        max_entries: int = 1000,
    ):
        self.db_path = Path(db_path) if db_path is not None else default_cache_path()
        self.ttl_seconds = default_cache_ttl_seconds() if ttl_seconds is None else float(ttl_seconds)
        self.max_entries = max(10, int(max_entries))
        self._lock = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        restrict_file_permissions(self.db_path.parent, is_dir=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(CACHE_SCHEMA)
                conn.commit()
            finally:
                conn.close()
            restrict_file_permissions(self.db_path, is_dir=False)

    @staticmethod
    def make_key(
        *,
        provider: str,
        model: str,
        effort: str,
        repo_fp: str,
        system: str,
        prompt: str,
    ) -> str:
        h = hashlib.sha256()
        for part in (provider, model, effort, repo_fp, system, prompt):
            h.update(part.encode("utf-8", errors="replace"))
            h.update(b"\x1f")
        return h.hexdigest()

    def get(self, cache_key: str, *, now: float | None = None) -> dict[str, Any] | None:
        ts = time.time() if now is None else now
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM llm_cache WHERE cache_key=?", (cache_key,)).fetchone()
                if row is None:
                    return None
                if self.ttl_seconds > 0 and (ts - float(row["created_at"])) > self.ttl_seconds:
                    conn.execute("DELETE FROM llm_cache WHERE cache_key=?", (cache_key,))
                    conn.commit()
                    return None
                conn.execute(
                    "UPDATE llm_cache SET hits = hits + 1, last_hit_at = ? WHERE cache_key=?",
                    (ts, cache_key),
                )
                conn.commit()
                return dict(row)
            finally:
                conn.close()

    def put(
        self,
        cache_key: str,
        *,
        provider: str,
        model: str,
        effort: str,
        repo_fp: str,
        response_text: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        cache_read_tokens: int = 0,
        cost_usd: float = 0.0,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else now
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO llm_cache(
                        cache_key, provider, model, effort, repo_fp, response_text,
                        input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                        cost_usd, created_at, last_hit_at, hits
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        cache_key,
                        provider,
                        model,
                        effort,
                        repo_fp,
                        response_text,
                        int(input_tokens),
                        int(output_tokens),
                        int(thinking_tokens),
                        int(cache_read_tokens),
                        float(cost_usd),
                        ts,
                        ts,
                    ),
                )
                count = conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
                if count > self.max_entries:
                    excess = count - self.max_entries
                    conn.execute(
                        "DELETE FROM llm_cache WHERE cache_key IN "
                        "(SELECT cache_key FROM llm_cache ORDER BY last_hit_at ASC LIMIT ?)",
                        (excess,),
                    )
                conn.commit()
            finally:
                conn.close()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS entries,
                        COALESCE(SUM(hits), 0) AS total_hits,
                        COALESCE(SUM(hits * (input_tokens + output_tokens)), 0) AS tokens_saved,
                        COALESCE(SUM(hits * cost_usd), 0.0) AS cost_saved_usd
                    FROM llm_cache
                    """
                ).fetchone()
                size_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
                return {
                    "db_path": str(self.db_path),
                    "entries": int(row["entries"]),
                    "total_hits": int(row["total_hits"]),
                    "tokens_saved": int(row["tokens_saved"]),
                    "cost_saved_usd": round(float(row["cost_saved_usd"]), 4),
                    "size_kb": round(size_bytes / 1024.0, 1),
                    "ttl_hours": round(self.ttl_seconds / 3600.0, 1),
                }
            finally:
                conn.close()

    def clear(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM llm_cache")
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()
