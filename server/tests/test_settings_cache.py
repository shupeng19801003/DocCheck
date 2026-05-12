"""Settings LRU 缓存可清空（P2-2），便于单测隔离环境变量。"""

import os
import unittest


class TestSettingsCache(unittest.TestCase):
    def test_reset_settings_cache_picks_up_env(self):
        from app import config as cfg

        os.environ["FORMAL_REVIEW_MAX_PDF_PAGES"] = "42"
        try:
            cfg.reset_settings_cache()
            self.assertEqual(cfg.get_settings().max_pdf_pages, 42)
        finally:
            os.environ.pop("FORMAL_REVIEW_MAX_PDF_PAGES", None)
            cfg.reset_settings_cache()


if __name__ == "__main__":
    unittest.main()
