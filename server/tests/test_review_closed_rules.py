"""规则包 review_closed 与关闭预填行为。"""

import unittest

from app.review_llm import (
    CLOSED_REVIEW_RULE_CODES,
    apply_review_closed_overlay_to_merged_items,
    prefill_closed_sr_rules,
    rule_entry_review_closed,
)


class TestReviewClosedRules(unittest.TestCase):
    def test_prefill_legacy_without_rule_items(self) -> None:
        pre = prefill_closed_sr_rules(None)
        self.assertEqual(set(pre.keys()), set(CLOSED_REVIEW_RULE_CODES))
        self.assertEqual(pre["SR-003"]["conclusion"], "关闭审查")
        self.assertEqual(pre["SR-003"]["review_method"], "disabled")

    def test_prefill_respects_review_closed_false(self) -> None:
        items = [
            {
                "rule_code": "SR-003",
                "review_closed": False,
            }
        ]
        pre = prefill_closed_sr_rules(items)
        self.assertNotIn("SR-003", pre)

    def test_prefill_review_closed_true_on_nonlegacy(self) -> None:
        items = [{"rule_code": "SR-004", "review_closed": True}]
        pre = prefill_closed_sr_rules(items)
        self.assertIn("SR-004", pre)

    def test_rule_entry_review_closed_absent_uses_default_set(self) -> None:
        rule = {"rule_code": "SR-005"}
        self.assertTrue(rule_entry_review_closed(rule, "SR-005"))
        rule_open = {"rule_code": "SR-001"}
        self.assertFalse(rule_entry_review_closed(rule_open, "SR-001"))

    def test_overlay_clears_programmatic_conclusion(self) -> None:
        rule_items = [{"rule_code": "SR-004", "review_closed": True}]
        merged = [
            {
                "rule_code": "SR-004",
                "conclusion": "通过",
                "rationale": "程序化",
                "evidence": [{"page": 1, "quote": "x"}],
                "review_method": "programmatic",
                "sub_checks": [{"check_id": "x"}],
            }
        ]
        out = apply_review_closed_overlay_to_merged_items(merged, rule_items)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["conclusion"], "关闭审查")
        self.assertEqual(out[0]["review_method"], "disabled")
        self.assertTrue(out[0].get("review_closed"))
        self.assertIsNone(out[0]["sub_checks"])
        self.assertEqual(out[0]["evidence"], [])


if __name__ == "__main__":
    unittest.main()
