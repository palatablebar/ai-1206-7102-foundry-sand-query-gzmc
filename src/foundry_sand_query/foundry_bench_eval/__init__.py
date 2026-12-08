"""Public facade for zero-division-safe retrieval benchmark evaluation."""

from foundry_sand_query.foundry_bench_eval.contracts import (
    BenchmarkSummary,
    EvalCase,
    EvalCaseResult,
    EvalOutcomeBucket,
)
from foundry_sand_query.foundry_bench_eval.service import FoundryBenchEvalService

__all__ = [
    "BenchmarkSummary",
    "EvalCase",
    "EvalCaseResult",
    "EvalOutcomeBucket",
    "FoundryBenchEvalService",
]
