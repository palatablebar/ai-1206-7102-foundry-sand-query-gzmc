"""Unit tests for refractory_policy priority arbitration and safety gating."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from foundry_sand_query.refractory_policy import (
    PolicyRule,
    PolicyVerdict,
    RefractoryPolicyService,
    RuleTier,
    SandCandidateSpec,
)


class TestRefractoryPolicy(unittest.TestCase):
    """Test cases for order-independent tier arbitration and high-temp silica sand blocking."""

    def setUp(self) -> None:
        root = Path(__file__).resolve().parents[1]
        rules_data = json.loads((root / "configs" / "foundry_rules.json").read_text(encoding="utf-8"))
        catalog_data = json.loads((root / "configs" / "sand_catalog_seed.json").read_text(encoding="utf-8"))
        self.raw_rules = rules_data["policy_rules"]
        self.catalog = [
            SandCandidateSpec(
                sku=s["sku"],
                name=s["name"],
                sand_base=s["sand_base"],
                refractoriness_c=s["refractoriness_c"],
                resin_traits=tuple(s["resin_traits"]),
                thermal_expansion_pct=s["thermal_expansion_pct"],
                suitable_alloys=tuple(s["suitable_alloys"]),
                pouring_min_c=s["pouring_min_c"],
                pouring_max_c=s["pouring_max_c"],
                base_logit=s["base_logit"],
            )
            for s in catalog_data["sands"]
        ]
        self.service = RefractoryPolicyService.from_raw_rules(self.raw_rules, config_hash="pol-v1")

    def test_high_manganese_steel_above_1520c_blocks_quartz_coated_sand(self) -> None:
        report = self.service.evaluate_catalog(
            self.catalog,
            alloy_context="高锰钢 ZGMn13",
            pouring_temp_c=1560,
        )
        blocked_skus = {b.sku for b in report.blocked}
        approved_skus = {a.sku for a in report.approved}
        self.assertIn("FS-QTZ-50100-STD", blocked_skus)
        self.assertIn("FS-QTZ-70140-LN", blocked_skus)
        self.assertIn("FS-REC-4070-ECO", blocked_skus)
        self.assertIn("FS-CER-50100-LN", approved_skus)
        self.assertIn("FS-CHR-4070-HT", approved_skus)

    def test_arbitration_is_invariant_to_rule_list_permutation(self) -> None:
        reversed_rules = list(reversed(self.raw_rules))
        svc_rev = RefractoryPolicyService.from_raw_rules(reversed_rules, config_hash="pol-rev")
        rep_a = self.service.evaluate_catalog(self.catalog, "高锰钢 铸钢", 1580)
        rep_b = svc_rev.evaluate_catalog(self.catalog, "高锰钢 铸钢", 1580)
        self.assertEqual(
            [(r.sku, r.verdict, r.winning_rule_id) for r in rep_a.approved],
            [(r.sku, r.verdict, r.winning_rule_id) for r in rep_b.approved],
        )
        self.assertEqual(
            [(r.sku, r.verdict, r.winning_rule_id) for r in rep_a.blocked],
            [(r.sku, r.verdict, r.winning_rule_id) for r in rep_b.blocked],
        )

    def test_safety_override_beats_cost_fallback_even_with_huge_cost_boost(self) -> None:
        cost_rule = PolicyRule(
            rule_id="COST-FIRST",
            tier=RuleTier.COST_FALLBACK,
            sub_priority=999,
            title="Cheap quartz boost",
            action="BOOST",
            score_delta=50.0,
            reason_code="COST_EFFICIENT",
            target_bases=("quartz_sand",),
        )
        safety_rule = PolicyRule(
            rule_id="SAFE-LAST",
            tier=RuleTier.SAFETY_OVERRIDE,
            sub_priority=1,
            title="Block quartz over 1520C",
            action="BLOCK",
            score_delta=-100.0,
            reason_code="SILICA_BLOCKED",
            temp_gt_c=1520,
            blocked_bases=("quartz_sand",),
        )
        quartz = next(c for c in self.catalog if c.sku == "FS-QTZ-50100-STD")
        svc_1 = RefractoryPolicyService([cost_rule, safety_rule], "h1")
        svc_2 = RefractoryPolicyService([safety_rule, cost_rule], "h2")
        dec_1 = svc_1.evaluate_candidate(quartz, "铸钢", 1540)
        dec_2 = svc_2.evaluate_candidate(quartz, "铸钢", 1540)
        self.assertEqual(dec_1.verdict, PolicyVerdict.BLOCKED)
        self.assertEqual(dec_2.verdict, PolicyVerdict.BLOCKED)
        self.assertEqual(dec_1.winning_tier, RuleTier.SAFETY_OVERRIDE)

    def test_grey_iron_at_1360c_allows_quartz_with_cost_boost(self) -> None:
        report = self.service.evaluate_catalog(self.catalog, "灰铁 HT250", 1360)
        qtz = next(r for r in report.approved if r.sku == "FS-QTZ-50100-STD")
        self.assertEqual(qtz.verdict, PolicyVerdict.APPROVED)
        self.assertIn("COST_EFFICIENT_LOW_TEMP", qtz.reason_codes)

    def test_ductile_iron_penalizes_standard_nitrogen_resin_under_alloy_tier(self) -> None:
        report = self.service.evaluate_catalog(self.catalog, "球铁 QT500-7", 1400)
        qtz_std = next(r for r in report.approved if r.sku == "FS-QTZ-50100-STD")
        self.assertEqual(qtz_std.verdict, PolicyVerdict.PENALIZED)
        self.assertIn("HIGH_NITROGEN_PINHOLE_RISK", qtz_std.reason_codes)

    def test_thermal_expansion_rule_boosts_low_expansion_sands_for_veining(self) -> None:
        report = self.service.evaluate_catalog(self.catalog, "薄壁 防脉纹 QT500-7", 1400)
        cer = next(r for r in report.approved if r.sku == "FS-CER-50100-LN")
        self.assertIn("LOW_THERMAL_EXPANSION_ANTI_VEINING", cer.reason_codes)
        self.assertGreater(cer.adjusted_logit, 3.0)

    def test_cache_invalidation_resets_policy_cache_and_updates_config_hash(self) -> None:
        first = self.service.evaluate_catalog(self.catalog, "高锰钢", 1560)
        second = self.service.evaluate_catalog(self.catalog, "高锰钢", 1560)
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)
        cleared = self.service.invalidate_cache("pol-v2")
        self.assertEqual(cleared, 1)
        third = self.service.evaluate_catalog(self.catalog, "高锰钢", 1560)
        self.assertFalse(third.cache_hit)
        self.assertEqual(third.config_hash, "pol-v2")


if __name__ == "__main__":
    unittest.main()
