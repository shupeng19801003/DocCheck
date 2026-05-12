"""POST /jobs/by-hash 与 GET /uploads/{sha256}（工作计划 F-1）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import reset_settings_cache

_PDF_HDR = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"


def _pdf(payload: bytes) -> bytes:
    return _PDF_HDR + payload + b"\n%%EOF\n"


class TestJobsByHash(unittest.TestCase):
    """通过环境变量改写上传目录（不 reload app）；路由内 ``Depends(get_settings)`` 会读到新缓存。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.upload_dir = Path(self.tmp.name)

        patcher = patch.dict(
            os.environ,
            {
                "FORMAL_REVIEW_UPLOAD_STORAGE_DIR": str(
                    self.upload_dir.resolve()
                ),
                "FORMAL_REVIEW_UPLOAD_RETENTION_DAYS": "7",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        reset_settings_cache()
        self.addCleanup(reset_settings_cache)

        from app.main import app

        self.app = app

    @patch("app.job_pipeline.call_unified_profile_extraction_llm", return_value=(None, None))
    @patch("app.job_pipeline.run_llm_rule_batches", return_value=({}, [], {"review_batches": []}))
    def test_post_by_hash_hit_returns_202(self, _b, _e) -> None:
        from app.upload_store import save_upload

        data = _pdf(b"hash-hit")
        st = save_upload(
            storage_dir=self.upload_dir, job_id="INIT", pdf_bytes=data, filename="a.pdf"
        )
        hx = st.sha256
        with TestClient(self.app, raise_server_exceptions=True) as client:
            r = client.post("/v1/formal-review/jobs/by-hash", json={"sha256": hx})
            self.assertEqual(r.status_code, 202, r.text)
            self.assertEqual(r.json().get("status"), "queued")

    def test_post_by_hash_miss_returns_404(self) -> None:
        fake = "b" * 64
        with TestClient(self.app, raise_server_exceptions=True) as client:
            r = client.post("/v1/formal-review/jobs/by-hash", json={"sha256": fake})
            self.assertEqual(r.status_code, 404, r.text)

    def test_post_by_hash_invalid_sha_returns_422(self) -> None:
        with TestClient(self.app, raise_server_exceptions=True) as client:
            r = client.post("/v1/formal-review/jobs/by-hash", json={"sha256": "bad"})
            self.assertEqual(r.status_code, 422)

    def test_get_upload_returns_exists(self) -> None:
        from app.upload_store import save_upload

        data = _pdf(b"exists")
        st = save_upload(
            storage_dir=self.upload_dir, job_id="G1", pdf_bytes=data, filename="x.pdf"
        )
        with TestClient(self.app, raise_server_exceptions=True) as client:
            r = client.get(f"/v1/formal-review/uploads/{st.sha256}")
            self.assertEqual(r.status_code, 200)
            js = r.json()
            self.assertTrue(js["exists"])
            self.assertEqual(js["sha256"], st.sha256)
            self.assertEqual(js["size"], len(data))


if __name__ == "__main__":
    unittest.main()
