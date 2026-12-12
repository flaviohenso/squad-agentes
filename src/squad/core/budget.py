"""Controles de FinOps em runtime: tabela de preços fallback e Circuit Breaker thread-safe (`BudgetGuard`)."""
from __future__ import annotations

from dataclasses import dataclass
import os
import threading
from typing import TYPE_CHECKING

from squad.core.llm import LLMError

if TYPE_CHECKING:
    from squad.core.llm import LLMResponse

DEFAULT_WORKFLOW_MAX_TOKENS: int = 1_500_000
DEFAULT_WORKFLOW_MAX_COST_USD: float = 5.0
DEFAULT_AGENT_MAX_TOKENS: int = 300_000
DEFAULT_AGENT_MAX_COST_USD: float = 1.5


class BudgetExceededError(LLMError):
    """Circuit breaker de FinOps acionado antes de uma nova chamada LLM (não retriable)."""

    def __init__(
        self,
        message: str,
        *,
        agent: str = "",
        total_tokens: int = 0,
        max_tokens: int | None = None,
        total_cost_usd: float = 0.0,
        max_cost_usd: float | None = None,
    ):
        super().__init__(message)
        self.agent = agent
        self.total_tokens = total_tokens
        self.max_tokens = max_tokens
        self.total_cost_usd = total_cost_usd
        self.max_cost_usd = max_cost_usd


@dataclass(frozen=True)
class ModelPricing:
    input_per_1m: float
    cache_read_per_1m: float
    output_per_1m: float


# Preços aproximados de referência (USD por 1M tokens) usados apenas quando o provedor não informa `cost_usd`.
_MODEL_PRICING_RULES: tuple[tuple[str, ModelPricing], ...] = (
    ("opus", ModelPricing(15.0, 1.5, 75.0)),
    ("sonnet", ModelPricing(3.0, 0.30, 15.0)),
    ("haiku", ModelPricing(0.80, 0.08, 4.0)),
    ("flash-lite", ModelPricing(0.10, 0.025, 0.40)),
    ("flash_lite", ModelPricing(0.10, 0.025, 0.40)),
    ("flash", ModelPricing(0.30, 0.075, 2.50)),
    ("gemini", ModelPricing(1.25, 0.31, 10.0)),
    ("gpt-4o-mini", ModelPricing(0.15, 0.075, 0.60)),
    ("gpt-4o", ModelPricing(2.50, 1.25, 10.0)),
)

_PROVIDER_DEFAULT_PRICING: dict[str, ModelPricing] = {
    "claude": ModelPricing(3.0, 0.30, 15.0),
    "agy": ModelPricing(1.25, 0.31, 10.0),
}

_FALLBACK_PRICING = ModelPricing(1.25, 0.31, 10.0)


def lookup_model_pricing(model: str, provider: str = "") -> ModelPricing:
    low_model = (model or "").strip().lower()
    for needle, pricing in _MODEL_PRICING_RULES:
        if needle in low_model:
            return pricing
    low_prov = (provider or "").strip().lower()
    return _PROVIDER_DEFAULT_PRICING.get(low_prov, _FALLBACK_PRICING)


def estimate_cost_usd(
    *,
    model: str = "",
    provider: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    thinking_tokens: int = 0,
) -> float:
    """Estima custo em USD quando o provedor retorna `cost_usd == 0.0`.

    Observação: `input_tokens` nos provedores da Squad já inclui `cache_read_tokens`, e `output_tokens`
    já inclui `thinking_tokens`, portanto descontamos apenas `cache_read_tokens` da parcela cheia de input.
    """
    _ = thinking_tokens  # já somado em output_tokens pelos provedores
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    cache_tok = max(0, min(in_tok, int(cache_read_tokens)))
    if in_tok == 0 and out_tok == 0:
        return 0.0
    pricing = lookup_model_pricing(model, provider)
    fresh_in = in_tok - cache_tok
    cost = (
        (fresh_in * pricing.input_per_1m)
        + (cache_tok * pricing.cache_read_per_1m)
        + (out_tok * pricing.output_per_1m)
    ) / 1_000_000.0
    return round(cost, 6)


