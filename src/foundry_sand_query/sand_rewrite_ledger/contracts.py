"""Data contracts for SHA-256 hash-chained rewrite ledger and atomic JSON export."""

from __future__ import annotations

from dataclasses import dataclass, field

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class LedgerEntry:
    """Single immutable audit record in the SHA-256 hash chain."""

    seq: int
    entry_id: str
    timestamp: str
    action: str
    config_hash: str
    query_hash: str
    payload: dict[str, object]
    prev_hash: str
    entry_hash: str

    def to_dict(self) -> dict[str, object]:
        """Serialize ledger entry."""
        return {
            "seq": self.seq,
            "entry_id": self.entry_id,
            "timestamp": self.timestamp,
            "action": self.action,
            "config_hash": self.config_hash,
            "query_hash": self.query_hash,
            "payload": dict(self.payload),
            "prev_hash": self.prev_hash,
            "entry_hash": self.entry_hash,
        }


@dataclass(frozen=True)
class ChainVerificationResult:
    """Integrity report after verifying all entries in the ledger hash chain."""

    valid: bool
    total_entries: int
    head_hash: str
    broken_seq: int | None = None
    reason: str = "CHAIN_INTACT"

    def to_dict(self) -> dict[str, object]:
        """Serialize hash-chain verification report."""
        return {
            "valid": self.valid,
            "total_entries": self.total_entries,
            "head_hash": self.head_hash,
            "broken_seq": self.broken_seq,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class LedgerQueryFilter:
    """Query criteria for reading ledger entries under a config_hash cache key."""

    config_hash: str | None = None
    action: str | None = None
    limit: int = 50


@dataclass(frozen=True)
class ExportResult:
    """Atomic JSON export outcome including degraded fallback reporting."""

    requested_path: str
    written_path: str | None
    degraded: bool
    reason: str
    entry_count: int
    config_hash: str
    bytes_written: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize export result."""
        return {
            "requested_path": self.requested_path,
            "written_path": self.written_path,
            "degraded": self.degraded,
            "reason": self.reason,
            "entry_count": self.entry_count,
            "config_hash": self.config_hash,
            "bytes_written": self.bytes_written,
            "warnings": list(self.warnings),
        }
