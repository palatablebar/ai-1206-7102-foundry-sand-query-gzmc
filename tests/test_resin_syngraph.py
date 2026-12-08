"""Unit tests for resin_syngraph Tarjan SCC condensation and beam search."""

from __future__ import annotations

import unittest

from foundry_sand_query.resin_syngraph import (
    CycleDetectedError,
    ResinSyngraphService,
    SynEdge,
)


class TestResinSyngraph(unittest.TestCase):
    """Test cases for synonym DAG condensation, cycle witness, and cache invalidation."""

    def _build_cyclic_edges(self) -> list[SynEdge]:
        return [
            SynEdge("宝珠砂", "电熔陶粒砂", 0.96, "material_alias", 1750),
            SynEdge("电熔陶粒砂", "宝珠砂", 0.94, "material_alias", 1750),
            SynEdge("高锰钢", "ZGMn13", 0.98, "alloy_alias", 1540),
            SynEdge("ZGMn13", "耐高温宝珠砂", 0.91, "steel_grade_expand", 1750),
            SynEdge("耐高温宝珠砂", "宝珠砂", 0.95, "canonical_lift", 1750),
            SynEdge("防粘砂", "宝珠砂", 0.86, "process_intent", 1750),
        ]

    def test_tarjan_scc_collapses_mutual_cycle_into_acyclic_dag(self) -> None:
        svc = ResinSyngraphService(self._build_cyclic_edges(), config_hash="hash-v1")
        report = svc.validate_graph(strict_cycle_check=False)
        self.assertGreaterEqual(report.cyclic_scc_count, 1)
        self.assertTrue(report.is_acyclic_dag)
        self.assertEqual(len(report.cycle_paths[0]), 3)

    def test_strict_cycle_validation_raises_with_explicit_cycle_path(self) -> None:
        edges = [
            SynEdge("A砂", "B砂", 0.9),
            SynEdge("B砂", "C砂", 0.9),
            SynEdge("C砂", "A砂", 0.9),
        ]
        svc = ResinSyngraphService(edges, config_hash="hash-strict")
        with self.assertRaises(CycleDetectedError) as ctx:
            svc.validate_graph(strict_cycle_check=True)
        self.assertEqual(ctx.exception.cycle_paths[0][0], ctx.exception.cycle_paths[0][-1])
        self.assertIn("A砂", ctx.exception.cycle_paths[0])

    def test_beam_search_expands_high_manganese_steel_to_ceramsite_sand(self) -> None:
        svc = ResinSyngraphService(self._build_cyclic_edges(), config_hash="hash-v1")
        res = svc.expand_terms(["高锰钢"], canary_active=False, top_k=5)
        terms = [c.rewritten_term for c in res.candidates]
        self.assertIn("ZGMn13", terms)
        self.assertIn("宝珠砂", terms)

    def test_canary_override_boosts_rewritten_candidate_score(self) -> None:
        svc = ResinSyngraphService(
            self._build_cyclic_edges(),
            config_hash="hash-canary",
            canary_overrides={"防粘砂->宝珠砂": 0.99},
        )
        base_res = svc.expand_terms(["防粘砂"], canary_active=False, top_k=5)
        canary_res = svc.expand_terms(["防粘砂"], canary_active=True, top_k=5)
        base_score = next(c.score for c in base_res.candidates if c.rewritten_term == "宝珠砂")
        canary_cand = next(c for c in canary_res.candidates if c.rewritten_term == "宝珠砂")
        self.assertTrue(canary_cand.canary_boosted)
        self.assertGreater(canary_cand.score, base_score)

    def test_cache_hits_on_identical_config_hash_and_clears_on_invalidation(self) -> None:
        svc = ResinSyngraphService(self._build_cyclic_edges(), config_hash="hash-v1")
        first = svc.expand_terms(["高锰钢"], canary_active=False, top_k=4)
        second = svc.expand_terms(["高锰钢"], canary_active=False, top_k=4)
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)

        cleared = svc.invalidate_cache("hash-v2")
        self.assertEqual(cleared, 1)
        third = svc.expand_terms(["高锰钢"], canary_active=False, top_k=4)
        self.assertFalse(third.cache_hit)
        self.assertEqual(third.config_hash, "hash-v2")

    def test_beam_width_truncation_keeps_top_scoring_paths(self) -> None:
        edges = [
            SynEdge("核心砂", f"目标砂_{i}", 0.5 + 0.05 * i)
            for i in range(1, 9)
        ]
        svc = ResinSyngraphService(edges, config_hash="hash-bw", beam_width=3)
        res = svc.expand_terms(["核心砂"], top_k=3)
        self.assertEqual(len(res.candidates), 3)
        self.assertEqual(res.candidates[0].rewritten_term, "核心砂")

    def test_self_loop_is_detected_and_removed_from_condensed_dag(self) -> None:
        edges = [SynEdge("锆英砂", "锆英砂", 0.99), SynEdge("锆英砂", "高耐火砂", 0.91)]
        svc = ResinSyngraphService(edges, config_hash="hash-self")
        with self.assertRaises(CycleDetectedError):
            svc.validate_graph(strict_cycle_check=True)
        report = svc.validate_graph(strict_cycle_check=False)
        self.assertTrue(report.is_acyclic_dag)


if __name__ == "__main__":
    unittest.main()
