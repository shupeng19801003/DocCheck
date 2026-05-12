from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from app.logging_setup import get_structlog_logger

JobStatus = Literal["queued", "running", "completed", "failed"]


@dataclass
class JobRecord:
    job_id: str
    status: JobStatus
    created_at: float
    expires_at: float
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    #: 客户端 DELETE /jobs 请求软取消（流水线内轮询）
    cancel_requested: bool = False


class JobStore:
    """内存任务存储，TTL 到期后 GET 返回 404。读写均经同一线程锁，避免与 worker 线程竞态。"""

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = ttl_seconds
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.RLock()

    def create(self) -> JobRecord:
        with self._lock:
            now = time.time()
            job_id = str(uuid.uuid4())
            rec = JobRecord(
                job_id=job_id,
                status="queued",
                created_at=now,
                expires_at=now + self._ttl,
            )
            self._jobs[job_id] = rec
            return rec

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            self._purge_expired_locked()
            return self._jobs.get(job_id)

    def set_running(self, job_id: str) -> None:
        with self._lock:
            if rec := self._jobs.get(job_id):
                rec.status = "running"

    def set_completed(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            if rec := self._jobs.get(job_id):
                rec.status = "completed"
                rec.result = payload
        get_structlog_logger("formal_review.job_store").info(
            "job_completed",
            job_id=job_id,
            has_result=bool(payload),
        )

    def set_failed(self, job_id: str, code: str, message: str) -> None:
        with self._lock:
            if rec := self._jobs.get(job_id):
                rec.status = "failed"
                rec.error = {"code": code, "message": message}
        get_structlog_logger("formal_review.job_store").info(
            "job_failed",
            job_id=job_id,
            code=code,
        )

    def request_cancel(self, job_id: str) -> bool:
        """对 queued/running 任务标记取消；成功返回 True。"""
        with self._lock:
            self._purge_expired_locked()
            if rec := self._jobs.get(job_id):
                if rec.status in ("queued", "running"):
                    rec.cancel_requested = True
                    return True
        return False

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            if rec := self._jobs.get(job_id):
                return bool(rec.cancel_requested)
        return False

    def count_jobs(self) -> int:
        with self._lock:
            self._purge_expired_locked()
            return len(self._jobs)

    def _purge_expired_locked(self) -> None:
        now = time.time()
        dead = [jid for jid, r in self._jobs.items() if r.expires_at < now]
        for jid in dead:
            del self._jobs[jid]
