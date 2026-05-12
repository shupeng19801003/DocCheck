"""try_registration_by_name_fallback（工作计划 F-2）。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.external.qichacha import try_registration_by_name_fallback

_USCC = "91110000000000000X"


class TestNameFallback(unittest.TestCase):
    @patch("app.external.qichacha.lookup_org_meta_free_text")
    def test_hit_when_prefix_and_date(self, mock_lookup) -> None:
        mock_lookup.return_value = {
            "name": "北京中油瑞飞信息技术有限责任公司",
            "registration_date": "2005-01-02",
            "raw": {"统一社会信用代码": _USCC},
        }
        rd, reason = try_registration_by_name_fallback(
            "北京中油瑞飞信息技术有限责任公司",
            mcp_url="http://x",
            bearer="t",
            db_path=":memory:",
        )
        self.assertEqual(rd, "2005-01-02")
        self.assertEqual(reason, "hit")

    @patch("app.external.qichacha.lookup_org_meta_free_text")
    def test_rejected_prefix(self, mock_lookup) -> None:
        mock_lookup.return_value = {
            "name": "昆仑数智科技有限责任公司",
            "registration_date": "2019-06-01",
            "raw": {"统一社会信用代码": _USCC},
        }
        rd, reason = try_registration_by_name_fallback(
            "北京中油瑞飞信息技术有限责任公司",
            mcp_url="http://x",
            bearer="t",
            db_path=":memory:",
            prefix_min_chars=6,
        )
        self.assertIsNone(rd)
        self.assertEqual(reason, "rejected_prefix")

    @patch("app.external.qichacha.lookup_org_meta_free_text")
    def test_rejected_no_date(self, mock_lookup) -> None:
        mock_lookup.return_value = {
            "name": "北京中油瑞飞信息技术有限责任公司",
            "raw": {"统一社会信用代码": _USCC},
        }
        rd, reason = try_registration_by_name_fallback(
            "北京中油瑞飞信息技术有限责任公司",
            mcp_url="http://x",
            bearer="t",
            db_path=":memory:",
        )
        self.assertIsNone(rd)
        self.assertEqual(reason, "rejected_no_date")


if __name__ == "__main__":
    unittest.main()
