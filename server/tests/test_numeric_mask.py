"""extract.numeric.mask_id_number（工作计划 F-3 脱敏）。"""

from __future__ import annotations

import unittest

from app.extract.numeric import mask_id_number


class TestMaskIdNumber(unittest.TestCase):
    def test_id_card_eighteen(self) -> None:
        s = mask_id_number("11010519900307123X")
        self.assertEqual(s, "110105********123X")

    def test_id_card_spaces_stripped(self) -> None:
        s = mask_id_number("110105 1990 0307123x")
        self.assertEqual(s, "110105********123X")

    def test_medium_alnum(self) -> None:
        s = mask_id_number("AB1234567890CD")
        self.assertGreater(len(s), 6)

    def test_none_empty(self) -> None:
        self.assertIsNone(mask_id_number(None))
        self.assertIsNone(mask_id_number(""))


if __name__ == "__main__":
    unittest.main()
