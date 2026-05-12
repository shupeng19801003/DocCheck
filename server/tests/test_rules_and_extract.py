"""默认规则加载与启发式抽取（轻量回归）。"""

import unittest

from app.catalog import repo_root
from app.extract.heuristic import extract_application_profile_heuristic
from app.rules_loader import try_load_default_rules
from app.review_llm import merge_rule_definitions_with_review
from app.sections import MANDATORY_BINDINGS


class TestDefaultRules(unittest.TestCase):
    def test_load_sr_2026(self):
        root = repo_root()
        expected = root / "docs" / "formal-review-rules-SR-2026.json"
        self.assertTrue(expected.is_file(), msg=f"missing {expected}")
        rid, rver, data = try_load_default_rules("docs/formal-review-rules-SR-2026.json")
        self.assertNotEqual(rid, "unknown")
        self.assertNotEqual(rver, "unknown")
        assert data is not None
        self.assertIsInstance(data.get("items"), list)
        self.assertGreater(len(data["items"]), 5)
        allowed = {t[0] for t in MANDATORY_BINDINGS}
        closed_true = 0
        for it in data["items"]:
            k = it.get("section_block_key")
            self.assertIsInstance(k, str, msg=it.get("rule_code"))
            self.assertIn(k, allowed, msg=it.get("rule_code"))
            self.assertIn("review_closed", it, msg=it.get("rule_code"))
            if it.get("review_closed") is True:
                closed_true += 1
        self.assertEqual(closed_true, 12)
        merged = merge_rule_definitions_with_review(
            list(data["items"]),
            {},
            no_api_key=True,
        )
        self.assertEqual(
            {x.get("section_block_key") for x in merged},
            {str(x.get("section_block_key")) for x in data["items"]},
        )


class TestHeuristicExtract(unittest.TestCase):
    def test_partial_from_keywords(self):
        text = """项目基本信息表\n项目名称：智能审计演示\n牵头申报单位：某某大学\n项目负责人：张三\n总经费：500 万元\n国拨经费：300\n自筹经费：200\n"""
        p = extract_application_profile_heuristic(page_texts=[text], pdf_bytes=None)
        self.assertEqual(p.extraction_status, "partial")
        self.assertEqual(p.project.project_name, "智能审计演示")
        self.assertEqual(p.project.lead_organization, "某某大学")
        self.assertIsNotNone(p.persons.project_leader)
        assert p.persons.project_leader is not None
        self.assertEqual(p.persons.project_leader.name, "张三")
        self.assertIsNotNone(p.funds.project)
        assert p.funds.project is not None
        self.assertEqual(p.funds.project.total, 500.0)

    def test_failed_empty(self):
        p = extract_application_profile_heuristic(page_texts=[], pdf_bytes=None)
        self.assertEqual(p.extraction_status, "failed")


if __name__ == "__main__":
    unittest.main()
