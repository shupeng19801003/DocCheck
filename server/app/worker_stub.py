"""兼容旧导入：请改用 `app.job_worker.run_formal_review_job`。"""

from app.job_worker import run_formal_review_job as run_job_stub

__all__ = ["run_job_stub"]
