"""金额、课题编号等解析工具（PR-2，与 P1-4 口径对齐）。"""

from __future__ import annotations

import re
from datetime import date as date_cls
from typing import Any


def parse_wan_amount(token: str | None) -> float | None:
    """从「500」「500.12 万」等片段解析万元浮点数。"""
    if not token:
        return None
    s = str(token).replace(",", "").replace("，", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def normalize_topic_id(raw: Any) -> str | None:
    """统一为 '1'、'2' 等阿拉伯数字字符串。"""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.isdigit():
        return str(int(s))
    m = re.match(r"^第?\s*([0-9一二三四五六七八九十百千两]+)\s*课题", s)
    if m:
        return _cn_or_arabic_to_int_str(m.group(1))
    m2 = re.match(r"^课题\s*([0-9一二三四五六七八九十]+)", s)
    if m2:
        return _cn_or_arabic_to_int_str(m2.group(1))
    if re.match(r"^\d+$", s):
        return str(int(s))
    return s


def _cn_or_arabic_to_int_str(chunk: str) -> str | None:
    chunk = chunk.strip()
    if chunk.isdigit():
        return str(int(chunk))
    # 极简中文数字 → int（覆盖「一」～「十」及「课题1」类）
    digit_map = {
        "零": 0,
        "〇": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    if len(chunk) == 1 and chunk in digit_map:
        return str(digit_map[chunk])
    if chunk == "十":
        return "10"
    if chunk.startswith("十") and len(chunk) == 2 and chunk[1] in digit_map:
        return str(10 + digit_map[chunk[1]])
    if chunk.endswith("十") and len(chunk) == 2 and chunk[0] in digit_map:
        return str(digit_map[chunk[0]] * 10)
    return None


_CHECKBOX_FILLED = "■☑✓✔√"
_CHECKBOX_EMPTY = "□☐"
_CHECKBOX_RE = re.compile(
    rf"[{_CHECKBOX_FILLED}]\s*([^{_CHECKBOX_EMPTY}{_CHECKBOX_FILLED}\s][^{_CHECKBOX_EMPTY}{_CHECKBOX_FILLED}]*)"
)


def parse_checkbox_choice(text: str | None) -> str | None:
    """从「■博士□硕士□学士□其他」之类的复选框串中取出被勾选项。

    规则：
    - 按 ``[■☑✓✔√]`` 后紧跟的非空白片段提取（直到下一个复选框标记），返回首个非空命中。
    - 若文本中根本没有复选框标记，但仅是普通短串（如 "博士"），按原文 strip 后返回。
    - 全空 / 仅有未选标记 / 标记后无字符 → ``None``。
    """
    if not text:
        return None
    s = str(text).strip()
    if not s:
        return None
    has_any_marker = any(ch in s for ch in (_CHECKBOX_FILLED + _CHECKBOX_EMPTY))
    if not has_any_marker:
        return s
    for m in _CHECKBOX_RE.finditer(s):
        choice = m.group(1).strip()
        if choice:
            return choice
    return None


def parse_iso_date_fragment(s: str | None) -> str | None:
    """取 YYYY-MM-DD 形态片段，便于 birth_date 落库。"""
    if not s:
        return None
    m = re.search(r"(\d{4})[./年-]\s*(\d{1,2})[./月-]\s*(\d{1,2})", s)
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2).zfill(2), m.group(3).zfill(2)
    return f"{y}-{mo}-{d}"


def calc_age_from_birth(
    birth: str | None, *, ref: date_cls | None = None
) -> int | None:
    """按基准日从出生日期字符串（YYYY-MM-DD 或可解析片段）计算周岁。

    未显式传入 ``ref`` 时使用调用时的 ``date.today()`` —— 这样年龄字段会跟随系统时钟，
    而不是被钉死在某个静态常量上。SR-004 程序化判定按出生日期阈值比较，与本函数无关。
    """
    if not birth:
        return None
    iso = parse_iso_date_fragment(birth)
    frag = iso if iso else str(birth).strip()
    try:
        parts = frag.replace("/", "-").split("-")
        if len(parts) < 3:
            return None
        y, mo, d = int(parts[0]), int(parts[1]), int(parts[2])
        bd = date_cls(y, mo, d)
    except (ValueError, IndexError):
        return None
    r = ref or date_cls.today()
    age = r.year - bd.year - ((r.month, r.day) < (bd.month, bd.day))
    return max(0, age)


def mask_id_number(raw: str | None) -> str | None:
    """证件号脱敏展示：18 位身份证保留前 6 + 后 4；其他长串做弱脱敏。"""
    if not raw:
        return None
    s = re.sub(r"\s+", "", str(raw))
    if re.fullmatch(r"\d{17}[\dXx]", s):
        s = s.upper()
        return s[:6] + "*" * 8 + s[-4:]
    if 10 <= len(s) <= 22 and re.fullmatch(r"[0-9A-Z]+", s, re.I):
        return s[:4] + "*" * max(4, len(s) - 8) + s[-4:] if len(s) > 8 else s[:3] + "***"
    if len(s) > 6:
        return s[:3] + "****" + s[-2:]
    return "***"
