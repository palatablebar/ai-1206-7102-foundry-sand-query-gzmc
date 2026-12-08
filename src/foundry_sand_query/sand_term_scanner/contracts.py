"""Data contracts for foundry query term scanning and offset projection."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TokenKind(str, Enum):
    """Semantic classification of scanned foundry workshop tokens."""

    MESH_SPEC = "MESH_SPEC"
    AFS_SPEC = "AFS_SPEC"
    LOI_SPEC = "LOI_SPEC"
    STRENGTH_SPEC = "STRENGTH_SPEC"
    TEMP_C = "TEMP_C"
    BASE_SAND = "BASE_SAND"
    RESIN_BINDER = "RESIN_BINDER"
    ALLOY_GRADE = "ALLOY_GRADE"
    PROCESS_INTENT = "PROCESS_INTENT"
    GENERAL = "GENERAL"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ScanOptions:
    """Configuration options controlling normalization and token classification."""

    strip_bom: bool = True
    strip_format_chars: bool = True
    apply_nfkc: bool = True
    preserve_combining_spans: bool = True
    lowercase_ascii: bool = False


@dataclass(frozen=True)
class ScannedToken:
    """Normalized token anchored back to raw character and UTF-8 byte spans."""

    text: str
    raw_slice: str
    kind: TokenKind
    char_start: int
    char_end: int
    byte_start: int
    byte_end: int
    norm_start: int
    norm_end: int
    has_combining_marks: bool = False
    crossed_format_chars: int = 0

    def to_dict(self) -> dict[str, object]:
        """Serialize token fields into a JSON-compatible dictionary."""
        return {
            "text": self.text,
            "raw_slice": self.raw_slice,
            "kind": self.kind.value,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "byte_start": self.byte_start,
            "byte_end": self.byte_end,
            "norm_start": self.norm_start,
            "norm_end": self.norm_end,
            "has_combining_marks": self.has_combining_marks,
            "crossed_format_chars": self.crossed_format_chars,
        }


@dataclass(frozen=True)
class ScanDiagnostics:
    """Diagnostic counters describing cleaned input artifacts."""

    raw_char_len: int
    raw_byte_len: int
    normalized_char_len: int
    bom_count: int
    stripped_cf_count: int
    stripped_cf_offsets: tuple[int, ...] = field(default_factory=tuple)
    fullwidth_clusters: int = 0
    combining_clusters: int = 0

    def to_dict(self) -> dict[str, object]:
        """Serialize diagnostic metrics."""
        return {
            "raw_char_len": self.raw_char_len,
            "raw_byte_len": self.raw_byte_len,
            "normalized_char_len": self.normalized_char_len,
            "bom_count": self.bom_count,
            "stripped_cf_count": self.stripped_cf_count,
            "stripped_cf_offsets": list(self.stripped_cf_offsets),
            "fullwidth_clusters": self.fullwidth_clusters,
            "combining_clusters": self.combining_clusters,
        }


@dataclass(frozen=True)
class TermScanResult:
    """Full output of scanning and normalizing a foundry sand search query."""

    raw_text: str
    normalized_text: str
    tokens: tuple[ScannedToken, ...]
    diagnostics: ScanDiagnostics

    def token_texts(self) -> list[str]:
        """Return normalized token surface forms in scan order."""
        return [tok.text for tok in self.tokens]

    def to_dict(self) -> dict[str, object]:
        """Serialize full scan result."""
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "tokens": [tok.to_dict() for tok in self.tokens],
            "diagnostics": self.diagnostics.to_dict(),
        }
