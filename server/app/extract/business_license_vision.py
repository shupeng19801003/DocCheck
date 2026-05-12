"""营业执照扫描件：PDF 页 → PNG → 视觉 LLM 结构化字段（ SR-002 / 归档展示 ）。"""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import date, datetime, timezone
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
from app.matching_funds import _pages_from_section_blocks, _unit_keys_match

_CACHE_MODEL_SUFFIX = "#bizlicense_v1"

_SYSTEM_ZH = (
    "你是政府科研项目申报材料形式审查助手。下图是申报书中「企业资质证明」里可能出现的"
    "一页（含营业执照、执照副本、事业单位法人证书等的扫描/拍照），请**只依据图像可读内容**作答，"
    "无法辨认的字段填 null；严禁臆造统一社会信用代码或日期。"
)

_USER_ZH = """请对本页图像做「是否像营业执照主体页 / 法人登记证照」判断，并抽取下列字段；只输出 JSON（不要 Markdown）。

字段（均为可见信息，读不到填 null）：
- is_business_license: 本页是否主要为「营业执照/市场主体证照」类版式（证照框、国徽、须知、统一社会信用代码等）→ true/false；完全无关（如纯文字说明）→ false；不确定 → null。
- company_name: 「名称」栏或照面主名称。
- company_type: 「类型」栏（有限责任公司/股份有限公司等）。
- unified_social_credit_code: 「统一社会信用代码」18 位（紧凑无空格）；读不全则 null。
- establishment_date: 「成立日期」，严格 YYYY-MM-DD；读不到则 null。
- operating_period_raw: 「营业期限」或「经营期限」栏目**原文**字符串（可含「长期」「至 XXXX 年 XX 月 XX 日」等）；无则 null。
- operating_period_end_date: 若为固定期限且有明确止期，则为止期 **YYYY-MM-DD**；若为「长期」或不可解析则 **null**。
- has_red_official_seal: 是否能看到**红色公章**（圆形市场监管等注册章）；无章/打印黑章视为 false；不确定填 null。
- notes: 80 字以内说明（如歪斜、翻拍、缺一截）；无可 null。

示例：{"is_business_license":true,"company_name":"甲公司","company_type":"有限责任公司","unified_social_credit_code":"91330000MAXXXX0000","establishment_date":"2010-05-08","operating_period_raw":"2010年5月8日至2030年5月7日","operating_period_end_date":"2030-05-07","has_red_official_seal":true,"notes":null}
"""

_LONG_TERM_HINTS = ("长期", "永续", "无固定期限")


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


def _coerce_txt(v: Any, *, mx: int) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none"):
        return None
    return s[:mx]


