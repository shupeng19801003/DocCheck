"""LLM 能力探测（如 ``response_format: json_object`` 是否可用），供 SR / 抽取共用。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

_log = logging.getLogger(__name__)

_supports_json_object: bool | None = None


def reset_llm_capabilities_cache() -> None:
    global _supports_json_object
    _supports_json_object = None


def get_llm_supports_json_object() -> bool:
    """未探测前视为 True（与历史行为一致）；探测失败则 False。"""
    if _supports_json_object is None:
        return True
    return _supports_json_object


def set_llm_supports_json_object(value: bool) -> None:
    global _supports_json_object
    _supports_json_object = value


def _parse_json_loose(raw: str) -> dict[str, Any]:
    raw = (raw or "").strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}\s*", raw)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {}


def probe_json_object_support(
    *,
    base_url: str,
    api_key: str,
    model: str,
    timeout_s: float = 5.0,
) -> bool:
    """
    启动时轻探测：无 Key 时返回 True（首次真实调用再降级）。
    探测失败（Unsupported / 400）→ False，后续走纯 prompt JSON。
    """
    if not str(api_key or "").strip():
        return True
    try:
        from openai import APIStatusError, OpenAI  # noqa: PLC0415
    except ImportError:
        return True

    client = OpenAI(
        base_url=str(base_url or "").rstrip("/"),
        api_key=api_key,
        timeout=timeout_s,
        max_retries=0,
    )
    try:
        resp = client.chat.completions.create(
            model=model,
            max_tokens=32,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "user",
                    "content": '只输出一个 JSON 对象，键 ok 布尔 true。例如：{"ok":true}',
                }
            ],
        )
        raw = resp.choices[0].message.content or "{}"
        data = _parse_json_loose(raw)
        ok = data.get("ok") is True or data == {"ok": True}
        if not ok:
            _log.warning("json_object_probe_parse_unexpected: %s", raw[:200])
        return True
    except APIStatusError as e:
        msg = str(e).lower()
        body = str(getattr(e, "body", "") or "").lower()
        if e.status_code == 400 and (
            "response_format" in msg
            or "json_object" in msg
            or "json_object" in body
        ):
            _log.info("json_object_probe_unsupported: %s", e)
            return False
        _log.warning("json_object_probe_status_error: %s", e)
        # 非「明确不支持 json_object」的 HTTP 错误：避免每批次反复尝试 json_object
        return False
    except Exception as e:
        _log.warning("json_object_probe_failed_assume_false: %s", e)
        return False
