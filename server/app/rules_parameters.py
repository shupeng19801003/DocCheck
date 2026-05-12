"""ruleset_parameters：占位符写入规则条目后再送 LLM（PRD §9.1）。"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

# SR-002 等常见模板占位（管理表导出）
_PLACEHOLDER_BLOCK = re.compile(
    r"xxxx\s*年\s*xx\s*月\s*xx\s*日|yyyy\s*年\s*MM\s*月\s*dd\s*日|"
    r"x+\s*年\s*x+\s*月\s*x+\s*日",
    flags=re.IGNORECASE,
)


def _iso_date_to_zh(s: str | None) -> str | None:
    if not s or not isinstance(s, str):
        return None
    s = s.strip()[:24]
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y}年{mo}月{d}日"


def normalize_ruleset_parameters(raw: dict[str, Any] | None) -> dict[str, str]:
    """统一成 str→str（日期等转展示串）。"""
    if not raw or not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if v is None:
            continue
        key = str(k).strip()
        if not key:
            continue
        if isinstance(v, (dict, list)):
            continue
        out[key] = str(v).strip()
    if "registration_deadline" not in out and "截止日期" in out:
        out["registration_deadline"] = out["截止日期"]
    if "recommend_upload_deadline" not in out and "推荐材料上传截止日期" in out:
        out["recommend_upload_deadline"] = out["推荐材料上传截止日期"]
    return out


def _replace_tokens(text: str, mapping: dict[str, str]) -> str:
    s = text
    for dk, dv in sorted(mapping.items(), key=lambda x: -len(x[0])):
        placeholder = "{{" + dk + "}}"
        if placeholder in s:
            s = s.replace(placeholder, dv)
    return s


def _choose_zh_for_segment(
    full_text: str, start: int, end: int, zh_primary: str, zh_secondary: str | None
) -> str:
    window = full_text[max(0, start - 48) : min(len(full_text), end + 48)]
    if zh_secondary and ("上传" in window or "推荐" in window or "推荐材料" in window):
        return zh_secondary
    return zh_primary


def _replace_deadline_patterns(
    text: str, zh_primary: str | None, zh_secondary: str | None
) -> str:
    if not zh_primary and not zh_secondary:
        return text
    p = zh_primary or zh_secondary or ""
    s2 = zh_secondary or p

    def repl(m: re.Match[str]) -> str:
        z = _choose_zh_for_segment(text, m.start(), m.end(), p, s2 if zh_secondary else None)
        return z + "前"

    s = _PLACEHOLDER_BLOCK.sub(repl, text)
    # 残余「xx 月 xx 日」类单独一行
    loose = re.compile(r"x{2,}\s*年\s*x{2,}\s*月\s*x{2,}\s*日", re.IGNORECASE)
    while True:
        m = loose.search(s)
        if not m:
            break
        z = _choose_zh_for_segment(s, m.start(), m.end(), p, s2 if zh_secondary else None)
        s = s[: m.start()] + z + "前" + s[m.end() :]
    return s


def apply_ruleset_parameters_deepcopy(
    rules_payload: dict[str, Any] | None, params_raw: dict[str, Any] | None
) -> dict[str, Any] | None:
    """
    深拷贝 rule pack 并改写每条 `review_standard` / `specific_requirements`。
    """
    if not rules_payload:
        return None
    data = copy.deepcopy(rules_payload)
    params = normalize_ruleset_parameters(params_raw)
    if not params:
        return data

    reg = params.get("registration_deadline")
    rec = params.get("recommend_upload_deadline")
    zh_reg: str | None = None
    zh_rec: str | None = None
    try:
        if reg and "-" in reg:
            zh_reg = _iso_date_to_zh(reg) or reg
        elif reg:
            zh_reg = reg
    except (ValueError, TypeError):
        zh_reg = str(reg)

    try:
        if rec and "-" in rec:
            zh_rec = _iso_date_to_zh(rec) or rec
        elif rec:
            zh_rec = rec
    except (ValueError, TypeError):
        zh_rec = str(rec)

    token_map = {k: v for k, v in params.items() if v}

    items = data.get("items")
    if not isinstance(items, list):
        return data

    for it in items:
        if not isinstance(it, dict):
            continue
        for field in ("review_standard", "specific_requirements"):
            txt = it.get(field)
            if not isinstance(txt, str) or not txt.strip():
                continue
            t2 = _replace_tokens(txt, token_map)
            if zh_reg or zh_rec:
                t2 = _replace_deadline_patterns(t2, zh_reg, zh_rec)
            it[field] = t2

    return data


def parse_ruleset_parameters_form(s: str | None) -> dict[str, Any] | None:
    """multipart 表单 JSON 字符串 → dict；缺省返回 None；JSON 语法错误抛出 ValueError。"""
    if s is None or not str(s).strip():
        return None
    raw = json.loads(str(s))
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("ruleset_parameters must be a JSON object")
    return raw
