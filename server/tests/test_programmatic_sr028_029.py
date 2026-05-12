"""SR-028 比例；SR-029～031 配套对账子项；SR-032 预填关闭。"""

import unittest

from app.programmatic_sr028_029 import (
    attach_sr028_programmatic_to_items,
    build_sr028_programmatic_review,
)
from app.programmatic_sr029_031 import (
    build_sr029_programmatic_review,
    build_sr030_programmatic_review,
    build_sr031_programmatic_review,
)
from app.review_llm import merge_rule_definitions_with_review, prefill_closed_sr_rules
from tests._helpers.sample_dump import ProgrammaticSampleMixin


def _minimal_matching_ok() -> dict:
    return {
        "status": "ok",
        "checks": {
            "topics_sum_vs_total": {
                "verdict": "ok",
                "sum": 500.0,
                "total": 500.0,
                "delta": 0.0,
            },
            "narrative_sum_vs_total": {
                "verdict": "skipped",
                "reason": "未发现自筹经费来源文字描述段",
            },
            "commitments_sum_vs_total": {
                "verdict": "ok",
                "sum": 500.0,
                "total": 500.0,
                "delta": 0.0,
            },
        },
        "extracted": {
            "by_unit_from_narrative": {
                "source_page": 9,
                "narrative_total_wan": 500.0,
                "units": [
                    {"unit_name": "牵头大学", "amount_wan": 300.0},
                    {"unit_name": "参与单位甲", "amount_wan": 200.0},
                ],
            },
            "by_unit_from_commitments": [
                {"unit_name": "牵头大学", "amount_wan": 300.0, "source_page": 10},
                {"unit_name": "参与单位甲", "amount_wan": 200.0, "source_page": 11},
            ],
        },
    }


