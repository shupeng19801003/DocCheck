"""outline_support 扩展（G-5）：与金标主路径解耦的辅助函数单测。"""

from __future__ import annotations

import unittest

from app.outline_support import detect_extended_toc_soft_penalty_indices, heading_signature_bonus


class TestOutlineSupportG5(unittest.TestCase):
    def test_soft_toc_detects_dot_leaders(self) -> None:
        pages = [
            "",
            "目录\n章一 ... 1\n章二 ... 3\n章三 ... 5\n章四 ... 7\n",
        ]
        s = detect_extended_toc_soft_penalty_indices(pages, min_dot_leaders=4)
        self.assertIn(1, s)

    def test_heading_signature_prefers_title_line(self) -> None:
        b = heading_signature_bonus(
            "正文财务报告……",
            heading_hints=("财务报告",),
            title_lines={"财务报告附件"},
        )
        self.assertGreater(b, 0.5)


if __name__ == "__main__":
    unittest.main()
