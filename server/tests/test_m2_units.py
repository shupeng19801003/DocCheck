"""summary / matching 单元测试（无 LLM）。"""

import unittest

from app.matching_funds import build_matching_funds_consistency, find_commitment_pages
from app.review_llm import merge_rule_definitions_with_review
from app.summary_aggregate import build_summary_from_merged_items


class TestFindingCommitments(unittest.TestCase):
    def test_prefers_commitment_block_over_other_pages(self) -> None:
        spi = {
            "blocks": [
                {
                    "key": "commitment_letters",
                    "page_range": {"start": 10, "end": 11},
                    "primary_page": 10,
                }
            ]
        }
        texts = [""] * 15
        texts[0] = "配套经费承诺书\n课题9配套9999万元\n"
        texts[9] = "配套经费承诺书\n课题1配套200万元\n"
        hits = find_commitment_pages(texts, section_page_index=spi)
        self.assertEqual(hits, [10])


class TestMatchingFunds(unittest.TestCase):
    def test_commitment_vs_application(self):
        # 注：新 schema (1.2.0) 引入了 7 项核对（含视觉与盖章）；本测试仅校验
        # 课题级累加与项目总数一致 + 老 rollup 兼容字段仍 "ok"，整体 status
        # 因其余检查 skipped 而为 "partial"。
        texts = [
            "",
            "配套经费承诺书\n课题1配套200万元\n课题2配套 100万元\n",
        ]
        ext = {
            "funds": {
                "project": {"matching_funds": 300.0},
                "by_topic": [
                    {"topic_id": "1", "matching_funds": 200.0},
                    {"topic_id": "2", "matching_funds": 100.0},
                ],
            }
        }
        m = build_matching_funds_consistency(
            page_texts=texts,
            extracted_application_profile=ext,
            tolerance_wan=0.02,
            section_page_index=None,
            pdf_bytes=None,
        )
        assert m is not None
        self.assertEqual(m["schema_version"], "1.2.0")
        self.assertEqual(m["checks"]["topics_sum_vs_total"]["verdict"], "ok")
        self.assertEqual(m["rollup"]["verdict"], "ok")
        self.assertIn(m["status"], ("ok", "partial"))

    def test_skipped_no_keyword(self):
        m = build_matching_funds_consistency(
            page_texts=["无承诺书"],
            extracted_application_profile={"funds": {}},
            tolerance_wan=0.01,
        )
        assert m is not None
        self.assertEqual(m["status"], "skipped")


class TestSummary(unittest.TestCase):
    def test_counts(self):
        merged = [
            {
                "rule_code": "SR-001",
                "category": "申报单位",
                "excel_disposition": "形式审查不通过",
                "conclusion": "通过",
            },
            {
                "rule_code": "SR-099",
                "category": "申报材料",
                "excel_disposition": "补充/修改相关材料",
                "conclusion": "疑似有问题",
            },
        ]
        s = build_summary_from_merged_items(merged)
        self.assertEqual(s["counts"]["通过"], 1)
        self.assertEqual(s["counts"]["疑似有问题"], 1)


class TestMergeReviewDisabled(unittest.TestCase):
    def test_sr_disabled_is_closed_not_suspect(self) -> None:
        rules = [
            {
                "id": "SR-003",
                "rule_code": "SR-003",
                "category": "申报单位",
                "review_type": "",
                "review_standard": "x",
                "specific_requirements": "",
                "excel_disposition": "",
                "severity": "hard_fail",
                "review_focus": "",
            }
        ]
        m = merge_rule_definitions_with_review(
            rules,
            {},
            no_api_key=False,
            review_disabled_reason=(
                "已按配置关闭 SR 模型审查（FORMAL_REVIEW_ENABLE_SR_REVIEW=0）。"
            ),
            programmatic_codes=frozenset(),
        )
        self.assertEqual(m[0]["conclusion"], "关闭审查")
        s = build_summary_from_merged_items(m)
        self.assertEqual(s["counts"].get("关闭审查"), 1)
        self.assertEqual(s["counts"].get("疑似有问题"), 0)


class TestMergeNoKey(unittest.TestCase):
    def test_all_suspect(self):
        rules = [
            {
                "id": "SR-001",
                "rule_code": "SR-001",
                "category": "x",
                "review_type": "",
                "review_standard": "s",
                "specific_requirements": "",
                "excel_disposition": "",
                "severity": "hard_fail",
                "review_focus": "",
            }
        ]
        m = merge_rule_definitions_with_review(rules, {}, no_api_key=True)
        self.assertEqual(m[0]["conclusion"], "疑似有问题")


if __name__ == "__main__":
    unittest.main()
