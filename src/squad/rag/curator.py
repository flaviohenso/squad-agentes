"""Base de aprendizado do repositório (L2: padrões/arquitetura, L4: histórico de demandas, L5: lições/golden examples).

Ao concluir cada demanda aprovada pelo PO, o curador persiste o resumo técnico e os padrões aprendidos em
`<repo>/.squad/KNOWLEDGE_BASE.md` e os indexa no SQLite FTS5 (`kind='memory'`), reduzindo o uso de tokens
de exploração em demandas futuras.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
import re

from squad.core.security import redact_secrets, sanitize_prompt_delimiters
from squad.models import DevOutput, POAcceptance, QAReport, RefinedStory, TechDesign
from squad.rag.indexer import db_path_for, index_repo
from squad.rag.store import Store

KB_FILENAME = "KNOWLEDGE_BASE.md"


@dataclass
class LearnedRecord:
    demand_key: str
    summary: str
    endpoints_touched: list[str]
    components_touched: list[str]
    patterns_established: list[str]
    lessons_learned: list[str]
    golden_snippet: str = ""


def kb_path_for(repo: Path) -> Path:
    return Path(repo).resolve() / ".squad" / KB_FILENAME


def curate_demand_knowledge(
    repo: str | Path,
    story: RefinedStory,
    design: TechDesign,
    dev_outputs: list[DevOutput],
    qa_report: QAReport,
    acceptance: POAcceptance,
) -> LearnedRecord:
    """Extrai fatos estruturados (L2/L4/L5) da demanda concluída e atualiza a base e o índice RAG."""
    repo = Path(repo).resolve()
    endpoints = [f"{ep.method} {ep.path} ({ep.summary})" for ep in design.api_contract]
    components = [f"{c.name} [{c.layer}:{c.change}]" for c in design.components]

    patterns: list[str] = []
    if design.adrs:
        patterns.extend(f"ADR {a.title}: {a.decision}" for a in design.adrs)
    for out in dev_outputs:
        if out.notes:
            patterns.append(out.notes)

    lessons: list[str] = []
    if qa_report.notes:
        lessons.append(f"QA: {qa_report.notes}")
    for b in qa_report.bugs:
        lessons.append(f"Bug evitado/corrigido ({b.severity}): {b.title} -> {b.expected}")

    golden = ""
    for out in dev_outputs:
        for ch in out.changes:
            if ch.path.endswith("Controller.java") or ch.path.endswith("Service.java"):
                golden = f"// Golden Example ({story.demand_key}) - {ch.path}\n" + ch.content[:1200]
                break
        if golden:
            break

    rec = LearnedRecord(
        demand_key=story.demand_key,
        summary=f"{story.summary} — Abordagem: {design.approach}",
        endpoints_touched=endpoints,
        components_touched=components,
        patterns_established=patterns[:4],
        lessons_learned=lessons[:4],
        golden_snippet=golden,
    )
    _append_to_kb(repo, rec, acceptance.release_notes)
    _index_kb_in_store(repo, rec)
    index_repo(repo)
    return rec


def _append_to_kb(repo: Path, rec: LearnedRecord, release_notes: str) -> Path:
    path = kb_path_for(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = "# Knowledge Base & Aprendizado da Squad (L2 / L4 / L5)\n\n"
    existing = path.read_text(encoding="utf-8") if path.exists() else header
    marker = f"## Demanda {rec.demand_key}"

    block = [
        marker,
        f"- **Resumo & Abordagem (L4):** {rec.summary}",
        f"- **Componentes impactados:** {', '.join(rec.components_touched) or 'n/d'}",
    ]
    if rec.endpoints_touched:
        block.append(f"- **Contratos/Endpoints (L3):** {'; '.join(rec.endpoints_touched)}")
    if rec.patterns_established:
        block.append("- **Padrões & Decisões (L2):**\n" + "\n".join(f"  - {p}" for p in rec.patterns_established))
    if rec.lessons_learned:
        block.append("- **Lições Aprendidas / Qualidade (L5):**\n" + "\n".join(f"  - {l}" for l in rec.lessons_learned))
    if release_notes:
        block.append(f"- **Release Notes:** {release_notes.splitlines()[0]}")
    if rec.golden_snippet:
        block.append(f"```java\n{rec.golden_snippet.strip()}\n```")

    block_text = sanitize_prompt_delimiters(redact_secrets("\n".join(block) + "\n\n"))
    if marker in existing:
        before, rest = existing.split(marker, 1)
        next_idx = rest.find("\n## Demanda ")
        after = rest[next_idx + 1 :] if next_idx != -1 else ""
        content = before.rstrip() + "\n\n" + block_text + after.lstrip("\n")
    else:
        content = existing.rstrip() + "\n\n" + block_text
    path.write_text(content, encoding="utf-8")
    return path


def _index_kb_in_store(repo: Path, rec: LearnedRecord) -> None:
    store = Store(db_path_for(repo))
    try:
        vpath = f".squad/memory/{rec.demand_key}.md"
        body = (
            f"Demanda {rec.demand_key}: {rec.summary}\n"
            f"Componentes: {', '.join(rec.components_touched)}\n"
            f"Padrões: {' | '.join(rec.patterns_established)}\n"
            f"Lições: {' | '.join(rec.lessons_learned)}"
        )
        digest = hashlib.sha1(body.encode("utf-8")).hexdigest()
        store.delete_file(vpath)
        store.add_file(vpath, digest, "memory")
        store.add_chunk(
            f"Memória {rec.demand_key}",
            body,
            vpath,
            rec.demand_key,
            "memory",
            1,
            body.count("\n") + 1,
        )
        store.commit()
    finally:
        store.close()


_DEMAND_SECTION_SPLIT_RE = re.compile(r"(?m)(?=^## Demanda )")
_FENCED_CODE_BLOCK_RE = re.compile(r"\n?```[\s\S]*?```\n?", re.MULTILINE)


def _trim_to_line_boundary(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return cut.rstrip()


def read_knowledge_summary(repo: str | Path, max_chars: int = 2500) -> str:
    """Lê os registros mais recentes de `KNOWLEDGE_BASE.md` preservando blocos completos de demanda."""
    path = kb_path_for(Path(repo))
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8").strip()
    if not text or len(text) <= max_chars:
        return text

    parts = [p.strip() for p in _DEMAND_SECTION_SPLIT_RE.split(text) if p.strip()]
    demand_blocks = [p for p in parts if p.startswith("## Demanda ")]
    if not demand_blocks:
        return _trim_to_line_boundary(text, max_chars)

    selected: list[str] = []
    used = 0
    for block in reversed(demand_blocks):
        sep = 2 if selected else 0
        if used + sep + len(block) <= max_chars:
            selected.append(block)
            used += sep + len(block)
        elif selected:
            break
        else:
            compact = _FENCED_CODE_BLOCK_RE.sub("\n", block).strip()
            if len(compact) <= max_chars:
                selected.append(compact)
            else:
                selected.append(_trim_to_line_boundary(compact, max_chars))
            break

    selected.reverse()
    return "\n\n".join(selected)
