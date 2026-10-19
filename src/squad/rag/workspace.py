"""Catálogo híbrido de projetos (Workspace Registry + Auto-Discovery p/ multi-repo e monorepo)
e Roteador de Demandas (identifica quais APIs são impactadas por uma demanda sem precisar de `--repo`).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from pydantic import BaseModel, Field

from squad.core.config import PROJECT_ROOT
from squad.models import Demand
from squad.rag.indexer import SKIP_DIRS, db_path_for, index_repo
from squad.rag.repomap import write_profile
from squad.rag.store import Store, split_terms


class ProjectEntry(BaseModel):
    name: str
    path: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    endpoints: list[str] = Field(default_factory=list)
    enabled: bool = True


class WorkspaceCatalog(BaseModel):
    projects: list[ProjectEntry] = Field(default_factory=list)


class ProjectMatch(BaseModel):
    name: str
    path: str
    score: float
    reasons: list[str]


def workspace_file_path() -> Path:
    custom = os.environ.get("SQUAD_WORKSPACE_FILE")
    return Path(custom) if custom else PROJECT_ROOT / ".squad" / "workspace.json"


def load_workspace(ws_file: Path | None = None) -> WorkspaceCatalog:
    p = ws_file or workspace_file_path()
    if not p.exists():
        return WorkspaceCatalog()
    return WorkspaceCatalog.model_validate_json(p.read_text(encoding="utf-8"))


def save_workspace(catalog: WorkspaceCatalog, ws_file: Path | None = None) -> Path:
    p = ws_file or workspace_file_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(catalog.model_dump_json(indent=2), encoding="utf-8")
    return p


def is_api_project_dir(path: Path) -> bool:
    """Identifica se um diretório é um projeto/módulo de API Java (Maven ou Gradle com src/main/java)."""
    has_build = any((path / f).is_file() for f in ("pom.xml", "build.gradle", "build.gradle.kts"))
    return has_build and (path / "src" / "main" / "java").is_dir()


def discover_project_dirs(root: Path) -> list[Path]:
    """Varre recursivamente um diretório raiz (suporta vários repositórios ou submódulos de monorepo)."""
    root = root.resolve()
    if is_api_project_dir(root):
        return [root]
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_dir():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIRS or part == "src" for part in rel_parts):
            continue
        if is_api_project_dir(p):
            found.append(p)
    return found


def build_project_entry(repo: Path, tags: list[str] | None = None) -> ProjectEntry:
    repo = repo.resolve()
    index_repo(repo)
    write_profile(repo)
    store = Store(db_path_for(repo))
    try:
        syms = store.symbols()
        eps = store.endpoints()
    finally:
        store.close()

    entities = sorted({s["name"] for s in syms if s["stereotype"] in ("entity", "record", "controller", "service")})
    endpoints = sorted({f"{e['http']} {e['path']}" for e in eps})
    desc = _extract_pom_description(repo)
    auto_tags = set(tags or [])
    auto_tags.add(repo.name.lower())
    for e in eps:
        for seg in e["path"].strip("/").split("/"):
            if seg and not seg.startswith("{") and not re.fullmatch(r"v\d+", seg):
                auto_tags.add(seg.lower())
    return ProjectEntry(
        name=repo.name,
        path=str(repo),
        description=desc,
        tags=sorted(auto_tags),
        entities=entities,
        endpoints=endpoints,
        enabled=True,
    )


def _extract_pom_description(repo: Path) -> str:
    pom = repo / "pom.xml"
    if not pom.exists():
        return ""
    text = pom.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"<description>(.*?)</description>", text, re.DOTALL)
    return m.group(1).strip() if m else ""


def register_project(
    repo: str | Path,
    tags: list[str] | None = None,
    ws_file: Path | None = None,
) -> ProjectEntry:
    repo_path = Path(repo).resolve()
    if not is_api_project_dir(repo_path):
        raise ValueError(f"Diretório '{repo_path}' não parece ser um projeto Java/Maven/Gradle (sem pom.xml + src/main/java)")
    entry = build_project_entry(repo_path, tags=tags)
    cat = load_workspace(ws_file)
    cat.projects = [p for p in cat.projects if p.name != entry.name and p.path != entry.path]
    cat.projects.append(entry)
    cat.projects.sort(key=lambda x: x.name)
    save_workspace(cat, ws_file)
    return entry


def scan_and_register(root: str | Path, ws_file: Path | None = None) -> list[ProjectEntry]:
    dirs = discover_project_dirs(Path(root))
    entries: list[ProjectEntry] = []
    for d in dirs:
        entries.append(register_project(d, ws_file=ws_file))
    return entries


def remove_project(name_or_path: str, ws_file: Path | None = None) -> bool:
    cat = load_workspace(ws_file)
    before = len(cat.projects)
    resolved = str(Path(name_or_path).resolve()) if Path(name_or_path).exists() else name_or_path
    cat.projects = [p for p in cat.projects if p.name != name_or_path and p.path != resolved]
    save_workspace(cat, ws_file)
    return len(cat.projects) < before


# ---------------- Roteamento Automático de Demandas ----------------
def route_demand(
    demand: Demand,
    ws_file: Path | None = None,
    auto_scan_dir: Path | None = None,
    min_score: float = 2.0,
) -> list[ProjectMatch]:
    """Identifica quais projetos do Workspace são afetados pela demanda (determinístico, 0 tokens LLM)."""
    cat = load_workspace(ws_file)
    enabled = [p for p in cat.projects if p.enabled and Path(p.path).exists()]
    if not enabled:
        fallback = auto_scan_dir or (PROJECT_ROOT / "examples")
        if fallback.exists():
            scan_and_register(fallback, ws_file=ws_file)
            cat = load_workspace(ws_file)
            enabled = [p for p in cat.projects if p.enabled and Path(p.path).exists()]

    query_text = " ".join([demand.title, demand.description, *demand.labels, *demand.acceptance_criteria]).lower()
    query_terms = set(split_terms(query_text))
    demand_labels = {lb.lower() for lb in demand.labels}

    matches: list[ProjectMatch] = []
    for proj in enabled:
        score = 0.0
        reasons: list[str] = []

        # 1. Match de labels do Jira com nome/tags do projeto
        label_hits = demand_labels & (set(proj.tags) | {proj.name.lower()})
        if label_hits:
            score += 10.0 * len(label_hits)
            reasons.append(f"label/tag: {', '.join(sorted(label_hits))}")

        # 2. Menção direta ao nome do repositório ou recurso de endpoint
        for tag in proj.tags:
            if len(tag) >= 3 and tag in query_text:
                score += 5.0
                reasons.append(f"recurso/serviço mencionado: '{tag}'")

        # 3. Menção a paths de endpoints da API (ex.: /api/v1/clientes)
        for ep in proj.endpoints:
            _, path = ep.split(" ", 1)
            base_path = path.split("/{")[0]
            if base_path and base_path.lower() in query_text:
                score += 8.0
                reasons.append(f"endpoint mencionado: '{base_path}'")
                break

        # 4. Menção a entidades/classes do domínio
        ent_hits = [ent for ent in proj.entities if ent.lower() in query_terms]
        if ent_hits:
            score += 3.0 * len(ent_hits)
            reasons.append(f"símbolos/entidades: {', '.join(ent_hits[:4])}")

        # 5. Busca BM25 no índice RAG do projeto
        db_file = db_path_for(Path(proj.path))
        if db_file.exists():
            store = Store(db_file)
            try:
                hits = store.search(f"{demand.title} {demand.description}", k=3)
                if hits:
                    score += min(4.0, len(hits) * 1.5)
                    reasons.append(f"RAG match: {hits[0]['title']}")
            finally:
                store.close()

        if score >= min_score:
            matches.append(ProjectMatch(name=proj.name, path=proj.path, score=round(score, 2), reasons=reasons))

    matches.sort(key=lambda m: (-m.score, m.name))
    if not matches and len(enabled) == 1:
        only = enabled[0]
        return [ProjectMatch(name=only.name, path=only.path, score=1.0, reasons=["único projeto ativo no workspace"])]

    # Filtra falsos positivos secundários: mantém projetos com score forte (>= 40% do líder ou com label/endpoint explícito)
    if len(matches) > 1:
        top_score = matches[0].score
        matches = [
            m for m in matches
            if m.score >= top_score * 0.4 or any(r.startswith(("label/tag:", "endpoint mencionado:")) for r in m.reasons)
        ]
    return matches
