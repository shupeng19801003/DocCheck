"""SR-002 程序化注册时间审查（无 LLM）。"""

import unittest

from app.programmatic_sr002 import (
    attach_sr002_programmatic_to_items,
    build_sr002_programmatic_review,
)
from tests._helpers.sample_dump import ProgrammaticSampleMixin


class TestSR002Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-002"
    sample_attach_fn = staticmethod(attach_sr002_programmatic_to_items)

    def test_empty_profile(self) -> None:
        r = build_sr002_programmatic_review({})
        self.assertEqual(r["overall_review_result"], "未检")
        self.assertEqual(len(r["checks"]), 1)
        self.assertEqual(r["deadline"], "2025-01-01")
        self.dump_sample(r)

    def test_all_units_before_default_deadline(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "registration_date": "1999-08-15",
                    "registration_source": "manual",
                },
                "participating_units": [
                    {
                        "name": "某某科技有限公司",
                        "registration_date": "2010-03-01",
                        "registration_source": "qichacha",
                    },
                ],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        rows = r["checks"][0]["per_unit"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["review_result"] == "通过" for row in rows))
        self.dump_sample(r)

    def test_unit_after_deadline_fails(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "registration_date": "1999-08-15",
                },
                "participating_units": [
                    {
                        "name": "新成立科技有限公司",
                        "registration_date": "2025-06-30",
                    },
                ],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "不通过")
        roles = {row["role"]: row["review_result"] for row in r["checks"][0]["per_unit"]}
        self.assertEqual(roles["lead"], "通过")
        self.assertEqual(roles["participant"], "不通过")
        self.dump_sample(r)

    def test_missing_date_company_is_suspect(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某科技有限公司",
                    "nature": "私营企业",
                    "registration_date": None,
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_missing_date_university_is_exempt_pass(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "registration_date": None,
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        row = r["checks"][0]["per_unit"][0]
        self.assertEqual(row["review_result"], "通过")
        self.assertIn("高等院校", row["rationale"])
        self.dump_sample(r)

    def test_unparseable_date_company_is_suspect(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某科技有限公司",
                    "nature": "私营企业",
                    "registration_date": "二〇〇〇年八月",
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_unparseable_date_university_is_exempt_pass(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某大学",
                    "registration_date": "二〇〇〇年八月",
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_deadline_boundary_equal_is_fail(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某科技股份有限公司",
                    "nature": "私营企业",
                    "registration_date": "2025-01-01",
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext, deadline="2025-01-01")
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_custom_deadline(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某某实业有限公司",
                    "nature": "私营企业",
                    "registration_date": "2024-06-30",
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext, deadline="2024-01-01")
        self.assertEqual(r["overall_review_result"], "不通过")
        self.assertEqual(r["deadline"], "2024-01-01")
        self.dump_sample(r)

    def test_lead_only_via_string(self) -> None:
        ext = {
            "project": {
                "lead_organization": "某某大学",
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertEqual(len(r["checks"][0]["per_unit"]), 1)
        self.dump_sample(r)

    def test_nature_public_institution_exempt(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "某省级测试中心",
                    "nature": "事业型研究单位",
                    "registration_date": None,
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertIn("事业型", r["checks"][0]["per_unit"][0]["rationale"])

    def test_pla_exempt_without_date(self) -> None:
        ext = {
            "project": {
                "participating_units": [
                    {
                        "name": "中国人民解放军国防科技大学",
                        "nature": "大专院校",
                        "registration_date": None,
                    },
                ],
            },
        }
        r = build_sr002_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        row = r["checks"][0]["per_unit"][0]
        self.assertIn("军队单位", row["rationale"])

    def test_stamped_license_date_overrides_profile_for_sr002(self) -> None:
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "测试科技有限公司",
                    "nature": "私营企业",
                    "registration_date": "2018-03-03",
                    "registration_source": "qichacha",
                },
                "participating_units": [],
            },
        }
        bundle = {
            "extractions": [
                {
                    "source_page": 9,
                    "company_name": "测试科技有限公司",
                    "establishment_date": "2027-06-01",
                    "has_red_official_seal": True,
                    "is_business_license": True,
                }
            ]
        }
        r = build_sr002_programmatic_review(
            ext,
            deadline="2030-01-01",
            business_license_bundle=bundle,
        )
        row = r["checks"][0]["per_unit"][0]
        self.assertEqual(row["registration_date_used_for_sr002"], "2027-06-01")
        self.assertEqual(row["effective_registration_source"], "business_license_scan")

    def test_unstamped_license_falls_back_to_profile_date(self) -> None:
        bundle = {
            "extractions": [
                {
                    "source_page": 1,
                    "company_name": "测试科技有限公司",
                    "establishment_date": "2027-06-01",
                    "has_red_official_seal": False,
                }
            ]
        }
        ext = {
            "project": {
                "lead_organization_record": {
                    "name": "测试科技有限公司",
                    "nature": "私营企业",
                    "registration_date": "2018-03-03",
                    "registration_source": "qichacha",
                },
                "participating_units": [],
            },
        }
        r = build_sr002_programmatic_review(
            ext,
            deadline="2025-01-01",
            business_license_bundle=bundle,
        )
        row = r["checks"][0]["per_unit"][0]
        self.assertEqual(row["registration_date_used_for_sr002"], "2018-03-03")
        self.assertEqual(row["registration_source"], "qichacha")

    def test_attach_to_sr002_only(self) -> None:
        items = [
            {"rule_code": "SR-001"},
            {"rule_code": "SR-002", "conclusion": "通过"},
            {"rule_code": "SR-003"},
        ]
        prog = build_sr002_programmatic_review({})
        out = attach_sr002_programmatic_to_items(items, prog)
        # 仅 SR-002 行被改写为程序化结论
        self.assertNotIn("programmatic_sr002", out[1])
        self.assertEqual(out[1]["review_method"], "programmatic")
        self.assertIn(out[1]["conclusion"], {"通过", "不通过", "疑似有问题"})
        self.assertEqual(out[1]["evidence"], [])
        self.assertIn("rationale", out[1])
        # 其他行保持原样
        self.assertNotIn("review_method", out[0])
        self.assertNotIn("review_method", out[2])


if __name__ == "__main__":
    unittest.main()
