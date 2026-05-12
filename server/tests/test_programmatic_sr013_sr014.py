"""SR-013-001 / SR-013-002 / SR-014 程序化审查（无 LLM）。"""

import unittest

from app.programmatic_sr013 import (
    attach_sr013_001_programmatic_to_items,
    attach_sr013_002_programmatic_to_items,
    build_sr013_001_programmatic_review,
    build_sr013_002_programmatic_review,
)
from app.programmatic_sr014 import (
    attach_sr014_programmatic_to_items,
    build_sr014_programmatic_review,
)
from tests._helpers.sample_dump import ProgrammaticSampleMixin


class TestSR013_001Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-013-001"
    sample_attach_fn = staticmethod(attach_sr013_001_programmatic_to_items)

    def test_empty_topics_suspect(self) -> None:
        r = build_sr013_001_programmatic_review({})
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_topic_count_over_limit(self) -> None:
        ext = {
            "project": {"participating_units": [{"name": "u"}]},
            "topics": [{"topic_id": str(i)} for i in range(6)],
        }
        r = build_sr013_001_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_five_topics_pass(self) -> None:
        ext = {"topics": [{"topic_id": str(i + 1)} for i in range(5)]}
        r = build_sr013_001_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_attach_to_sr013_001_only(self) -> None:
        items = [{"rule_code": "SR-013-001"}, {"rule_code": "SR-014"}]
        prog = build_sr013_001_programmatic_review({})
        out = attach_sr013_001_programmatic_to_items(items, prog)
        self.assertEqual(out[0]["review_method"], "programmatic")
        self.assertIn(out[0]["conclusion"], {"通过", "不通过", "疑似有问题"})
        self.assertEqual(out[0]["evidence"], [])
        self.assertNotIn("review_method", out[1])


class TestSR013_002Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-013-002"
    sample_attach_fn = staticmethod(attach_sr013_002_programmatic_to_items)

    def test_unknown_type_suspect(self) -> None:
        r = build_sr013_002_programmatic_review({})
        self.assertEqual(r["project_type"], "unknown")
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.assertEqual(r["checks"][0]["review_result"], "未检")
        self.dump_sample(r)

    def test_demonstration_within_limit(self) -> None:
        ext = {
            "project": {
                "application_project_type": "应用示范",
                "guide_direction": "1.2 工业控制系统安全保护技术应用示范",
                "participating_units": [{"name": f"u{i}"} for i in range(15)],
            },
            "topics": [{"topic_id": str(i + 1)} for i in range(5)],
        }
        r = build_sr013_002_programmatic_review(ext)
        self.assertEqual(r["project_type"], "major_demonstration")
        self.assertEqual(r["participant_limit"], 15)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_demonstration_over_unit_limit(self) -> None:
        ext = {
            "project": {
                "application_project_type": "应用示范",
                "participating_units": [{"name": f"u{i}"} for i in range(25)],
            },
            "topics": [{"topic_id": str(i + 1)} for i in range(5)],
        }
        r = build_sr013_002_programmatic_review(ext)
        self.assertEqual(r["project_type"], "major_demonstration")
        self.assertEqual(r["overall_review_result"], "不通过")
        unit_check = r["checks"][0]
        self.assertEqual(unit_check["review_result"], "不通过")
        self.assertEqual(unit_check["limit"], 15)
        self.assertEqual(unit_check["participant_count"], 25)
        self.dump_sample(r)

    def test_strategic_frontier_limit_6(self) -> None:
        ext = {
            "project": {
                "special_program": "战略前沿技术",
                "participating_units": [{"name": f"u{i}"} for i in range(7)],
            },
            "topics": [{"topic_id": "1"}],
        }
        r = build_sr013_002_programmatic_review(ext)
        self.assertEqual(r["project_type"], "strategic_frontier")
        self.assertEqual(r["participant_limit"], 6)
        self.assertEqual(r["overall_review_result"], "不通过")
        self.dump_sample(r)

    def test_major_equipment_limit_10(self) -> None:
        ext = {
            "project": {
                "application_project_type": "重大技术装备",
                "participating_units": [{"name": f"u{i}"} for i in range(10)],
            },
            "topics": [{"topic_id": "1"}],
        }
        r = build_sr013_002_programmatic_review(ext)
        self.assertEqual(r["project_type"], "major_equipment")
        self.assertEqual(r["participant_limit"], 10)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_unknown_type_uncompared(self) -> None:
        ext = {
            "project": {
                "application_project_type": "其他",
                "participating_units": [{"name": f"u{i}"} for i in range(50)],
            },
            "topics": [{"topic_id": str(i)} for i in range(5)],
        }
        r = build_sr013_002_programmatic_review(ext)
        self.assertEqual(r["project_type"], "unknown")
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.assertEqual(r["checks"][0]["review_result"], "未检")
        self.dump_sample(r)

    def test_attach_to_sr013_002_only(self) -> None:
        items = [{"rule_code": "SR-013-002"}, {"rule_code": "SR-014"}]
        prog = build_sr013_002_programmatic_review({})
        out = attach_sr013_002_programmatic_to_items(items, prog)
        self.assertEqual(out[0]["review_method"], "programmatic")
        self.assertNotIn("review_method", out[1])


