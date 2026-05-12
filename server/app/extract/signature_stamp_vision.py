"""SR-021 签字盖章：关键页 PNG → 视觉 LLM（章 / 手写签），独立缓存后缀。"""

from __future__ import annotations

import base64
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from app.errors import safe_error_str
from app.extract.commitment_vision import (
    _cache_get,
    _cache_put,
    _open_db,
    _parse_vision_json,
    render_pdf_page_to_png,
)

_CACHE_MODEL_SUFFIX = "#sr021_sigstamp_v1"

_SYSTEM_ZH = (
    "你是政府科研项目申报材料形式审查助手。下图是申报书 PDF 单页渲染图，可能含正文、表格落款、盖章区。"
    "仅依据图像可见内容判断公章与手写签名是否存在，严禁臆测；不明确填 null/false（按字段说明）。"
)

_USER_ZH = """请在签章完整性场景下研判本页，只输出 JSON（不要 Markdown）。

字段：
- page_role：从下列严格选一——"封面或基本信息"、"联合体或协议落款"、"资质或执照扫描"、"经费承诺或自筹证明"、"诚信承诺类"、"其它表格落款"、"其它"；
- has_red_official_seal：是否可见红色公章（圆形/椭圆，印泥红；纯打印无章文则 false）；无把握填 null。
- has_handwritten_signature：是否可见手写签名笔迹（与打印姓名区分）；未见笔迹或无把握填 false / null。
- notes：80 字以内可见限制说明；无则 null。

示例：{"page_role": "其它", "has_red_official_seal": true, "has_handwritten_signature": false, "notes": null}
"""


def _empty_obs(reason: str) -> dict[str, Any]:
    return {
        "page_role": "其它",
        "has_red_official_seal": None,
        "has_handwritten_signature": None,
        "notes": reason[:200] if reason else None,
    }


def _coerce_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("true", "yes", "1", "是", "有"):
        return True
    if s in ("false", "no", "0", "否", "无"):
        return False
    return None


def _coerce_role(v: Any) -> str:
    s = str(v or "").strip()
    return s[:80] if s else "其它"


def normalize_signature_stamp_payload(raw: dict[str, Any]) -> dict[str, Any]:
    notes_raw = raw.get("notes")
    notes: str | None
    if notes_raw is None or str(notes_raw).strip().lower() in ("", "null"):
        notes = None
    else:
        notes = str(notes_raw).strip()[:200]
    return {
        "page_role": _coerce_role(raw.get("page_role")),
        "has_red_official_seal": _coerce_bool(raw.get("has_red_official_seal")),
        "has_handwritten_signature": _coerce_bool(raw.get("has_handwritten_signature")),
        "notes": notes,
    }


def call_vision_for_signature_stamp_page(
    *,
    pdf_bytes: bytes,
    page_no_1based: int,
    base_url: str,
    api_key: str,
    model: str,
    timeout_s: float,
    max_retries: int,
    cache_db_path: str | None,
    ttl_success_days: int,
    ttl_fail_days: int,
    dpi: int = 200,
) -> dict[str, Any]:
    cache_model = (model or "").strip() + _CACHE_MODEL_SUFFIX
    base_meta: dict[str, Any] = {
        "model": model,
        "source_page": page_no_1based,
        "image_sha256": "",
        "result_source": "skipped",
    }
    png = render_pdf_page_to_png(pdf_bytes, page_no_1based, dpi=dpi)
    if not png:
        return {**base_meta, **_empty_obs("render_failed"), "result_source": "error"}

    import hashlib

    sha = hashlib.sha256(png).hexdigest()
    base_meta["image_sha256"] = sha

    conn = None
    if cache_db_path:
        try:
            conn = _open_db(cache_db_path)
            cached = _cache_get(
                conn,
                sha,
                cache_model,
                ttl_success_days=ttl_success_days,
                ttl_fail_days=ttl_fail_days,
            )
            if cached is not None and isinstance(cached, dict):
                norm = normalize_signature_stamp_payload(cached)
                return {**base_meta, **norm, "result_source": "cache"}
        except Exception:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            conn = None

    if not (api_key or "").strip():
        out = {**base_meta, **_empty_obs("vision_no_api_key"), "result_source": "skipped"}
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return out

    data_url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    client = OpenAI(
        base_url=(base_url or "").rstrip("/") or None,
        api_key=api_key,
        timeout=timeout_s,
    )

    attempt = 0
    raw = ""
    last_err: Exception | None = None
    while attempt <= max_retries:
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=0,
                messages=[
                    {"role": "system", "content": _SYSTEM_ZH},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _USER_ZH},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ],
            )
            raw = (resp.choices[0].message.content or "").strip()
            last_err = None
            break
        except (RateLimitError, APITimeoutError, APIConnectionError) as e:
            last_err = e
            attempt += 1
            if attempt > max_retries:
                break
            backoff_s = (
                60.0 + 5.0 * attempt
                if isinstance(e, RateLimitError)
                else min(2.0, 0.4 * attempt)
            )
            import time as _t

            _t.sleep(backoff_s)
            continue
        except BadRequestError as e:
            last_err = e
            break
        except Exception as e:  # pragma: no cover
            last_err = e
            attempt += 1
            if attempt > max_retries:
                break
            import time as _t

            _t.sleep(0.5)
            continue

    if last_err is not None:
        out = {
            **base_meta,
            **_empty_obs(f"vision_error:{safe_error_str(last_err)}"),
            "result_source": "error",
        }
        if conn:
            try:
                _cache_put(
                    conn,
                    sha,
                    cache_model,
                    dict(_empty_obs(str(out.get("notes") or ""))),
                    success=False,
                )
                conn.close()
            except Exception:
                pass
        return out

    parsed = _parse_vision_json(raw)
    if not isinstance(parsed, dict):
        out = {
            **base_meta,
            **_empty_obs(f"vision_parse_error:{(raw or '')[:80]}"),
            "result_source": "parse_error",
        }
        if conn:
            try:
                _cache_put(
                    conn,
                    sha,
                    cache_model,
                    dict(_empty_obs(str(out.get("notes") or ""))),
                    success=False,
                )
                conn.close()
            except Exception:
                pass
        return out

    norm = normalize_signature_stamp_payload(parsed)
    out = {**base_meta, **norm, "result_source": "ok"}
    if conn:
        try:
            _cache_put(conn, sha, cache_model, norm, success=True)
            conn.close()
        except Exception:
            pass
    return out
