"""
§5.1 板块定位金标：基线 PDF 存在时跑定位并断言 page_range / status。

环境变量：FORMAL_REVIEW_BASELINE_PDF = 基线 PDF 绝对路径（可选）。
未设置时尝试实施方案 §七 冻结路径；文件不存在则 skip。
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from app.catalog import default_catalog_path, load_proposal_catalog
from app.outline import locate_mandatory_blocks_and_outline
from app.pdf_extract import pdf_page_count_and_text

# 实施方案 §七 / README 冻结基线
_DEFAULT_BASELINE = Path(
    r"D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
)


def _baseline_pdf_path() -> Path | None:
    env = os.environ.get("FORMAL_REVIEW_BASELINE_PDF", "").strip()
    p = Path(env) if env else _DEFAULT_BASELINE
    return p if p.is_file() else None


def _blocks_by_key(spi: dict) -> dict[str, dict]:
    return {b["key"]: b for b in spi["blocks"]}


def _overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 <= b1 and a1 >= b0


class TestTargetPdfLocations(unittest.TestCase):
    """对冻结目标 PDF 的定位回归（见 fixtures/golden/target_pdf_locations.json）。"""

    @classmethod
    def setUpClass(cls):
        cls.catalog = load_proposal_catalog(default_catalog_path())
        cls.pdf_path = _baseline_pdf_path()
        cls.pdf_bytes: bytes | None = None
        cls.page_texts: list[str] = []
        if cls.pdf_path:
            cls.pdf_bytes = cls.pdf_path.read_bytes()
            _, cls.page_texts = pdf_page_count_and_text(cls.pdf_bytes)

    def setUp(self):
        if not self.pdf_path or not self.pdf_bytes:
            self.skipTest(
                "未找到基线 PDF：设置 FORMAL_REVIEW_BASELINE_PDF 或放置文件到默认路径"
            )

    def test_section_page_index_schema_and_all_located(self):
        spi, _, warnings = locate_mandatory_blocks_and_outline(
            page_texts=self.page_texts,
            catalog=self.catalog,
            pdf_bytes=self.pdf_bytes,
        )
        self.assertEqual(spi.get("schema_version"), "1.2.0")
        blocks = spi["blocks"]
        self.assertEqual(len(blocks), 10)
        for b in blocks:
            self.assertEqual(
                b["status"],
                "located",
                msg=f"{b['key']}: expected located, got {b} warnings={warnings}",
            )
            self.assertIsNotNone(b.get("primary_page"))
            self.assertIsNotNone(b.get("page_range_zh"))
        byk = _blocks_by_key(spi)

        # —— 以下与 §5.1 表对齐（容忍度见各条注释）——
        margin = 2  # 表首段「偏差 ≤ 2 页」

        # project_basic_info | 3-3 | 严格
        pr = byk["project_basic_info"]["page_range"]
        assert pr is not None
        self.assertLessEqual(abs(pr["start"] - 3), margin, pr)
        self.assertLessEqual(abs(pr["end"] - 3), margin, pr)

        # research_goals_content | 13-30 区间内有效命中 | start ≤ 30, end > start
        pr = byk["research_goals_content"]["page_range"]
        assert pr is not None
        self.assertLessEqual(pr["start"], 30, pr)
        self.assertGreater(pr["end"], pr["start"], pr)
        self.assertGreaterEqual(pr["start"], 13 - margin, pr)

        # applicant_research_base | 35-83 区间内 | start 在 30-90
        pr = byk["applicant_research_base"]["page_range"]
        assert pr is not None
        self.assertGreaterEqual(pr["start"], 30, pr)
        self.assertLessEqual(pr["start"], 90, pr)
        self.assertTrue(_overlap(pr["start"], pr["end"], 35, 83), pr)

        # progress_schedule | 不 ambiguous、不锚到 p1–2
        b = byk["progress_schedule"]
        self.assertEqual(b["status"], "located")
        pp = b["primary_page"]
        assert pp is not None
        self.assertGreater(pp, 2, b)

        # research_team | 83 附近、不锚到 p2（目录）
        b = byk["research_team"]
        pp = b["primary_page"]
        assert pp is not None
        self.assertNotEqual(pp, 2, b)
        self.assertGreaterEqual(pp, 78 - margin, b)
        self.assertLessEqual(pp, 90 + margin, b)

        # cooperation_agreement | 117-130 严格
        pr = byk["cooperation_agreement"]["page_range"]
        assert pr is not None
        self.assertTrue(_overlap(pr["start"], pr["end"], 117, 130), pr)

        # entity_qualification | 192-196 | start 在 190-210
        pr = byk["entity_qualification"]["page_range"]
        assert pr is not None
        self.assertGreaterEqual(pr["start"], 190, pr)
        self.assertLessEqual(pr["start"], 210, pr)
        self.assertTrue(_overlap(pr["start"], pr["end"], 192, 196), pr)

        # financial_report | 207-230 区间 | start 在 200-235
        pr = byk["financial_report"]["page_range"]
        assert pr is not None
        self.assertGreaterEqual(pr["start"], 200, pr)
        self.assertLessEqual(pr["start"], 235, pr)
        self.assertTrue(_overlap(pr["start"], pr["end"], 207, 230), pr)

        # self_funding_source | 78-81 或 239-241 命中其一
        pr = byk["self_funding_source"]["page_range"]
        assert pr is not None
        hit_lo = _overlap(pr["start"], pr["end"], 78, 81)
        hit_hi = _overlap(pr["start"], pr["end"], 239, 241)
        self.assertTrue(hit_lo or hit_hi, pr)

        # commitment_letters | 256-257 严格
        pr = byk["commitment_letters"]["page_range"]
        assert pr is not None
        self.assertTrue(_overlap(pr["start"], pr["end"], 256, 257), pr)


if __name__ == "__main__":
    unittest.main()