class TestSR028Unified(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-028"
    sample_attach_fn = staticmethod(attach_sr028_programmatic_to_items)

    def test_major_equipment_ratio_pass_and_checks(self) -> None:
        ext = {
            "project": {
                "application_project_type": "重大技术装备",
                "lead_organization": "牵头大学",
                "participating_units": [{"name": "参与单位甲"}],
            },
            "funds": {
                "project": {
                    "central_fiscal": 100.0,
                    "matching_funds": 500.0,
                },
                "by_topic": [
                    {"topic_id": "1", "matching_funds": 300.0},
                    {"topic_id": "2", "matching_funds": 200.0},
                ],
            },
        }
        r = build_sr028_programmatic_review(ext, None, tolerance_wan=0.01)
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertEqual(r["project_type"], "major_equipment")
        ids = [c["check_id"] for c in r["checks"]]
        self.assertIn("CHK-SR-028-PROJECT_KIND", ids)
        self.assertIn("CHK-SR-028-RATIO_FOR_KIND", ids)
        self.assertEqual(len([i for i in ids if i.startswith("CHK-SR-028")]), 2)
        ratio_chk = next(c for c in r["checks"] if c["check_id"] == "CHK-SR-028-RATIO_FOR_KIND")
        self.assertEqual(ratio_chk["required_min_ratio_n_to_1"], 5.0)
        self.dump_sample(r)

    def test_strategic_frontier_na_scope(self) -> None:
        ext = {
            "project": {
                "application_project_type": "战略前沿技术类",
                "guide_direction": "战略前沿",
            },
            "funds": {"project": {"central_fiscal": 1.0, "matching_funds": 5.0}},
        }
        r = build_sr028_programmatic_review(ext, None, tolerance_wan=0.01)
        self.assertEqual(r["project_type"], "strategic_frontier")
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertEqual(r["checks"][0]["check_id"], "CHK-SR-028-PROJECT_KIND")
        self.assertEqual(r["checks"][1]["check_id"], "CHK-SR-028-NA_SCOPE")

    def test_ratio_fail_equipment(self) -> None:
        ext = {
            "project": {"application_project_type": "重大技术装备"},
            "funds": {"project": {"central_fiscal": 100.0, "matching_funds": 400.0}},
        }
        r = build_sr028_programmatic_review(ext, None, tolerance_wan=0.01)
        self.assertEqual(r["overall_review_result"], "不通过")

    def test_demonstration_requires_6_to_1(self) -> None:
        ext = {
            "project": {
                "special_program": "应用示范",
                "lead_organization": "A大学",
                "participating_units": [{"name": "B公司"}],
            },
            "funds": {
                "project": {"central_fiscal": 50.0, "matching_funds": 250.0},
                "by_topic": [{"topic_id": "1", "matching_funds": 250.0}],
            },
        }
        r = build_sr028_programmatic_review(ext, None, tolerance_wan=0.01)
        self.assertEqual(r["project_type"], "major_demonstration")
        ratio_chk = next(c for c in r["checks"] if c["check_id"] == "CHK-SR-028-RATIO_FOR_KIND")
        self.assertEqual(ratio_chk["required_min_ratio_n_to_1"], 6.0)
        self.assertEqual(r["overall_review_result"], "不通过")

    def test_demonstration_6_to_1_pass(self) -> None:
        ext = {
            "project": {"special_program": "应用示范", "lead_organization": "A大学"},
            "funds": {
                "project": {"central_fiscal": 50.0, "matching_funds": 300.0},
                "by_topic": [{"topic_id": "1", "matching_funds": 300.0}],
            },
        }
        r = build_sr028_programmatic_review(ext, None, tolerance_wan=0.01)
        self.assertEqual(r["overall_review_result"], "通过")


class TestSR029to031(unittest.TestCase):
    def test_sr029_topics_from_matching(self) -> None:
        ext = {
            "funds": {
                "project": {"matching_funds": 500.0},
                "by_topic": [
                    {"topic_id": "1", "matching_funds": 300.0},
                    {"topic_id": "2", "matching_funds": 200.0},
                ],
            }
        }
        r = build_sr029_programmatic_review(ext, _minimal_matching_ok())
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertEqual(r["checks"][0]["check_id"], "CHK-SR-029-TOPICS_SUM")

    def test_sr030_units_from_matching(self) -> None:
        ext: dict = {"funds": {"project": {"matching_funds": 500.0}}}
        r = build_sr030_programmatic_review(ext, _minimal_matching_ok())
        self.assertEqual(r["overall_review_result"], "通过")

    def test_sr031_proofs(self) -> None:
        ext = {
            "project": {
                "lead_organization": "牵头大学",
                "participating_units": [{"name": "参与单位甲"}],
            }
        }
        r = build_sr031_programmatic_review(ext, _minimal_matching_ok())
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertEqual(len(r["checks"][0]["expected_unit_names_from_narrative"]), 2)

    def test_sr031_missing_narrative_suspect(self) -> None:
        m = _minimal_matching_ok()
        del m["extracted"]["by_unit_from_narrative"]
        r = build_sr031_programmatic_review({}, m)
        self.assertEqual(r["overall_review_result"], "疑似有问题")

    def test_sr031_one_unit_missing_in_commitments(self) -> None:
        m = _minimal_matching_ok()
        m["extracted"]["by_unit_from_commitments"] = [
            {"unit_name": "牵头大学", "amount_wan": 300.0, "source_page": 10},
        ]
        r = build_sr031_programmatic_review({}, m)
        self.assertEqual(r["overall_review_result"], "不通过")
        self.assertIn("参与单位甲", r["checks"][0]["rationale"])


class TestSR032Closed(unittest.TestCase):
    def test_prefill_and_merge_review_method(self) -> None:
        pre = prefill_closed_sr_rules()
        for code in (
            "SR-003",
            "SR-005",
            "SR-006",
            "SR-007",
            "SR-008",
            "SR-009",
            "SR-010",
            "SR-011",
            "SR-012",
            "SR-022",
            "SR-023",
            "SR-032",
        ):
            self.assertIn(code, pre)
            self.assertEqual(pre[code]["conclusion"], "关闭审查")
        self.assertNotIn("SR-024", pre)
        self.assertIn("配套资金", pre["SR-032"]["rationale"])
        merged = merge_rule_definitions_with_review(
            [
                {
                    "id": "SR-032",
                    "rule_code": "SR-032",
                    "category": "经费配套",
                    "review_type": "任务合同书配套",
                    "review_standard": "x",
                    "specific_requirements": "y",
                    "excel_disposition": "z",
                    "severity": "supplement",
                    "review_focus": None,
                }
            ],
            {"SR-032": pre["SR-032"]},
            no_api_key=False,
            review_disabled_reason=None,
            programmatic_codes=frozenset(),
        )
        self.assertEqual(merged[0]["conclusion"], "关闭审查")
        self.assertEqual(merged[0]["review_method"], "disabled")


if __name__ == "__main__":
    unittest.main()
