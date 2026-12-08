"""Data contracts for refractory safety gates and priority-tier conflict resolution."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum


class RuleTier(IntEnum):
    """Explicit priority hierarchy; higher numeric rank always wins arbitration."""

    COST_FALLBACK = 100
    THERMAL_EXPANSION = 200
    ALLOY_GRADE = 300
    SAFETY_OVERRIDE = 400

    @classmethod
    def from_name(cls, name: str) -> RuleTier:
        """Resolve tier enum from canonical configuration string."""
        normalized = name.strip().upper()
        if normalized not in cls.__members__:
            raise ValueError(f"Unknown policy tier: {name}")
        return cls[normalized]


class PolicyVerdict(str, Enum):
    """Final per-candidate eligibility verdict after priority arbitration."""

    APPROVED = "APPROVED"
    PENALIZED = "PENALIZED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class PolicyRule:
    """Single refractory or alloy suitability rule with explicit tier rank."""

    rule_id: str
    tier: RuleTier
    sub_priority: int
    title: str
    action: str
    score_delta: float
    reason_code: str
    alloy_patterns: tuple[str, ...] = field(default_factory=tuple)
    target_bases: tuple[str, ...] = field(default_factory=tuple)
    blocked_bases: tuple[str, ...] = field(default_factory=tuple)
    required_resin_traits: tuple[str, ...] = field(default_factory=tuple)
    min_temp_c: int | None = None
    max_temp_c: int | None = None
    temp_gt_c: int | None = None
    blocked_max_refractory_c: int | None = None
    safety_margin_c: int | None = None

    def arbitration_key(self) -> tuple[int, int, str]:
        """Order-independent sorting key descending by tier and sub-priority."""
        return (-int(self.tier), -self.sub_priority, self.rule_id)


@dataclass(frozen=True)
class SandCandidateSpec:
    """Candidate coated sand SKU evaluated by the refractory policy gate."""

    sku: str
    name: str
    sand_base: str
    refractoriness_c: int
    resin_traits: tuple[str, ...]
    thermal_expansion_pct: float
    suitable_alloys: tuple[str, ...]
    pouring_min_c: int
    pouring_max_c: int
    base_logit: float = 1.0


@dataclass(frozen=True)
class PolicyDecisionRecord:
    """Arbitrated verdict and provenance for one coated sand candidate."""

    sku: str
    name: str
    sand_base: str
    verdict: PolicyVerdict
    winning_tier: RuleTier | None
    winning_rule_id: str | None
    adjusted_logit: float
    reason_codes: tuple[str, ...]
    matched_rules: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize policy decision record."""
        return {
            "sku": self.sku,
            "name": self.name,
            "sand_base": self.sand_base,
            "verdict": self.verdict.value,
            "winning_tier": self.winning_tier.name if self.winning_tier else None,
            "winning_rule_id": self.winning_rule_id,
            "adjusted_logit": round(self.adjusted_logit, 4),
            "reason_codes": list(self.reason_codes),
            "matched_rules": list(self.matched_rules),
        }


@dataclass(frozen=True)
class PolicyBatchReport:
    """Aggregated policy evaluation across all catalog candidates for a query."""

    config_hash: str
    alloy_context: str
    pouring_temp_c: int
    cache_hit: bool
    approved: tuple[PolicyDecisionRecord, ...]
    blocked: tuple[PolicyDecisionRecord, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize policy batch report."""
        return {
            "config_hash": self.config_hash,
            "alloy_context": self.alloy_context,
            "pouring_temp_c": self.pouring_temp_c,
            "cache_hit": self.cache_hit,
            "approved_count": len(self.approved),
            "blocked_count": len(self.blocked),
            "approved": [item.to_dict() for item in self.approved],
            "blocked": [item.to_dict() for item in self.blocked],
        }
