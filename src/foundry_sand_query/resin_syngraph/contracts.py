"""Data contracts for foundry sand synonym graph condensation and beam rewriting."""

from __future__ import annotations

from dataclasses import dataclass, field


class CycleDetectedError(ValueError):
    """Raised when strict cycle validation detects non-trivial cycles in the graph."""

    def __init__(self, cycle_paths: tuple[tuple[str, ...], ...]) -> None:
        self.cycle_paths = cycle_paths
        formatted = "; ".join(" -> ".join(path) for path in cycle_paths)
        super().__init__(f"Synonym graph contains cycles: {formatted}")


@dataclass(frozen=True)
class SynEdge:
    """Directed weighted synonym edge between sand/resin/alloy terms."""

    source: str
    target: str
    weight: float
    edge_type: str = "material_alias"
    min_refractory_c: int = 1400

    def edge_key(self) -> str:
        """Canonical string key used for canary weight overrides."""
        return f"{self.source}->{self.target}"


@dataclass(frozen=True)
class SccComponent:
    """Strongly connected component collapsed into a canonical representative."""

    component_id: int
    canonical: str
    members: tuple[str, ...]
    is_cyclic: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize SCC component."""
        return {
            "component_id": self.component_id,
            "canonical": self.canonical,
            "members": list(self.members),
            "is_cyclic": self.is_cyclic,
        }


@dataclass(frozen=True)
class GraphValidationReport:
    """Structural summary of SCC condensation and DAG acyclicity verification."""

    node_count: int
    edge_count: int
    scc_count: int
    cyclic_scc_count: int
    cycle_paths: tuple[tuple[str, ...], ...]
    dag_edge_count: int
    is_acyclic_dag: bool


@dataclass(frozen=True)
class RewriteCandidate:
    """Single beam-search rewrite expansion derived from the condensed DAG."""

    seed_term: str
    rewritten_term: str
    path: tuple[str, ...]
    score: float
    min_refractory_c: int
    canary_boosted: bool = False

    def to_dict(self) -> dict[str, object]:
        """Serialize rewrite candidate."""
        return {
            "seed_term": self.seed_term,
            "rewritten_term": self.rewritten_term,
            "path": list(self.path),
            "score": round(self.score, 4),
            "min_refractory_c": self.min_refractory_c,
            "canary_boosted": self.canary_boosted,
        }


@dataclass(frozen=True)
class RewriteTreeResult:
    """Cached query rewrite result bound to a dictionary config_hash."""

    config_hash: str
    canary_active: bool
    cache_hit: bool
    candidates: tuple[RewriteCandidate, ...]
    canonical_map: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """Serialize rewrite tree result."""
        return {
            "config_hash": self.config_hash,
            "canary_active": self.canary_active,
            "cache_hit": self.cache_hit,
            "candidates": [cand.to_dict() for cand in self.candidates],
            "canonical_map": dict(self.canonical_map),
        }
