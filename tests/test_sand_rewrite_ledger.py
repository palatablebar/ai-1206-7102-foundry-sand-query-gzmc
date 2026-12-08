"""Unit tests for sand_rewrite_ledger SHA-256 hash chain and atomic export."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from foundry_sand_query.sand_rewrite_ledger import (
    GENESIS_HASH,
    LedgerQueryFilter,
    SandRewriteLedgerService,
)
from foundry_sand_query.sand_sqlite_hub import SandSqliteHub


class TestSandRewriteLedger(unittest.TestCase):
    """Test cases for hash chain linkage, tamper detection, cache invalidation, and atomic JSON export."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "ledger_test.sqlite3"
        self.fallback_dir = Path(self.tmp_dir.name) / "fallback"
        self.hub = SandSqliteHub(self.db_path)
        self.ledger = SandRewriteLedgerService(
            self.hub,
            config_hash="cfg-v1",
            fallback_dir=self.fallback_dir,
        )

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_append_builds_valid_sha256_hash_chain_from_genesis(self) -> None:
        e1 = self.ledger.append_entry("EXPAND_QUERY", "50/100目宝珠砂", {"sku": "FS-CER-50100-LN"})
        e2 = self.ledger.append_entry("EXPAND_QUERY", "70/140目低氮酚醛", {"sku": "FS-QTZ-70140-LN"})
        self.assertEqual(e1.prev_hash, GENESIS_HASH)
        self.assertEqual(e2.prev_hash, e1.entry_hash)
        check = self.ledger.verify_chain()
        self.assertTrue(check.valid)
        self.assertEqual(check.total_entries, 2)
        self.assertEqual(check.head_hash, e2.entry_hash)

    def test_verify_chain_detects_payload_tampering(self) -> None:
        self.ledger.append_entry("EXPAND_QUERY", "q1", {"sku": "FS-CER-50100-LN"})
        e2 = self.ledger.append_entry("EXPAND_QUERY", "q2", {"sku": "FS-CHR-4070-HT"})
        with self.hub.immediate_transaction() as conn:
            conn.execute(
                "UPDATE rewrite_ledger SET payload_json = ? WHERE seq = ?",
                (json.dumps({"sku": "TAMPERED"}), e2.seq),
            )
        check = self.ledger.verify_chain()
        self.assertFalse(check.valid)
        self.assertEqual(check.broken_seq, e2.seq)
        self.assertIn("TAMPERED", check.reason)

    def test_verify_chain_detects_broken_prev_hash_linkage(self) -> None:
        self.ledger.append_entry("EXPAND_QUERY", "q1", {"ok": True})
        e2 = self.ledger.append_entry("EXPAND_QUERY", "q2", {"ok": True})
        with self.hub.immediate_transaction() as conn:
            conn.execute(
                "UPDATE rewrite_ledger SET prev_hash = ? WHERE seq = ?",
                ("f" * 64, e2.seq),
            )
        check = self.ledger.verify_chain()
        self.assertFalse(check.valid)
        self.assertEqual(check.broken_seq, e2.seq)
        self.assertIn("PREV_HASH_MISMATCH", check.reason)

    def test_atomic_json_export_writes_valid_snapshot_without_leftover_tmp(self) -> None:
        self.ledger.append_entry("EXPAND_QUERY", "50/100目宝珠砂", {"sku": "FS-CER-50100-LN"})
        out_path = Path(self.tmp_dir.name) / "exports" / "ledger.json"
        res = self.ledger.export_atomic_json(out_path)
        self.assertFalse(res.degraded)
        self.assertEqual(res.reason, "OK")
        self.assertTrue(out_path.is_file())
        data = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertTrue(data["verification"]["valid"])
        self.assertEqual(len(data["entries"]), 1)
        leftover_tmps = list(out_path.parent.glob("*.tmp"))
        self.assertEqual(leftover_tmps, [])

    def test_non_writable_parent_file_triggers_degraded_fallback_export(self) -> None:
        self.ledger.append_entry("EXPAND_QUERY", "70/140目锆英砂", {"sku": "FS-ZIR-70140-HP"})
        regular_file_parent = Path(self.tmp_dir.name) / "blocking_regular_file"
        regular_file_parent.write_text("cannot be a directory", encoding="utf-8")
        unwritable_target = regular_file_parent / "ledger_export.json"

        res = self.ledger.export_atomic_json(unwritable_target)
        self.assertTrue(res.degraded)
        self.assertIn("PRIMARY_UNWRITABLE_FALLBACK", res.reason)
        self.assertIsNotNone(res.written_path)
        self.assertTrue(Path(res.written_path).is_file())  # type: ignore[arg-type]

    def test_ledger_query_cache_clears_on_config_hash_invalidation(self) -> None:
        self.ledger.append_entry("EXPAND_QUERY", "q1", {"v": 1}, config_hash="cfg-v1")
        _ = self.ledger.list_entries(LedgerQueryFilter(limit=10))
        self.assertEqual(len(self.ledger._query_cache), 1)
        cleared = self.ledger.invalidate_cache("cfg-v2")
        self.assertEqual(cleared, 1)
        self.assertEqual(self.ledger.config_hash, "cfg-v2")
        self.assertEqual(len(self.ledger._query_cache), 0)

    def test_empty_ledger_verifies_as_valid_with_genesis_head(self) -> None:
        check = self.ledger.verify_chain()
        self.assertTrue(check.valid)
        self.assertEqual(check.total_entries, 0)
        self.assertEqual(check.head_hash, GENESIS_HASH)


if __name__ == "__main__":
    unittest.main()
