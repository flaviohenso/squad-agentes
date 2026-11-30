"""Roteamento declarativo de modelos e nível de esforço (effort) por papel, etapa e perfil."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

Tier = Literal["fast", "balanced", "reasoning"]
ProfileName = Literal["eco", "balanced", "quality"]
StageName = Literal["execute", "readiness", "present", "review", "retry"]

VALID_TIERS: tuple[Tier, ...] = ("fast", "balanced", "reasoning")
VALID_PROFILES: tuple[ProfileName, ...] = ("eco", "balanced", "quality")

DEFAULT_PROVIDER_TIERS: dict[str, dict[Tier, dict[str, str | None]]] = {
    "agy": {
        "fast": {"model": "", "effort": "low"},
        "balanced": {"model": "", "effort": "low"},
        "reasoning": {"model": "", "effort": "medium"},
    },
    "claude": {
        "fast": {"model": "haiku", "effort": "low"},
        "balanced": {"model": "sonnet", "effort": "medium"},
        "reasoning": {"model": "opus", "effort": "high"},
    },
}

DEFAULT_MODELS_YAML_TEMPLATE = """# Configuração de roteamento de modelos e esforço por tier/papel do `squad`.
# Arquivo padrão: ~/.squad/models.yaml (sobrescrevível via SQUAD_MODELS_CONFIG).
#
# No `agy`, deixe `model: ""` para usar o modelo padrão da sua sessão diferenciando
# apenas o `--effort` (calibrado em low/low/medium; use `--profile quality` para `high`),
# ou informe nomes exatos retornados por `agy models` (ex.: Flash para fast/balanced).
# No `claude`, aliases oficiais estáveis (`haiku`, `sonnet`, `opus`) já vêm prontos.

default_profile: balanced  # eco | balanced | quality

providers:
  agy:
    fast:
      model: ""
      effort: low
    balanced:
      model: ""
      effort: low
    reasoning:
      model: ""
      effort: medium
  claude:
    fast:
      model: haiku
      effort: low
    balanced:
      model: sonnet
      effort: medium
    reasoning:
      model: opus
      effort: high

