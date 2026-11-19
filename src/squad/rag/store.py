"""Armazenamento do índice (SQLite): símbolos, grafo de dependências, endpoints e busca FTS5."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, hash TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS symbols(
    fqn TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, stereotype TEXT NOT NULL,
    path TEXT NOT NULL, start_line INT, end_line INT, is_test INT NOT NULL DEFAULT 0, package TEXT);
CREATE INDEX IF NOT EXISTS ix_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS ix_symbols_path ON symbols(path);
CREATE TABLE IF NOT EXISTS edges(src_fqn TEXT NOT NULL, dst_name TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_edges_dst ON edges(dst_name);
CREATE INDEX IF NOT EXISTS ix_edges_path ON edges(path);
CREATE TABLE IF NOT EXISTS endpoints(
    http TEXT, path TEXT, handler_fqn TEXT, method_name TEXT, file TEXT, line INT);
CREATE INDEX IF NOT EXISTS ix_endpoints_file ON endpoints(file);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
    terms, title, file UNINDEXED, fqn UNINDEXED, kind UNINDEXED,
    start_line UNINDEXED, end_line UNINDEXED, body UNINDEXED, tokenize='unicode61');
"""

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD = re.compile(r"[A-Za-zÀ-ÿ0-9_]+")


def split_terms(text: str) -> list[str]:
    """Tokeniza código: preserva o identificador inteiro e adiciona partes camelCase/snake_case."""
    out: list[str] = []
    for w in _WORD.findall(text):
        low = w.lower()
        out.append(low)
        parts = [p.lower() for p in _CAMEL.sub(" ", w.replace("_", " ")).split() if p]
        if len(parts) > 1:
            out.extend(parts)
    return out


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path, timeout=30.0)
        self.db.row_factory = sqlite3.Row
        has_schema = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files'"
        ).fetchone()
        if not has_schema:
            self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # ---------- escrita ----------
    def file_hashes(self) -> dict[str, str]:
        return {r["path"]: r["hash"] for r in self.db.execute("SELECT path, hash FROM files")}

    def delete_file(self, path: str) -> None:
        d = self.db
        d.execute("DELETE FROM files WHERE path=?", (path,))
        d.execute("DELETE FROM symbols WHERE path=?", (path,))
        d.execute("DELETE FROM edges WHERE path=?", (path,))
        d.execute("DELETE FROM endpoints WHERE file=?", (path,))
        d.execute("DELETE FROM chunks WHERE file=?", (path,))

    def add_file(self, path: str, digest: str, kind: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?)", (path, digest, kind))

    def add_symbol(self, fqn, name, kind, stereotype, path, start, end, is_test, package) -> None:
        self.db.execute("INSERT OR REPLACE INTO symbols VALUES(?,?,?,?,?,?,?,?,?)",
                        (fqn, name, kind, stereotype, path, start, end, int(is_test), package))

    def add_edge(self, src_fqn: str, dst_name: str, kind: str, path: str) -> None:
        self.db.execute("INSERT INTO edges VALUES(?,?,?,?)", (src_fqn, dst_name, kind, path))

    def add_endpoint(self, http, path, handler_fqn, method_name, file, line) -> None:
        self.db.execute("INSERT INTO endpoints VALUES(?,?,?,?,?,?)", (http, path, handler_fqn, method_name, file, line))

    def add_chunk(self, title: str, body: str, file: str, fqn: str, kind: str, start: int, end: int) -> None:
        terms = " ".join(split_terms(f"{title}\n{body}"))
        self.db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)", (terms, title, file, fqn, kind, start, end, body))

    def commit(self) -> None:
        self.db.commit()

    # ---------- leitura ----------
    def search(self, query: str, k: int = 8, kinds: list[str] | None = None) -> list[sqlite3.Row]:
        terms = list(dict.fromkeys(split_terms(query)))
        if not terms:
            return []
        match = " OR ".join(f'"{t}"' for t in terms)
        sql = ("SELECT title, file, fqn, kind, start_line, end_line, body, bm25(chunks, 1.0, 3.0) AS score "
               "FROM chunks WHERE chunks MATCH ?")
        args: list = [match]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        sql += " ORDER BY score LIMIT ?"
        args.append(k)
        return self.db.execute(sql, args).fetchall()

    def symbols(self, include_tests: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM symbols" + ("" if include_tests else " WHERE is_test=0") + " ORDER BY package, name"
        return self.db.execute(sql).fetchall()

    def endpoints(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM endpoints ORDER BY path, http").fetchall()

    def dependencies(self, name: str) -> list[sqlite3.Row]:
        """O que `name` usa (arestas de saída resolvidas para símbolos do projeto)."""
        return self.db.execute(
            "SELECT DISTINCT e.kind, s.fqn, s.stereotype FROM edges e JOIN symbols s ON s.name=e.dst_name "
            "WHERE e.src_fqn IN (SELECT fqn FROM symbols WHERE name=? OR fqn=?)", (name, name)).fetchall()

    def impact(self, name: str, max_depth: int = 3, include_tests: bool = False) -> list[tuple[int, str, str]]:
        """Quem é afetado por mudanças em `name`: fechamento transitivo reverso. Retorna (profundidade, fqn, stereotype)."""
        seen: dict[str, int] = {}
        target = name.split(".")[-1]
        frontier = [target]
        for depth in range(1, max_depth + 1):
            nxt: list[str] = []
            for dst in frontier:
                rows = self.db.execute(
                    "SELECT DISTINCT s.fqn, s.name, s.stereotype, s.is_test FROM edges e "
                    "JOIN symbols s ON s.fqn=e.src_fqn WHERE e.dst_name=?", (dst,)).fetchall()
                for r in rows:
                    if r["fqn"] in seen or r["name"] == target:
                        continue
                    if r["is_test"] and not include_tests:
                        continue
                    seen[r["fqn"]] = depth
                    nxt.append(r["name"])
            frontier = nxt
        stereo = {r["fqn"]: r["stereotype"] for r in self.db.execute("SELECT fqn, stereotype FROM symbols")}
        return sorted(((d, f, stereo.get(f, "")) for f, d in seen.items()))
