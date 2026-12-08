"""Dirty workshop query scanner with NFKC, Cf stripping, and exact offset projection."""

from __future__ import annotations

import re
import unicodedata

from foundry_sand_query.sand_term_scanner.contracts import (
    ScanDiagnostics,
    ScanOptions,
    ScannedToken,
    TermScanResult,
    TokenKind,
)

_COMBINING_CATEGORIES = {"Mn", "Mc", "Me"}

_BASE_SAND_TERMS = {
    "宝珠砂", "电熔陶粒砂", "球形陶粒砂", "宝珠覆膜砂", "宝珠", "耐高温宝珠砂",
    "低膨胀宝珠砂", "铬铁矿砂", "铬矿砂", "铬矿", "锆英砂", "锆砂",
    "刚玉砂", "电熔刚玉砂", "石英砂", "硅砂", "普通石英砂", "擦洗石英砂",
    "石英覆膜砂", "再生砂", "热法再生覆膜砂", "镁橄榄石砂",
}
_RESIN_TERMS = {
    "低氮酚醛树脂砂", "低氮酚醛", "低氮树脂", "低氮低发气覆膜砂",
    "高氨树脂", "高强高氨酚醛砂", "酚醛树脂砂", "覆膜砂", "乌洛托品酚醛",
}
_ALLOY_TERMS = {
    "高锰钢", "铸钢", "灰铁", "球铁", "球墨铸铁", "铝合金", "合金铸钢",
}
_PROCESS_TERMS = {"防粘砂", "防脉纹", "薄壁", "耐冲刷", "低发气", "低膨胀"}

_TOKEN_PATTERN = re.compile(
    r"(?:"
    r"\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*目"
    r"|\d+(?:\.\d+)?\s*目"
    r"|(?:AFS|afs)\s*\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?"
    r"|(?:细度模数|AFS细度)\s*\d+(?:\.\d+)?"
    r"|(?:灼减量|LOI|loi)\s*\d+(?:\.\d+)?\s*%?"
    r"|(?:抗弯强度|热态抗弯)\s*\d+(?:\.\d+)?\s*(?:MPa|mpa)?"
    r"|\d+(?:\.\d+)?\s*(?:°C|℃|度)"
    r"|\d+(?:\.\d+)?\s*(?:MPa|mpa|%)"
    r"|(?:ZG|QT|HT|ZL)[A-Za-z0-9-]+"
    r"|(?:宝珠覆膜砂|电熔陶粒砂|球形陶粒砂|耐高温宝珠砂|低膨胀宝珠砂|宝珠砂|宝珠|"
    r"铬铁矿砂|铬矿砂|铬矿|锆英砂|锆砂|电熔刚玉砂|刚玉砂|"
    r"普通石英砂|擦洗石英砂|石英覆膜砂|石英砂|硅砂|热法再生覆膜砂|再生砂|"
    r"低氮酚醛树脂砂|低氮低发气覆膜砂|高强高氨酚醛砂|低氮酚醛|低氮树脂|高氨树脂|酚醛树脂砂|覆膜砂|"
    r"高锰钢|合金铸钢|球墨铸铁|铸钢|灰铁|球铁|铝合金|防粘砂|防脉纹|薄壁)"
    r"|[\u4e00-\u9fff]+"
    r"|[A-Za-z0-9\u00C0-\u024F]+(?:[._/-][A-Za-z0-9\u00C0-\u024F]+)*"
    r"|[^\s]"
    r")"
)


