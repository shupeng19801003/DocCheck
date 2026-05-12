"""进程启动时一次性校验（多 worker 与当前 JobStore 语义不兼容）。"""

from __future__ import annotations

import os


def enforce_single_worker_process() -> None:
    """
    Uvicorn/Gunicorn 等若配置 workers>1，各进程内存隔离，JobStore 无法共享任务状态。
    通过常见环境变量探测；未设置则视为单 worker。
    """
    for key in ("UVICORN_WORKERS", "WEB_CONCURRENCY", "GUNICORN_WORKERS"):
        raw = os.environ.get(key, "").strip()
        if not raw:
            continue
        try:
            n = int(raw)
        except ValueError:
            continue
        if n > 1:
            raise RuntimeError(
                f"{key}={n}：形式审查服务使用进程内 JobStore，请勿使用多 worker。"
                " 请使用单进程（不设 --workers 或设为 1）；横向扩展需队列/Redis 等方案。"
            )
