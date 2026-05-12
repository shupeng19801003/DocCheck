"""errors.safe_error_str 回归。"""

import unittest

from app.errors import safe_error_str


class TestSafeErrorStr(unittest.TestCase):
    def test_strips_sk_like(self) -> None:
        e = RuntimeError("call failed sk-abcdefghijklmnopqrst token")
        s = safe_error_str(e)
        self.assertNotIn("sk-abcde", s)
        self.assertIn("REDACTED", s)

    def test_truncates(self) -> None:
        e = ValueError("x" * 500)
        s = safe_error_str(e, max_len=50)
        self.assertLessEqual(len(s), 65)


if __name__ == "__main__":
    unittest.main()
