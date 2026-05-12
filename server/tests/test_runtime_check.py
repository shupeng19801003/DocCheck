"""runtime_check：多 worker 守卫。"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.runtime_check import enforce_single_worker_process


class TestRuntimeCheck(unittest.TestCase):
    def test_workers_gt_one_raises(self) -> None:
        for key in ("UVICORN_WORKERS", "WEB_CONCURRENCY", "GUNICORN_WORKERS"):
            with self.subTest(env=key):
                with self.assertRaises(RuntimeError) as ctx:
                    with patch.dict(os.environ, {key: "2"}, clear=False):
                        enforce_single_worker_process()
                self.assertIn(key, str(ctx.exception))

    def test_workers_one_no_raise(self) -> None:
        with patch.dict(os.environ, {"UVICORN_WORKERS": "1"}, clear=False):
            enforce_single_worker_process()

    def test_workers_env_unset_no_raise(self) -> None:
        """三项均未设置时应视为单 worker。"""
        keys = ("UVICORN_WORKERS", "WEB_CONCURRENCY", "GUNICORN_WORKERS")
        saved = {k: os.environ.pop(k, None) for k in keys}
        try:
            enforce_single_worker_process()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
