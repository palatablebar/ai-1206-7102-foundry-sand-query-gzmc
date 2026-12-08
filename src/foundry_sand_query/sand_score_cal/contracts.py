"""Data contracts for temperature-scaled logit calibration and OOD energy gating."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class OodStatus(str, Enum):
    """In-distribution vs out-of-distribution rejection status."""

    IN_DISTRIBUTION = "IN_DISTRIBUTION"
    OOD_ENERGY_REJECTED = "OOD_ENERGY_REJECTED"
    OOD_LOW_DOMAIN_SIGNAL = "OOD_LOW_DOMAIN_SIGNAL"
    EMPTY_CANDIDATES = "EMPTY_CANDIDATES"


@dataclass(frozen=True)
class CalibrationConfig:
    """Parameters governing temperature scaling and energy-based OOD thresholding."""

    temperature: float = 1.25
    energy_threshold: float = -1.35
    min_top_prob: float = 0.28
    min_domain_coverage: float = 0.15

    def __post_init__(self) -> None:
        if self.temperature <= 0.0:
            raise ValueError("temperature must be strictly positive")


@dataclass(frozen=True)
class ScoreCandidate:
    """Raw candidate logit prior to shift-stabilized LogSumExp calibration."""

    item_id: str
    label: str
    raw_logit: float


@dataclass(frozen=True)
class CalibratedCandidate:
    """Calibrated probability and normalized log-probability for one candidate."""

    item_id: str
    label: str
    raw_logit: float
    scaled_logit: float
    probability: float
    log_probability: float

    def to_dict(self) -> dict[str, object]:
        """Serialize calibrated candidate score."""
        return {
            "item_id": self.item_id,
            "label": self.label,
            "raw_logit": round(self.raw_logit, 6),
            "scaled_logit": round(self.scaled_logit, 6),
            "probability": round(self.probability, 8),
            "log_probability": round(self.log_probability, 6),
        }


@dataclass(frozen=True)
class CalibrationResult:
    """Full calibration output including free energy and OOD rejection decision."""

    ood_status: OodStatus
    ood_rejected: bool
    rejection_reason: str | None
    log_sum_exp: float
    free_energy: float
    top_probability: float
    probability_sum: float
    candidates: tuple[CalibratedCandidate, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize calibration summary."""
        return {
            "ood_status": self.ood_status.value,
            "ood_rejected": self.ood_rejected,
            "rejection_reason": self.rejection_reason,
            "log_sum_exp": round(self.log_sum_exp, 6),
            "free_energy": round(self.free_energy, 6),
            "top_probability": round(self.top_probability, 8),
            "probability_sum": round(self.probability_sum, 8),
            "candidates": [c.to_dict() for c in self.candidates],
        }
