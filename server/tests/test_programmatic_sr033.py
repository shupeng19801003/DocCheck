"""SR-033 承担年限：先类别后年限。"""

import unittest

from app.programmatic_sr033 import (
    attach_sr033_programmatic_to_items,
    build_sr033_programmatic_review,
)
from tests._helpers.sample_dump import ProgrammaticSampleMixin


class TestSR033(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-033"
    sample_attach_fn = staticmethod(attach_sr033_programmatic_to_items)

    def test_demonstration_36_months_fails(self) -> None:
        ext = {
            "project": {
                "application_project_type": "应用示范",
                "duration_months": 36,
            }
        }
        r = build_sr033_programmatic_review(ext)
        self.assertEqual(r["project_type"], "major_demonstration")
        self.assertEqual(r["overall_review_result"], "不通过")
        ids = [c["check_id"] for c in r["checks"]]
        self.assertEqual(
            ids,
            ["CHK-SR033-PROJECT_KIND", "CHK-SR033-DURATION_FOR_KIND"],
        )
        self.assertEqual(
            r["checks"][1]["review_result"],
            "不通过",
        )
        self.dump_sample(r)

    def test_equipment_42_ok(self) -> None:
        ext = {
            "project": {
                "application_project_type": "重大技术装备",
                "duration_months": 42,
            }
        }
        r = build_sr033_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")

    def test_strategic_unknown_duration_suspect(self) -> None:
        ext = {"project": {"special_program": "战略前沿技术"}}
        r = build_sr033_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "疑似有问题")

    def test_unknown_type(self) -> None:
        ext = {"project": {"application_project_type": "其他类型"}}
        r = build_sr033_programmatic_review(ext)
        self.assertEqual(r["project_type"], "unknown")
        self.assertEqual(r["overall_review_result"], "疑似有问题")


class TestAttach033(unittest.TestCase):
    def test_attach_only_sr033(self) -> None:
        items = [{"rule_code": "SR-032"}, {"rule_code": "SR-033"}]
        prog = build_sr033_programmatic_review({})
        out = attach_sr033_programmatic_to_items(items, prog)
        self.assertNotIn("review_method", out[0])
        self.assertEqual(out[1]["review_method"], "programmatic")


if __name__ == "__main__":
    unittest.main()
