"""upload_store: 内容哈希落盘 + 去重 + 过期清理。"""

from __future__ import annotations

import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.upload_store import (
    describe_upload_blob,
    load_meta,
    load_pdf_bytes,
    load_pdf_bytes_by_hash,
    normalize_sha256_hex,
    save_upload,
    sweep_expired,
)


_PDF_HEADER = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"


def _fake_pdf(payload: bytes = b"hello world") -> bytes:
    return _PDF_HEADER + payload + b"\n%%EOF\n"


class TestSaveUpload(unittest.TestCase):
    def test_first_upload_writes_blob_and_meta(self) -> None:
        with TemporaryDirectory() as td:
            stored = save_upload(
                storage_dir=td, job_id="JOB-A",
                pdf_bytes=_fake_pdf(b"alpha"), filename="alpha.pdf",
            )
            self.assertTrue(stored.blob_path.is_file())
            self.assertTrue(stored.meta_path.is_file())
            meta = json.loads(stored.meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta["job_id"], "JOB-A")
            self.assertEqual(meta["filename"], "alpha.pdf")
            self.assertEqual(meta["sha256"], stored.sha256)
            self.assertGreater(meta["size"], 10)

    def test_same_content_two_jobs_dedupes_blob(self) -> None:
        with TemporaryDirectory() as td:
            data = _fake_pdf(b"same bytes")
            a = save_upload(storage_dir=td, job_id="J1", pdf_bytes=data, filename="x.pdf")
            b = save_upload(storage_dir=td, job_id="J2", pdf_bytes=data, filename="y.pdf")
            self.assertEqual(a.sha256, b.sha256)
            self.assertEqual(a.blob_path, b.blob_path)
            blobs = list((Path(td) / "blobs").rglob("*.pdf"))
            self.assertEqual(len(blobs), 1)

    def test_load_pdf_bytes_by_hash_and_describe_blob(self) -> None:
        with TemporaryDirectory() as td:
            data = _fake_pdf(b"same bytes")
            a = save_upload(storage_dir=td, job_id="J1", pdf_bytes=data, filename="x.pdf")
            self.assertEqual(load_pdf_bytes_by_hash(td, a.sha256), data)
            d = describe_upload_blob(td, a.sha256)
            self.assertTrue(d["exists"])
            self.assertEqual(d["size"], len(data))

    def test_normalize_sha256_hex_invalid_returns_none(self) -> None:
        self.assertIsNone(normalize_sha256_hex(""))
        self.assertIsNone(normalize_sha256_hex("xx"))
        self.assertIsNone(normalize_sha256_hex("z" * 64))

    def test_load_pdf_bytes_round_trip(self) -> None:
        with TemporaryDirectory() as td:
            data = _fake_pdf(b"round-trip")
            save_upload(storage_dir=td, job_id="J3", pdf_bytes=data, filename=None)
            self.assertEqual(load_pdf_bytes(td, "J3"), data)
            self.assertIsNone(load_pdf_bytes(td, "MISSING"))

    def test_load_meta_returns_dict(self) -> None:
        with TemporaryDirectory() as td:
            save_upload(storage_dir=td, job_id="J4", pdf_bytes=_fake_pdf(), filename="m.pdf")
            meta = load_meta(td, "J4")
            self.assertIsNotNone(meta)
            self.assertEqual(meta["filename"], "m.pdf")


class TestSweepExpired(unittest.TestCase):
    def test_expired_meta_and_unreferenced_blob_removed(self) -> None:
        with TemporaryDirectory() as td:
            stored = save_upload(
                storage_dir=td, job_id="OLD",
                pdf_bytes=_fake_pdf(b"to-delete"), filename="o.pdf",
            )
            # backdate mtime past the cutoff
            old = time.time() - 10 * 86400
            os.utime(stored.meta_path, (old, old))
            os.utime(stored.blob_path, (old, old))

            stats = sweep_expired(td, retention_days=7)
            self.assertEqual(stats["jobs_removed"], 1)
            self.assertEqual(stats["blobs_removed"], 1)
            self.assertFalse(stored.meta_path.exists())
            self.assertFalse(stored.blob_path.exists())

    def test_unexpired_meta_kept(self) -> None:
        with TemporaryDirectory() as td:
            stored = save_upload(
                storage_dir=td, job_id="FRESH",
                pdf_bytes=_fake_pdf(), filename="f.pdf",
            )
            stats = sweep_expired(td, retention_days=7)
            self.assertEqual(stats["jobs_removed"], 0)
            self.assertEqual(stats["blobs_removed"], 0)
            self.assertTrue(stored.meta_path.exists())
            self.assertTrue(stored.blob_path.exists())

    def test_blob_kept_when_other_job_still_references_it(self) -> None:
        with TemporaryDirectory() as td:
            data = _fake_pdf(b"shared content")
            a = save_upload(storage_dir=td, job_id="A", pdf_bytes=data, filename="a.pdf")
            b = save_upload(storage_dir=td, job_id="B", pdf_bytes=data, filename="b.pdf")
            self.assertEqual(a.blob_path, b.blob_path)

            old = time.time() - 10 * 86400
            os.utime(a.meta_path, (old, old))
            os.utime(a.blob_path, (old, old))
            # B 的 meta 仍然新鲜 → blob 不应被删

            stats = sweep_expired(td, retention_days=7)
            self.assertEqual(stats["jobs_removed"], 1)
            self.assertEqual(stats["blobs_removed"], 0)
            self.assertFalse(a.meta_path.exists())
            self.assertTrue(b.meta_path.exists())
            self.assertTrue(b.blob_path.exists())

    def test_retention_zero_disables_cleanup(self) -> None:
        with TemporaryDirectory() as td:
            stored = save_upload(
                storage_dir=td, job_id="X", pdf_bytes=_fake_pdf(), filename="x.pdf",
            )
            old = time.time() - 999 * 86400
            os.utime(stored.meta_path, (old, old))
            os.utime(stored.blob_path, (old, old))

            stats = sweep_expired(td, retention_days=0)
            self.assertEqual(stats, {"jobs_removed": 0, "blobs_removed": 0})
            self.assertTrue(stored.meta_path.exists())


if __name__ == "__main__":
    unittest.main()
