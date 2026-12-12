"""Configuração declarativa de um agente: agent.yaml + rules.md + skills (biblioteca compartilhada e locais).

Skills seguem o formato SKILL.md (frontmatter `name`/`description` + corpo markdown), o mesmo usado
pelo Antigravity/Claude, então podem ser importadas direto (`squad skills import <pasta>`).

Modos de carga (controlam o custo de tokens):
- `always`  : o corpo entra sempre no prompt do agente;
- `trigger` : o corpo entra só se alguma palavra de `triggers` aparecer na entrada;
- `index`   : só nome + descrição entram no prompt (o corpo não é carregado).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[3]
VALID_MODES = ("always", "trigger", "index")
DEFAULT_DOMAIN_CONTEXT = "uma squad de desenvolvimento de APIs Java 21 / Spring Boot 4"


def skills_library_dir() -> Path:
    """Biblioteca compartilhada de skills (sobrescrevível via SQUAD_SKILLS_DIR)."""
    return Path(os.environ.get("SQUAD_SKILLS_DIR") or PROJECT_ROOT / "skills")


class Skill(BaseModel):
    name: str
    description: str
    body: str
    mode: str = "index"
    triggers: list[str] = Field(default_factory=list)
    source: str = ""  # arquivo de origem (diagnóstico)

    @property
    def always(self) -> bool:  # compatibilidade
        return self.mode == "always"

    def is_active_for(self, text: str) -> bool:
        if self.mode == "always":
            return True
        if self.mode == "trigger":
            low = text.lower()
            for t in self.triggers:
                tok = t.strip().lower()
                if not tok:
                    continue
                if re.search(rf"(?<!\w){re.escape(tok)}", low):
                    return True
            return False
        return False


class AgentConfig(BaseModel):
    name: str
    role: str
    description: str = ""
    domain_context: str = DEFAULT_DOMAIN_CONTEXT
    tier: str = "balanced"  # fast | balanced | reasoning
    readiness_tier: str = "fast"  # tier usado em readiness/present
    model: str | None = None  # override explícito de modelo da execução principal
    effort: str | None = None  # override explícito de esforço da execução principal
    readiness_model: str | None = None  # modelo barato para o readiness check
    readiness_effort: str | None = None  # esforço para readiness/present
    escalate_tier_on_retry: bool = False  # eleva tier na retentativa final se falhar
    llm_readiness: bool = True  # se False, pula chamada LLM de DoR (mantém validação Pydantic)
    require_approval: bool = True
    max_retries: int = 1  # retentativas de validação de saída
    readiness_checklist: list[str] = Field(default_factory=list)  # Definition of Ready
    definition_of_done: list[str] = Field(default_factory=list)
    rules: str = ""
    skills: list[Skill] = Field(default_factory=list)


def _load_frontmatter(fm: str) -> dict:
    """YAML do frontmatter; tolera descrições com ':' sem aspas (comuns em skills escritas à mão)."""
    try:
        return yaml.safe_load(fm) or {}
    except yaml.YAMLError:
        meta: dict = {}
        for line in fm.strip().splitlines():
            if ":" in line and not line.lstrip().startswith("#"):
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip().strip("\"'")
        return meta


def parse_skill_file(path: Path) -> Skill:
    """Lê um SKILL.md (ou .md solto) e extrai frontmatter + corpo."""
    text = path.read_text(encoding="utf-8")
    meta: dict = {}
    body = text
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        meta = _load_frontmatter(fm)
    triggers = list(meta.get("triggers", []) or [])
    mode = meta.get("mode") or ("always" if meta.get("always") else ("trigger" if triggers else "index"))
    default_name = path.parent.name if path.name == "SKILL.md" else path.stem
    return Skill(
        name=str(meta.get("name", default_name)),
        description=str(meta.get("description", "")).strip(),
        mode=mode,
        triggers=triggers,
        body=body.strip(),
        source=str(path),
    )


def find_library_skill(name: str, library: Path | None = None) -> Path:
    lib = library or skills_library_dir()
    for candidate in (lib / name / "SKILL.md", lib / f"{name}.md"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Skill '{name}' não encontrada em {lib}. Use `squad skills list` / `squad skills import`.")


def list_library_skills(library: Path | None = None) -> list[Skill]:
    lib = library or skills_library_dir()
    if not lib.is_dir():
        return []
    paths = sorted(lib.glob("*/SKILL.md")) + sorted(lib.glob("*.md"))
    return [parse_skill_file(p) for p in paths]


def _resolve_ref(ref: str | dict, library: Path | None) -> Skill:
    spec = {"name": ref} if isinstance(ref, str) else dict(ref)
    skill = parse_skill_file(find_library_skill(spec["name"], library))
    if "mode" in spec:  # o agent.yaml tem precedência sobre o frontmatter
        skill.mode = spec["mode"]
    if "triggers" in spec:
        skill.triggers = list(spec["triggers"])
    if skill.mode not in VALID_MODES:
        raise ValueError(f"Modo inválido '{skill.mode}' para a skill '{skill.name}'. Use: {VALID_MODES}")
    return skill


def load_agent_config(agent_dir: str | Path, library: Path | None = None) -> AgentConfig:
    d = Path(agent_dir)
    data = yaml.safe_load((d / "agent.yaml").read_text(encoding="utf-8")) or {}
    refs = data.pop("skills", []) or []  # skills da biblioteca compartilhada
    rules_file = d / "rules.md"
    data["rules"] = rules_file.read_text(encoding="utf-8").strip() if rules_file.exists() else ""
    skills = [_resolve_ref(r, library) for r in refs]
    local = d / "skills"  # skills exclusivas deste agente
    if local.is_dir():
        have = {s.name for s in skills}
        skills += [s for s in (parse_skill_file(p) for p in sorted(local.glob("*.md"))) if s.name not in have]
    data["skills"] = skills
    if not data.get("domain_context"):
        env_domain = os.environ.get("SQUAD_DOMAIN_CONTEXT", "").strip()
        if env_domain:
            data["domain_context"] = env_domain
    return AgentConfig(**data)