class TestSR014Programmatic(ProgrammaticSampleMixin, unittest.TestCase):
    sample_sr_code = "SR-014"
    sample_attach_fn = staticmethod(attach_sr014_programmatic_to_items)

    def test_empty_profile_all_suspect(self) -> None:
        r = build_sr014_programmatic_review({})
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_normal_pass_pl_concurrent_one_topic(self) -> None:
        ext = {
            "persons": {"project_leader": {"name": "褚健"}},
            "topics": [
                {"topic_id": "1", "leader_name": "程鹏"},
                {"topic_id": "2", "leader_name": "吴云峰"},
                {"topic_id": "3", "leader_name": "褚健"},  # 项目负责人兼任
                {"topic_id": "4", "leader_name": "田志宏"},
                {"topic_id": "5", "leader_name": "江毅"},
            ],
        }
        r = build_sr014_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        s3 = next(c for c in r["checks"] if c["check_id"] == "CHK-SR014-PL_TOPIC_OVERLAP")
        self.assertEqual(s3["concurrency"], 1)
        self.dump_sample(r)

    def test_pl_concurrent_two_topics_fails(self) -> None:
        ext = {
            "persons": {"project_leader": {"name": "X"}},
            "topics": [
                {"topic_id": "1", "leader_name": "X"},
                {"topic_id": "2", "leader_name": "X"},
                {"topic_id": "3", "leader_name": "Y"},
            ],
        }
        r = build_sr014_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "不通过")
        s3 = next(c for c in r["checks"] if c["check_id"] == "CHK-SR014-PL_TOPIC_OVERLAP")
        self.assertEqual(s3["review_result"], "不通过")
        self.assertEqual(s3["concurrency"], 2)
        self.dump_sample(r)

    def test_missing_topic_leader_is_suspect(self) -> None:
        ext = {
            "persons": {"project_leader": {"name": "X"}},
            "topics": [
                {"topic_id": "1", "leader_name": "A"},
                {"topic_id": "2", "leader_name": None},
                {"topic_id": "3", "leader_name": ""},
            ],
        }
        r = build_sr014_programmatic_review(ext)
        s2 = next(c for c in r["checks"] if c["check_id"] == "CHK-SR014-TOPIC_LEADERS_PRESENT")
        self.assertEqual(s2["review_result"], "疑似有问题")
        self.assertEqual(s2["missing_count"], 2)
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_missing_project_leader_is_suspect(self) -> None:
        ext = {
            "persons": {},
            "topics": [
                {"topic_id": "1", "leader_name": "A"},
            ],
        }
        r = build_sr014_programmatic_review(ext)
        s1 = next(c for c in r["checks"] if c["check_id"] == "CHK-SR014-PROJECT_LEADER_SINGLE")
        self.assertEqual(s1["review_result"], "疑似有问题")
        self.assertEqual(r["overall_review_result"], "疑似有问题")
        self.dump_sample(r)

    def test_pl_not_in_any_topic_is_pass(self) -> None:
        ext = {
            "persons": {"project_leader": {"name": "X"}},
            "topics": [
                {"topic_id": "1", "leader_name": "A"},
                {"topic_id": "2", "leader_name": "B"},
            ],
        }
        r = build_sr014_programmatic_review(ext)
        self.assertEqual(r["overall_review_result"], "通过")
        self.dump_sample(r)

    def test_attach_to_sr014_only(self) -> None:
        items = [{"rule_code": "SR-013-001"}, {"rule_code": "SR-014"}]
        prog = build_sr014_programmatic_review({})
        out = attach_sr014_programmatic_to_items(items, prog)
        self.assertNotIn("programmatic_sr014", out[1])
        self.assertEqual(out[1]["review_method"], "programmatic")
        self.assertIn(out[1]["conclusion"], {"通过", "不通过", "疑似有问题"})
        self.assertEqual(out[1]["evidence"], [])
        self.assertNotIn("review_method", out[0])


if __name__ == "__main__":
    unittest.main()
