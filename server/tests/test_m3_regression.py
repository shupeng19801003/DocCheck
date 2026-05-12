"""M3/M4 回归：占位符注入、上下文选页、内容类策略、聚焦经费抽取（无外部 LLM）。"""

from __future__ import annotations

import unittest

from app.context_builder import (
    build_section_prioritized_context,
    collect_pages_for_block_keys,
)
from app.extract.orchestrator import merge_topics_funds_into_extracted_dict
from app.rules_parameters import apply_ruleset_parameters_deepcopy


class TestRulesetParameters(unittest.TestCase):
    def test_deadline_placeholder_injected(self) -> None:
        pack = {
            "ruleset_id": "t",
            "ruleset_version": "1",
            "items": [
                {
                    "rule_code": "SR-002",
                    "review_standard": (
                        "须于xxxx年xx月xx日前完成注册。"
                        "{{registration_deadline}}"
                    ),
                    "specific_requirements": "",
                }
            ],
        }
        params = {"registration_deadline": "2025-03-01"}
        out = apply_ruleset_parameters_deepcopy(pack, params)
        assert isinstance(out, dict)
        txt = str(out["items"][0]["review_standard"])
        self.assertIn("2025年3月1日", txt)
        self.assertIn("2025-03-01", txt)


class TestSectionContext(unittest.TestCase):
    def test_collect_focus_pages_by_key(self) -> None:
        spi = {
            "blocks": [
                {
                    "key": "research_team",
                    "page_range": {"start": 5, "end": 6},
                    "status": "located",
                },
                {
                    "key": "progress_schedule",
                    "page_range": {"start": 99, "end": 100},
                    "status": "located",
                },
            ]
        }
        pages = collect_pages_for_block_keys(spi, page_count=20, keys=("research_team",))
        self.assertTrue(all(4 <= p <= 7 for p in pages))

    def test_prioritized_includes_block_pages(self) -> None:
        pts = [f"页{i}正文" for i in range(1, 21)]
        pts[4] = "研究团队\n课题1：AAA\n"
        pts[5] = "配套说明"
        spi = {
            "blocks": [
                {
                    "key": "research_team",
                    "page_range": {"start": 5, "end": 5},
                    "status": "located",
                }
            ]
        }
        ctx = build_section_prioritized_context(
            pts,
            section_page_index=spi,
            document_outline={"sections": []},
            max_chars=5000,
        )
        self.assertIn("PDF 第5 页", ctx)
        self.assertIn("研究团队", ctx)


class TestFocusFundsMerge(unittest.TestCase):
    def test_concat_focus_fallback_when_blocks_unlocated(self) -> None:
        from app.context_builder import concat_focus_blocks_text

        pts = [
            "项目名称：试\n",
            "研究团队\n课题1：材料计算\n",
        ]
        spi = {
            "blocks": [
                {"key": "research_team", "status": "not_found", "page_range": None},
            ]
        }
        blob = concat_focus_blocks_text(pts, spi, max_chars=8000)
        self.assertIn("课题1", blob)

    def test_by_topic_from_focus(self) -> None:
        ext: dict = {"funds": {"by_topic": []}, "topics": []}
        focus = (
            "研究团队\n课题1：先进材料\n课题1 配套经费 200 万元\n"
            "课题2：智能系统 总经费：100万元\n"
        )
        merge_topics_funds_into_extracted_dict(ext, focus)
        byt = ext["funds"]["by_topic"]
        self.assertGreaterEqual(len(byt), 1)
        keyed = {row["topic_id"]: row for row in byt}
        self.assertIn("1", keyed)
        self.assertEqual(keyed["1"]["matching_funds"], 200.0)


class TestSubjectPrefill(unittest.TestCase):
    def test_prefill_keys_only_when_not_soft(self) -> None:
        from app.review_llm import (
            merge_rule_definitions_with_review,
            prefill_content_subject_reviews,
        )

        pre = prefill_content_subject_reviews(
            "always_suspect", frozenset({"SR-025"})
        )
        rules = [
            {
                "rule_code": "SR-025",
                "category": "内容",
                "review_standard": "x",
                "specific_requirements": "",
            }
        ]
        merged = merge_rule_definitions_with_review(
            rules, {**pre}, no_api_key=False
        )
        self.assertEqual(merged[0]["conclusion"], "疑似有问题")
        self.assertIn("PRD §10.2", merged[0]["rationale"])


if __name__ == "__main__":
    unittest.main()
