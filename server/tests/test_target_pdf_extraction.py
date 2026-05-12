"""
§5.2 / 补丁清单：基线 PDF 上抽取 + 表文补强回归（不依赖真实 LLM 的部分）。

环境变量：FORMAL_REVIEW_BASELINE_PDF（可选）。默认路径同 test_target_pdf_locations。
无文件时 skip。金标期望见 fixtures/golden/target_pdf_profile.json。
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from app.catalog import default_catalog_path, load_proposal_catalog
from app.extract.orchestrator import run_application_profile_extraction
from app.outline import locate_mandatory_blocks_and_outline
from app.pdf_extract import extract_pdf_for_pipeline

_DEFAULT_BASELINE = Path(
    r"D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
)


def _baseline_pdf_path() -> Path | None:
    env = os.environ.get("FORMAL_REVIEW_BASELINE_PDF", "").strip()
    p = Path(env) if env else _DEFAULT_BASELINE
    return p if p.is_file() else None


def _golden_profile() -> dict:
    p = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "golden"
        / "target_pdf_profile.json"
    )
    return json.loads(p.read_text(encoding="utf-8"))


class TestTargetPdfExtraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_proposal_catalog(default_catalog_path())
        cls.pdf_path = _baseline_pdf_path()
        cls.pdf_bytes: bytes | None = None
        cls.page_texts: list[str] = []
        if cls.pdf_path:
            cls.pdf_bytes = cls.pdf_path.read_bytes()
            _, cls.page_texts, _ = extract_pdf_for_pipeline(
                cls.pdf_bytes, max_pages=None
            )

    def setUp(self):
        if not self.pdf_path or not self.pdf_bytes:
            self.skipTest(
                "未找到基线 PDF：设置 FORMAL_REVIEW_BASELINE_PDF 或放置文件到默认路径"
            )

    def test_funds_from_tables_matches_golden_tolerance(self):
        """P-3：按板块裁剪表扫后，项目三档经费应接近金标（万元）。"""
        gold = _golden_profile()["funds_project_wan"]
        spi, _, _ = locate_mandatory_blocks_and_outline(
            page_texts=self.page_texts,
            catalog=self.catalog,
            pdf_bytes=self.pdf_bytes,
        )
        prof = run_application_profile_extraction(
            page_texts=self.page_texts,
            pdf_bytes=self.pdf_bytes,
            _section_page_index=spi if isinstance(spi, dict) else None,
        )
        d = prof.to_response_dict()
        pj = (d.get("funds") or {}).get("project") or {}
        tol = float(gold["tolerance"])
        for key in ("total", "central_fiscal", "self_raised"):
            ev = gold.get(key)
            if ev is None:
                continue
            gv = pj.get(key)
            self.assertIsNotNone(
                gv,
                msg=f"funds.project.{key} 不应为空（表文补强 + 板块裁剪）",
            )
            assert gv is not None
            self.assertLessEqual(
                abs(float(gv) - float(ev)),
                tol,
                msg=(key, gv, ev),
            )

    def test_by_topic_ids_are_normalized_digits(self):
        """P-2：分课题经费 topic_id 应为归一化阿拉伯数字串。"""
        spi, _, _ = locate_mandatory_blocks_and_outline(
            page_texts=self.page_texts,
            catalog=self.catalog,
            pdf_bytes=self.pdf_bytes,
        )
        prof = run_application_profile_extraction(
            page_texts=self.page_texts,
            pdf_bytes=self.pdf_bytes,
            _section_page_index=spi if isinstance(spi, dict) else None,
        )
        d = prof.to_response_dict()
        rows = (d.get("funds") or {}).get("by_topic") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            tid = row.get("topic_id")
            if tid is None:
                continue
            s = str(tid).strip()
            self.assertTrue(
                s.isdigit(),
                msg=f"topic_id 应为数字串，got {tid!r} row={row}",
            )


class TestCalcAgeFromBirth(unittest.TestCase):
    """P-5：numeric.calc_age_from_birth"""

    def test_baseline_leader_age(self):
        from datetime import date

        from app.extract.numeric import calc_age_from_birth

        # 显式传入基准日，避免随系统时钟漂移
        a = calc_age_from_birth("1963-04-06", ref=date(2024, 12, 31))
        self.assertEqual(a, 61)
        # 默认基准日 = today()：随系统时钟变化，仅约束相对范围
        b = calc_age_from_birth("1963-04-06")
        assert b is not None
        self.assertGreaterEqual(b, 61)


if __name__ == "__main__":
    unittest.main()
