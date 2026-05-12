"""outline_support 纯启发式单测（不依赖外部 PDF）。"""

from __future__ import annotations

import unittest

from app.outline_support import detect_toc_indices_0based, norm_line


class TestOutlineSupport(unittest.TestCase):
    def test_norm_line_collapses_ws(self):
        self.assertEqual(norm_line("  a  \t  b  "), "a b")

    def test_detect_toc_by_heading(self):
        texts = [
            "封面文字",
            "目 录\n一、项目基本情况 .......... 3",
            "正文页开始",
        ]
        exc = detect_toc_indices_0based(texts, max_scan_pages=5)
        self.assertIn(1, exc)

    def test_detect_toc_dot_leader(self):
        texts = [
            "foo",
            "研究内容 .......... 15",
        ]
        exc = detect_toc_indices_0based(texts, max_scan_pages=3)
        self.assertIn(1, exc)


if __name__ == "__main__":
    unittest.main()
