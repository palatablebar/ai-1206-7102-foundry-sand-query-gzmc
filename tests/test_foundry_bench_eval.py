"""Unit tests for foundry_bench_eval retrieval metrics and empty-set safety."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from foundry_sand_query.foundry_bench_eval import (
    EvalCase,
    EvalOutcomeBucket,
    FoundryBenchEvalService,
)


class TestFoundryBenchEval(unittest.TestCase):
    """Test cases for MRR, NDCG@k, Recall@k, and empty relevant/prediction buckets."""

    def setUp(self) -> None:
        self.evaluator = FoundryBenchEvalService()

    def test_empty_relevant_set_is_bucketed_without_zero_division(self) -> None:
        case = EvalCase(
            case_id="EMPTY-REL",
            query="未标注查询",
            predictions=("FS-CER-50100-LN",),
            relevant_ids=(),
        )
        res = self.evaluator.evaluate_case(case, k=5)
        self.assertEqual(res.bucket, EvalOutcomeBucket.EMPTY_RELEVANT_SET)
        self.assertEqual(res.mrr, 0.0)
        self.assertEqual(res.ndcg_at_k, 0.0)
        self.assertEqual(res.recall_at_k, 0.0)

    def test_empty_predictions_is_classified_as_empty_predictions_bucket(self) -> None:
        case = EvalCase(
            case_id="EMPTY-PRED",
            query="域外拒识查询",
            predictions=(),
            relevant_ids=("FS-CER-50100-LN",),
        )
        res = self.evaluator.evaluate_case(case, k=5)
        self.assertEqual(res.bucket, EvalOutcomeBucket.EMPTY_PREDICTIONS)
        self.assertEqual(res.mrr, 0.0)
        self.assertEqual(res.recall_at_k, 0.0)

    def test_all_miss_predictions_classified_as_all_negative_bucket(self) -> None:
        case = EvalCase(
            case_id="ALL-NEG",
            query="高锰钢耐火砂",
            predictions=("FS-QTZ-50100-STD", "FS-REC-4070-ECO"),
            relevant_ids=("FS-CHR-4070-HT",),
        )
        res = self.evaluator.evaluate_case(case, k=5)
        self.assertEqual(res.bucket, EvalOutcomeBucket.ALL_NEGATIVE_BUCKET)
        self.assertIsNone(res.first_hit_rank)
        self.assertEqual(res.hit_count, 0)

    def test_exact_mrr_ndcg_and_recall_calculation_for_ranked_hits(self) -> None:
        case = EvalCase(
            case_id="RANKED-HIT",
            query="50/100目宝珠砂",
            predictions=("FS-QTZ-50100-STD", "FS-CER-50100-LN", "FS-CHR-4070-HT"),
            relevant_ids=("FS-CER-50100-LN", "FS-CHR-4070-HT"),
        )
        res = self.evaluator.evaluate_case(case, k=3)
        self.assertEqual(res.bucket, EvalOutcomeBucket.SCORED)
        self.assertEqual(res.first_hit_rank, 2)
        self.assertAlmostEqual(res.mrr, 0.5, places=6)
        self.assertAlmostEqual(res.recall_at_k, 1.0, places=6)
        self.assertGreater(res.ndcg_at_k, 0.6)
        self.assertLess(res.ndcg_at_k, 0.8)

    def test_duplicate_predictions_do_not_inflate_recall_or_ndcg(self) -> None:
        case = EvalCase(
            case_id="DUP-PRED",
            query="宝珠砂",
            predictions=("FS-CER-50100-LN", "FS-CER-50100-LN", "FS-CER-50100-LN"),
            relevant_ids=("FS-CER-50100-LN", "FS-CHR-4070-HT"),
        )
        res = self.evaluator.evaluate_case(case, k=3)
        self.assertEqual(res.hit_count, 1)
        self.assertAlmostEqual(res.recall_at_k, 0.5, places=6)

    def test_batch_summary_counts_all_four_buckets_on_sample_eval_cases(self) -> None:
        root = Path(__file__).resolve().parents[1]
        raw_cases = json.loads((root / "sample_data" / "sand_eval_cases.json").read_text(encoding="utf-8"))
        cases = self.evaluator.parse_cases(raw_cases)
        summary = self.evaluator.evaluate_batch(cases, k=5)
        self.assertEqual(summary.total_cases, 5)
        self.assertEqual(summary.scored_count, 2)
        self.assertEqual(summary.empty_relevant_count, 1)
        self.assertEqual(summary.empty_predictions_count, 1)
        self.assertEqual(summary.all_negative_count, 1)
        self.assertEqual(summary.evaluable_cases, 4)

    def test_all_empty_relevant_batch_and_invalid_k_handling(self) -> None:
        summary = self.evaluator.evaluate_batch(
            [EvalCase("E1", "q", ("A",), ())],
            k=3,
        )
        self.assertEqual(summary.evaluable_cases, 0)
        self.assertEqual(summary.mean_mrr, 0.0)
        with self.assertRaises(ValueError):
            self.evaluator.evaluate_batch([], k=0)


if __name__ == "__main__":
    unittest.main()
