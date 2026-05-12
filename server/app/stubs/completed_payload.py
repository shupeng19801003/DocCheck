"""兼容旧路径 `app.stubs.completed_payload`；新代码请用 `app.payload.completed`。"""

from app.payload.completed import (
    DEFAULT_LIMITATIONS_AFTER_OUTLINE,
    DEFAULT_LIMITATIONS_FALLBACK,
    build_completed_payload,
    build_minimal_placeholder_completed,
    build_stub_completed,
)

__all__ = [
    "DEFAULT_LIMITATIONS_AFTER_OUTLINE",
    "DEFAULT_LIMITATIONS_FALLBACK",
    "build_completed_payload",
    "build_minimal_placeholder_completed",
    "build_stub_completed",
]
