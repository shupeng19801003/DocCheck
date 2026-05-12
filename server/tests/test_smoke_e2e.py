"""
阶段 A：HTTP 端到端冒烟（TestClient 进程内）。

- **默认**：`run_llm_rule_batches` mock，秒级稳定过 CI（不测真实模型）。
- **全链路**：设环境变量 ``FORMAL_REVIEW_E2E_REAL_LLM=1``，跑 ``TestSmokeE2ERealLLM``
  （需可用的 LLM Key，耗时取决于规则条数）。
"""
from __future__ import annotations

import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


def _load_golden() -> dict:
    p = Path(__file__).resolve().parent / "fixtures" / "golden" / "smoke_completed_checklist.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _has_llm_key() -> bool:
    from app.config import Settings, get_settings

    get_settings.cache_clear()
    s = Settings()
    return bool(s.llm_api_key.strip())


def _assert_golden_completed(body: dict, gold: dict) -> None:
    assert body.get("status") == gold["expect_status"], body.get("status")
    for k in gold["top_level_must_keys"]:
        assert k in body, f"missing top-level key: {k}"

    spi = body.get("section_page_index") or {}
    assert spi.get("schema_version") == "2.0.0", spi.get("schema_version")
    blocks = spi.get("blocks")
    assert isinstance(blocks, list) and len(blocks) >= 2, blocks
    got_keys = [b.get("key") for b in blocks if isinstance(b, dict)]
    for i, want in enumerate(gold["section_page_index_must_block_keys_in_order"]):
        assert got_keys[i] == want, (i, got_keys[i], want)
    for must_key in gold.get("section_page_index_must_contain_block_keys", []):
        assert must_key in got_keys, (must_key, got_keys)
    att = next(
        (b for b in blocks if isinstance(b, dict) and b.get("key") == "attachments"),
        None,
    )
    assert isinstance(att, dict), blocks
    sub_keys = [
        s.get("key") for s in (att.get("subsections") or []) if isinstance(s, dict)
    ]
    for must_sub in gold.get("section_page_index_attachments_must_subsection_keys", []):
        assert must_sub in sub_keys, (must_sub, sub_keys)

    meta = body.get("meta") or {}
    for k in gold["meta_must_have_keys"]:
        assert k in meta, f"meta missing {k}"
    assert meta.get("llm_review_context_mode") == gold["meta_llm_review_context_mode"]

    updf = meta.get("uploaded_pdf")
    if isinstance(updf, dict) and updf.get("sha256"):
        hx = str(updf["sha256"]).lower().strip()
        assert len(hx) == 64 and all(c in "0123456789abcdef" for c in hx), updf

    assert isinstance(meta.get("pipeline_elapsed_ms"), int)
    assert meta["pipeline_elapsed_ms"] >= 0

    mch = body.get("matching_funds_consistency")
    assert isinstance(mch, dict), mch
    st = mch.get("status")
    assert st in gold["matching_funds_allowed_status"], st

    summ = body.get("summary") or {}
    assert "counts" in summ
    assert isinstance(body.get("items"), list) and len(body["items"]) > 0

    if _has_llm_key():
        n = gold.get("with_llm_key_items_min_if_key_set", 1)
        assert len(body["items"]) >= n
        for it in body["items"][:5]:
            assert "conclusion" in it and it.get("conclusion")


def _poll_job(
    client: TestClient, job_id: str, *, max_wait_s: float
) -> dict:
    deadline = time.monotonic() + max_wait_s
    last: dict = {}
    while time.monotonic() < deadline:
        gr = client.get(f"/v1/formal-review/jobs/{job_id}")
        assert gr.status_code == 200, gr.text
        last = gr.json()
        if last.get("status") in ("completed", "failed"):
            break
        time.sleep(0.08)
    return last


# unittest discover -s tests 时以 tests 为 sys.path
from smoke_pdf import minimal_formal_review_pdf_bytes  # noqa: E402


class TestSmokeE2EHttpMockLLM(unittest.TestCase):
    """A1/A2：金标巡检 + API 链路（LLM mock，合并前门禁）。"""

    @patch("app.job_pipeline.call_unified_profile_extraction_llm", return_value=(None, None))
    @patch(
        "app.job_pipeline.run_llm_rule_batches",
        return_value=({}, [], {"model": "mock", "review_batches": []}),
    )
    def test_minimal_pdf_post_poll_completed(self, _m_batches, _m_enrich) -> None:
        gold = _load_golden()
        pdf_bytes = minimal_formal_review_pdf_bytes()

        max_wait = float(os.environ.get("FORMAL_REVIEW_E2E_POLL_TIMEOUT", "120"))
        with TestClient(app, raise_server_exceptions=True) as client:
            files = {"document": ("smoke_minimal.pdf", pdf_bytes, "application/pdf")}
            r = client.post("/v1/formal-review/jobs", files=files)
            self.assertEqual(r.status_code, 202, r.text)
            job_id = r.json().get("job_id")
            self.assertTrue(job_id)

            last = _poll_job(client, job_id, max_wait_s=max_wait)

        self.assertEqual(
            last.get("status"),
            "completed",
            msg=f"job_id={last.get('job_id')!r} excerpt={json.dumps(last, ensure_ascii=False)[:2000]}",
        )
        _assert_golden_completed(last, gold)


@unittest.skipUnless(
    os.environ.get("FORMAL_REVIEW_E2E_REAL_LLM", "").strip() == "1",
    "slow / costs money; export FORMAL_REVIEW_E2E_REAL_LLM=1 to enable",
)
class TestSmokeE2ERealLLM(unittest.TestCase):
    """A1（可选）：真实 LLM；适合夜间或手动，需 Key。"""

    def test_minimal_pdf_post_poll_completed_real(self) -> None:
        gold = _load_golden()
        pdf_bytes = minimal_formal_review_pdf_bytes()
        max_wait = float(os.environ.get("FORMAL_REVIEW_E2E_POLL_TIMEOUT", "420"))

        with TestClient(app, raise_server_exceptions=True) as client:
            files = {"document": ("smoke_minimal.pdf", pdf_bytes, "application/pdf")}
            r = client.post("/v1/formal-review/jobs", files=files)
            self.assertEqual(r.status_code, 202, r.text)
            jid = r.json().get("job_id")
            self.assertTrue(jid)
            last = _poll_job(client, jid, max_wait_s=max_wait)

        self.assertEqual(last.get("status"), "completed", last)
        _assert_golden_completed(last, gold)


if __name__ == "__main__":
    unittest.main()
