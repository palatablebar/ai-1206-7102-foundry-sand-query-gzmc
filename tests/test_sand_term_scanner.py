"""Unit tests for sand_term_scanner dirty text cleaning and exact offset mapping."""

from __future__ import annotations

import unittest

from foundry_sand_query.sand_term_scanner import (
    SandTermScannerService,
    ScanOptions,
    TokenKind,
)


class TestSandTermScanner(unittest.TestCase):
    """Test cases for workshop query normalization and char/byte span projection."""

    def setUp(self) -> None:
        self.scanner = SandTermScannerService()

    def test_strip_bom_and_cf_preserves_exact_char_and_byte_spans(self) -> None:
        raw = "\ufeff\u200b50/100目\u200d 宝珠砂\u200c"
        res = self.scanner.scan(raw)
        self.assertEqual(res.diagnostics.bom_count, 1)
        self.assertEqual(res.diagnostics.stripped_cf_count, 4)
        self.assertEqual(res.normalized_text, "50/100目 宝珠砂")
        mesh_tok = res.tokens[0]
        sand_tok = res.tokens[1]
        self.assertEqual(mesh_tok.kind, TokenKind.MESH_SPEC)
        self.assertEqual(raw[mesh_tok.char_start:mesh_tok.char_end], "50/100目")
        self.assertTrue(self.scanner.verify_span_roundtrip(raw, mesh_tok))
        self.assertEqual(raw[sand_tok.char_start:sand_tok.char_end], "宝珠砂")
        self.assertTrue(self.scanner.verify_span_roundtrip(raw, sand_tok))

    def test_intervening_zero_width_inside_term_maps_full_raw_envelope(self) -> None:
        raw = "耐火 宝\u200d珠砂 高锰钢"
        res = self.scanner.scan(raw)
        sand_tok = next(t for t in res.tokens if t.text == "宝珠砂")
        self.assertEqual(sand_tok.crossed_format_chars, 1)
        self.assertEqual(raw[sand_tok.char_start:sand_tok.char_end], "宝\u200d珠砂")
        self.assertTrue(self.scanner.verify_span_roundtrip(raw, sand_tok))

    def test_fullwidth_nfkc_projection_back_to_raw_offsets(self) -> None:
        raw = "５０／１００目　１５６０℃"
        res = self.scanner.scan(raw)
        self.assertGreaterEqual(res.diagnostics.fullwidth_clusters, 7)
        self.assertEqual(res.tokens[0].text, "50/100目")
        self.assertEqual(raw[res.tokens[0].char_start:res.tokens[0].char_end], "５０／１００目")
        temp_tok = res.tokens[1]
        self.assertEqual(temp_tok.kind, TokenKind.TEMP_C)
        self.assertEqual(temp_tok.text, "1560°C")
        self.assertEqual(raw[temp_tok.char_start:temp_tok.char_end], "１５６０℃")
        self.assertTrue(self.scanner.verify_span_roundtrip(raw, temp_tok))

    def test_combining_grapheme_clusters_preserve_original_char_and_byte_bounds(self) -> None:
        raw = "cafe\u0301 70/140目 低氮酚醛"
        res = self.scanner.scan(raw)
        self.assertEqual(res.diagnostics.combining_clusters, 1)
        first = res.tokens[0]
        self.assertTrue(first.has_combining_marks)
        self.assertEqual(first.text, "café")
        self.assertEqual(raw[first.char_start:first.char_end], "cafe\u0301")
        self.assertEqual(
            raw.encode("utf-8")[first.byte_start:first.byte_end].decode("utf-8"),
            "cafe\u0301",
        )

    def test_token_kind_classification_covers_foundry_entities(self) -> None:
        raw = "70/140目 AFS85 灼减量2.4% 抗弯强度4.6MPa 铬铁矿砂 低氮酚醛树脂砂 ZGMn13 防粘砂 1580℃"
        res = self.scanner.scan(raw)
        kinds = {t.text: t.kind for t in res.tokens}
        self.assertEqual(kinds["70/140目"], TokenKind.MESH_SPEC)
        self.assertEqual(kinds["AFS85"], TokenKind.AFS_SPEC)
        self.assertEqual(kinds["灼减量2.4%"], TokenKind.LOI_SPEC)
        self.assertEqual(kinds["抗弯强度4.6MPa"], TokenKind.STRENGTH_SPEC)
        self.assertEqual(kinds["铬铁矿砂"], TokenKind.BASE_SAND)
        self.assertEqual(kinds["低氮酚醛树脂砂"], TokenKind.RESIN_BINDER)
        self.assertEqual(kinds["ZGMn13"], TokenKind.ALLOY_GRADE)
        self.assertEqual(kinds["防粘砂"], TokenKind.PROCESS_INTENT)
        self.assertEqual(kinds["1580°C"], TokenKind.TEMP_C)

    def test_empty_and_format_only_input_returns_zero_tokens(self) -> None:
        res = self.scanner.scan("\ufeff\u200b\u200c\u3000")
        self.assertEqual(res.tokens, ())
        self.assertEqual(res.normalized_text.strip(), "")
        self.assertEqual(res.diagnostics.bom_count, 1)

    def test_rejects_non_string_input(self) -> None:
        scanner = SandTermScannerService(ScanOptions(lowercase_ascii=True))
        with self.assertRaises(TypeError):
            scanner.scan(12345)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
