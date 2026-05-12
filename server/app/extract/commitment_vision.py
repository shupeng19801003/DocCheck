"""配套资金承诺书：盖章件视觉抽取（PDF 页 → PNG → 视觉 LLM）。

设计要点
========
- 默认模型：``Qwen/Qwen2.5-VL-72B-Instruct``（SiliconFlow，OpenAI 兼容 ``/chat/completions``）。
- 输入：PDF 字节 + 1-based 页号 + 期望单位名（用于盖章名比对）。
- 输出（dict）::

    {
        "stamped_amount_wan": float | None,   # 盖章件正文中的实际配套金额（万元）
        "has_stamp": bool | None,             # 是否能看到红色公章
        "stamp_text": str | None,             # 章上文字（如果可读）
        "stamp_type_guess": str | None,       # 章型猜测：法人章 / 财务章 / 公章 / 合同章 / 其它
        "stamp_match_unit_name": bool | None, # 章上单位名是否与期望单位名匹配（容错前缀/包含）
        "notes": str | None,                  # 模型自由说明（异常 / 不可读 等）
        "model": str,                         # 使用的模型 id
        "source_page": int,                   # 1-based 页号（供回溯）
        "image_sha256": str,                  # PNG 字节 SHA-256，缓存键
        "result_source": str,                 # ok | cache | parse_error | error | skipped
    }

- 缓存：SQLite，按 ``image_sha256`` 落库；TTL 默认 30 天（与图像/页面/模型严格对应）。
- 失败：所有网络/解析异常都落到 result_source=error/parse_error；上层只读字段。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from app.errors import safe_error_str
from app.matching_funds import _normalize_unit_name, _unit_keys_match


_DDL = """
CREATE TABLE IF NOT EXISTS commitment_vision_cache (
    image_sha256    TEXT NOT NULL,
    model           TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    fetched_at      TEXT NOT NULL,
    success         INTEGER NOT NULL,
    PRIMARY KEY (image_sha256, model)
);
"""

_DEFAULT_TTL_SUCCESS_DAYS = 30
_DEFAULT_TTL_FAIL_DAYS = 1

_PROMPT_SYSTEM_ZH = (
    "你是一名严谨的政府申报材料审查助理。下面给你一张「自筹经费来源证明 / 配套资金承诺书」"
    "的 PDF 页面截图。请你只依据**图像可见内容**作答，严禁臆测，并返回 JSON。"
)

_PROMPT_USER_TEMPLATE_ZH = """请观察这张盖章承诺书图片，回答下列问题，并仅返回一个 JSON 对象（不要任何额外文字 / Markdown）。

期望承诺单位名（仅供你比对盖章上的文字，可能为空）：{expected_unit_name}

字段说明：
- stamped_amount_wan: 正文中承诺方实际承诺的配套金额（**万元**）；只取数字，单位若为「元」请换算为万元；若图中无清晰金额请填 null；
- has_stamp: 是否能看到红色印章 / 公章（true | false）；
- stamp_text: 章上可识读到的完整文字（如「XX大学」、「XX有限公司公章」）；不可读填 null；
- stamp_type_guess: 章型猜测，从下列枚举里选一个：「法人章」「公章」「财务章」「合同章」「其它」「无法判断」；
- stamp_match_unit_name: 章上单位文字是否与期望单位名一致（true / false / null=无法判断）；
- notes: 任何你认为审查人员需要知道的简短异常或限制（如「扫描歪斜」「金额被遮挡」「图为空白页」）；不超过 80 字。

