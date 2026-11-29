"""Framework de avaliação quantitativa (AI Evals) para a squad multi-agente."""
from .runner import (
    EvalCase,
    EvalCaseResult,
    EvalComparison,
    EvalRunReport,
    EvalSuite,
    compare_eval_reports,
    format_eval_markdown,
    load_eval_suite,
    run_eval_suite,
)

__all__ = [
    "EvalCase",
    "EvalCaseResult",
    "EvalComparison",
    "EvalRunReport",
    "EvalSuite",
    "compare_eval_reports",
    "format_eval_markdown",
    "load_eval_suite",
    "run_eval_suite",
]
