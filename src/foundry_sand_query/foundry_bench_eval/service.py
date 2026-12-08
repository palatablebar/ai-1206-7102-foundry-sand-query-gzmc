"""Offline retrieval benchmark evaluator with safe empty-set bucket accounting."""

from __future__ import annotations

import math

from foundry_sand_query.foundry_bench_eval.contracts import (
    BenchmarkSummary,
    EvalCase,
    EvalCaseResult,
    EvalOutcomeBucket,
)


class FoundryBenchEvalService:
    """Computes MRR, NDCG@k, Recall@k, and Precision@k without empty-set division errors."""

    @staticmethod
    def _deduplicate_preserve_order(items: tuple[str, ...]) -> list[str]:
        seen: set[str] = set()
        deduped: list[str] = []
        for item in items:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return deduped

    def evaluate_case(self, case: EvalCase, k: int = 5) -> EvalCaseResult:
        """Score a single query case and classify edge buckets explicitly."""
        if k <= 0:
            raise ValueError("k must be a positive integer")

        rel_set = {rid for rid in case.relevant_ids if rid}
        if not rel_set:
            return EvalCaseResult(
                case_id=case.case_id,
                bucket=EvalOutcomeBucket.EMPTY_RELEVANT_SET,
                mrr=0.0,
                ndcg_at_k=0.0,
                recall_at_k=0.0,
                precision_at_k=0.0,
                first_hit_rank=None,
                hit_count=0,
                relevant_count=0,
            )

        preds = self._deduplicate_preserve_order(case.predictions)[:k]
        if not preds:
            return EvalCaseResult(
                case_id=case.case_id,
                bucket=EvalOutcomeBucket.EMPTY_PREDICTIONS,
                mrr=0.0,
                ndcg_at_k=0.0,
                recall_at_k=0.0,
                precision_at_k=0.0,
                first_hit_rank=None,
                hit_count=0,
                relevant_count=len(rel_set),
            )

        dcg = 0.0
        first_hit_rank: int | None = None
        hit_count = 0
        for rank_idx, pred_id in enumerate(preds, start=1):
            if pred_id in rel_set:
                hit_count += 1
                if first_hit_rank is None:
                    first_hit_rank = rank_idx
                dcg += 1.0 / math.log2(rank_idx + 1)

        if hit_count == 0:
            return EvalCaseResult(
                case_id=case.case_id,
                bucket=EvalOutcomeBucket.ALL_NEGATIVE_BUCKET,
                mrr=0.0,
                ndcg_at_k=0.0,
                recall_at_k=0.0,
                precision_at_k=0.0,
                first_hit_rank=None,
                hit_count=0,
                relevant_count=len(rel_set),
            )

        ideal_hits = min(len(rel_set), k)
        idcg = sum(1.0 / math.log2(rank_idx + 1) for rank_idx in range(1, ideal_hits + 1))
        ndcg = dcg / idcg if idcg > 0.0 else 0.0
        mrr = 1.0 / first_hit_rank if first_hit_rank is not None else 0.0
        recall = hit_count / len(rel_set)
        precision = hit_count / len(preds)

        return EvalCaseResult(
            case_id=case.case_id,
            bucket=EvalOutcomeBucket.SCORED,
            mrr=mrr,
            ndcg_at_k=ndcg,
            recall_at_k=recall,
            precision_at_k=precision,
            first_hit_rank=first_hit_rank,
            hit_count=hit_count,
            relevant_count=len(rel_set),
        )

    def evaluate_batch(
        self,
        cases: list[EvalCase] | tuple[EvalCase, ...],
        k: int = 5,
    ) -> BenchmarkSummary:
        """Evaluate a collection of query cases and summarize metrics safely."""
        if k <= 0:
            raise ValueError("k must be a positive integer")

        results = tuple(self.evaluate_case(c, k=k) for c in cases)
        scored_count = sum(1 for r in results if r.bucket == EvalOutcomeBucket.SCORED)
        empty_rel_count = sum(
            1 for r in results if r.bucket == EvalOutcomeBucket.EMPTY_RELEVANT_SET
        )
        empty_pred_count = sum(
            1 for r in results if r.bucket == EvalOutcomeBucket.EMPTY_PREDICTIONS
        )
        all_neg_count = sum(
            1 for r in results if r.bucket == EvalOutcomeBucket.ALL_NEGATIVE_BUCKET
        )

        # Exclude EMPTY_RELEVANT_SET from positive-label macro averages so empty sets do not dilute or divide by zero.
        evaluable = [
            r for r in results if r.bucket != EvalOutcomeBucket.EMPTY_RELEVANT_SET
        ]
        denom = len(evaluable)
        if denom == 0:
            mean_mrr = 0.0
            mean_ndcg = 0.0
            mean_recall = 0.0
            mean_precision = 0.0
        else:
            mean_mrr = sum(r.mrr for r in evaluable) / denom
            mean_ndcg = sum(r.ndcg_at_k for r in evaluable) / denom
            mean_recall = sum(r.recall_at_k for r in evaluable) / denom
            mean_precision = sum(r.precision_at_k for r in evaluable) / denom

        return BenchmarkSummary(
            k=k,
            total_cases=len(results),
            evaluable_cases=denom,
            scored_count=scored_count,
            empty_relevant_count=empty_rel_count,
            empty_predictions_count=empty_pred_count,
            all_negative_count=all_neg_count,
            mean_mrr=mean_mrr,
            mean_ndcg_at_k=mean_ndcg,
            mean_recall_at_k=mean_recall,
            mean_precision_at_k=mean_precision,
            case_results=results,
        )

    @staticmethod
    def parse_cases(raw_items: list[dict[str, object]]) -> list[EvalCase]:
        """Parse raw JSON evaluation case dictionaries into EvalCase records."""
        parsed: list[EvalCase] = []
        for idx, item in enumerate(raw_items):
            case_id = str(item.get("case_id") or f"CASE-{idx + 1}")
            query = str(item.get("query") or "")
            preds = tuple(str(x) for x in item.get("predictions", ()))
            rels = tuple(str(x) for x in item.get("relevant_ids", ()))
            parsed.append(
                EvalCase(
                    case_id=case_id,
                    query=query,
                    predictions=preds,
                    relevant_ids=rels,
                )
            )
        return parsed
