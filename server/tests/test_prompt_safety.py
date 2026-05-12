import unittest

from app.prompt_safety import DOCUMENT_BEGIN, DOCUMENT_END, wrap_document_excerpt


class TestPromptSafety(unittest.TestCase):
    def test_wrap_contains_markers(self):
        w = wrap_document_excerpt("hello\n世界")
        self.assertIn(DOCUMENT_BEGIN, w)
        self.assertIn(DOCUMENT_END, w)
        self.assertIn("hello", w)


if __name__ == "__main__":
    unittest.main()
