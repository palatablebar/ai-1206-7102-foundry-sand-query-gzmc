"""SQLite WAL persistence hub with optimistic version locking and atomic JSON export."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


class StaleVersionLockError(RuntimeError):
    """Raised when an optimistic-locked write sees a mismatched version."""


@dataclass(frozen=True)
class AtomicExportOutcome:
    """Result metadata for an atomic file export operation."""

    requested_path: str
    written_path: str | None
    degraded: bool
    reason: str
    bytes_written: int = 0


class SandSqliteHub:
    """Thread-safe SQLite WAL storage manager for dictionary versions and ledger rows."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        """Open a SQLite connection configured with WAL mode and busy timeout."""
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @contextmanager
    def immediate_transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire a serialized BEGIN IMMEDIATE write transaction."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        ddl_statements = (
            """
            CREATE TABLE IF NOT EXISTS binder_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                active_version INTEGER NOT NULL,
                canary_version INTEGER,
                canary_ratio INTEGER NOT NULL DEFAULT 0,
                config_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS binder_editions (
                version INTEGER PRIMARY KEY,
                edition_tag TEXT NOT NULL,
                description TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS config_invalidation_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                old_hash TEXT NOT NULL,
                new_hash TEXT NOT NULL,
                version INTEGER NOT NULL,
                subscribers_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS rewrite_ledger (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id TEXT NOT NULL UNIQUE,
                timestamp TEXT NOT NULL,
                action TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                query_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """,
        )
        with self.immediate_transaction() as conn:
            for stmt in ddl_statements:
                conn.execute(stmt)

    def fetch_one(self, query: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        """Execute a read-only SELECT returning at most one row."""
        conn = self.connect()
        try:
            return conn.execute(query, params).fetchone()
        finally:
            conn.close()

    def fetch_all(self, query: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        """Execute a read-only SELECT returning all matching rows."""
        conn = self.connect()
        try:
            return conn.execute(query, params).fetchall()
        finally:
            conn.close()

    @staticmethod
    def atomic_write_json(
        target_path: str | Path,
        payload: Any,
        fallback_dir: str | Path | None = None,
    ) -> AtomicExportOutcome:
        """Write JSON via temp file + fsync + os.replace with degraded fallback."""
        target = Path(target_path)
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        raw_bytes = serialized.encode("utf-8")

        def _write_atomic(dest: Path) -> None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{dest.name}.",
                suffix=".tmp",
                dir=str(dest.parent),
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, dest)
            except Exception:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

        try:
            _write_atomic(target)
            return AtomicExportOutcome(
                requested_path=str(target),
                written_path=str(target),
                degraded=False,
                reason="OK",
                bytes_written=len(raw_bytes),
            )
        except OSError as exc:
            if fallback_dir is not None:
                fb_path = Path(fallback_dir) / target.name
                try:
                    _write_atomic(fb_path)
                    return AtomicExportOutcome(
                        requested_path=str(target),
                        written_path=str(fb_path),
                        degraded=True,
                        reason=f"PRIMARY_UNWRITABLE_FALLBACK:{type(exc).__name__}",
                        bytes_written=len(raw_bytes),
                    )
                except OSError as fb_exc:
                    return AtomicExportOutcome(
                        requested_path=str(target),
                        written_path=None,
                        degraded=True,
                        reason=f"EXPORT_FAILED:{type(exc).__name__}:{type(fb_exc).__name__}",
                        bytes_written=0,
                    )
            return AtomicExportOutcome(
                requested_path=str(target),
                written_path=None,
                degraded=True,
                reason=f"EXPORT_FAILED:{type(exc).__name__}",
                bytes_written=0,
            )
