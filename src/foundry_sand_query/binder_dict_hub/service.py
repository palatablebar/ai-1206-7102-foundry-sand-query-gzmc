"""Optimistic-locked dictionary publishing, canary rollout, and downstream invalidation."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone

from foundry_sand_query.binder_dict_hub.contracts import (
    BinderEdition,
    CanaryRequest,
    CanaryRolloutState,
    ConflictVersionError,
    InvalidationEvent,
    PublishRequest,
    RollbackRequest,
    RouteAssignment,
)
from foundry_sand_query.refractory_policy import RefractoryPolicyService
from foundry_sand_query.resin_syngraph import ResinSyngraphService
from foundry_sand_query.sand_rewrite_ledger import SandRewriteLedgerService
from foundry_sand_query.sand_sqlite_hub import SandSqliteHub


class BinderDictHubService:
    """Manages dictionary editions with BEGIN IMMEDIATE optimistic locks and cache broadcasts."""

    def __init__(
        self,
        sqlite_hub: SandSqliteHub,
        seed_rules: dict[str, object],
        syngraph_service: ResinSyngraphService | None = None,
        policy_service: RefractoryPolicyService | None = None,
        ledger_service: SandRewriteLedgerService | None = None,
    ) -> None:
        self.hub = sqlite_hub
        self._syngraph = syngraph_service
        self._policy = policy_service
        self._ledger = ledger_service
        self._ensure_seeded(seed_rules)

    def bind_downstream(
        self,
        syngraph_service: ResinSyngraphService,
        policy_service: RefractoryPolicyService,
        ledger_service: SandRewriteLedgerService,
    ) -> None:
        """Bind the three downstream services notified on config_hash transitions."""
        self._syngraph = syngraph_service
        self._policy = policy_service
        self._ledger = ledger_service
        state = self.get_state()
        active = self.get_edition(state.active_version)
        self._sync_downstream_services(active.payload, state.config_hash)

    @staticmethod
    def compute_config_hash(
        active_version: int,
        canary_version: int | None,
        canary_ratio: int,
        active_payload: dict[str, object],
        canary_payload: dict[str, object] | None = None,
    ) -> str:
        """Compute deterministic SHA-256 config_hash from version state and rule payloads."""
        material = json.dumps(
            {
                "active_version": active_version,
                "canary_version": canary_version,
                "canary_ratio": canary_ratio,
                "active_payload": active_payload,
                "canary_payload": canary_payload or {},
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]

    def _ensure_seeded(self, seed_rules: dict[str, object]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.hub.immediate_transaction() as conn:
            row = conn.execute("SELECT active_version FROM binder_state WHERE id = 1").fetchone()
            if row is not None:
                return
            payload = copy.deepcopy(seed_rules)
            cfg_hash = self.compute_config_hash(1, None, 0, payload, None)
            payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO binder_editions (
                    version, edition_tag, description, payload_json, config_hash, created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (1, "v2026.12.01-seed", "Initial foundry coated sand seed dictionary", payload_json, cfg_hash, now, "ACTIVE"),
            )
            conn.execute(
                """
                INSERT INTO binder_state (
                    id, active_version, canary_version, canary_ratio, config_hash, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?)
                """,
                (1, None, 0, cfg_hash, now),
            )

    def get_state(self) -> CanaryRolloutState:
        """Read current active/canary version state and config_hash."""
        row = self.hub.fetch_one(
            "SELECT active_version, canary_version, canary_ratio, config_hash, updated_at FROM binder_state WHERE id = 1"
        )
        if row is None:
            raise RuntimeError("binder_state table is uninitialized")
        return CanaryRolloutState(
            active_version=int(row["active_version"]),
            canary_version=int(row["canary_version"]) if row["canary_version"] is not None else None,
            canary_ratio=int(row["canary_ratio"]),
            config_hash=str(row["config_hash"]),
            updated_at=str(row["updated_at"]),
        )

    def get_edition(self, version: int) -> BinderEdition:
        """Fetch a specific dictionary edition by monotonic version number."""
        row = self.hub.fetch_one(
            """
            SELECT version, edition_tag, description, payload_json, config_hash, created_at, status
            FROM binder_editions WHERE version = ?
            """,
            (version,),
        )
        if row is None:
            raise ValueError(f"Unknown dictionary version: {version}")
        return BinderEdition(
            version=int(row["version"]),
            edition_tag=str(row["edition_tag"]),
            description=str(row["description"]),
            payload=json.loads(str(row["payload_json"])),
            config_hash=str(row["config_hash"]),
            created_at=str(row["created_at"]),
            status=str(row["status"]),
        )

    def list_editions(self) -> list[BinderEdition]:
        """List all persisted dictionary editions ordered by version ascending."""
        rows = self.hub.fetch_all(
            """
            SELECT version, edition_tag, description, payload_json, config_hash, created_at, status
            FROM binder_editions ORDER BY version ASC
            """
        )
        return [
            BinderEdition(
                version=int(r["version"]),
                edition_tag=str(r["edition_tag"]),
                description=str(r["description"]),
                payload=json.loads(str(r["payload_json"])),
                config_hash=str(r["config_hash"]),
                created_at=str(r["created_at"]),
                status=str(r["status"]),
            )
            for r in rows
        ]

    def list_invalidation_events(self) -> list[InvalidationEvent]:
        """Return recorded downstream cache invalidation events."""
        rows = self.hub.fetch_all(
            """
            SELECT action, old_hash, new_hash, version, subscribers_json, created_at
            FROM config_invalidation_events ORDER BY event_id ASC
            """
        )
        return [
            InvalidationEvent(
                action=str(r["action"]),
                old_hash=str(r["old_hash"]),
                new_hash=str(r["new_hash"]),
                version=int(r["version"]),
                notified_modules=tuple(json.loads(str(r["subscribers_json"]))),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def _sync_downstream_services(self, payload: dict[str, object], new_hash: str) -> tuple[str, ...]:
        notified: list[str] = []
        raw_edges = payload.get("synonym_edges")
        canary_overrides = payload.get("canary_edge_overrides")
        raw_rules = payload.get("policy_rules")

        if self._syngraph is not None:
            self._syngraph.invalidate_cache(
                new_config_hash=new_hash,
                raw_edges=raw_edges if isinstance(raw_edges, list) else None,
                canary_overrides=canary_overrides if isinstance(canary_overrides, dict) else None,
            )
            notified.append("resin_syngraph")
        if self._policy is not None:
            self._policy.invalidate_cache(
                new_config_hash=new_hash,
                raw_rules=raw_rules if isinstance(raw_rules, list) else None,
            )
            notified.append("refractory_policy")
        if self._ledger is not None:
            self._ledger.invalidate_cache(new_config_hash=new_hash)
            notified.append("sand_rewrite_ledger")
        return tuple(notified)

    @staticmethod
    def _merge_payload(
        base_payload: dict[str, object],
        patches: tuple[dict[str, object], ...],
        canary_overrides: dict[str, float],
    ) -> dict[str, object]:
        merged = copy.deepcopy(base_payload)
        existing_edges = list(merged.get("synonym_edges", []))
        edge_index = {(e["source"], e["target"]): i for i, e in enumerate(existing_edges)}
        for patch in patches:
            key = (patch["source"], patch["target"])
            if key in edge_index:
                existing_edges[edge_index[key]] = dict(patch)
            else:
                existing_edges.append(dict(patch))
                edge_index[key] = len(existing_edges) - 1
        merged["synonym_edges"] = existing_edges
        if canary_overrides:
            ov = dict(merged.get("canary_edge_overrides", {}))
            ov.update(canary_overrides)
            merged["canary_edge_overrides"] = ov
        return merged

    def publish_edition(self, request: PublishRequest) -> tuple[CanaryRolloutState, InvalidationEvent]:
        """Publish a new monotonic edition under BEGIN IMMEDIATE optimistic locking."""
        if not 0 <= request.canary_ratio <= 100:
            raise ValueError("canary_ratio must be within [0, 100]")
        now = datetime.now(timezone.utc).isoformat()

        with self.hub.immediate_transaction() as conn:
            state_row = conn.execute(
                "SELECT active_version, canary_version, canary_ratio, config_hash FROM binder_state WHERE id = 1"
            ).fetchone()
            assert state_row is not None
            cur_active = int(state_row["active_version"])
            old_hash = str(state_row["config_hash"])
            if request.expected_version != cur_active:
                raise ConflictVersionError(request.expected_version, cur_active)

            max_row = conn.execute("SELECT MAX(version) AS max_v FROM binder_editions").fetchone()
            next_version = int(max_row["max_v"]) + 1

            active_row = conn.execute(
                "SELECT payload_json FROM binder_editions WHERE version = ?",
                (cur_active,),
            ).fetchone()
            assert active_row is not None
            active_payload = json.loads(str(active_row["payload_json"]))
            new_payload = self._merge_payload(
                active_payload,
                request.synonym_patches,
                request.canary_edge_overrides,
            )

            if request.activate_immediately:
                new_active = next_version
                new_canary = None
                new_ratio = 0
                eff_active_payload = new_payload
                eff_canary_payload = None
                status = "ACTIVE"
                conn.execute(
                    "UPDATE binder_editions SET status = 'SUPERSEDED' WHERE version = ?",
                    (cur_active,),
                )
            else:
                new_active = cur_active
                new_canary = next_version
                new_ratio = request.canary_ratio
                eff_active_payload = active_payload
                eff_canary_payload = new_payload
                status = "CANARY" if new_ratio > 0 else "STAGED"

            new_hash = self.compute_config_hash(
                new_active, new_canary, new_ratio, eff_active_payload, eff_canary_payload
            )
            conn.execute(
                """
                INSERT INTO binder_editions (
                    version, edition_tag, description, payload_json, config_hash, created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_version,
                    request.edition_tag,
                    request.description,
                    json.dumps(new_payload, sort_keys=True, ensure_ascii=False),
                    new_hash,
                    now,
                    status,
                ),
            )
            conn.execute(
                """
                UPDATE binder_state
                SET active_version = ?, canary_version = ?, canary_ratio = ?, config_hash = ?, updated_at = ?
                WHERE id = 1
                """,
                (new_active, new_canary, new_ratio, new_hash, now),
            )
            notified = self._sync_downstream_services(eff_active_payload, new_hash)
            conn.execute(
                """
                INSERT INTO config_invalidation_events (
                    action, old_hash, new_hash, version, subscribers_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("PUBLISH", old_hash, new_hash, next_version, json.dumps(list(notified)), now),
            )

        new_state = CanaryRolloutState(
            active_version=new_active,
            canary_version=new_canary,
            canary_ratio=new_ratio,
            config_hash=new_hash,
            updated_at=now,
        )
        event = InvalidationEvent(
            action="PUBLISH",
            old_hash=old_hash,
            new_hash=new_hash,
            version=next_version,
            notified_modules=notified,
            created_at=now,
        )
        return new_state, event

    def switch_canary(self, request: CanaryRequest) -> tuple[CanaryRolloutState, InvalidationEvent]:
        """Adjust canary traffic ratio or promote/disable canary under optimistic lock."""
        if not 0 <= request.canary_ratio <= 100:
            raise ValueError("canary_ratio must be within [0, 100]")
        now = datetime.now(timezone.utc).isoformat()

        with self.hub.immediate_transaction() as conn:
            state_row = conn.execute(
                "SELECT active_version, canary_version, canary_ratio, config_hash FROM binder_state WHERE id = 1"
            ).fetchone()
            assert state_row is not None
            cur_active = int(state_row["active_version"])
            old_hash = str(state_row["config_hash"])
            if request.expected_version != cur_active:
                raise ConflictVersionError(request.expected_version, cur_active)

            active_row = conn.execute(
                "SELECT payload_json FROM binder_editions WHERE version = ?",
                (cur_active,),
            ).fetchone()
            assert active_row is not None
            active_payload = json.loads(str(active_row["payload_json"]))

            target_canary = request.canary_version
            canary_payload: dict[str, object] | None = None
            if target_canary is not None:
                c_row = conn.execute(
                    "SELECT payload_json FROM binder_editions WHERE version = ?",
                    (target_canary,),
                ).fetchone()
                if c_row is None:
                    raise ValueError(f"Canary edition version not found: {target_canary}")
                canary_payload = json.loads(str(c_row["payload_json"]))

            if request.canary_ratio == 100 and target_canary is not None and canary_payload is not None:
                new_active = target_canary
                new_canary = None
                new_ratio = 0
                eff_active_payload = canary_payload
                eff_canary_payload = None
                conn.execute(
                    "UPDATE binder_editions SET status = 'SUPERSEDED' WHERE version = ?",
                    (cur_active,),
                )
                conn.execute(
                    "UPDATE binder_editions SET status = 'ACTIVE' WHERE version = ?",
                    (target_canary,),
                )
            else:
                new_active = cur_active
                new_canary = target_canary if request.canary_ratio > 0 else None
                new_ratio = request.canary_ratio if target_canary is not None else 0
                eff_active_payload = active_payload
                eff_canary_payload = canary_payload if new_canary is not None else None
                if new_canary is not None:
                    conn.execute(
                        "UPDATE binder_editions SET status = 'CANARY' WHERE version = ?",
                        (new_canary,),
                    )

            new_hash = self.compute_config_hash(
                new_active, new_canary, new_ratio, eff_active_payload, eff_canary_payload
            )
            conn.execute(
                """
                UPDATE binder_state
                SET active_version = ?, canary_version = ?, canary_ratio = ?, config_hash = ?, updated_at = ?
                WHERE id = 1
                """,
                (new_active, new_canary, new_ratio, new_hash, now),
            )
            notified = self._sync_downstream_services(eff_active_payload, new_hash)
            event_ver = target_canary if target_canary is not None else cur_active
            conn.execute(
                """
                INSERT INTO config_invalidation_events (
                    action, old_hash, new_hash, version, subscribers_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("CANARY_SWITCH", old_hash, new_hash, event_ver, json.dumps(list(notified)), now),
            )

        state = CanaryRolloutState(
            active_version=new_active,
            canary_version=new_canary,
            canary_ratio=new_ratio,
            config_hash=new_hash,
            updated_at=now,
        )
        event = InvalidationEvent(
            action="CANARY_SWITCH",
            old_hash=old_hash,
            new_hash=new_hash,
            version=event_ver,
            notified_modules=notified,
            created_at=now,
        )
        return state, event

    def rollback_edition(self, request: RollbackRequest) -> tuple[CanaryRolloutState, InvalidationEvent]:
        """Roll back to a prior edition by minting a monotonic successor version."""
        now = datetime.now(timezone.utc).isoformat()
        with self.hub.immediate_transaction() as conn:
            state_row = conn.execute(
                "SELECT active_version, config_hash FROM binder_state WHERE id = 1"
            ).fetchone()
            assert state_row is not None
            cur_active = int(state_row["active_version"])
            old_hash = str(state_row["config_hash"])
            if request.expected_version != cur_active:
                raise ConflictVersionError(request.expected_version, cur_active)

            target_row = conn.execute(
                "SELECT edition_tag, payload_json FROM binder_editions WHERE version = ?",
                (request.target_version,),
            ).fetchone()
            if target_row is None:
                raise ValueError(f"Rollback target version not found: {request.target_version}")

            max_row = conn.execute("SELECT MAX(version) AS max_v FROM binder_editions").fetchone()
            next_version = int(max_row["max_v"]) + 1
            target_payload = json.loads(str(target_row["payload_json"]))
            new_hash = self.compute_config_hash(next_version, None, 0, target_payload, None)

            conn.execute(
                "UPDATE binder_editions SET status = 'ROLLED_BACK' WHERE version = ?",
                (cur_active,),
            )
            conn.execute(
                """
                INSERT INTO binder_editions (
                    version, edition_tag, description, payload_json, config_hash, created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_version,
                    f"rollback-to-v{request.target_version}",
                    f"Rollback from v{cur_active} to v{request.target_version}: {request.reason}",
                    str(target_row["payload_json"]),
                    new_hash,
                    now,
                    "ACTIVE",
                ),
            )
            conn.execute(
                """
                UPDATE binder_state
                SET active_version = ?, canary_version = NULL, canary_ratio = 0, config_hash = ?, updated_at = ?
                WHERE id = 1
                """,
                (next_version, new_hash, now),
            )
            notified = self._sync_downstream_services(target_payload, new_hash)
            conn.execute(
                """
                INSERT INTO config_invalidation_events (
                    action, old_hash, new_hash, version, subscribers_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("ROLLBACK", old_hash, new_hash, next_version, json.dumps(list(notified)), now),
            )

        state = CanaryRolloutState(
            active_version=next_version,
            canary_version=None,
            canary_ratio=0,
            config_hash=new_hash,
            updated_at=now,
        )
        event = InvalidationEvent(
            action="ROLLBACK",
            old_hash=old_hash,
            new_hash=new_hash,
            version=next_version,
            notified_modules=notified,
            created_at=now,
        )
        return state, event

    def route_request(self, request_key: str) -> RouteAssignment:
        """Deterministically route a query into active or canary dictionary slice."""
        state = self.get_state()
        digest = hashlib.sha256(request_key.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % 100
        use_canary = (
            state.canary_version is not None
            and state.canary_ratio > 0
            and bucket < state.canary_ratio
        )
        routed_ver = state.canary_version if use_canary and state.canary_version is not None else state.active_version
        edition = self.get_edition(routed_ver)
        return RouteAssignment(
            request_key=request_key,
            bucket=bucket,
            is_canary=use_canary,
            routed_version=routed_ver,
            config_hash=state.config_hash,
            payload=edition.payload,
        )
