"""Data contracts for MRR, NDCG@k, Recall@k, and empty-relevant bucket classification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class EvalOutcomeBucket(str, Enum):
    """Explicit evaluation bucket preventing empty-denominator ZeroDivisionError."""

    SCORED = "SCORED"
    EMPTY_RELEVANT_SET = "EMPTY_RELEVANT_SET"
    EMPTY_PREDICTIONS = "EMPTY_PREDICTIONS"
    ALL_NEGATIVE_BUCKET = "ALL_NEGATIVE_BUCKET"


@dataclass(frozen=True)
class EvalCase:
    """Single query evaluation case with predicted SKUs and ground-truth relevant SKUs."""

    case_id: str
    query: str
    predictions: tuple[str, ...]
    relevant_ids: tuple[str, ...]


@dataclass(frozen=True)
class EvalCaseResult:
    """Per-case retrieval quality metrics and explicit bucket tag."""

    case_id: str
    bucket: EvalOutcomeBucket
    mrr: float
    ndcg_at_k: float
    recall_at_k: float
    precision_at_k: float
    first_hit_rank: int | None
    hit_count: int
    relevant_count: int

    def to_dict(self) -> dict[str, object]:
        """Serialize single case evaluation result."""
        return {
            "case_id": self.case_id,
            "bucket": self.bucket.value,
            "mrr": round(self.mrr, 6),
            "ndcg_at_k": round(self.ndcg_at_k, 6),
            "recall_at_k": round(self.recall_at_k, 6),
            "precision_at_k": round(self.precision_at_k, 6),
            "first_hit_rank": self.first_hit_rank,
            "hit_count": self.hit_count,
            "relevant_count": self.relevant_count,
        }


@dataclass(frozen=True)
class BenchmarkSummary:
    """Aggregated offline benchmark metrics and edge-bucket counts."""

    k: int
    total_cases: int
    evaluable_cases: int
    scored_count: int
    empty_relevant_count: int
    empty_predictions_count: int
    all_negative_count: int
    mean_mrr: float
    mean_ndcg_at_k: float
    mean_recall_at_k: float
    mean_precision_at_k: float
    case_results: tuple[EvalCaseResult, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize aggregated benchmark report."""
        return {
            "k": self.k,
            "total_cases": self.total_cases,
            "evaluable_cases": self.evaluable_cases,
            "bucket_counts": {
                "SCORED": self.scored_count,
                "EMPTY_RELEVANT_SET": self.empty_relevant_count,
                "EMPTY_PREDICTIONS": self.empty_predictions_count,
                "ALL_NEGATIVE_BUCKET": self.all_negative_count,
            },
            "mean_mrr": round(self.mean_mrr, 6),
            "mean_ndcg_at_k": round(self.mean_ndcg_at_k, 6),
            "mean_recall_at_k": round(self.mean_recall_at_k, 6),
            "mean_precision_at_k": round(self.mean_precision_at_k, 6),
            "cases": [c.to_dict() for c in self.case_results],
        }
