"""SR-024 申报材料必备组成（程序化：section_page_index 优先）。"""

import unittest

from app.programmatic_sr024 import (
    attach_sr024_programmatic_to_items,
    build_sr024_programmatic_review,
)


def _spi_all_located() -> dict:
    def b(key: str, label: str) -> dict:
        return {
            "key": key,
            "label_zh": label,
            "page_range": {"start": 5, "end": 6},
            "page_range_zh": "第5–6页",
            "primary_page": 5,
            "status": "located",
            "confidence": "high",
        }

    return {
        "schema_version": "1.2.0",
        "blocks": [
            b("research_goals_content", "研究目标及内容"),
            b("progress_schedule", "进度安排"),
            b("research_team", "研究团队"),
            b("financial_report", "财务报告"),
        ],
    }


class TestSR024Programmatic(unittest.TestCase):
    def test_empty_pages_suspect(self) -> None:
        r = build_sr024_programmatic_review({"project": {}, "topics": []}, [], None)
        self.assertEqual(r["overall_review_result"], "疑似有问题")

    def test_all_pass_from_text_and_extract(self) -> None:
        pages = [
            "研究目标\n研究内容\n技术路线",
            "进度安排 里程碑 实施周期",
            "研究团队 课题负责人",
            "经费预算 预算表 编制说明 万元",
        ]
        ext = {
            "project": {"duration_months": 36},
            "topics": [{"topic_id": "1", "name": "课题一"}],
            "persons": {"project_leader": {"name": "张三"}},
            "funds": {"project": {"total": 100.0}, "by_topic": []},
        }
        r = build_sr024_programmatic_review(ext, pages, None)
        self.assertEqual(r["overall_review_result"], "通过")

    def test_spi_priority_minimal_text(self) -> None:
        """有必选块定位时弱依赖正文关键词。"""
        r = build_sr024_programmatic_review({}, ["x"], _spi_all_located())
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertIn("section_page_index", r["checks"][0]["rationale"])

    def test_budget_spi_project_basic_info(self) -> None:
        spi = {
            "blocks": [
                {
                    "key": "research_goals_content",
                    "label_zh": "研究目标及内容",
                    "status": "located",
                    "page_range_zh": "第2页",
                },
                {
                    "key": "progress_schedule",
                    "label_zh": "进度安排",
                    "status": "located",
                    "page_range_zh": "第3页",
                },
                {
                    "key": "research_team",
                    "label_zh": "研究团队",
                    "status": "located",
                    "page_range_zh": "第4页",
                },
                {
                    "key": "project_basic_info",
                    "label_zh": "项目基本信息表",
                    "status": "located",
                    "page_range_zh": "第1页",
                },
            ]
        }
        r = build_sr024_programmatic_review({}, ["y"], spi)
        self.assertEqual(r["overall_review_result"], "通过")
        self.assertIn("project_basic_info", r["checks"][3]["rationale"])

    def test_attach_only_sr024(self) -> None:
        items = [{"rule_code": "SR-023"}, {"rule_code": "SR-024"}]
        prog = build_sr024_programmatic_review({}, ["研究目标", "研究内容"], None)
        out = attach_sr024_programmatic_to_items(items, prog)
        self.assertNotIn("review_method", out[0])
        self.assertEqual(out[1]["review_method"], "programmatic")


if __name__ == "__main__":
    unittest.main()
