"""POI enrich：程序化证据注入与字符区间/几何回补。"""

from __future__ import annotations

import unittest

from app.evidence_geom import char_span_for_quote, geometry_for_page_quote
from app.evidence_enrich import enrich_review_items_evidence_poi


class TestCharSpan(unittest.TestCase):
    def test_exact_match(self) -> None:
        s = char_span_for_quote("prefix 配套经费中段 suffix", "配套经费中段")
        self.assertEqual(s, (7, 13))

    def test_short_quote_returns_none(self) -> None:
        self.assertIsNone(char_span_for_quote("abc", "a"))


class TestInjectProgrammatic(unittest.TestCase):
    def test_sr019_001_unit_pages(self) -> None:
        item = {
            "rule_code": "SR-019-001",
            "review_method": "programmatic",
            "evidence": [],
            "conclusion": "通过",
        }
        integrity = {"unit_results": [{"matched_page": 3, "expected_name": "甲单位"}]}
        enriched = enrich_review_items_evidence_poi(
            [item],
            pdf_bytes=None,
            page_texts=[],
            page_count=10,
            meta_warnings=[],
            section_page_index=None,
            matching_funds=None,
            integrity_review=integrity,
            signature_stamp_audit=None,
            enable_pdf_geometry=False,
        )
        ev = enriched[0].get("evidence") or []
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].get("page"), 3)
        self.assertIn("甲单位", ev[0].get("quote", ""))


class TestGeometryForPageQuote(unittest.TestCase):
    def test_returns_rect_or_chars(self) -> None:
        try:
            import fitz  # pylint: disable=import-outside-toplevel
        except ImportError:
            self.skipTest("PyMuPDF (fitz) not installed")

        doc = fitz.open()
        page = doc.new_page()
        needle = "DocCheckPOITestPhrase"
        page.insert_text((72, 120), needle)
        pdf_bytes = doc.tobytes()
        doc.close()

        d2 = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            txt = d2[0].get_text()
        finally:
            d2.close()

        geo = geometry_for_page_quote(pdf_bytes, 1, needle, page_text=txt)
        self.assertIsNotNone(geo)
        assert geo is not None
        self.assertEqual(geo.get("coord_space"), "pdf_user_space")
        self.assertTrue("rect_pdf" in geo or "char_start" in geo)

