"""Unit tests for sand_score_cal LogSumExp numerical stability and OOD rejection."""

from __future__ import annotations

import unittest

from foundry_sand_query.sand_score_cal import (
    CalibrationConfig,
    OodStatus,
    SandScoreCalService,
    ScoreCandidate,
)


class TestSandScoreCal(unittest.TestCase):
    """Test cases for shifted LogSumExp stability vs Decimal and energy OOD gating."""

    def setUp(self) -> None:
        self.cal = SandScoreCalService(
            CalibrationConfig(
                temperature=1.25,
                energy_threshold=-1.35,
                min_top_prob=0.28,
                min_domain_coverage=0.15,
            )
        )

    def test_extreme_positive_500_logits_do_not_overflow_and_match_decimal(self) -> None:
        cands = [
            ScoreCandidate("FS-CER-50100-LN", "宝珠砂", 502.5),
            ScoreCandidate("FS-CHR-4070-HT", "铬铁矿砂", 501.0),
            ScoreCandidate("FS-ZIR-70140-HP", "锆英砂", 499.0),
        ]
        res = self.cal.calibrate(cands, domain_coverage=1.0)
        self.assertAlmostEqual(res.probability_sum, 1.0, places=9)
        ok, max_err = self.cal.verify_against_decimal(cands, rel_tol=1e-6)
        self.assertTrue(ok)
        self.assertLess(max_err, 1e-6)

    def test_extreme_negative_500_logits_do_not_underflow_to_zero_division(self) -> None:
        cands = [
            ScoreCandidate("FS-CER-50100-LN", "宝珠砂", -498.0),
            ScoreCandidate("FS-CHR-4070-HT", "铬铁矿砂", -500.0),
            ScoreCandidate("FS-ZIR-70140-HP", "锆英砂", -502.0),
        ]
        res = self.cal.calibrate(cands, domain_coverage=1.0)
        self.assertAlmostEqual(res.probability_sum, 1.0, places=9)
        ok, max_err = self.cal.verify_against_decimal(cands, rel_tol=1e-6)
        self.assertTrue(ok)
        self.assertLess(max_err, 1e-6)

    def test_shift_invariance_holds_across_1000_unit_offset(self) -> None:
        base = [
            ScoreCandidate("A", "Sand A", 2.4),
            ScoreCandidate("B", "Sand B", 1.2),
            ScoreCandidate("C", "Sand C", 0.1),
        ]
        shifted = [ScoreCandidate(c.item_id, c.label, c.raw_logit + 500.0) for c in base]
        res_base = self.cal.calibrate(base, domain_coverage=1.0)
        res_shift = self.cal.calibrate(shifted, domain_coverage=1.0)
        for p1, p2 in zip(res_base.candidates, res_shift.candidates):
            self.assertAlmostEqual(p1.probability, p2.probability, places=9)

    def test_high_free_energy_noise_triggers_ood_rejection(self) -> None:
        flat_low = [
            ScoreCandidate("A", "Sand A", -1.8),
            ScoreCandidate("B", "Sand B", -1.9),
            ScoreCandidate("C", "Sand C", -2.0),
        ]
        res = self.cal.calibrate(flat_low, domain_coverage=0.8)
        self.assertTrue(res.ood_rejected)
        self.assertEqual(res.ood_status, OodStatus.OOD_ENERGY_REJECTED)
        self.assertGreater(res.free_energy, -1.35)

    def test_zero_domain_coverage_triggers_low_domain_signal_rejection(self) -> None:
        cands = [
            ScoreCandidate("A", "Sand A", 3.5),
            ScoreCandidate("B", "Sand B", 1.1),
        ]
        res = self.cal.calibrate(cands, domain_coverage=0.0)
        self.assertTrue(res.ood_rejected)
        self.assertEqual(res.ood_status, OodStatus.OOD_LOW_DOMAIN_SIGNAL)

    def test_empty_candidate_list_returns_empty_ood_state(self) -> None:
        res = self.cal.calibrate([], domain_coverage=1.0)
        self.assertTrue(res.ood_rejected)
        self.assertEqual(res.ood_status, OodStatus.EMPTY_CANDIDATES)
        self.assertEqual(res.probability_sum, 0.0)

    def test_non_finite_or_invalid_temperature_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            CalibrationConfig(temperature=0.0)
        with self.assertRaises(ValueError):
            self.cal.calibrate([ScoreCandidate("A", "Bad", float("nan"))])


if __name__ == "__main__":
    unittest.main()
