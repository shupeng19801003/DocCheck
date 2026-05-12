"""提纲定位单元测试（unittest，无需 pytest）。"""

import unittest

from app.catalog import default_catalog_path, load_proposal_catalog
from app.outline import locate_mandatory_blocks_and_outline


class TestOutlineLocate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_proposal_catalog(default_catalog_path())

    def test_synthetic_pages_each_block_separate(self):
        texts = [
            "项目基本情况表 项目名称 申报单位",
            "研究目标 考核指标 研究内容与技术路线 关键技术",
            "研究基础 前期工作基础 已有成果 承担的相关科研项目",
            "进度安排 里程碑 年度计划",
            "研究团队 任务分工 课题设置",
            "联合申报协议 合作协议",
            "营业执照 事业单位法人证书 资质证明",
            "财务报告 审计报告 资产负债表",
            "自筹经费 配套资金 资金来源说明",
            "诚信承诺书 作风学风",
        ]
        spi, doc, warnings = locate_mandatory_blocks_and_outline(
            page_texts=texts,
            catalog=self.catalog,
        )
        self.assertEqual(len(spi["blocks"]), 10)
        for b in spi["blocks"]:
            self.assertEqual(b["status"], "located")
            pr = b["page_range"]
            self.assertIsNotNone(pr)
            self.assertIn("primary_page", b)
            pp = b["primary_page"]
            self.assertIsNotNone(pp)
            self.assertGreaterEqual(pp, pr["start"])
            self.assertLessEqual(pp, pr["end"])
            self.assertIsNotNone(b.get("page_range_zh"))
            self.assertTrue(str(b["page_range_zh"]).startswith("第"))
        self.assertIsInstance(doc["sections"], list)
        self.assertGreater(len(doc["sections"]), 0)

    def test_empty_pdf_no_locate(self):
        spi, _, _ = locate_mandatory_blocks_and_outline(
            page_texts=[""],
            catalog=self.catalog,
        )
        for b in spi["blocks"]:
            self.assertEqual(b["status"], "not_found")
            self.assertIsNone(b.get("primary_page"))
            self.assertIsNone(b.get("page_range_zh"))


if __name__ == "__main__":
    unittest.main()