def _parse_env_int(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_env_float(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def resolve_budget_limits(
    max_tokens: int | None = None,
    max_cost_usd: float | None = None,
    *,
    default_max_tokens: int | None = None,
    default_max_cost_usd: float | None = None,
) -> tuple[int | None, float | None]:
    """Resolve limites efetivos (argumento explícito > env > padrão). Valores <= 0 desativam o limite."""
    raw_tok = max_tokens if max_tokens is not None else _parse_env_int("SQUAD_MAX_TOKENS")
    if raw_tok is None:
        eff_tok = default_max_tokens if (default_max_tokens is not None and default_max_tokens > 0) else None
    else:
        eff_tok = raw_tok if raw_tok > 0 else None

    raw_cost = max_cost_usd if max_cost_usd is not None else _parse_env_float("SQUAD_MAX_COST_USD")
    if raw_cost is None:
        eff_cost = default_max_cost_usd if (default_max_cost_usd is not None and default_max_cost_usd > 0) else None
    else:
        eff_cost = float(raw_cost) if raw_cost > 0 else None

    return eff_tok, eff_cost


class BudgetGuard:
    """Circuit breaker thread-safe de tokens e custo USD compartilhado entre agentes e ondas paralelas."""

    def __init__(
        self,
        *,
        max_tokens: int | None = None,
        max_cost_usd: float | None = None,
    ):
        self.max_tokens = int(max_tokens) if (max_tokens is not None and max_tokens > 0) else None
        self.max_cost_usd = float(max_cost_usd) if (max_cost_usd is not None and max_cost_usd > 0) else None
        self._lock = threading.Lock()
        self.total_tokens: int = 0
        self.total_cost_usd: float = 0.0

    @property
    def enabled(self) -> bool:
        return self.max_tokens is not None or self.max_cost_usd is not None

    def check_before_call(self, agent: str = "") -> None:
        """Verifica se o orçamento já foi excedido antes de disparar uma nova chamada LLM."""
        if not self.enabled:
            return
        with self._lock:
            tok = self.total_tokens
            cost = self.total_cost_usd
        actor = f" (agente '{agent}')" if agent else ""
        if self.max_tokens is not None and tok >= self.max_tokens:
            raise BudgetExceededError(
                f"Circuit breaker FinOps acionado{actor}: consumo atingiu {tok:,} tokens "
                f"(limite: {self.max_tokens:,}). Use `--max-tokens 0` para desativar ou ajuste o teto.",
                agent=agent,
                total_tokens=tok,
                max_tokens=self.max_tokens,
                total_cost_usd=cost,
                max_cost_usd=self.max_cost_usd,
            )
        if self.max_cost_usd is not None and cost >= self.max_cost_usd:
            raise BudgetExceededError(
                f"Circuit breaker FinOps acionado{actor}: custo estimado atingiu USD {cost:.4f} "
                f"(limite: USD {self.max_cost_usd:.2f}). Use `--max-cost-usd 0` para desativar ou ajuste o teto.",
                agent=agent,
                total_tokens=tok,
                max_tokens=self.max_tokens,
                total_cost_usd=cost,
                max_cost_usd=self.max_cost_usd,
            )

    def record(self, resp: "LLMResponse") -> None:
        """Contabiliza tokens e custo de uma resposta LLM concluída (cache hits locais custam 0)."""
        if getattr(resp, "cache_hit_local", False):
            return
        delta_tokens = max(0, int(resp.input_tokens)) + max(0, int(resp.output_tokens))
        delta_cost = max(0.0, float(resp.cost_usd))
        with self._lock:
            self.total_tokens += delta_tokens
            self.total_cost_usd += delta_cost

    def snapshot(self) -> tuple[int, float]:
        with self._lock:
            return self.total_tokens, round(self.total_cost_usd, 6)


def create_budget_guard(
    max_tokens: int | None = None,
    max_cost_usd: float | None = None,
    *,
    default_max_tokens: int | None = None,
    default_max_cost_usd: float | None = None,
) -> BudgetGuard | None:
    eff_tok, eff_cost = resolve_budget_limits(
        max_tokens,
        max_cost_usd,
        default_max_tokens=default_max_tokens,
        default_max_cost_usd=default_max_cost_usd,
    )
    if eff_tok is None and eff_cost is None:
        return None
    return BudgetGuard(max_tokens=eff_tok, max_cost_usd=eff_cost)
