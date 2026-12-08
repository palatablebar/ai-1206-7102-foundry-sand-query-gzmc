"""Data contracts for AFS grain fineness, sieve distributions, and pouring bands."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class GrainNormStatus(str, Enum):
    """Outcome classification for grain size and binder normalization."""

    PARSED = "PARSED"
    ESTIMATED_FROM_MESH = "ESTIMATED_FROM_MESH"
    DEFAULTS_APPLIED = "DEFAULTS_APPLIED"
    INVALID_RANGE = "INVALID_RANGE"


@dataclass(frozen=True)
class SieveDistribution:
    """Normalized ASTM/GB foundry sieve distribution and AFS fineness number."""

    mesh_spec: str
    coarse_mesh: int
    fine_mesh: int
    afs_gfn: float
    sieve_weights: dict[int, float]
    dominant_sieves: tuple[int, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize sieve distribution into JSON-friendly dictionary."""
        return {
            "mesh_spec": self.mesh_spec,
            "coarse_mesh": self.coarse_mesh,
            "fine_mesh": self.fine_mesh,
            "afs_gfn": round(self.afs_gfn, 2),
            "sieve_weights": {str(k): round(v, 4) for k, v in self.sieve_weights.items()},
            "dominant_sieves": list(self.dominant_sieves),
        }


@dataclass(frozen=True)
class ResinQualitySpec:
    """Extracted resin binder parameters including LOI and bending strength."""

    sand_base_key: str
    sand_base_cn: str
    resin_grade: str
    loi_pct: float
    bending_mpa: float
    refractoriness_c: int
    gas_porosity_risk: str

    def to_dict(self) -> dict[str, object]:
        """Serialize resin quality parameters."""
        return {
            "sand_base_key": self.sand_base_key,
            "sand_base_cn": self.sand_base_cn,
            "resin_grade": self.resin_grade,
            "loi_pct": round(self.loi_pct, 2),
            "bending_mpa": round(self.bending_mpa, 2),
            "refractoriness_c": self.refractoriness_c,
            "gas_porosity_risk": self.gas_porosity_risk,
        }


@dataclass(frozen=True)
class PouringTempBand:
    """Target alloy casting family and safe pouring temperature window in Celsius."""

    alloy_family: str
    min_temp_c: int
    max_temp_c: int
    requested_temp_c: int | None
    within_sand_limit: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize pouring temperature band."""
        return {
            "alloy_family": self.alloy_family,
            "min_temp_c": self.min_temp_c,
            "max_temp_c": self.max_temp_c,
            "requested_temp_c": self.requested_temp_c,
            "within_sand_limit": self.within_sand_limit,
        }


@dataclass(frozen=True)
class GrainNormRequest:
    """Input payload for AFS fineness and coated sand quality normalization."""

    query_text: str
    alloy_hint: str | None = None
    pouring_temp_c: int | None = None


@dataclass(frozen=True)
class GrainNormResult:
    """Normalized coated sand technical profile derived from query text."""

    status: GrainNormStatus
    sieve: SieveDistribution
    quality: ResinQualitySpec
    pouring_band: PouringTempBand
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize full grain normalization result."""
        return {
            "status": self.status.value,
            "sieve": self.sieve.to_dict(),
            "quality": self.quality.to_dict(),
            "pouring_band": self.pouring_band.to_dict(),
            "warnings": list(self.warnings),
        }
