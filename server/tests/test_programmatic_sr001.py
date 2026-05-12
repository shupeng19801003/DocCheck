"""SR-001 程序化单位审查（无 LLM）。"""

import unittest

from app.programmatic_sr001 import (
    attach_sr001_programmatic_to_items,
    build_sr001_programmatic_review,
    _has_valid_legacy_org_code,
)
from tests._helpers.sample_dump import ProgrammaticSampleMixin


class TestSR001Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-001"
    sample_attach_fn = staticmethod(attach_sr001_programmatic_to_items)

    def test_empty_profile(self) -> None:
        r = build_sr001_programmatic_review({})
        self.assertEqual(r["overall_review_result"], "未检")
        self.assertEqual(len(r["checks"]), 3)
        self.dump_sample(r)

    def test_lead_with_credit_code_and_college(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "nature": "大专院校",
                    "org_code": "91110000123456789X",
                    "location": "北京市",
                    "confidence": "high",
                },
                "participating_units": [
                    {
                        "name": "某某科技有限公司",
                        "nature": "私营企业",
                        "org_code": "91110000987654321Y",
                        "confidence": "high",
                    },
                ],
            },
        }
        r = build_sr001_programmatic_review(ext)
        self.assertEqual(r["checks"][0]["check_id"], "CHK-SR001-LEGAL_PERSON")
        self.assertEqual(r["checks"][0]["review_result"], "通过")
        self.assertEqual(r["checks"][1]["review_result"], "通过")
        self.assertEqual(r["checks"][2]["review_result"], "通过")
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_lead_government_organ(self) -> None:
        ext = {
            "project": {
                "lead_organization": "某省某市人民政府",
                "participating_units": [],
            },
        }
        r = build_sr001_programmatic_review(ext)
        self.assertEqual(r["checks"][2]["review_result"], "不通过")
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_participant_government_organ(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "nature": "大专院校",
                    "org_code": "91110000123456789X",
                },
                "participating_units": [
                    {
                        "name": "某某省发展和改革委员会",
                        "nature": None,
                        "org_code": None,
                    },
                ],
            },
        }
        r = build_sr001_programmatic_review(ext)
        organ_check = r["checks"][2]
        self.assertEqual(organ_check["check_id"], "CHK-SR001-NO_STATE_ORGAN_APPLICANT")
        self.assertEqual(organ_check["review_result"], "不通过")
        roles = {row["role"]: row["review_result"] for row in organ_check["per_unit"]}
        self.assertEqual(roles.get("lead"), "通过")
        self.assertEqual(roles.get("participant"), "不通过")
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_hk_in_name(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "香港某某研究院",
                    "nature": "科研院所",
                    "org_code": "91110000123456789X",
                },
                "participating_units": [],
            },
        }
        r = build_sr001_programmatic_review(ext)
        self.assertEqual(r["checks"][1]["review_result"], "不通过")
        self.dump_sample(r)

    def test_legacy_org_code_9_digits_accepted(self) -> None:
        self.assertTrue(_has_valid_legacy_org_code("332070267"))
        self.assertTrue(_has_valid_legacy_org_code("79670031x"))
        self.assertFalse(_has_valid_legacy_org_code("79670031999"))
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "示例科技有限公司",
                    "nature": "私营企业",
                    "org_code": "79670031X",
                },
                "participating_units": [],
            },
        }
        r = build_sr001_programmatic_review(ext)
        legal = r["checks"][0]
        self.assertEqual(legal["review_result"], "通过")
        self.assertIn("18 位统一码或既往 9 位代码", legal["per_unit"][0]["rationale"])

    def test_pla_university_placeholder_org_code_passes_legal(self) -> None:
        ext = {
            "project": {
                "participating_units": [
                    {
                        "name": "中国人民解放军国防科技大学",
                        "nature": "大专院校",
                        "org_code": "000000000",
                    },
                ],
            },
        }
        r = build_sr001_programmatic_review(ext)
        legal = r["checks"][0]
        row = legal["per_unit"][0]
        self.assertEqual(row["review_result"], "通过")
        self.assertIn("军队系统单位", row["rationale"])

    def test_attach_to_sr001_only(self) -> None:
        items = [
            {"rule_code": "SR-001", "conclusion": "通过"},
            {"rule_code": "SR-002"},
        ]
        prog = build_sr001_programmatic_review({})
        out = attach_sr001_programmatic_to_items(items, prog)
        # 命中行：写入顶层结论 + review_method=programmatic
        self.assertEqual(out[0]["review_method"], "programmatic")
        self.assertIn(out[0]["conclusion"], {"通过", "不通过", "疑似有问题"})
        self.assertIn("rationale", out[0])
        self.assertEqual(out[0]["evidence"], [])
        self.assertIn("sub_checks", out[0])
        # 顶层不再写 programmatic_sr001 并列字段
        self.assertNotIn("programmatic_sr001", out[0])
        # 未命中行保持原状（不应被注入 review_method/conclusion 之外的内容）
        self.assertNotIn("programmatic_sr001", out[1])
        self.assertNotIn("review_method", out[1])


if __name__ == "__main__":
    unittest.main()
