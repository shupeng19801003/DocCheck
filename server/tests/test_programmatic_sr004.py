"""SR-004 程序化负责人资质审查（无 LLM）。"""

import unittest

from app.programmatic_sr004 import (
    attach_sr004_programmatic_to_items,
    build_sr004_programmatic_review,
)
from tests._helpers.sample_dump import ProgrammaticSampleMixin


def _wrap(persons: dict, *, duration_months: int | None = 36) -> dict:
    return {
        "project": {"duration_months": duration_months},
        "persons": persons,
    }


class TestSR004Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-004"
    sample_attach_fn = staticmethod(attach_sr004_programmatic_to_items)

    def test_empty_profile(self) -> None:
        r = build_sr004_programmatic_review({})
        self.assertEqual(r["overall_review_result"], "未检")
        self.assertEqual(len(r["checks"]), 3)
        self.dump_sample(r)

    def test_pl_doctorate_age_ok_months_ok_via_general_lookup(self) -> None:
        # 项目负责人：基本信息表里有 title/degree/birth_date 但无工时；
        # 同名行落在 general_participants 携带 total_invested_months=18
        ext = _wrap(
            {
                "project_leader": {
                    "name": "张三",
                    "title": "副教授",
                    "degree": "博士",
                    "birth_date": "1980-05-20",
                },
                "topic_leaders": [],
                "general_participants": [
                    {"name": "张三", "total_invested_months": 18},
                ],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        # 18 月 / 3 年 = 6 月 → 通过（边界 ≥）
        for c in r["checks"]:
            self.assertEqual(c["review_result"], "通过", msg=c["check_id"])
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_topic_leader_senior_title(self) -> None:
        ext = _wrap(
            {
                "topic_leaders": [
                    {
                        "name": "李四",
                        "title": "高级工程师",
                        "degree": "硕士",
                        "birth_date": "1975-01-01",
                        "total_invested_months": 24,
                    },
                ],
            },
            duration_months=24,
        )
        r = build_sr004_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_age_overaged_fails(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "钱五",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1960-01-01",
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        age_check = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-AGE_LIMIT")
        self.assertEqual(age_check["review_result"], "不通过")
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_birth_date_unparseable_is_suspect(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "孙六",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1980年5月",
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        age_check = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-AGE_LIMIT")
        self.assertEqual(age_check["review_result"], "疑似有问题")
        # rationale 必须写明原文
        self.assertIn("1980年5月", age_check["per_person"][0]["rationale"])
        self.dump_sample(r)

    def test_no_title_no_degree_is_suspect(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "周七",
                    "title": None,
                    "degree": None,
                    "birth_date": "1980-01-01",
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        title_check = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-TITLE_OR_DOCTORATE")
        self.assertEqual(title_check["review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_low_title_no_degree_fails(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "吴八",
                    "title": "助理工程师",
                    "degree": "学士",
                    "birth_date": "1980-01-01",
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        title_check = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-TITLE_OR_DOCTORATE")
        self.assertEqual(title_check["review_result"], "不通过")
        self.dump_sample(r)

    def test_months_below_threshold_fails(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "郑九",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1980-01-01",
                    "total_invested_months": 12,  # 12/3=4 月/年 < 6
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        m = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-WORKING_MONTHS")
        self.assertEqual(m["review_result"], "不通过")
        self.assertEqual(m["per_person"][0]["per_year_months"], 4.0)
        self.dump_sample(r)

    def test_missing_invested_months_is_suspect(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "王十",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1980-01-01",
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        m = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-WORKING_MONTHS")
        self.assertEqual(m["review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_missing_duration_months_is_suspect(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "赵十一",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1980-01-01",
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=None,
        )
        r = build_sr004_programmatic_review(ext)
        m = next(c for c in r["checks"] if c["check_id"] == "CHK-SR004-WORKING_MONTHS")
        self.assertEqual(m["review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_topic_leader_overaged_drives_overall_fail(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "PL",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1980-01-01",
                    "total_invested_months": 18,
                },
                "topic_leaders": [
                    {
                        "name": "TL-old",
                        "title": "教授",
                        "degree": "博士",
                        "birth_date": "1955-08-15",
                        "total_invested_months": 18,
                    },
                ],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_attach_to_sr004_only(self) -> None:
        items = [
            {"rule_code": "SR-003"},
            {"rule_code": "SR-004", "conclusion": "通过"},
            {"rule_code": "SR-005"},
        ]
        prog = build_sr004_programmatic_review({})
        out = attach_sr004_programmatic_to_items(items, prog)
        self.assertNotIn("programmatic_sr004", out[1])
        self.assertEqual(out[1]["review_method"], "programmatic")
        self.assertIn(out[1]["conclusion"], {"通过", "不通过", "疑似有问题"})
        self.assertEqual(out[1]["evidence"], [])
        self.assertIn("rationale", out[1])
        self.assertNotIn("review_method", out[0])
        self.assertNotIn("review_method", out[2])

    def test_custom_thresholds(self) -> None:
        ext = _wrap(
            {
                "project_leader": {
                    "name": "X",
                    "title": "教授",
                    "degree": "博士",
                    "birth_date": "1965-12-31",  # 早于默认 1966-01-01 → 不通过
                    "total_invested_months": 18,
                },
                "topic_leaders": [],
            },
            duration_months=36,
        )
        r = build_sr004_programmatic_review(
            ext,
            birth_date_floor="1960-01-01",  # 放宽
            min_months_per_year=4.0,  # 放宽
        )
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)


if __name__ == "__main__":
    unittest.main()
