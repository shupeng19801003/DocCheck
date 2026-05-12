"""异步 Worker：multipart rules 校验 + 线程内同步流水线 + 异常兜底。"""

from __future__ import annotations

import asyncio
import functools
import json
from typing import Any

from app.config import Settings
from app.errors import JobCancelled, safe_error_str
from app.job_pipeline import run_job_pipeline_sync
from app.job_store import JobStore


async def run_formal_review_job(
    *,
    store: JobStore,
    settings: Settings,
    job_id: str,
    pdf_bytes: bytes | None,
    filename: str | None,
    rules_bytes: bytes | None,
    ruleset_parameters: dict[str, Any] | None = None,
    upload_meta: dict[str, Any] | None = None,
    review_prompt: str | None = None,
) -> None:
    store.set_running(job_id)
    await asyncio.sleep(0)

    rules_data = None
    if rules_bytes:
        try:
            rules_data = json.loads(rules_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            store.set_failed(
                job_id,
                "invalid_rules_json",
                "rules 部分不是合法 UTF-8 JSON",
            )
            return

    try:
        payload = await asyncio.to_thread(
            functools.partial(
                run_job_pipeline_sync,
                settings,
                job_id,
                pdf_bytes,
                filename,
                rules_data,
                ruleset_parameters=ruleset_parameters,
                review_prompt=review_prompt,
                cancel_requested=lambda: store.is_cancel_requested(job_id),
            )
        )
        if upload_meta and isinstance(payload, dict):
            meta = payload.setdefault("meta", {})
            if isinstance(meta, dict):
                meta["uploaded_pdf"] = dict(upload_meta)
        store.set_completed(job_id, payload)
    except JobCancelled:
        store.set_failed(job_id, "job_cancelled", "审查任务已被取消")
    except Exception as e:  # pragma: no cover — 兜底
        store.set_failed(
            job_id,
            "worker_error",
            safe_error_str(e, max_len=2000),
        )
