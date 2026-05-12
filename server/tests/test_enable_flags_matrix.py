"""enable_extraction / enable_sr_review / enable_matching_funds 三联开关（轻量流水线断言）。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.config import Settings
from app.job_pipeline import TIER_A_RULES, run_job_pipeline_sync
from app.rules_loader import try_load_default_rules


def _base_settings(**overrides) -> Settings:
    s = Settings()
    b = s.model_copy(
        update={
            "llm_api_key": "",
            "enable_qichacha_lookup": False,
            "enable_commitment_vision": False,
            "enable_signature_stamp_vision": False,
            "enable_business_license_vision": False,
            "enable_evidence_poi_enrich": False,
            "enable_extract_llm_enrich": False,
            "default_rules_path": "docs/formal-review-rules-SR-2026.json",
            **overrides,
        }
    )
    return b


class TestEnableFlagsMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _rid, _rver, rp = try_load_default_rules("docs/formal-review-rules-SR-2026.json")
        assert rp is not None
        cls.rules_pack = rp

    @patch("app.job_pipeline.run_business_license_scan_extractions")
    @patch("app.job_pipeline.run_signature_stamp_audit")
    @patch("app.job_pipeline.run_integrity_commitment_review")
    @patch("app.job_pipeline.call_unified_profile_extraction_llm", return_value=(None, None))
    @patch("app.job_pipeline.run_llm_rule_batches", return_value=({}, [], {"review_batches": []}))
    def test_matching_funds_off_phase_pending(
        self, _llm, _enrich, _integ, _sig, _biz
    ) -> None:
        _integ.return_value = {"warnings": [], "schema_version": "1.0.0"}
        _sig.return_value = {"warnings": [], "schema_version": "2.0.0"}
        _biz.return_value = {
            "schema_version": "1.0.0",
            "status": "absent",
            "warnings": [],
            "extractions": [],
        }
        st = _base_settings(enable_matching_funds=False)
        out = run_job_pipeline_sync(
            st,
            "j1",
            None,
            None,
            self.rules_pack,
        )
        m = out.get("matching_funds_consistency") or {}
        self.assertEqual(m.get("status"), "phase_pending")

    @patch("app.job_pipeline.run_business_license_scan_extractions")
    @patch("app.job_pipeline.run_signature_stamp_audit")
    @patch("app.job_pipeline.run_integrity_commitment_review")
    @patch("app.job_pipeline.call_unified_profile_extraction_llm", return_value=(None, None))
    @patch("app.job_pipeline.run_llm_rule_batches", return_value=({}, [], {"review_batches": []}))
    def test_sr_review_off_warning_and_closed_items(
        self, _llm, _enrich, _integ, _sig, _biz
    ) -> None:
        _integ.return_value = {"warnings": [], "schema_version": "1.0.0"}
        _sig.return_value = {"warnings": [], "schema_version": "2.0.0"}
        _biz.return_value = {
            "schema_version": "1.0.0",
            "status": "absent",
            "warnings": [],
            "extractions": [],
        }
        st = _base_settings(enable_sr_review=False)
        out = run_job_pipeline_sync(
            st,
            "j2",
            None,
            None,
            self.rules_pack,
        )
        meta = out.get("meta") or {}
        w = meta.get("warnings") or []
        self.assertTrue(any("sr_review_disabled_by_config" in str(x) for x in w))
        for it in out.get("items") or []:
            code = str(it.get("rule_code") or "").strip().upper()
            if code in TIER_A_RULES:
                continue
            self.assertEqual(
                it.get("conclusion"),
                "关闭审查",
                msg=f"non-tier-A {code} should be closed when sr_review off",
            )

    @patch("app.job_pipeline.run_business_license_scan_extractions")
    @patch("app.job_pipeline.run_signature_stamp_audit")
    @patch("app.job_pipeline.run_integrity_commitment_review")
    @patch("app.job_pipeline.call_unified_profile_extraction_llm", return_value=(None, None))
    @patch("app.job_pipeline.run_llm_rule_batches", return_value=({}, [], {"review_batches": []}))
    def test_extraction_off_skips_profile(
        self, _llm, _enrich, _integ, _sig, _biz
    ) -> None:
        _integ.return_value = {"warnings": [], "schema_version": "1.0.0"}
        _sig.return_value = {"warnings": [], "schema_version": "2.0.0"}
        _biz.return_value = {
            "schema_version": "1.0.0",
            "status": "absent",
            "warnings": [],
            "extractions": [],
        }
        st = _base_settings(enable_extraction=False)
        out = run_job_pipeline_sync(
            st,
            "j3",
            None,
            None,
            self.rules_pack,
        )
        eap = out.get("extracted_application_profile") or {}
        self.assertEqual(eap.get("extraction_status"), "failed")
        meta = out.get("meta") or {}
        lim = meta.get("limitations") or []
        self.assertTrue(
            any("跳过" in str(x) and "抽取" in str(x) for x in lim),
            lim,
        )


if __name__ == "__main__":
    unittest.main()
