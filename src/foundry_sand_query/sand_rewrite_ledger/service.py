"""SHA-256 hash-chained rewrite ledger with config-hash cache and atomic export."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from foundry_sand_query.sand_rewrite_ledger.contracts import (
    ChainVerificationResult,
    ExportResult,
    GENESIS_HASH,
    LedgerEntry,
    LedgerQueryFilter,
)
from foundry_sand_query.sand_sqlite_hub import SandSqliteHub


class SandRewriteLedgerService:
    """Maintains a tamper-evident SHA-256 audit chain and atomic JSON export."""

    def __init__(
        self,
        sqlite_hub: SandSqliteHub,
        config_hash: str = "seed-init",
        fallback_dir: str | Path | None = None,
    ) -> None:
        self.hub = sqlite_hub
        self.config_hash = config_hash
        self.fallback_dir = Path(fallback_dir) if fallback_dir is not None else None
        self._query_cache: dict[tuple[str, str | None, str | None, int], tuple[LedgerEntry, ...]] = {}
        self.invalidation_count: int = 0

    @staticmethod
    def compute_query_hash(raw_query: str) -> str:
        """Compute canonical SHA-256 digest for a workshop search string."""
        return hashlib.sha256(raw_query.encode("utf-8")).hexdigest()

    @staticmethod
    def compute_entry_hash(
        *,
        entry_id: str,
        timestamp: str,
        action: str,
        config_hash: str,
        query_hash: str,
        payload: dict[str, object],
        prev_hash: str,
    ) -> str:
        """Compute deterministic SHA-256 link digest over canonical JSON."""
        canonical = json.dumps(
            {
                "entry_id": entry_id,
                "timestamp": timestamp,
                "action": action,
                "config_hash": config_hash,
                "query_hash": query_hash,
                "payload": payload,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def invalidate_cache(self, new_config_hash: str) -> int:
        """Clear ledger query cache and bind new active config_hash."""
        cleared = len(self._query_cache)
        self._query_cache.clear()
        self.config_hash = new_config_hash
        self.invalidation_count += 1
        return cleared

    def append_entry(
        self,
        action: str,
        raw_query: str,
        payload: dict[str, object],
        config_hash: str | None = None,
    ) -> LedgerEntry:
        """Append a new hash-linked entry inside an immediate SQLite transaction."""
        eff_hash = config_hash or self.config_hash
        entry_id = f"ldg-{uuid.uuid4().hex[:12]}"
        timestamp = datetime.now(timezone.utc).isoformat()
        query_hash = self.compute_query_hash(raw_query)

        with self.hub.immediate_transaction() as conn:
            last = conn.execute(
                "SELECT entry_hash FROM rewrite_ledger ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(last["entry_hash"]) if last is not None else GENESIS_HASH
            entry_hash = self.compute_entry_hash(
                entry_id=entry_id,
                timestamp=timestamp,
                action=action,
                config_hash=eff_hash,
                query_hash=query_hash,
                payload=payload,
                prev_hash=prev_hash,
            )
            payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
            cur = conn.execute(
                """
                INSERT INTO rewrite_ledger (
                    entry_id, timestamp, action, config_hash, query_hash,
                    payload_json, prev_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    timestamp,
                    action,
                    eff_hash,
                    query_hash,
                    payload_json,
                    prev_hash,
                    entry_hash,
                ),
            )
            seq = int(cur.lastrowid)

        self._query_cache.clear()
        return LedgerEntry(
            seq=seq,
            entry_id=entry_id,
            timestamp=timestamp,
            action=action,
            config_hash=eff_hash,
            query_hash=query_hash,
            payload=dict(payload),
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )

    def list_entries(self, query_filter: LedgerQueryFilter | None = None) -> tuple[LedgerEntry, ...]:
        """Return ledger entries using cache keyed by active config_hash."""
        qf = query_filter or LedgerQueryFilter()
        cache_key = (self.config_hash, qf.config_hash, qf.action, qf.limit)
        if cache_key in self._query_cache:
            return self._query_cache[cache_key]

        clauses: list[str] = []
        params: list[object] = []
        if qf.config_hash:
            clauses.append("config_hash = ?")
            params.append(qf.config_hash)
        if qf.action:
            clauses.append("action = ?")
            params.append(qf.action)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT seq, entry_id, timestamp, action, config_hash, query_hash, "
            f"payload_json, prev_hash, entry_hash FROM rewrite_ledger {where_sql} "
            f"ORDER BY seq DESC LIMIT ?"
        )
        params.append(max(1, qf.limit))
        rows = self.hub.fetch_all(sql, tuple(params))
        entries = tuple(
            LedgerEntry(
                seq=int(row["seq"]),
                entry_id=str(row["entry_id"]),
                timestamp=str(row["timestamp"]),
                action=str(row["action"]),
                config_hash=str(row["config_hash"]),
                query_hash=str(row["query_hash"]),
                payload=json.loads(str(row["payload_json"])),
                prev_hash=str(row["prev_hash"]),
                entry_hash=str(row["entry_hash"]),
            )
            for row in rows
        )
        self._query_cache[cache_key] = entries
        return entries

    def verify_chain(self) -> ChainVerificationResult:
        """Recompute every SHA-256 link from genesis and detect any tampering."""
        rows = self.hub.fetch_all(
            """
            SELECT seq, entry_id, timestamp, action, config_hash, query_hash,
                   payload_json, prev_hash, entry_hash
            FROM rewrite_ledger ORDER BY seq ASC
            """
        )
        if not rows:
            return ChainVerificationResult(
                valid=True,
                total_entries=0,
                head_hash=GENESIS_HASH,
                broken_seq=None,
                reason="EMPTY_LEDGER_VALID",
            )

        expected_prev = GENESIS_HASH
        head_hash = GENESIS_HASH
        for row in rows:
            seq = int(row["seq"])
            prev_hash = str(row["prev_hash"])
            if prev_hash != expected_prev:
                return ChainVerificationResult(
                    valid=False,
                    total_entries=len(rows),
                    head_hash=head_hash,
                    broken_seq=seq,
                    reason=f"PREV_HASH_MISMATCH_AT_SEQ_{seq}",
                )
            payload = json.loads(str(row["payload_json"]))
            recomputed = self.compute_entry_hash(
                entry_id=str(row["entry_id"]),
                timestamp=str(row["timestamp"]),
                action=str(row["action"]),
                config_hash=str(row["config_hash"]),
                query_hash=str(row["query_hash"]),
                payload=payload,
                prev_hash=prev_hash,
            )
            stored_hash = str(row["entry_hash"])
            if recomputed != stored_hash:
                return ChainVerificationResult(
                    valid=False,
                    total_entries=len(rows),
                    head_hash=head_hash,
                    broken_seq=seq,
                    reason=f"ENTRY_HASH_TAMPERED_AT_SEQ_{seq}",
                )
            expected_prev = stored_hash
            head_hash = stored_hash

        return ChainVerificationResult(
            valid=True,
            total_entries=len(rows),
            head_hash=head_hash,
            broken_seq=None,
            reason="CHAIN_INTACT",
        )

    def export_atomic_json(
        self,
        target_path: str | Path,
        limit: int = 200,
    ) -> ExportResult:
        """Atomically export ledger snapshot + verification state via fsync + os.replace."""
        entries = self.list_entries(LedgerQueryFilter(limit=limit))
        chain_check = self.verify_chain()
        snapshot = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "active_config_hash": self.config_hash,
            "verification": chain_check.to_dict(),
            "entries": [item.to_dict() for item in entries],
        }
        outcome = self.hub.atomic_write_json(
            target_path=target_path,
            payload=snapshot,
            fallback_dir=self.fallback_dir,
        )
        warnings: tuple[str, ...] = ()
        if outcome.degraded:
            warnings = (f"DEGRADED_ATOMIC_EXPORT:{outcome.reason}",)
        return ExportResult(
            requested_path=outcome.requested_path,
            written_path=outcome.written_path,
            degraded=outcome.degraded,
            reason=outcome.reason,
            entry_count=len(entries),
            config_hash=self.config_hash,
            bytes_written=outcome.bytes_written,
            warnings=warnings,
        )