class SandTermScannerService:
    """Scans dirty workshop queries while preserving raw char and UTF-8 byte offsets."""

    def __init__(self, options: ScanOptions | None = None) -> None:
        self.options = options or ScanOptions()

    @staticmethod
    def _build_utf8_byte_offsets(raw_text: str) -> list[int]:
        offsets = [0]
        total = 0
        for ch in raw_text:
            total += len(ch.encode("utf-8"))
            offsets.append(total)
        return offsets

    @staticmethod
    def _classify_token(surface: str) -> TokenKind:
        compact = surface.replace(" ", "")
        if re.fullmatch(r"\d+(?:\.\d+)?/\d+(?:\.\d+)?目|\d+(?:\.\d+)?目", compact):
            return TokenKind.MESH_SPEC
        if re.fullmatch(r"(?:AFS|细度模数|AFS细度)\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?", compact, re.I):
            return TokenKind.AFS_SPEC
        if re.fullmatch(r"(?:灼减量|LOI)\d+(?:\.\d+)?%?", compact, re.I):
            return TokenKind.LOI_SPEC
        if re.fullmatch(r"(?:抗弯强度|热态抗弯)\d+(?:\.\d+)?(?:MPa)?|\d+(?:\.\d+)?MPa", compact, re.I):
            return TokenKind.STRENGTH_SPEC
        if re.fullmatch(r"\d+(?:\.\d+)?(?:°C|℃|度)", compact):
            return TokenKind.TEMP_C
        if compact in _BASE_SAND_TERMS:
            return TokenKind.BASE_SAND
        if compact in _RESIN_TERMS:
            return TokenKind.RESIN_BINDER
        if compact in _ALLOY_TERMS or re.fullmatch(r"(?:ZG|QT|HT|ZL)[A-Za-z0-9-]+", compact):
            return TokenKind.ALLOY_GRADE
        if compact in _PROCESS_TERMS:
            return TokenKind.PROCESS_INTENT
        if re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9._/-]+", compact):
            return TokenKind.GENERAL
        return TokenKind.UNKNOWN

    def scan(self, raw_text: str) -> TermScanResult:
        """Normalize raw workshop input and extract tokens with exact raw spans."""
        if not isinstance(raw_text, str):
            raise TypeError("raw_text must be a str")

        byte_offsets = self._build_utf8_byte_offsets(raw_text)
        norm_chars: list[str] = []
        norm_to_raw_span: list[tuple[int, int]] = []
        norm_combining_flags: list[bool] = []
        stripped_cf_offsets: list[int] = []
        bom_count = 0
        fullwidth_clusters = 0
        combining_clusters = 0

        idx = 0
        n_raw = len(raw_text)
        while idx < n_raw:
            ch = raw_text[idx]
            cat = unicodedata.category(ch)
            if (self.options.strip_bom and ch == "\ufeff") or (
                self.options.strip_format_chars and cat == "Cf"
            ):
                if ch == "\ufeff":
                    bom_count += 1
                stripped_cf_offsets.append(idx)
                idx += 1
                continue

            cluster_start = idx
            idx += 1
            has_comb = False
            while idx < n_raw:
                nxt = raw_text[idx]
                nxt_cat = unicodedata.category(nxt)
                if nxt_cat in _COMBINING_CATEGORIES:
                    has_comb = True
                    idx += 1
                else:
                    break
            cluster_end = idx
            cluster_raw = raw_text[cluster_start:cluster_end]
            if has_comb:
                combining_clusters += 1

            if self.options.apply_nfkc:
                cluster_norm = unicodedata.normalize("NFKC", cluster_raw)
            else:
                cluster_norm = cluster_raw

            if cluster_norm == "\u3000" or (cluster_norm.isspace() and cluster_raw == "\u3000"):
                cluster_norm = " "
            if cluster_raw != cluster_norm and any(
                "\uff01" <= c <= "\uff5e" or c == "\u3000" for c in cluster_raw
            ):
                fullwidth_clusters += 1

            if self.options.lowercase_ascii:
                cluster_norm = "".join(
                    c.lower() if "A" <= c <= "Z" else c for c in cluster_norm
                )

            if not cluster_norm:
                continue

            for n_ch in cluster_norm:
                norm_chars.append(n_ch)
                norm_to_raw_span.append((cluster_start, cluster_end))
                norm_combining_flags.append(has_comb)

        normalized_text = "".join(norm_chars)
        cf_set = set(stripped_cf_offsets)
        tokens: list[ScannedToken] = []

        for match in _TOKEN_PATTERN.finditer(normalized_text):
            n_start, n_end = match.span()
            if n_start >= n_end:
                continue
            token_text = match.group(0)
            if not token_text.strip():
                continue

            raw_char_start = norm_to_raw_span[n_start][0]
            raw_char_end = norm_to_raw_span[n_end - 1][1]
            raw_byte_start = byte_offsets[raw_char_start]
            raw_byte_end = byte_offsets[raw_char_end]
            crossed_cf = sum(
                1 for off in cf_set if raw_char_start <= off < raw_char_end
            )
            has_comb_tok = any(norm_combining_flags[n_start:n_end])

            tokens.append(
                ScannedToken(
                    text=token_text,
                    raw_slice=raw_text[raw_char_start:raw_char_end],
                    kind=self._classify_token(token_text),
                    char_start=raw_char_start,
                    char_end=raw_char_end,
                    byte_start=raw_byte_start,
                    byte_end=raw_byte_end,
                    norm_start=n_start,
                    norm_end=n_end,
                    has_combining_marks=has_comb_tok,
                    crossed_format_chars=crossed_cf,
                )
            )

        diagnostics = ScanDiagnostics(
            raw_char_len=len(raw_text),
            raw_byte_len=byte_offsets[-1],
            normalized_char_len=len(normalized_text),
            bom_count=bom_count,
            stripped_cf_count=len(stripped_cf_offsets),
            stripped_cf_offsets=tuple(stripped_cf_offsets),
            fullwidth_clusters=fullwidth_clusters,
            combining_clusters=combining_clusters,
        )
        return TermScanResult(
            raw_text=raw_text,
            normalized_text=normalized_text,
            tokens=tuple(tokens),
            diagnostics=diagnostics,
        )

    @staticmethod
    def verify_span_roundtrip(raw_text: str, token: ScannedToken) -> bool:
        """Verify that raw char and UTF-8 byte slices decode to the exact same fragment."""
        char_slice = raw_text[token.char_start:token.char_end]
        raw_bytes = raw_text.encode("utf-8")
        byte_slice = raw_bytes[token.byte_start:token.byte_end].decode("utf-8")
        return char_slice == token.raw_slice and byte_slice == token.raw_slice
