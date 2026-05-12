"""
企查查（Qichacha）MCP 客户端 + 本地 SQLite 缓存。

设计要点
========
- 用企查查官方 **MCP Streamable HTTP** 服务（非传统 REST），子服务 ``company`` 暴露
  ``get_company_registration_info`` 工具：传 ``searchKey`` = 企业名 / 统一社会信用代码，
  返回核心工商登记信息（含「成立日期」）。
- 输入键统一为 ``org_code``（统一社会信用代码 / 旧版 9 位组织机构代码）。同一键
  命中 SQLite 仅限**成功条目**，TTL 默认 30 天；失败不写库；读库如遇历史 failure 行
  （success=0）会删除后立即重试 MCP。
- 不抛——任何网络/鉴权/数据异常都视为「lookup_failed」，上层只读 dict 字段。
- MCP 是 async 协议；本模块对外暴露**同步**入口（内部 ``asyncio.run``），
  以便在 [job_pipeline.py] 同步流水线中直接调用。

返回字段约定
============
``lookup_org_meta(org_code)`` → dict 或 None：
    {
        "registration_date": "YYYY-MM-DD" | None,
        "name":              str | None,   # 工商登记名（可与申报书名做交叉验证）
        "raw":               dict | None,  # 原响应（落库 / 排错；外层可丢）
    }
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


_DDL = """
CREATE TABLE IF NOT EXISTS qichacha_lookup (
    org_code        TEXT PRIMARY KEY,
    registration_date TEXT,
    org_name        TEXT,
    raw_response    TEXT,
    fetched_at      TEXT NOT NULL,
    success         INTEGER NOT NULL
);
"""

_DEFAULT_TTL_SUCCESS_DAYS = 30
_DEFAULT_TTL_FAIL_DAYS = 1
_DEFAULT_TOOL = "get_company_registration_info"


def _normalize_code(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    if not re.match(r"^[0-9A-HJ-NP-Z]{8,20}$", s):
        return None
    return s


# 18 位统一社会信用代码首两位：11=机关、12=事业单位、13=社团 → 不走企查查（仅工商企业有「成立日期」）
_INSTITUTIONAL_USCC_PREFIXES = ("11", "12", "13")
# 单位性质字段中的关键词（兜底；USCC 前缀已能覆盖绝大多数 18 位代码，
# 此列表主要救援 9 位旧组织机构代码 + 18 位但代码异常的高校/事业单位）
_INSTITUTIONAL_NATURE_KEYWORDS = (
    "高校", "高等学校", "院校", "大学",
    "事业",          # 覆盖「事业单位」「事业型研究单位」「事业法人」等
    "机关", "政府", "部委",
)


def _is_institutional(code: str | None, nature: str | None = None) -> bool:
    """高校 / 事业单位 / 机关 → 不查企查查（API 不返回成立日期，浪费配额）。"""
    if code:
        s = code.strip().upper()
        if len(s) >= 2 and s[:2] in _INSTITUTIONAL_USCC_PREFIXES:
            return True
    if nature:
        n = str(nature)
        if any(kw in n for kw in _INSTITUTIONAL_NATURE_KEYWORDS):
            return True
    return False


def _normalize_iso_date(s: str) -> str | None:
    s = s.strip()
    m = re.search(r"(\d{4})[./年-]\s*(\d{1,2})[./月-]\s*(\d{1,2})", s)
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2).zfill(2), m.group(3).zfill(2)
    return f"{y}-{mo}-{d}"


def _open_db(db_path: str) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5.0)
    conn.execute(_DDL)
    conn.commit()
    return conn


def _cache_get(
    conn: sqlite3.Connection,
    code: str,
    *,
    ttl_success_days: int,
    ttl_fail_days: int,  # 保留兼容；失败条目不再落库，此参数不参与 TTL。
) -> dict[str, Any] | None:
    with closing(conn.execute(
        "SELECT registration_date, org_name, raw_response, fetched_at, success "
        "FROM qichacha_lookup WHERE org_code = ?",
        (code,),
    )) as cur:
        row = cur.fetchone()
    if not row:
        return None
    reg_date, name, raw_resp, fetched_at, success = row
    try:
        ts = datetime.fromisoformat(fetched_at)
    except ValueError:
        return None
    if not success:
        conn.execute("DELETE FROM qichacha_lookup WHERE org_code = ?", (code,))
        conn.commit()
        return None

    ttl_days = ttl_success_days
    if datetime.now(timezone.utc) - ts > timedelta(days=ttl_days):
        return None
    raw = None
    if raw_resp:
        try:
            raw = json.loads(raw_resp)
        except json.JSONDecodeError:
            raw = None
    return {
        "registration_date": reg_date,
        "name": name,
        "raw": raw,
        "from_cache": True,
        "success": bool(success),
    }


def _cache_put(
    conn: sqlite3.Connection,
    code: str,
    *,
    registration_date: str | None,
    org_name: str | None,
    raw_response: dict[str, Any] | None,
    success: bool,
) -> None:
    """仅写入成功命中；失败不落库，避免短时错误长期阻塞重试。"""
    if not success:
        return
    conn.execute(
        "INSERT OR REPLACE INTO qichacha_lookup "
        "(org_code, registration_date, org_name, raw_response, fetched_at, success) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            registration_date,
            org_name,
            json.dumps(raw_response, ensure_ascii=False) if raw_response else None,
            datetime.now(timezone.utc).isoformat(),
            1,
        ),
    )
    conn.commit()


_DATE_KEYS_CN = ("成立日期", "登记日期", "注册时间", "注册日期")
_NAME_KEYS_CN = ("企业名称", "公司名称", "名称")


def _extract_from_payload(payload: Any) -> tuple[str | None, str | None]:
    """从企查查 MCP 返回 dict（中文键）中拿 (成立日期, 企业名称)。"""
    if not isinstance(payload, dict):
        return None, None
    reg_date = None
    org_name = None
    for k in _DATE_KEYS_CN:
        v = payload.get(k)
        if v:
            reg_date = _normalize_iso_date(str(v))
            if reg_date:
                break
    for k in _NAME_KEYS_CN:
        v = payload.get(k)
        if v:
            org_name = str(v).strip()
            break
    return reg_date, org_name


def _parse_tool_result(
    result: Any,
) -> tuple[bool, str | None, str | None, dict[str, Any] | None]:
    """
    企查查 MCP 把核心 JSON 放在 content[0].text；解析出
    ``(found, reg_date, org_name, raw_dict)``。

    ``found``：是否拿到了企业/单位的工商记录（事业单位常返回有记录但
    ``成立日期=""``，这种情况仍算 found=True，避免 TTL 内反复回调浪费配额）。
    """
    payload: dict[str, Any] | None = None
    sm = getattr(result, "structuredContent", None)
    if isinstance(sm, dict):
        payload = sm
    if payload is None:
        for blk in getattr(result, "content", []) or []:
            text = getattr(blk, "text", None)
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                payload = parsed
                break
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                payload = parsed[0]
                break
    if payload is None:
        return False, None, None, None
    reg_date, org_name = _extract_from_payload(payload)
    found = bool(org_name) or bool(payload.get("统一社会信用代码"))
    return found, reg_date, org_name, payload


async def _fetch_one_async(
    code: str,
    *,
    mcp_url: str,
    bearer: str,
    tool_name: str,
    timeout_s: float,
) -> tuple[bool, str | None, str | None, dict[str, Any] | None]:
    headers = {"Authorization": f"Bearer {bearer}"}
    try:
        async with asyncio.timeout(timeout_s):
            async with streamablehttp_client(mcp_url, headers=headers) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, {"searchKey": code})
                    if getattr(result, "isError", False):
                        return False, None, None, None
                    return _parse_tool_result(result)
    except (asyncio.TimeoutError, Exception):
        return False, None, None, None


async def _fetch_many_async(
    codes: list[str],
    *,
    mcp_url: str,
    bearer: str,
    tool_name: str,
    timeout_s: float,
) -> dict[str, tuple[bool, str | None, str | None, dict[str, Any] | None]]:
    """单 session 串行多次调用（企查查接口本身按次计费，无须并发卷它）。"""
    results: dict[str, tuple[bool, str | None, str | None, dict[str, Any] | None]] = {}
    headers = {"Authorization": f"Bearer {bearer}"}
    try:
        async with streamablehttp_client(mcp_url, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for code in codes:
                    try:
                        async with asyncio.timeout(timeout_s):
                            r = await session.call_tool(
                                tool_name, {"searchKey": code}
                            )
                        if getattr(r, "isError", False):
                            results[code] = (False, None, None, None)
                            continue
                        results[code] = _parse_tool_result(r)
                    except (asyncio.TimeoutError, Exception):
                        results[code] = (False, None, None, None)
    except Exception:
        for code in codes:
            results.setdefault(code, (False, None, None, None))
    return results


def lookup_org_meta(
    code: str,
    *,
    mcp_url: str,
    bearer: str,
    db_path: str,
    tool_name: str = _DEFAULT_TOOL,
    timeout_s: float = 12.0,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
) -> dict[str, Any] | None:
    """对单个 org_code 查询「成立日期」+「企业名称」，命中即写缓存。失败返回 None。"""
    norm = _normalize_code(code)
    if not norm or not bearer.strip() or not mcp_url.strip():
        return None
    conn = _open_db(db_path)
    try:
        cached = _cache_get(
            conn, norm,
            ttl_success_days=ttl_success_days,
            ttl_fail_days=ttl_fail_days,
        )
        if cached is not None:
            return cached
        ok, reg_date, org_name, payload = asyncio.run(
            _fetch_one_async(
                norm,
                mcp_url=mcp_url,
                bearer=bearer,
                tool_name=tool_name,
                timeout_s=timeout_s,
            )
        )
        _cache_put(
            conn, norm,
            registration_date=reg_date,
            org_name=org_name,
            raw_response=payload,
            success=ok,
        )
        if not ok:
            return None
        return {
            "registration_date": reg_date,
            "name": org_name,
            "raw": payload,
            "from_cache": False,
            "success": True,
        }
    finally:
        conn.close()


def _common_prefix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _uscc_from_payload(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    v = payload.get("统一社会信用代码")
    if not v:
        return None
    s = re.sub(r"\s+", "", str(v)).strip().upper()
    if len(s) < 18:
        return None
    return s


def _name_lookup_cache_key(declared_name: str) -> str:
    norm = re.sub(r"\s+", "", str(declared_name).strip())
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    return f"NM|{digest}"


def lookup_org_meta_free_text(
    search_key: str,
    *,
    mcp_url: str,
    bearer: str,
    db_path: str,
    tool_name: str = _DEFAULT_TOOL,
    timeout_s: float = 12.0,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
) -> dict[str, Any] | None:
    """
    MCP ``searchKey`` 可为单位全称等非标准代码串；SQLite 主键独立于 ``org_code`` 缓存。
    """
    raw_key = str(search_key or "").strip()
    if len(raw_key) < 2 or not bearer.strip() or not mcp_url.strip():
        return None
    cache_key = _name_lookup_cache_key(raw_key)
    conn = _open_db(db_path)
    try:
        cached = _cache_get(
            conn, cache_key,
            ttl_success_days=ttl_success_days,
            ttl_fail_days=ttl_fail_days,
        )
        if cached is not None:
            return cached
        ok, reg_date, org_name, payload = asyncio.run(
            _fetch_one_async(
                raw_key,
                mcp_url=mcp_url,
                bearer=bearer,
                tool_name=tool_name,
                timeout_s=timeout_s,
            )
        )
        _cache_put(
            conn, cache_key,
            registration_date=reg_date,
            org_name=org_name,
            raw_response=payload,
            success=ok,
        )
        if not ok:
            return None
        return {
            "registration_date": reg_date,
            "name": org_name,
            "raw": payload,
            "from_cache": False,
            "success": True,
        }
    finally:
        conn.close()


def try_registration_by_name_fallback(
    declared_org_name: str,
    *,
    mcp_url: str,
    bearer: str,
    db_path: str,
    prefix_min_chars: int = 6,
    tool_name: str = _DEFAULT_TOOL,
    timeout_s: float = 12.0,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
) -> tuple[str | None, str]:
    """(成立日期 ISO 或 None, 原因)：``hit`` / ``mcp_miss`` / ``rejected_*``"""
    decl = str(declared_org_name or "").strip()
    if len(decl) < 4:
        return None, "mcp_miss"
    meta = lookup_org_meta_free_text(
        decl,
        mcp_url=mcp_url,
        bearer=bearer,
        db_path=db_path,
        tool_name=tool_name,
        timeout_s=timeout_s,
        ttl_success_days=ttl_success_days,
        ttl_fail_days=ttl_fail_days,
    )
    if not meta:
        return None, "mcp_miss"
    raw = meta.get("raw")
    if not isinstance(raw, dict):
        return None, "rejected_no_payload"
    uscc = _uscc_from_payload(raw)
    qn_compact = re.sub(r"\s+", "", str(meta.get("name") or "").strip())
    dn_compact = re.sub(r"\s+", "", decl)
    if not uscc:
        return None, "rejected_no_uscc"
    if _common_prefix_len(dn_compact, qn_compact) < prefix_min_chars:
        return None, "rejected_prefix"
    rd = meta.get("registration_date")
    if rd:
        return str(rd), "hit"
    return None, "rejected_no_date"


def enrich_profile_registration_dates(
    extracted: dict[str, Any],
    *,
    mcp_url: str,
    bearer: str,
    db_path: str,
    tool_name: str = _DEFAULT_TOOL,
    timeout_s: float = 12.0,
    ttl_success_days: int = _DEFAULT_TTL_SUCCESS_DAYS,
    ttl_fail_days: int = _DEFAULT_TTL_FAIL_DAYS,
) -> list[str]:
    """
    遍历 extracted_application_profile.dict（牵头单位 + 参与单位），对每个 org_code 查询并填充
    ``registration_date`` + ``registration_source="qichacha"``。
    返回：警告 / 提示行的列表（已查询的总数、命中数、失败数等）。

    缓存命中的项不会消耗企查查配额；首次查询用单 MCP session 串行调用。
    """
    warnings: list[str] = []
    if not mcp_url.strip():
        return warnings
    # bearer 为空时仍允许走"只读缓存"路径：缓存命中即填充；未命中走 fail 计数
    network_enabled = bool(bearer.strip())

    proj = extracted.get("project") if isinstance(extracted, dict) else None
    if not isinstance(proj, dict):
        return warnings

    targets: list[dict[str, Any]] = []
    lead = proj.get("lead_organization_record")
    if isinstance(lead, dict):
        targets.append(lead)
    units = proj.get("participating_units")
    if isinstance(units, list):
        for u in units:
            if isinstance(u, dict):
                targets.append(u)

    # 收集需要查询的 org_code（去重 + 跳过已有 registration_date / 已被缓存命中的 / 跳过事业单位）
    conn = _open_db(db_path)
    try:
        to_query: list[str] = []
        cached_hits: dict[str, dict[str, Any]] = {}
        seen_codes: set[str] = set()
        institutional_codes: set[str] = set()
        skipped_institutional = 0
        for rec in targets:
            if rec.get("registration_date"):
                continue
            code = _normalize_code(rec.get("org_code"))
            if not code:
                continue
            if _is_institutional(code, rec.get("nature")):
                # 高校 / 事业单位 / 机关：不查企查查，留空 registration_date
                institutional_codes.add(code)
                skipped_institutional += 1
                continue
            if code in seen_codes:
                continue
            seen_codes.add(code)
            cached = _cache_get(
                conn, code,
                ttl_success_days=ttl_success_days,
                ttl_fail_days=ttl_fail_days,
            )
            if cached is not None:
                cached_hits[code] = cached
                continue
            to_query.append(code)

        fresh: dict[str, tuple[bool, str | None, str | None, dict[str, Any] | None]] = {}
        if to_query and network_enabled:
            fresh = asyncio.run(
                _fetch_many_async(
                    to_query,
                    mcp_url=mcp_url,
                    bearer=bearer,
                    tool_name=tool_name,
                    timeout_s=timeout_s,
                )
            )
            for code, (ok, reg_date, org_name, payload) in fresh.items():
                _cache_put(
                    conn, code,
                    registration_date=reg_date,
                    org_name=org_name,
                    raw_response=payload,
                    success=ok,
                )
                if ok:
                    cached_hits[code] = {
                        "registration_date": reg_date,
                        "name": org_name,
                        "raw": payload,
                    }

        queried = len(to_query)
        cache_hit = len(seen_codes) - queried
        hits = 0
        no_date = 0
        fails = 0
        for rec in targets:
            if rec.get("registration_date"):
                continue
            code = _normalize_code(rec.get("org_code"))
            if not code:
                continue
            if code in institutional_codes:
                continue
            meta = cached_hits.get(code)
            if meta and meta.get("registration_date"):
                rec["registration_date"] = meta["registration_date"]
                rec["registration_source"] = "qichacha"
                hits += 1
            elif meta:
                # 找到工商记录但「成立日期」字段为空（少数旧 9 位组织机构代码）
                no_date += 1
            else:
                fails += 1

        name_fb_hits = 0
        name_fb_rej = 0
        if not network_enabled:
            # 无 bearer 时不做名字兜底；只有缓存数据可用
            if to_query:
                warnings.append(
                    f"qichacha_no_bearer_skip_network: codes_unresolved={len(to_query)}"
                )
        for rec in targets:
            if not network_enabled:
                break
            if rec.get("registration_date"):
                continue
            code = _normalize_code(rec.get("org_code"))
            if not code or code in institutional_codes:
                continue
            decl = str(rec.get("name") or "").strip()
            if len(decl) < 4:
                continue
            rd, why = try_registration_by_name_fallback(
                decl,
                mcp_url=mcp_url,
                bearer=bearer,
                db_path=db_path,
                tool_name=tool_name,
                timeout_s=timeout_s,
                ttl_success_days=ttl_success_days,
                ttl_fail_days=ttl_fail_days,
            )
            if why == "hit" and rd:
                rec["registration_date"] = rd
                rec["registration_source"] = "qichacha"
                hits += 1
                name_fb_hits += 1
            elif why != "mcp_miss":
                name_fb_rej += 1

        if (
            queried
            or hits
            or skipped_institutional
            or name_fb_hits
            or name_fb_rej
        ):
            warnings.append(
                f"qichacha_lookup_summary: queried={queried} cache_hit={max(cache_hit,0)} "
                f"hits={hits} no_date={no_date} fails={fails} "
                f"skipped_institutional={skipped_institutional} "
                f"name_fallback_hits={name_fb_hits} name_fallback_rejected={name_fb_rej}"
            )
        methods = extracted.get("extraction_methods")
        if isinstance(methods, list) and hits > 0 and "qichacha_v1" not in methods:
            methods.append("qichacha_v1")
        return warnings
    finally:
        conn.close()