def parse_iso_date_flexible(raw: str | None) -> date | None:
    """YYYY-MM-DD 或常见中文年月日片段。"""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.search(r"(\d{4})[．./年\-]\s*(\d{1,2})[．./月\-]\s*(\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _tail_end_date_from_period_raw(raw: str | None) -> date | None:
    """从营业期限原文里抓「至」之后的最后一个日期。"""
    if not raw:
        return None
    if any(h in raw for h in _LONG_TERM_HINTS):
        return None
    dates: list[date] = []
    for m in re.finditer(
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?",
        raw,
    ):
        try:
            dates.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            continue
    if dates:
        return dates[-1]
    return None


def evaluate_license_expiry(
    *,
    operating_period_end_date: str | None,
    operating_period_raw: str | None,
    today: date | None = None,
) -> tuple[bool | None, str]:
    """(是否已过期, 说明)。长期/无固定期限 → 未过期；无法判断 → (None, …)。"""
    td = today or datetime.now(timezone.utc).date()
    raw = operating_period_raw or ""
    if any(h in raw for h in _LONG_TERM_HINTS):
        return False, "营业期限为长期或同等表述，未判定为过期。"
    end = parse_iso_date_flexible(operating_period_end_date)
    if end is None:
        end = _tail_end_date_from_period_raw(raw)
    if end is None:
        return None, "营业止期不可解析，过期状态未知。"
    if end < td:
        return True, f"营业期限已于 {end.isoformat()} 届满（相对当前日期 {td.isoformat()}）。"
    return False, f"营业期限未届满（止期 {end.isoformat()}）。"


def normalize_business_license_payload(
    raw: dict[str, Any],
    *,
    source_page: int,
) -> dict[str, Any]:
    est = parse_iso_date_flexible(_coerce_txt(raw.get("establishment_date"), mx=32))
    end_iso = _coerce_txt(raw.get("operating_period_end_date"), mx=32)
    op_raw = _coerce_txt(raw.get("operating_period_raw"), mx=240)
    expired, exp_note = evaluate_license_expiry(
        operating_period_end_date=end_iso,
        operating_period_raw=op_raw,
    )
    uscc = _coerce_txt(raw.get("unified_social_credit_code"), mx=24)
    if uscc:
        uscc = re.sub(r"\s+", "", uscc).upper()
        if len(uscc) != 18:
            uscc = None
    return {
        "source_page": int(source_page),
        "is_business_license": _coerce_bool(raw.get("is_business_license")),
        "company_name": _coerce_txt(raw.get("company_name"), mx=200),
        "company_type": _coerce_txt(raw.get("company_type"), mx=80),
        "unified_social_credit_code": uscc,
        "establishment_date": est.isoformat() if est else None,
        "operating_period_raw": op_raw,
        "operating_period_end_date": (
            (ed := parse_iso_date_flexible(end_iso)) and ed.isoformat() or None
        ),
        "license_expired": expired,
        "license_expiry_note": exp_note,
        "has_red_official_seal": _coerce_bool(raw.get("has_red_official_seal")),
        "notes": _coerce_txt(raw.get("notes"), mx=200),
    }


def _empty_row(page: int, reason: str) -> dict[str, Any]:
    return {
        "source_page": page,
        "is_business_license": None,
        "company_name": None,
        "company_type": None,
        "unified_social_credit_code": None,
        "establishment_date": None,
        "operating_period_raw": None,
        "operating_period_end_date": None,
        "license_expired": None,
        "license_expiry_note": reason[:200],
        "has_red_official_seal": None,
        "notes": reason[:200],
    }


def collect_business_license_candidate_pages(
    page_texts: list[str],
    section_page_index: dict[str, Any] | None,
    *,
    max_pages: int,
) -> list[int]:
    """企业资质必选块内，优先挑像执照页的页；再补全块内其它页（有序、去重）。"""
    base = sorted(
        set(
            _pages_from_section_blocks(
                section_page_index,
                keys=("entity_qualification",),
            )
        )
    )
    if not base:
        return []
    n = len(page_texts)
    hints = (
        "营业执照",
        "统一社会信用代码",
        "有限责任公司",
        "股份有限公司",
        "登记机关",
        "市场主体",
        "注册资本",
    )
    scored: list[tuple[int, int]] = []
    for p in base:
        if not (1 <= p <= n):
            continue
        t = page_texts[p - 1] or ""
        score = sum(1 for h in hints if h in t)
        scored.append((score, p))
    scored.sort(key=lambda x: (-x[0], x[1]))
    ordered_unique: list[int] = []
    seen: set[int] = set()
    for _, p in scored:
        if p not in seen:
            seen.add(p)
            ordered_unique.append(p)
    for p in base:
        if p not in seen and 1 <= p <= n:
            ordered_unique.append(p)
    return ordered_unique[: max(0, max_pages)]


def call_vision_for_business_license_page(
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
        return {
            **base_meta,
            **_empty_row(page_no_1based, "render_failed"),
            "result_source": "error",
        }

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
                norm = normalize_business_license_payload(cached, source_page=page_no_1based)
                return {**base_meta, **norm, "result_source": "cache"}
        except Exception:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = None

    if not (api_key or "").strip():
        out = {**base_meta, **_empty_row(page_no_1based, "vision_no_api_key"), "result_source": "skipped"}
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
            import time as _t

            backoff_s = (
                60.0 + 5.0 * attempt
                if isinstance(e, RateLimitError)
                else min(2.0, 0.4 * attempt)
            )
            _t.sleep(backoff_s)
            continue
        except BadRequestError as e:
            last_err = e
            break
        except Exception as e:
            last_err = e
            attempt += 1
            if attempt > max_retries:
                break
            import time as _t

            _t.sleep(0.5)

    parsed: dict[str, Any] | None = None
    if raw:
        parsed = _parse_vision_json(raw)
    ok_parse = isinstance(parsed, dict)
    payload_for_cache = (
        parsed
        if ok_parse
        else {"parse_error": (raw[:500] if raw else ""), "_error": "json_parse_failed"}
    )
    result_source = "ok" if ok_parse else "parse_error"
    if last_err is not None and not ok_parse:
        result_source = "error"

    if conn and cache_db_path:
        try:
            _cache_put(
                conn,
                sha,
                cache_model,
                payload_for_cache if isinstance(payload_for_cache, dict) else {},
                bool(ok_parse),
            )
        except Exception:
            pass

    if conn:
        try:
            conn.close()
        except Exception:
            pass

    if not ok_parse:
        reason = safe_error_str(last_err)[:120] if last_err else "json_parse_failed"
        return {
            **base_meta,
            **_empty_row(page_no_1based, reason),
            "result_source": result_source,
        }

    norm = normalize_business_license_payload(parsed or {}, source_page=page_no_1based)
    return {**base_meta, **norm, "result_source": "ok"}


def pick_license_record_for_unit_name(
    unit_name: str,
    extractions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """按照面名称与申报单位名称对齐（启发式）；取首条置信匹配。"""
    decl = (unit_name or "").strip()
    if not decl or not extractions:
        return None
    for ex in extractions:
        cn = (ex.get("company_name") or "").strip()
        if not cn:
            continue
        if _unit_keys_match(decl, cn):
            return ex
    return None


def run_business_license_scan_extractions(
    *,
    pdf_bytes: bytes | None,
    page_texts: list[str],
    section_page_index: dict[str, Any] | None,
    vision_enabled: bool,
    vision: dict[str, Any] | None,
    max_pages: int,
) -> dict[str, Any]:
    """对候选页逐项调用视觉；返回结构化包供 completed 挂载。"""
    out: dict[str, Any] = {
        "schema_version": "1.0.0",
        "status": "pending",
        "warnings": [],
        "candidate_pages": [],
        "pages_scanned": [],
        "vision_pages_used": 0,
        "extractions": [],
        "comparison_as_of": datetime.now(timezone.utc).date().isoformat(),
    }
    if not pdf_bytes:
        out["status"] = "skipped_no_pdf"
        out["warnings"].append("business_license_no_pdf")
        return out
    cand = collect_business_license_candidate_pages(
        page_texts,
        section_page_index,
        max_pages=max(1, max_pages),
    )
    out["candidate_pages"] = cand
    if not cand:
        out["status"] = "skipped_no_entity_qual_pages"
        out["warnings"].append("business_license_no_candidate_pages")
        return out

    if not vision_enabled or not isinstance(vision, dict):
        out["status"] = "skipped_vision_disabled"
        out["warnings"].append("business_license_vision_disabled")
        return out

    vs = vision
    api_key = str(vs.get("api_key") or "").strip()
    budget = max(0, int(vs.get("max_pages") or 0))
    if not api_key:
        out["status"] = "skipped_no_api_key"
        out["warnings"].append("business_license_no_api_key")
        return out

    used = 0
    rows: list[dict[str, Any]] = []
    cap_warned = False
    for p in cand:
        if budget <= 0:
            out["warnings"].append("business_license_max_pages_budget:0_disabled_or_unset")
            break
        if used >= budget:
            if not cap_warned:
                out["warnings"].append(
                    f"budget_exhausted_business_license_vision_pages:{budget}",
                )
                cap_warned = True
            break
        row = call_vision_for_business_license_page(
            pdf_bytes=pdf_bytes,
            page_no_1based=p,
            base_url=str(vs.get("base_url") or ""),
            api_key=api_key,
            model=str(vs.get("model") or ""),
            timeout_s=float(vs.get("timeout_s") or 120.0),
            max_retries=max(0, int(vs.get("max_retries") or 0)),
            cache_db_path=vs.get("cache_db_path"),
            ttl_success_days=int(vs.get("ttl_success_days") or 30),
            ttl_fail_days=int(vs.get("ttl_fail_days") or 1),
            dpi=int(vs.get("render_dpi") or vs.get("dpi") or 200),
        )
        used += 1
        public = {
            k: row[k]
            for k in (
                "source_page",
                "is_business_license",
                "company_name",
                "company_type",
                "unified_social_credit_code",
                "establishment_date",
                "operating_period_raw",
                "operating_period_end_date",
                "license_expired",
                "license_expiry_note",
                "has_red_official_seal",
                "notes",
                "result_source",
            )
            if k in row
        }
        rows.append(public)

    out["pages_scanned"] = [r["source_page"] for r in rows if r.get("source_page")]
    out["vision_pages_used"] = used
    out["extractions"] = rows
    out["status"] = "ok"
    return out
