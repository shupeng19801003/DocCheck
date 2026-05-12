"""对外错误信息脱敏：避免异常原串带回路径、URL、疑似密钥片段。"""

from __future__ import annotations

import re
from typing import Pattern


class JobCancelled(Exception):
    """DELETE /jobs 软取消后流水线提前退出。"""


_RE_SK: Pattern[str] = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_RE_BEARER: Pattern[str] = re.compile(r"Bearer\s+\S+", re.I)
_RE_URL: Pattern[str] = re.compile(r"https?://[^\s)]+")


def safe_error_str(exc: BaseException, *, max_len: int = 400) -> str:
    """
    返回可写进 API/log 的短字符串：异常类型名 + 净化后的 message（截断）。
    """
    name = type(exc).__name__
    msg = str(exc).replace("\n", " ").strip()
    if not msg:
        return name
    msg = _RE_SK.sub("[REDACTED]", msg)
    msg = _RE_BEARER.sub("Bearer [REDACTED]", msg)
    msg = _RE_URL.sub("[URL]", msg)
    if len(msg) > max_len:
        msg = msg[: max_len - 1] + "…"
    return f"{name}: {msg}"
