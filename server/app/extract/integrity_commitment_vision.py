"""诚信承诺书（扫描件）单页视觉识别：区分单位盖章件 vs 负责人签字件。

与 ``commitment_vision.py``（自筹经费盖章金额）共用渲染与缓存库，但 **prompt / 解析字段不同**，
缓存键使用 ``{model}#integrity_v1`` 与配套资金视觉区分。
"""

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


def _empty_integrity(reason: str) -> dict[str, Any]:
    return {
        "doc_kind": "unknown",
        "visible_unit_name": None,
        "visible_person_name": None,
        "has_red_official_seal": None,
        "has_handwritten_signature": None,
        "notes": reason[:200] if reason else None,
    }

_CACHE_MODEL_SUFFIX = "#integrity_v1"

_SYSTEM_ZH = (
    "你是一名严谨的政府科研项目申报材料审查助理。下面是一张申报书 PDF 页面的截图。"
    "诚信承诺书常以**扫描图片**嵌入正文，文字层可能几乎为空。请**只依据图像可见内容**判断，"
    "严禁臆测；不确定的字段填 null / unknown。"
)

_USER_ZH = """请识别本页文档类型并与诚信承诺相关的要素，只输出一个 JSON 对象（不要 Markdown）。

字段（务必齐全）：
- doc_kind: 从下列**严格选一**：
  - "unit_integrity" ：国家重点研发计划**申报单位**诚信承诺书（或同等含义的单位承诺），正文或落款体现法人单位，通常需**红色公章**；
  - "personal_integrity" ：**项目负责人 / 课题负责人**个人诚信承诺书，通常需**手写签名**（允许同时有单位章）；
  - "funding_or_matching" ：自筹经费、配套资金、经费来源证明等（非本条诚信承诺审查对象）；
  - "other" ：其它或与上述均不符；
  - "unknown" ：分辨率过低、空白、无法辨认。

- visible_unit_name: string | null。若为单位诚信承诺书，给出文中/落款可见的**单位名称**（简写可原样输出）；
- visible_person_name: string | null。若为个人诚信承诺书，给出承诺人**姓名**；
- has_red_official_seal: boolean | null。是否可见单位公章类红色印章（圆形/椭圆，偏财务章也可算单位章一类；无则 false）；
- has_handwritten_signature: boolean | null。是否可见**手写签名笔迹**（与个人诚信承诺相关；纯打印姓名无笔迹则 false）；
- notes: string | null。可见的其它限制（遮挡、模糊），不超过 80 字。

仅输出 JSON。"""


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


def _coerce_text(v: Any, *, max_len: int = 120) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none"):
        return None
    return s[:max_len]


def normalize_integrity_vision_payload(raw: dict[str, Any]) -> dict[str, Any]:
    kind = _coerce_text(raw.get("doc_kind"), max_len=32) or "unknown"
    kind_l = kind.lower()
    if kind_l in ("unit_integrity_letter", "unit", "单位"):
        kind_norm = "unit_integrity"
    elif kind_l in ("personal_integrity_letter", "personal", "个人"):
        kind_norm = "personal_integrity"
    elif kind_l in ("funding_or_matching", "matching", "funding"):
        kind_norm = "funding_or_matching"
    elif kind_l == "other":
        kind_norm = "other"
    else:
        kind_norm = kind_l if kind_l in (
            "unit_integrity",
            "personal_integrity",
            "funding_or_matching",
            "unknown",
        ) else "unknown"

    return {
        "doc_kind": kind_norm,
        "visible_unit_name": _coerce_text(raw.get("visible_unit_name")),
        "visible_person_name": _coerce_text(raw.get("visible_person_name")),
        "has_red_official_seal": _coerce_bool(raw.get("has_red_official_seal")),
        "has_handwritten_signature": _coerce_bool(raw.get("has_handwritten_signature")),
        "notes": _coerce_text(raw.get("notes"), max_len=200),
    }


def call_vision_for_integrity_page(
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
    """单页视觉；返回字段含 result_source、source_page、image_sha256、解析后的承诺书本体字段。"""
    cache_model = (model or "").strip() + _CACHE_MODEL_SUFFIX
    base_meta: dict[str, Any] = {
        "model": model,
        "source_page": page_no_1based,
        "image_sha256": "",
        "result_source": "skipped",
    }
    png = render_pdf_page_to_png(pdf_bytes, page_no_1based, dpi=dpi)
    if not png:
        return {**base_meta, **_empty_integrity("render_failed"), "result_source": "error"}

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
                norm = normalize_integrity_vision_payload(cached)
                return {
                    **base_meta,
                    **norm,
                    "result_source": "cache",
                }
        except Exception:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            conn = None

    if not (api_key or "").strip():
        out = {**base_meta, **_empty_integrity("vision_no_api_key"), "result_source": "skipped"}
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
            backoff_s = 60.0 + 5.0 * attempt if isinstance(e, RateLimitError) else min(2.0, 0.4 * attempt)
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
            **_empty_integrity(f"vision_error:{safe_error_str(last_err)}"),
            "result_source": "error",
        }
        if conn:
            try:
                _cache_put(
                    conn,
                    sha,
                    cache_model,
                    {**_empty_integrity(str(out.get("notes") or ""))},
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
            **_empty_integrity(f"vision_parse_error:{(raw or '')[:80]}"),
            "result_source": "parse_error",
        }
        if conn:
            try:
                fail_pl = {**_empty_integrity(str(out.get("notes") or ""))}
                _cache_put(conn, sha, cache_model, fail_pl, success=False)
                conn.close()
            except Exception:
                pass
        return out

    norm = normalize_integrity_vision_payload(parsed)
    out = {**base_meta, **norm, "result_source": "ok"}
    if conn:
        try:
            _cache_put(conn, sha, cache_model, norm, success=True)
            conn.close()
        except Exception:
            pass
    return out