# Overrides opcionais por papel específico (ex.: po-refiner, tech-lead, dev, qa-explorer, qa-tester, po-acceptor)
roles: {}
"""


class TierSpec(BaseModel):
    model: str = ""
    effort: str | None = None


class RoleOverride(BaseModel):
    tier: Tier | None = None
    model: str | None = None
    effort: str | None = None


class ModelsConfig(BaseModel):
    default_profile: ProfileName = "balanced"
    providers: dict[str, dict[str, TierSpec]] = Field(default_factory=dict)
    roles: dict[str, RoleOverride] = Field(default_factory=dict)


class ResolvedRoute(BaseModel):
    role: str
    stage: str
    provider: str
    tier: Tier
    model: str | None = None
    effort: str | None = None
    source: str = "default"


def models_config_path() -> Path:
    custom = os.environ.get("SQUAD_MODELS_CONFIG")
    return Path(custom) if custom else Path.home() / ".squad" / "models.yaml"


def load_models_config(cfg_path: Path | None = None) -> ModelsConfig:
    path = cfg_path or models_config_path()
    if not path.is_file():
        return ModelsConfig()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict):
            return ModelsConfig.model_validate(raw)
    except Exception:
        pass
    return ModelsConfig()


def save_default_models_config(cfg_path: Path | None = None, *, overwrite: bool = False) -> Path:
    from squad.core.security import restrict_file_permissions

    path = cfg_path or models_config_path()
    if path.exists() and not overwrite:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    restrict_file_permissions(path.parent, is_dir=True)
    path.write_text(DEFAULT_MODELS_YAML_TEMPLATE, encoding="utf-8")
    restrict_file_permissions(path, is_dir=False)
    return path


def _normalize_tier(raw: str | None, fallback: Tier = "balanced") -> Tier:
    val = (raw or "").strip().lower()
    if val in VALID_TIERS:
        return val  # type: ignore[return-value]
    return fallback


def _escalate_tier(tier: Tier) -> Tier:
    if tier == "fast":
        return "balanced"
    return "reasoning"


def _apply_profile(tier: Tier, effort: str | None, profile: ProfileName, stage: StageName) -> tuple[Tier, str | None]:
    if profile == "eco":
        eff_tier: Tier = "fast" if tier in ("fast", "balanced") else "balanced"
        return eff_tier, "low"
    if profile == "quality":
        if stage in ("readiness", "present"):
            return tier, effort
        eff_tier = "reasoning" if tier in ("balanced", "reasoning") else "balanced"
        eff = effort if effort in ("high", "xhigh", "max") else "high"
        return eff_tier, eff
    return tier, effort


def _canonical_role_key(role: str) -> str:
    low = (role or "").strip().lower()
    if low.startswith("dev-") or low == "dev":
        return "dev"
    if low == "po":
        return "po-refiner"
    return low


class ModelRouter:
    """Resolve `(model, effort)` por papel, estágio e perfil respeitando precedência clara."""

    def __init__(
        self,
        provider_name: str,
        cfg: ModelsConfig | None = None,
        *,
        profile: str | None = None,
        cli_model: str | None = None,
        cli_effort: str | None = None,
    ):
        self.provider_name = (provider_name or "agy").strip().lower()
        self.cfg = cfg or load_models_config()
        raw_profile = (profile or os.environ.get("SQUAD_PROFILE") or self.cfg.default_profile or "balanced").strip().lower()
        if raw_profile not in VALID_PROFILES:
            raise ValueError(f"Perfil de roteamento inválido: '{raw_profile}'. Use: {', '.join(VALID_PROFILES)}.")
        self.profile: ProfileName = raw_profile  # type: ignore[assignment]
        self.cli_model = (cli_model or "").strip() or None
        self.cli_effort = (cli_effort or "").strip().lower() or None

    def _provider_tier_spec(self, tier: Tier) -> tuple[str | None, str | None, str]:
        prov_map = self.cfg.providers.get(self.provider_name) or {}
        if tier in prov_map:
            spec = prov_map[tier]
            return (spec.model.strip() or None), (spec.effort.strip().lower() if spec.effort else None), "models.yaml"
        defaults = DEFAULT_PROVIDER_TIERS.get(self.provider_name, DEFAULT_PROVIDER_TIERS["agy"])
        d = defaults.get(tier, defaults["balanced"])
        m = (d.get("model") or "").strip() or None
        e = (d.get("effort") or "").strip().lower() or None
        return m, e, "default"

    def resolve(
        self,
        role: str,
        *,
        stage: StageName = "execute",
        default_tier: str = "balanced",
        agent_model: str | None = None,
        agent_effort: str | None = None,
        escalate_on_retry: bool = False,
    ) -> ResolvedRoute:
        role_key = _canonical_role_key(role)
        base_tier = _normalize_tier(default_tier, "balanced")
        if stage in ("readiness", "present"):
            base_tier = _normalize_tier(default_tier, "fast")
        elif stage == "review":
            base_tier = "reasoning"
        elif stage == "retry" and escalate_on_retry:
            base_tier = _escalate_tier(base_tier)

        role_ov = self.cfg.roles.get(role_key) or self.cfg.roles.get(role)
        if role_ov is not None and role_ov.tier is not None and stage not in ("readiness", "present"):
            base_tier = _escalate_tier(role_ov.tier) if (stage == "retry" and escalate_on_retry) else role_ov.tier

        # 1. Perfil ajusta tier/effort antes de resolver modelo do provedor
        eff_tier, prof_effort = _apply_profile(base_tier, None, self.profile, stage)
        tier_model, tier_effort, source = self._provider_tier_spec(eff_tier)
        if self.profile != "balanced":
            source = f"{source}+profile:{self.profile}"

        resolved_model: str | None = tier_model
        resolved_effort: str | None = prof_effort or tier_effort

        # 2. Override do agent.yaml (quando definido explicitamente)
        if agent_model and agent_model.strip():
            resolved_model = agent_model.strip()
            source = "agent.yaml"
        if agent_effort and agent_effort.strip():
            resolved_effort = agent_effort.strip().lower()

        # 3. Override cirúrgico por papel em ~/.squad/models.yaml
        if role_ov is not None and stage not in ("readiness", "present"):
            if role_ov.model is not None and role_ov.model.strip():
                resolved_model = role_ov.model.strip()
                source = "models.yaml:role"
            if role_ov.effort is not None and role_ov.effort.strip():
                resolved_effort = role_ov.effort.strip().lower()
                if source == "default":
                    source = "models.yaml:role"

        # 4. Flags explícitas da CLI têm precedência máxima
        if self.cli_model:
            resolved_model = self.cli_model
            source = "cli:--model"
        if self.cli_effort:
            resolved_effort = self.cli_effort
            if source == "default":
                source = "cli:--effort"

        return ResolvedRoute(
            role=role_key,
            stage=stage,
            provider=self.provider_name,
            tier=eff_tier,
            model=resolved_model,
            effort=resolved_effort,
            source=source,
        )

    def describe_matrix(self, configs: list[Any]) -> list[ResolvedRoute]:
        rows: list[ResolvedRoute] = []
        for cfg in configs:
            rows.append(
                self.resolve(
                    cfg.name,
                    stage="execute",
                    default_tier=getattr(cfg, "tier", "balanced"),
                    agent_model=getattr(cfg, "model", None),
                    agent_effort=getattr(cfg, "effort", None),
                )
            )
            if getattr(cfg, "llm_readiness", True) and getattr(cfg, "readiness_checklist", None):
                rows.append(
                    self.resolve(
                        cfg.name,
                        stage="readiness",
                        default_tier=getattr(cfg, "readiness_tier", "fast"),
                        agent_model=getattr(cfg, "readiness_model", None),
                        agent_effort=getattr(cfg, "readiness_effort", None),
                    )
                )
            if getattr(cfg, "escalate_tier_on_retry", False):
                rows.append(
                    self.resolve(
                        cfg.name,
                        stage="retry",
                        default_tier=getattr(cfg, "tier", "balanced"),
                        agent_model=getattr(cfg, "model", None),
                        agent_effort=getattr(cfg, "effort", None),
                        escalate_on_retry=True,
                    )
                )
        return rows
