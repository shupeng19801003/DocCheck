"""SR-021 signature_stamp_audit 分段 / 委派 / 程序化汇总单元测试。"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.programmatic_sr021 import build_sr021_programmatic_review
from app.signature_stamp_audit import (
    _matching_funds_stamp_delegate,
    run_signature_stamp_audit,
    segment_entity_qualification_pages,
)


class TestEvidenceLocationsSkipped(unittest.TestCase):
    def test_skipped_no_pdf_rows_have_empty_locations(self) -> None:
        out = run_signature_stamp_audit(
            checklist_path_str="docs/sr021-signature-stamp-checklist.json",
            pdf_bytes=None,
            page_texts=[],
            section_page_index={},
            integrity_commitment_bundle=None,
            matching_funds_consistency=None,
            vision_enabled=False,
            vision=None,
        )
        self.assertEqual(out.get("status"), "skipped_no_pdf")
        for r in out.get("checklist_results") or []:
            if isinstance(r, dict):
                self.assertEqual(r.get("evidence_locations"), [])


class TestQualificationSegments(unittest.TestCase):
    def test_segment_merges_continuation_splits_on_fin_doc_title(self) -> None:
        page_texts = [""] * 30
        page_texts[9] = "营业执照\n副本"
        page_texts[10] = "续表内容\n..."
        page_texts[11] = "财务报表\n资产负债表"
        s = segment_entity_qualification_pages(page_texts, [10, 11, 12])
        self.assertEqual(s, [[10, 11], [12]])

    def test_attachment_numbering_starts_segment(self) -> None:
        page_texts = [""] * 20
        page_texts[4] = "附件3、经营状况"
        page_texts[5] = "审计报告\n注册会计师"
        segs = segment_entity_qualification_pages(page_texts, [5, 6])
        self.assertEqual(segs, [[5], [6]])


class TestMatchingFundsDelegate(unittest.TestCase):
    def test_mismatch_stamp_present_maps_missing_seal(self) -> None:
        m = {
            "status": "ok",
            "checks": {
                "stamps_present_per_unit": {"verdict": "mismatch"},
                "stamps_legitimate_per_unit": {"verdict": "ok"},
            },
        }
        self.assertEqual(_matching_funds_stamp_delegate(m)[0], "missing_seal")

    def test_phase_pending_uncertain(self) -> None:
        self.assertEqual(_matching_funds_stamp_delegate({"status": "phase_pending"})[0], "uncertain")


class TestRunSignatureStampAuditMocks(unittest.TestCase):
    def _minimal_spi_entity(self) -> dict:
        return {
            "blocks": [
                {
                    "key": "entity_qualification",
                    "page_range": {"start": 1, "end": 3},
                    "status": "located",
                },
                {"key": "cooperation_agreement", "page_range": {"start": 9, "end": 9}},
            ]
        }

    @patch(
        "app.signature_stamp_audit.call_vision_for_signature_stamp_page",
        autospec=True,
    )
    def test_first_pages_only_budget(self, mock_vision: MagicMock) -> None:
        mock_vision.return_value = {
            "result_source": "ok",
            "page_role": "其它",
            "has_red_official_seal": True,
            "has_handwritten_signature": False,
            "notes": "",
        }
        pts = ["营业执照\n"] + ["正文续"] + ["财务报表\n资产负债表"] + ([""] * 20)
        out = run_signature_stamp_audit(
            checklist_path_str="docs/sr021-signature-stamp-checklist.json",
            pdf_bytes=b"x",
            page_texts=pts,
            section_page_index=self._minimal_spi_entity(),
            integrity_commitment_bundle={
                "status": "ok",
                "unit_results": [
                    {"expected_name": "A", "status": "ok", "matched_page": 12}
                ],
                "leader_results": [
                    {"expected_name": "B", "status": "ok", "matched_page": 13}
                ],
            },
            matching_funds_consistency={
                "status": "ok",
                "commitment_source_pages": [20, 21],
                "extracted": {
                    "by_unit_from_narrative": {"source_page": 19},
                    "by_unit_from_commitments": [
                        {"unit_name": "甲方", "source_page": 20},
                    ],
                },
                "checks": {
                    "stamps_present_per_unit": {"verdict": "ok"},
                    "stamps_legitimate_per_unit": {"verdict": "ok"},
                },
            },
            vision_enabled=True,
            vision={
                "base_url": "http://x",
                "api_key": "k",
                "model": "m",
                "timeout_s": 1,
                "max_retries": 0,
                "max_pages": 10,
                "render_dpi": 72,
            },
        )
        self.assertGreaterEqual(mock_vision.call_count, 1)
        self.assertEqual(out.get("schema_version"), "2.1.0")
        first_arg_pages = {c.kwargs["page_no_1based"] for c in mock_vision.call_args_list}
        self.assertTrue(first_arg_pages.issubset({1, 3}), first_arg_pages)
        rows = {r["id"]: r for r in out.get("checklist_results", []) if isinstance(r, dict)}
        self.assertEqual(rows["cooperation_agreement"]["source"], "reference_sr018_no_vision_rescan")
        coop_locs = rows["cooperation_agreement"].get("evidence_locations") or []
        self.assertTrue(coop_locs)
        self.assertEqual(coop_locs[0].get("page"), 9)
        self.assertIn(9, coop_locs[0].get("pages") or [])
        self.assertEqual(rows["self_funding_proof"]["source"], "reuse_matching_funds_stamps")
        sf = rows["self_funding_proof"].get("evidence_locations") or []
        self.assertTrue(any(loc.get("page") == 19 for loc in sf))
        self.assertTrue(any(loc.get("page") == 20 for loc in sf))
        self.assertEqual(rows["integrity_commitments"]["source"], "reuse_integrity_commitment_bundle")
        integ = rows["integrity_commitments"].get("evidence_locations") or []
        pages_i = {loc.get("page") for loc in integ if isinstance(loc.get("page"), int)}
        self.assertIn(12, pages_i)
        self.assertIn(13, pages_i)
        self.assertEqual(rows["entity_qualification"]["source"], "visual_scan")
        ent_locs = rows["entity_qualification"].get("evidence_locations") or []
        self.assertTrue(ent_locs)
        self.assertEqual(
            ent_locs[0].get("anchor_source"),
            "signature_stamp_audit.per_page_observations",
        )


class TestProgrammaticSR021(unittest.TestCase):
    def test_overall_pass_when_weighted_rows_ok(self) -> None:
        audit = {
            "status": "ok",
            "checklist_results": [
                {
                    "id": "entity_qualification",
                    "label_zh": "资质",
                    "status": "ok",
                    "rationale": "x",
                    "counts_toward_overall_worst": True,
                },
                {
                    "id": "self_funding_proof",
                    "label_zh": "自筹",
                    "status": "ok",
                    "rationale": "y",
                    "counts_toward_overall_worst": True,
                },
                {
                    "id": "integrity_commitments",
                    "label_zh": "诚信",
                    "status": "ok",
                    "rationale": "z",
                    "counts_toward_overall_worst": True,
                },
                {
                    "id": "cooperation_agreement",
                    "label_zh": "联合体",
                    "status": "ok",
                    "rationale": "SR-018",
                    "counts_toward_overall_worst": False,
                },
            ],
        }
        p = build_sr021_programmatic_review(audit)
        self.assertEqual(p["overall_review_result"], "通过")


if __name__ == "__main__":
    unittest.main()
