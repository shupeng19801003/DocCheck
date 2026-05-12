"""可选结构化日志（structlog），与 stdlib logging 兼容。"""

from __future__ import annotations

import logging
import sys


def configure_logging(*, json_logs: bool = False) -> None:
    """
    json_logs=True 时采用 structlog JSON 风格事件输出（适合采集）；
    False 时仅保证 structlog 可用，控制台仍为可读格式。
    """
    try:
        import structlog
    except ImportError:
        return

    shared = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
    ]
    if json_logs:
        processors = [
            *shared,
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ]
    else:
        processors = [
            *shared,
            structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()),
        ]

    structlog.configure(
        processors=processors,
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )


def get_structlog_logger(name: str = __name__):
    try:
        import structlog

        return structlog.get_logger(name)
    except ImportError:
        return logging.getLogger(name)
