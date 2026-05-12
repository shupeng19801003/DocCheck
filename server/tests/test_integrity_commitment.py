"""诚信承诺书期望名单与 SR-019 程序化 rollup（无视觉调用）。"""

import unittest

from app.integrity_commitment import (
    build_integrity_expectations,
    build_sr019_001_programmatic_review,
    build_sr019_002_programmatic_review,
)


class TestIntegrityExpectations(unittest.TestCase):
    def test_units_and_leaders_from_profile(self):
        prof = {
            "project": {
                "lead_organization": "甲方单位",
                "participating_units": [{"name": "乙方单位"}],
            },
            "persons": {
                "project_leader": {"name": "张三"},
                "topic_leaders": [{"name": "李四"}],
            },
            "topics": [],
        }
        exp, warns = build_integrity_expectations(prof)
        self.assertEqual(len(exp["units"]), 2)
        self.assertEqual(len(exp["leaders"]), 2)
        self.assertFalse(any("no_lead" in w for w in warns))

    def test_topic_leader_fallback_from_topics(self):
        prof = {
            "project": {"lead_organization": "A大学"},
            "persons": {"project_leader": {"name": "王五"}},
            "topics": [{"topic_id": "1", "leader_name": "赵六"}],
        }
        exp, _ = build_integrity_expectations(prof)
        names = [x["name"] for x in exp["leaders"]]
        self.assertIn("王五", names)
        self.assertIn("赵六", names)


class TestSr019Programmatic(unittest.TestCase):
    def test_all_ok_units(self):
        bundle = {
            "status": "ok",
            "unit_results": [
                {
                    "expected_name": "A",
                    "role": "lead",
                    "status": "ok",
                    "matched_page": 1,
                    "rationale": "ok",
                }
            ],
        }
        b = build_sr019_001_programmatic_review(bundle)
        assert b is not None
        self.assertEqual(b["overall_review_result"], "通过")

    def test_missing_leader(self):
        bundle = {
            "status": "ok",
            "leader_results": [
                {
                    "expected_name": "张三",
                    "role": "project_leader",
                    "status": "missing",
                    "matched_page": None,
                    "rationale": "no page",
                }
            ],
        }
        b = build_sr019_002_programmatic_review(bundle)
        assert b is not None
        self.assertEqual(b["overall_review_result"], "不通过")


if __name__ == "__main__":
    unittest.main()
