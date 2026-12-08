"""Data contracts for SQLite-backed binder dictionary editions and canary routing."""

from __future__ import annotations

from dataclasses import dataclass, field


class ConflictVersionError(RuntimeError):
    """Raised when expected_version does not match the persisted monotonic version."""

    def __init__(self, expected_version: int, actual_version: int) -> None:
        self.expected_version = expected_version
        self.actual_version = actual_version
        super().__init__(
            f"Stale dictionary version lock: expected={expected_version}, actual={actual_version}"
        )


@dataclass(frozen=True)
class BinderEdition:
    """Versioned snapshot of foundry sand synonym and refractory policy rules."""

    version: int
    edition_tag: str
    description: str
    payload: dict[str, object]
    config_hash: str
    created_at: str
    status: str

    def to_dict(self) -> dict[str, object]:
        """Serialize edition summary without dumping redundant giant payloads."""
        return {
            "version": self.version,
            "edition_tag": self.edition_tag,
            "description": self.description,
            "config_hash": self.config_hash,
            "created_at": self.created_at,
            "status": self.status,
            "synonym_edge_count": len(self.payload.get("synonym_edges", [])),
            "policy_rule_count": len(self.payload.get("policy_rules", [])),
        }


@dataclass(frozen=True)
class CanaryRolloutState:
    """Current active edition, optional canary edition, traffic ratio, and config_hash."""

    active_version: int
    canary_version: int | None
    canary_ratio: int
    config_hash: str
    updated_at: str

    def to_dict(self) -> dict[str, object]:
        """Serialize rollout state."""
        return {
            "active_version": self.active_version,
            "canary_version": self.canary_version,
            "canary_ratio": self.canary_ratio,
            "config_hash": self.config_hash,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class InvalidationEvent:
    """Broadcast event emitted to downstream caches when config_hash mutates."""

    action: str
    old_hash: str
    new_hash: str
    version: int
    notified_modules: tuple[str, ...]
    created_at: str

    def to_dict(self) -> dict[str, object]:
        """Serialize invalidation broadcast event."""
        return {
            "action": self.action,
            "old_hash": self.old_hash,
            "new_hash": self.new_hash,
            "version": self.version,
            "notified_modules": list(self.notified_modules),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class PublishRequest:
    """Request to publish a new monotonic dictionary edition."""

    expected_version: int
    edition_tag: str
    description: str
    synonym_patches: tuple[dict[str, object], ...] = field(default_factory=tuple)
    canary_edge_overrides: dict[str, float] = field(default_factory=dict)
    activate_immediately: bool = False
    canary_ratio: int = 0


@dataclass(frozen=True)
class CanaryRequest:
    """Request to update canary edition target and traffic percentage (0..100)."""

    expected_version: int
    canary_version: int | None
    canary_ratio: int


@dataclass(frozen=True)
class RollbackRequest:
    """Request to roll back active dictionary state to a prior historical version."""

    expected_version: int
    target_version: int
    reason: str = "operator_rollback"


@dataclass(frozen=True)
class RouteAssignment:
    """Deterministic traffic routing outcome for a single query request."""

    request_key: str
    bucket: int
    is_canary: bool
    routed_version: int
    config_hash: str
    payload: dict[str, object]
