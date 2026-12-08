"""Unit tests for binder_dict_hub SQLite WAL optimistic locking and invalidation broadcast."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from foundry_sand_query.binder_dict_hub import (
    BinderDictHubService,
    CanaryRequest,
    ConflictVersionError,
    PublishRequest,
    RollbackRequest,
)
from foundry_sand_query.refractory_policy import RefractoryPolicyService
from foundry_sand_query.resin_syngraph import ResinSyngraphService
from foundry_sand_query.sand_rewrite_ledger import LedgerQueryFilter, SandRewriteLedgerService
from foundry_sand_query.sand_sqlite_hub import SandSqliteHub


class TestBinderDictHub(unittest.TestCase):
    """Test cases for monotonic edition locks, canary split, rollback, and cache broadcast."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "binder_test.sqlite3"
        root = Path(__file__).resolve().parents[1]
        self.seed_rules = json.loads((root / "configs" / "foundry_rules.json").read_text(encoding="utf-8"))
        self.sqlite_hub = SandSqliteHub(self.db_path)
        self.dict_hub = BinderDictHubService(self.sqlite_hub, self.seed_rules)
        state = self.dict_hub.get_state()
        self.syngraph = ResinSyngraphService.from_raw_rules(
            self.seed_rules["synonym_edges"], state.config_hash
        )
        self.policy = RefractoryPolicyService.from_raw_rules(
            self.seed_rules["policy_rules"], state.config_hash
        )
        self.ledger = SandRewriteLedgerService(self.sqlite_hub, state.config_hash)
        self.dict_hub.bind_downstream(self.syngraph, self.policy, self.ledger)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_initial_seed_uses_wal_mode_and_version_one(self) -> None:
        state = self.dict_hub.get_state()
        self.assertEqual(state.active_version, 1)
        self.assertEqual(state.canary_ratio, 0)
        conn = self.sqlite_hub.connect()
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(str(mode).lower(), "wal")

    def test_publish_broadcasts_config_hash_invalidation_to_three_downstream_modules(self) -> None:
        # Warm downstream caches first
        self.syngraph.expand_terms(["高锰钢"])
        self.ledger.list_entries(LedgerQueryFilter())
        old_hash = self.dict_hub.get_state().config_hash
        prev_inv = (
            self.syngraph.invalidation_count,
            self.policy.invalidation_count,
            self.ledger.invalidation_count,
        )

        new_state, event = self.dict_hub.publish_edition(
            PublishRequest(
                expected_version=1,
                edition_tag="v2026.12.02",
                description="Add wear liner alias",
                synonym_patches=(
                    {"source": "耐磨衬板砂", "target": "铬铁矿砂", "weight": 0.94, "edge_type": "alloy_intent", "min_refractory_c": 1820},
                ),
                activate_immediately=True,
            )
        )
        self.assertEqual(new_state.active_version, 2)
        self.assertNotEqual(new_state.config_hash, old_hash)
        self.assertEqual(
            set(event.notified_modules),
            {"resin_syngraph", "refractory_policy", "sand_rewrite_ledger"},
        )
        self.assertEqual(self.syngraph.invalidation_count, prev_inv[0] + 1)
        self.assertEqual(self.policy.invalidation_count, prev_inv[1] + 1)
        self.assertEqual(self.ledger.invalidation_count, prev_inv[2] + 1)
        self.assertEqual(self.syngraph.config_hash, new_state.config_hash)
        self.assertEqual(self.policy.config_hash, new_state.config_hash)
        self.assertEqual(self.ledger.config_hash, new_state.config_hash)

    def test_stale_expected_version_is_rejected_without_mutating_state(self) -> None:
        self.dict_hub.publish_edition(
            PublishRequest(
                expected_version=1,
                edition_tag="v2",
                description="Active v2",
                activate_immediately=True,
            )
        )
        before = self.dict_hub.get_state()
        with self.assertRaises(ConflictVersionError):
            self.dict_hub.publish_edition(
                PublishRequest(
                    expected_version=1,
                    edition_tag="v3-stale",
                    description="Should fail",
                    activate_immediately=True,
                )
            )
        after = self.dict_hub.get_state()
        self.assertEqual(after.active_version, before.active_version)
        self.assertEqual(after.config_hash, before.config_hash)

    def test_canary_traffic_split_routes_deterministically_and_promotes_at_100(self) -> None:
        self.dict_hub.publish_edition(
            PublishRequest(
                expected_version=1,
                edition_tag="v2-canary",
                description="Canary edition",
                activate_immediately=False,
                canary_ratio=50,
            )
        )
        assignments = [self.dict_hub.route_request(f"req-{i}") for i in range(40)]
        self.assertTrue(any(a.is_canary for a in assignments))
        self.assertTrue(any(not a.is_canary for a in assignments))
        # Repeat same key must produce identical routing
        self.assertEqual(
            self.dict_hub.route_request("req-7").routed_version,
            assignments[7].routed_version,
        )

        promoted_state, _ = self.dict_hub.switch_canary(
            CanaryRequest(expected_version=1, canary_version=2, canary_ratio=100)
        )
        self.assertEqual(promoted_state.active_version, 2)
        self.assertIsNone(promoted_state.canary_version)

    def test_rollback_creates_monotonic_version_and_restores_prior_payload(self) -> None:
        self.dict_hub.publish_edition(
            PublishRequest(
                expected_version=1,
                edition_tag="v2-bad",
                description="Temp bad patch",
                synonym_patches=(
                    {"source": "临时错词", "target": "石英砂", "weight": 0.9, "edge_type": "material_alias", "min_refractory_c": 1460},
                ),
                activate_immediately=True,
            )
        )
        rb_state, event = self.dict_hub.rollback_edition(
            RollbackRequest(expected_version=2, target_version=1, reason="revert bad alias")
        )
        self.assertEqual(rb_state.active_version, 3)
        self.assertEqual(event.action, "ROLLBACK")
        ed1 = self.dict_hub.get_edition(1)
        ed3 = self.dict_hub.get_edition(3)
        self.assertEqual(ed3.payload["synonym_edges"], ed1.payload["synonym_edges"])

    def test_invalid_canary_ratio_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            self.dict_hub.switch_canary(
                CanaryRequest(expected_version=1, canary_version=None, canary_ratio=150)
            )

    def test_rollback_unknown_target_raises_and_leaves_state_unchanged(self) -> None:
        before = self.dict_hub.get_state()
        with self.assertRaises(ValueError):
            self.dict_hub.rollback_edition(
                RollbackRequest(expected_version=1, target_version=999)
            )
        self.assertEqual(self.dict_hub.get_state().config_hash, before.config_hash)


if __name__ == "__main__":
    unittest.main()
