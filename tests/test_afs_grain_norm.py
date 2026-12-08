"""Unit tests for afs_grain_norm sieve normalization and pouring window mapping."""

from __future__ import annotations

import unittest

from foundry_sand_query.afs_grain_norm import (
    AfsGrainNormService,
    GrainNormRequest,
    GrainNormStatus,
)


class TestAfsGrainNorm(unittest.TestCase):
    """Test cases for AFS fineness, sieve distribution, LOI, and pouring temperature bands."""

    def setUp(self) -> None:
        self.service = AfsGrainNormService()

    def test_dual_mesh_ceramsite_produces_normalized_sieve_weights_sum_one(self) -> None:
        res = self.service.normalize(
            GrainNormRequest(
                query_text="50/100目宝珠砂 灼减量2.1% 抗弯强度4.8MPa 高锰钢 1560℃",
                alloy_hint="高锰钢",
                pouring_temp_c=1560,
            )
        )
        self.assertEqual(res.status, GrainNormStatus.ESTIMATED_FROM_MESH)
        self.assertAlmostEqual(sum(res.sieve.sieve_weights.values()), 1.0, places=6)
        self.assertEqual(res.sieve.coarse_mesh, 50)
        self.assertEqual(res.sieve.fine_mesh, 100)
        self.assertEqual(res.quality.sand_base_key, "ceramsite_sand")
        self.assertTrue(res.pouring_band.within_sand_limit)

    def test_explicit_afs_gfn_parses_and_maps_to_nearest_sieve_band(self) -> None:
        res = self.service.normalize(
            GrainNormRequest(query_text="AFS 60-70 低氮酚醛树脂砂 球铁 QT500-7 1390℃")
        )
        self.assertEqual(res.status, GrainNormStatus.PARSED)
        self.assertAlmostEqual(res.sieve.afs_gfn, 65.0, places=2)
        self.assertEqual(res.quality.resin_grade, "低氮酚醛树脂")
        self.assertEqual(res.quality.bending_mpa, 4.6)

    def test_quartz_sand_for_high_temp_steel_flags_refractory_warning(self) -> None:
        res = self.service.normalize(
            GrainNormRequest(
                query_text="50/100目普通石英砂 高锰钢 1580℃",
                alloy_hint="高锰钢",
                pouring_temp_c=1580,
            )
        )
        self.assertFalse(res.pouring_band.within_sand_limit)
        self.assertIn("REFRACTORY_BELOW_POURING_SAFETY_MARGIN", res.warnings)

    def test_high_loi_with_fine_mesh_flags_gas_porosity_risk(self) -> None:
        res = self.service.normalize(
            GrainNormRequest(query_text="70/140目石英砂 灼减量3.6% 灰铁 1360℃")
        )
        self.assertEqual(res.quality.gas_porosity_risk, "HIGH")
        self.assertIn("FINE_GRAIN_HIGH_LOI_GAS_DEFECT_RISK", res.warnings)

    def test_reversed_mesh_bounds_auto_normalized(self) -> None:
        res = self.service.normalize(GrainNormRequest(query_text="140/70目铬铁矿砂"))
        self.assertEqual(res.sieve.coarse_mesh, 70)
        self.assertEqual(res.sieve.fine_mesh, 140)
        self.assertIn("REVERSED_MESH_BOUNDS_NORMALIZED", res.warnings)

    def test_single_mesh_and_missing_mesh_fallback_behavior(self) -> None:
        single_res = self.service.normalize(GrainNormRequest(query_text="70目锆英砂"))
        self.assertEqual(single_res.status, GrainNormStatus.ESTIMATED_FROM_MESH)
        self.assertEqual(single_res.quality.sand_base_key, "zircon_sand")

        default_res = self.service.normalize(GrainNormRequest(query_text="铸造覆膜砂"))
        self.assertEqual(default_res.status, GrainNormStatus.DEFAULTS_APPLIED)
        self.assertIn("DEFAULT_50_100_MESH_ASSUMED", default_res.warnings)

    def test_out_of_range_afs_reports_invalid_range_status(self) -> None:
        res = self.service.normalize(GrainNormRequest(query_text="AFS 999 宝珠砂"))
        self.assertEqual(res.status, GrainNormStatus.INVALID_RANGE)
        self.assertIn("AFS_OUT_OF_PHYSICAL_RANGE", res.warnings)


if __name__ == "__main__":
    unittest.main()
