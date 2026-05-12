"""营业执照视觉抽取字段：过期判定、名称匹配辅助。"""

from __future__ import annotations

import unittest
from datetime import date

from app.extract.business_license_vision import (
    evaluate_license_expiry,
    pick_license_record_for_unit_name,
)


class TestExpiry(unittest.TestCase):
    def test_long_term_not_expired(self) -> None:
        exp, _ = evaluate_license_expiry(
            operating_period_end_date=None,
            operating_period_raw="长期",
            today=date(2030, 1, 1),
        )
        self.assertFalse(exp)

    def test_fixed_end_before_today_expired(self) -> None:
        exp, note = evaluate_license_expiry(
            operating_period_end_date=None,
            operating_period_raw="2010年1月1日至2015年6月30日",
            today=date(2020, 1, 1),
        )
        self.assertTrue(exp)
        self.assertIn("2015", note)

    def test_fixed_end_future_not_expired(self) -> None:
        exp, _ = evaluate_license_expiry(
            operating_period_end_date="2099-12-31",
            operating_period_raw=None,
            today=date(2020, 1, 1),
        )
        self.assertFalse(exp)


class TestPick(unittest.TestCase):
    def test_match_by_unit_key(self) -> None:
        ex = [{
            "source_page": 3,
            "company_name": "浙江某某科技有限公司",
        }]
        r = pick_license_record_for_unit_name("浙江某某科技有限公司", ex)
        self.assertEqual(r["source_page"], 3)