只输出 JSON，例：
{{"stamped_amount_wan": 500.0, "has_stamp": true, "stamp_text": "浙江中控技术股份有限公司", "stamp_type_guess": "公章", "stamp_match_unit_name": true, "notes": null}}
"""

_VALID_STAMP_TYPES = {"法人章", "公章", "财务章", "合同章", "其它", "无法判断"}


def _open_db(db_path: str) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5.0)
    conn.execute(_DDL)
    conn.commit()
    return conn


def _cache_get(
    conn: sqlite3.Connection,
    image_sha256: str,
    model: str,
    *,
    ttl_success_days: int,
    ttl_fail_days: int,
) -> dict[str, Any] | None:
    with closing(conn.execute(
        "SELECT payload_json, fetched_at, success FROM commitment_vision_cache "
        "WHERE image_sha256 = ? AND model = ?",
        (image_sha256, model),
    )) as cur:
        row = cur.fetchone()
    if not row:
        return None
    payload_json, fetched_at, success = row
    try:
        fetched_dt = datetime.fromisoformat(fetched_at)
    except ValueError:
        return None
    if fetched_dt.tzinfo is None:
        fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - fetched_dt
    ttl_days = ttl_success_days if int(success) else ttl_fail_days
    if age > timedelta(days=ttl_days):
        return None
    try:
        return json.loads(payload_json)
    except json.JSONDecodeError:
        return None


def _cache_put(
    conn: sqlite3.Connection,
    image_sha256: str,
    model: str,
    payload: dict[str, Any],
    success: bool,
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO commitment_vision_cache "
        "(image_sha256, model, payload_json, fetched_at, success) VALUES (?, ?, ?, ?, ?)",
        (
            image_sha256,
            model,
            json.dumps(payload, ensure_ascii=False),
            datetime.now(timezone.utc).isoformat(),
            1 if success else 0,
        ),
    )
    conn.commit()


def render_pdf_page_to_png(pdf_bytes: bytes, page_no_1based: int, *, dpi: int = 200) -> bytes | None:
    """PDF 页面 → PNG bytes（PyMuPDF）；失败返回 None。"""
    if not pdf_bytes or page_no_1based < 1:
        return None
    try:
        import fitz  # pymupdf
    except ImportError:
        return None
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return None
    try:
        if doc.is_encrypted and not doc.authenticate(""):
            return None
        idx = page_no_1based - 1
        if idx < 0 or idx >= int(doc.page_count or 0):
            return None
        page = doc.load_page(idx)
        zoom = dpi / 72.0
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        return pix.tobytes("png")
    except Exception:
        return None
    finally:
        try:
            doc.close()
        except Exception:
            pass


def _parse_vision_json(raw: str) -> dict[str, Any] | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    return None


def _coerce_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    s = str(v).strip()
    if not s:
        return None
    s = re.sub(r"[,，\s]", "", s)
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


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


def _coerce_text(v: Any, *, max_len: int = 200) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none"):
        return None
    return s[:max_len]


def _normalize_vision_payload(
    raw_data: dict[str, Any],
    *,
    expected_unit_name: str | None,
) -> dict[str, Any]:
    stamped = _coerce_float(raw_data.get("stamped_amount_wan"))
    has_stamp = _coerce_bool(raw_data.get("has_stamp"))
    stamp_text = _coerce_text(raw_data.get("stamp_text"), max_len=120)
    stamp_type = _coerce_text(raw_data.get("stamp_type_guess"), max_len=20)
    if stamp_type and stamp_type not in _VALID_STAMP_TYPES:
        stamp_type = "其它"
    stamp_match = _coerce_bool(raw_data.get("stamp_match_unit_name"))
    # 后置一致性：若模型未给出 match 判断，但有 stamp_text + 期望单位名，则用启发式比对
    if stamp_match is None and stamp_text and expected_unit_name:
        try:
            stamp_match = _unit_keys_match(stamp_text, expected_unit_name)
        except Exception:
            stamp_match = None
    notes = _coerce_text(raw_data.get("notes"), max_len=200)
    return {
        "stamped_amount_wan": stamped,
        "has_stamp": has_stamp,
        "stamp_text": stamp_text,
        "stamp_type_guess": stamp_type,
        "stamp_match_unit_name": stamp_match,
        "notes": notes,
    }


def _empty_payload(reason: str) -> dict[str, Any]:
    return {
        "stamped_amount_wan": None,
        "has_stamp": None,
        "stamp_text": None,
        "stamp_type_guess": None,
        "stamp_match_unit_name": None,
        "notes": reason[:200] if reason else None,
    }


def call_vision_for_commitment_page(
    *,
    pdf_bytes: bytes,
    page_no_1based: int,
    expected_unit_name: str | None,
    base_url: str,
    api_key: str,
    model: str,
    timeout_s: float,
    max_retries: int,
    cache_db_path: str | None,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
    dpi: int = 200,
) -> dict[str, Any]:
    """对单页调用视觉 LLM 抽取盖章 / 金额；带 SQLite 缓存。"""
    base_meta = {
        "model": model,
        "source_page": page_no_1based,
        "image_sha256": "",
        "result_source": "skipped",
    }
    png = render_pdf_page_to_png(pdf_bytes, page_no_1based, dpi=dpi)
    if not png:
        return {**base_meta, **_empty_payload("render_failed")}
    sha = hashlib.sha256(png).hexdigest()
    base_meta["image_sha256"] = sha

    conn: sqlite3.Connection | None = None
    if cache_db_path:
        try:
            conn = _open_db(cache_db_path)
            cached = _cache_get(
                conn,
                sha,
                model,
                ttl_success_days=ttl_success_days,
                ttl_fail_days=ttl_fail_days,
            )
            if cached is not None:
                # 缓存命中：用缓存中的字段，但 source_page 用本次（同 PNG 同一 sha 不同页号情况罕见）
                cached_norm = _normalize_vision_payload(
                    cached, expected_unit_name=expected_unit_name
                )
                return {
                    **base_meta,
                    **cached_norm,
                    "result_source": "cache",
                }
        except Exception:
            # 缓存读错不阻塞主流程
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            conn = None

    if not (api_key or "").strip():
        out = {**base_meta, **_empty_payload("vision_no_api_key"), "result_source": "skipped"}
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return out

    user_prompt = _PROMPT_USER_TEMPLATE_ZH.format(
        expected_unit_name=expected_unit_name or "（未提供）"
    )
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
                    {"role": "system", "content": _PROMPT_SYSTEM_ZH},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": data_url},
                            },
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
            time.sleep(backoff_s)
            continue
        except BadRequestError as e:  # 模型不支持图像 / 输入超长 → 不重试
            last_err = e
            break
        except Exception as e:  # pragma: no cover
            last_err = e
            attempt += 1
            if attempt > max_retries:
                break
            time.sleep(0.5)
            continue

    if last_err is not None:
        out = {
            **base_meta,
            **_empty_payload(f"vision_error:{safe_error_str(last_err)}"),
            "result_source": "error",
        }
        if conn:
            try:
                _cache_put(conn, sha, model, _empty_payload(out["notes"] or ""), success=False)
                conn.close()
            except Exception:
                pass
        return out

    parsed = _parse_vision_json(raw)
    if not isinstance(parsed, dict):
        out = {
            **base_meta,
            **_empty_payload(f"vision_parse_error:{(raw or '')[:80]}"),
            "result_source": "parse_error",
        }
        if conn:
            try:
                _cache_put(conn, sha, model, _empty_payload(out["notes"] or ""), success=False)
                conn.close()
            except Exception:
                pass
        return out

    norm = _normalize_vision_payload(parsed, expected_unit_name=expected_unit_name)
    out = {**base_meta, **norm, "result_source": "ok"}
    if conn:
        try:
            _cache_put(conn, sha, model, norm, success=True)
            conn.close()
        except Exception:
            pass
    return out


def _infer_commitment_page_range(
    commits: list[dict[str, Any]],
    section_page_index: dict[str, Any] | None,
) -> list[int]:
    """根据已识别的承诺书页 + section_page_index 推断完整页范围。

    优先用已识别 commits 的 [min, max] 闭区间（扫描页夹在中间最常见）；
    若 commits 为空，回退到 section_page_index 的 commitment_letters /
    matching_support_proof 块。
    """
    src_pages = sorted(
        {int(c["source_page"]) for c in commits if isinstance(c.get("source_page"), int)}
    )
    if src_pages:
        return list(range(src_pages[0], src_pages[-1] + 1))
    if not isinstance(section_page_index, dict):
        return []
    pages: list[int] = []
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if str(b.get("key") or "") not in ("commitment_letters", "matching_support_proof"):
            continue
        pr = b.get("page_range")
        if isinstance(pr, dict):
            try:
                s, e = int(pr["start"]), int(pr["end"])
                pages.extend(range(s, e + 1))
            except (TypeError, KeyError, ValueError):
                pass
    return sorted(set(pages))


def _infer_index_from_neighbors(
    page: int, sorted_known: list[dict[str, Any]]
) -> int | None:
    """对未识别页 p：用最近的左邻或右邻已知 (page, index) 按页号差线性推算。
    要求邻项 index 为 int；否则返回 None。
    """
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    for c in sorted_known:
        sp = c.get("source_page")
        if not isinstance(sp, int):
            continue
        if sp < page:
            before = c
        elif sp > page and after is None:
            after = c
    if before and isinstance(before.get("index"), int):
        return int(before["index"]) + (page - int(before["source_page"]))
    if after and isinstance(after.get("index"), int):
        return int(after["index"]) - (int(after["source_page"]) - page)
    return None


def enrich_commitments_with_vision(
    commits: list[dict[str, Any]],
    *,
    pdf_bytes: bytes | None,
    base_url: str,
    api_key: str,
    model: str,
    timeout_s: float,
    max_retries: int,
    max_pages: int,
    cache_db_path: str | None,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
    dpi: int = 200,
    page_texts: list[str] | None = None,
    section_page_index: dict[str, Any] | None = None,
    discovery_max_text_chars: int = 40,
) -> tuple[list[dict[str, Any]], list[str]]:
    """对 ``commits`` 的每页调视觉抽取（标题行可选），并对**未被启发式抽到的承诺书页**
    （多为纯扫描图，无标题行文本）做"视觉发现"补抽（discovery）。

    Inputs
    ------
    commits: 启发式抽到的标题行命中列表 ``[{index, unit_name, amount_wan, source_page}, ...]``
    page_texts / section_page_index: 用于判定承诺书页范围以及哪些页是疑似纯扫描页
        （文字层 ≤ ``discovery_max_text_chars`` 字符）。两者均为空时不做发现性补抽。

    Output
    ------
    (rows, warns) — rows 新增字段：``discovered_via_vision: bool``。
    """
    warns: list[str] = []
    out: list[dict[str, Any]] = []

    enabled = bool(pdf_bytes) and bool((api_key or "").strip())
    pages_done = 0

    # === Phase 1：已识别 commits 的视觉补强 ===
    for c in commits:
        unit_name = c.get("unit_name") or ""
        page = c.get("source_page")
        title_claimed = c.get("amount_wan")
        base_row = {
            "index": c.get("index"),
            "unit_name": unit_name,
            "title_claimed_amount": title_claimed,
            "stamped_amount_wan": None,
            "source_page": page,
            "vision": None,
            "discovered_via_vision": False,
        }
        if not enabled or not isinstance(page, int) or page < 1:
            out.append(base_row)
            continue
        if pages_done >= max_pages:
            warns.append(f"commitment_vision_max_pages_reached:{max_pages}")
            out.append(base_row)
            continue
        v = call_vision_for_commitment_page(
            pdf_bytes=pdf_bytes,
            page_no_1based=page,
            expected_unit_name=unit_name,
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_s=timeout_s,
            max_retries=max_retries,
            cache_db_path=cache_db_path,
            ttl_success_days=ttl_success_days,
            ttl_fail_days=ttl_fail_days,
            dpi=dpi,
        )
        pages_done += 1
        if v.get("result_source") in ("error", "parse_error"):
            warns.append(
                f"commitment_vision_failed:p{page}:{v.get('result_source')}"
            )
        base_row["stamped_amount_wan"] = v.get("stamped_amount_wan")
        base_row["vision"] = v
        out.append(base_row)

    if not enabled:
        return out, warns

    # === Phase 2：视觉发现（标题行缺失的纯扫描页）===
    page_range = _infer_commitment_page_range(commits, section_page_index)
    if not page_range:
        return out, warns
    known_pages = {int(c["source_page"]) for c in out if isinstance(c.get("source_page"), int)}
    discover_candidates = [p for p in page_range if p not in known_pages]
    if not discover_candidates:
        return out, warns

    # 仅对"文字层很短"的页（疑似扫描）跑视觉，避免浪费配额扫到目录/签名等无关页
    if isinstance(page_texts, list):
        filtered: list[int] = []
        for p in discover_candidates:
            i = p - 1
            if i < 0 or i >= len(page_texts):
                continue
            text_len = len((page_texts[i] or "").strip())
            if text_len <= discovery_max_text_chars:
                filtered.append(p)
        discover_candidates = filtered

    sorted_known = sorted(
        [c for c in out if isinstance(c.get("source_page"), int)],
        key=lambda c: int(c["source_page"]),
    )

    for p in discover_candidates:
        if pages_done >= max_pages:
            warns.append(f"commitment_vision_max_pages_reached:{max_pages}")
            break
        v = call_vision_for_commitment_page(
            pdf_bytes=pdf_bytes,
            page_no_1based=p,
            expected_unit_name=None,
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_s=timeout_s,
            max_retries=max_retries,
            cache_db_path=cache_db_path,
            ttl_success_days=ttl_success_days,
            ttl_fail_days=ttl_fail_days,
            dpi=dpi,
        )
        pages_done += 1
        if v.get("result_source") in ("error", "parse_error"):
            warns.append(f"commitment_vision_failed:p{p}:{v.get('result_source')}")
            continue
        # 严格判定：仅当视觉确认"有公章 且 (有金额 或 有单位名)"才视为承诺书
        is_commit = (
            v.get("has_stamp") is True
            and (v.get("stamped_amount_wan") is not None or v.get("stamp_text"))
        )
        if not is_commit:
            warns.append(f"commitment_vision_discover_no_signal:p{p}")
            continue
        unit_name_from_vision = v.get("stamp_text") or "(视觉发现-未识别单位名)"
        out.append(
            {
                "index": _infer_index_from_neighbors(p, sorted_known),
                "unit_name": unit_name_from_vision,
                "title_claimed_amount": None,
                "stamped_amount_wan": v.get("stamped_amount_wan"),
                "source_page": p,
                "vision": v,
                "discovered_via_vision": True,
            }
        )

    # 最终按 source_page 排序，方便对账与展示
    out.sort(key=lambda c: (c.get("source_page") or 10**9))

    # 缓存命中统计（result_source=cache）：方便观察"命中→不扣 token"的次数
    cache_hits = sum(
        1 for c in out
        if isinstance(c.get("vision"), dict)
        and c["vision"].get("result_source") == "cache"
    )
    live_calls = sum(
        1 for c in out
        if isinstance(c.get("vision"), dict)
        and c["vision"].get("result_source") in ("ok", "parse_error", "error")
    )
    try:
        import structlog

        structlog.get_logger(__name__).info(
            "commitment_vision_cache_summary",
            cache_hits=cache_hits,
            live_calls=live_calls,
            total_pages=cache_hits + live_calls,
            model=model,
        )
    except Exception:
        import logging

        logging.getLogger(__name__).info(
            "commitment_vision_cache_summary cache_hits=%d live_calls=%d total=%d model=%s",
            cache_hits, live_calls, cache_hits + live_calls, model,
        )

    return out, warns
