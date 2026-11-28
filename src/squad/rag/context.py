"""Montagem de contexto RAG com orçamento: perfil + mapa + trechos relevantes + impacto (determinístico)."""
from __future__ import annotations

from pathlib import Path

from .curator import read_knowledge_summary
from .indexer import db_path_for, index_repo
from .repomap import build_profile, build_repo_map
from .store import Store


def build_context(repo: str | Path, query: str, *, max_chars: int = 12000, k: int = 6,
                  map_chars: int = 4000, snippet_chars: int = 700, include_tests: bool = False) -> str:
    """Contexto em 2 estágios, dentro de `max_chars`:
    1. visão geral barata (perfil + memória aprendida + mapa); 2. só os trechos e o impacto do que a consulta tocar."""
    repo = Path(repo).resolve()
    if not db_path_for(repo).exists():
        index_repo(repo)
    store = Store(db_path_for(repo))
    try:
        mem_hits = store.search(query, k=2, kinds=["memory"])
        effective_k = max(2, k // 2) if mem_hits else k
        hits = [r for r in store.search(query, effective_k * 2) if not r["kind"].startswith("test_") and r["kind"] != "memory"][:effective_k]
        parts = ["### Perfil do projeto\n" + build_profile(repo).strip()]
        kb = read_knowledge_summary(repo, max_chars=2000)
        if kb:
            parts.append("### Aprendizado de demandas anteriores (L2/L4/L5)\n" + kb)
        if mem_hits:
            extra_mem = [f"- **{r['title']}**: {r['body']}" for r in mem_hits if not kb or r["fqn"] not in kb]
            if extra_mem:
                parts.append("### Memórias relevantes de demandas anteriores\n" + "\n".join(extra_mem))
        parts.append("### Mapa do repositório\n" + build_repo_map(repo, map_chars))
        if hits:
            snippets = []
            for r in hits:
                body = r["body"] if len(r["body"]) <= snippet_chars else r["body"][:snippet_chars] + "\n..."
                snippets.append(f"// {r['file']}:{r['start_line']}-{r['end_line']} ({r['title']})\n{body}")
            parts.append("### Trechos relevantes\n" + "\n\n".join(snippets))
            classes = list(dict.fromkeys(r["fqn"].split("#")[0].rsplit(".", 1)[-1] for r in hits
                                         if r["kind"] in ("type", "method")))[:3]
            impact_lines = []
            for c in classes:
                affected = store.impact(c, max_depth=2, include_tests=include_tests)
                if affected:
                    impact_lines.append(f"- Mudar `{c}` afeta: " + ", ".join(
                        f"{fqn.rsplit('.', 1)[-1]}[{st}](nível {d})" for d, fqn, st in affected))
            if impact_lines:
                parts.append("### Impacto (grafo de dependências)\n" + "\n".join(impact_lines))
    finally:
        store.close()
    text = "\n\n".join(parts)
    return text if len(text) <= max_chars else text[:max_chars].rsplit("\n", 1)[0] + "\n... (contexto truncado)"
