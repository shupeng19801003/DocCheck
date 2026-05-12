"""
section_page_index v2 公开模式（仅起始页，结束页不可靠）。

定位策略：
- 项目基本信息表：标题候选行匹配「项目基本信息表/项目基本情况表」（前 12 页扫描）。
- 主体各部分：标题候选行匹配 `第N部分/第N章`（动态识别 part_index）。
- 附件：标题候选行匹配「附件/附录/申报书附件」；其下小节复用旧版 SPI 的 primary_page：
  联合申请协议 / 企业资质证明 / 自筹经费证明 / 诚信承诺书。

输出：``{"schema_version": "2.0.0", "blocks": [...]}``，每个 block 仅含 ``start_page``。
旧版 SPI（含 page_range/primary_page）继续保留在内存中供 extract / matching_funds 等下游消费。
"""

from __future__ import annotations

import re
from typing import Any

from app.outline_support import norm_line, title_candidate_lines_per_page

# 项目基本信息表标题候选关键词
_PROJECT_BASIC_INFO_KEYWORDS: tuple[str, ...] = (
    "项目基本信息表",
    "项目基本情况表",
)

# 附件块标题关键词
_ATTACHMENTS_TITLE_KEYWORDS: tuple[str, ...] = (
    "申报书附件",
    "附件清单",
    "附件",
    "附录",
)

# 部分编号识别：第一部分 / 第1部分 / 第一章
_PART_TITLE_RE = re.compile(
    r"第\s*([一二三四五六七八九十百0-9]+)\s*(部分|章)\b",
)
_CN_NUMS: dict[str, int] = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

# 旧版 SPI key → v2 附件子项 key + 中文标签
_ATTACHMENT_SUBSECTION_MAP: tuple[tuple[str, str, str], ...] = (
    ("cooperation_agreement", "joint_application_agreement", "联合申请协议"),
    ("entity_qualification", "entity_qualification", "企业资质证明"),
    ("self_funding_source", "self_funding_source", "自筹经费证明"),
    ("commitment_letters", "commitment_letter", "诚信承诺书"),
)


def _cn_to_int(s: str) -> int | None:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        try:
            return int(s)
        except ValueError:
            return None
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        ai = _CN_NUMS.get(a, 1) if a else 1
        bi = _CN_NUMS.get(b, 0) if b else 0
        return ai * 10 + bi
    if len(s) == 1 and s in _CN_NUMS:
        return _CN_NUMS[s]
    return None


def _find_project_basic_info_page(
    title_lines_per_page: list[set[str]], page_texts: list[str]
) -> tuple[int | None, str | None]:
    """返回 (1-based start_page, matched_title_text)；未命中返回 (None, None)。"""
    n = len(title_lines_per_page)
    upto = min(12, n)
    # 1) 标题候选行优先
    for i in range(upto):
        for line in title_lines_per_page[i]:
            for kw in _PROJECT_BASIC_INFO_KEYWORDS:
                if kw in line:
                    return i + 1, kw
    # 2) 正文兜底
    for i in range(upto):
        t = page_texts[i] if i < len(page_texts) else ""
        for kw in _PROJECT_BASIC_INFO_KEYWORDS:
            if kw in t:
                return i + 1, kw
    return None, None


def _scan_part_titles(
    title_lines_per_page: list[set[str]],
) -> dict[int, tuple[int, str]]:
    """
    扫描各页标题候选行，识别 `第N部分/章`。

    返回 ``{part_index: (1-based page, matched_title_text)}``。
    每个 part_index 取最早出现的页（即「概要被错误标为第一部分」时也会被首次命中覆盖；
    实际项目中主体部分标题字号最大，目录已被排除）。
    """
    out: dict[int, tuple[int, str]] = {}
    for i, lines in enumerate(title_lines_per_page):
        for line in lines:
            ln = norm_line(line)
            m = _PART_TITLE_RE.search(ln)
            if not m:
                continue
            num_raw = m.group(1)
            idx = _cn_to_int(num_raw)
            if idx is None or idx <= 0 or idx >= 50:
                continue
            if idx in out:
                continue
            out[idx] = (i + 1, ln)
    return out


def _find_attachments_title_page(
    title_lines_per_page: list[set[str]],
    *,
    after_page_1based: int | None,
) -> tuple[int | None, str | None]:
    """在主体部分之后扫描附件标题。after_page_1based=None 表示全卷扫描。"""
    start_idx = (after_page_1based - 1 + 1) if after_page_1based else 0
    for i in range(max(0, start_idx), len(title_lines_per_page)):
        for line in title_lines_per_page[i]:
            ln = norm_line(line)
            for kw in _ATTACHMENTS_TITLE_KEYWORDS:
                if kw == ln or (kw in ln and len(ln) <= 24):
                    return i + 1, kw
    return None, None


def _legacy_block_by_key(
    legacy_blocks: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for b in legacy_blocks or []:
        if not isinstance(b, dict):
            continue
        k = b.get("key")
        if isinstance(k, str):
            out[k] = b
    return out


def _legacy_start_page(b: dict[str, Any] | None) -> int | None:
    if not isinstance(b, dict):
        return None
    pp = b.get("primary_page")
    if isinstance(pp, int) and pp > 0:
        return pp
    pr = b.get("page_range")
    if isinstance(pr, dict):
        s = pr.get("start")
        if isinstance(s, int) and s > 0:
            return s
    return None


def _block_status_from_start(start_page: int | None) -> str:
    return "located" if start_page else "not_found"


def build_top_level_section_page_index(
    *,
    page_texts: list[str],
    pdf_bytes: bytes | None,
    legacy_section_page_index: dict[str, Any] | None,
) -> dict[str, Any]:
    """构建 v2 公开 SPI（仅起始页）。

    legacy_section_page_index 用于复用附件子项（联合申请协议 / 企业资质证明 /
    自筹经费证明 / 诚信承诺书）的定位结果——这些块在旧版 SPI 中已有打分。
    """
    n = len(page_texts)
    if n == 0:
        return {"schema_version": "2.0.0", "blocks": []}

    title_pp = title_candidate_lines_per_page(pdf_bytes, n)

    blocks: list[dict[str, Any]] = []

    # 1) 项目基本信息表
    pbi_page, pbi_title = _find_project_basic_info_page(title_pp, page_texts)
    blocks.append(
        {
            "key": "project_basic_info",
            "label_zh": "项目基本信息表",
            "start_page": pbi_page,
            "matched_title_text": pbi_title,
            "status": _block_status_from_start(pbi_page),
        }
    )

    # 2) 主体各部分（动态）
    part_map = _scan_part_titles(title_pp)
    last_part_page: int | None = None
    if part_map:
        for idx in sorted(part_map.keys()):
            pg, title = part_map[idx]
            blocks.append(
                {
                    "key": f"part_{idx}",
                    "label_zh": title,
                    "part_index": idx,
                    "start_page": pg,
                    "matched_title_text": title,
                    "status": "located",
                }
            )
            if last_part_page is None or pg > last_part_page:
                last_part_page = pg

    # 3) 附件（含子项）
    legacy_blocks = []
    if isinstance(legacy_section_page_index, dict):
        lb = legacy_section_page_index.get("blocks")
        if isinstance(lb, list):
            legacy_blocks = lb
    legacy_by_key = _legacy_block_by_key(legacy_blocks)

    subsections: list[dict[str, Any]] = []
    sub_start_pages: list[int] = []
    for legacy_key, v2_key, label_zh in _ATTACHMENT_SUBSECTION_MAP:
        lb = legacy_by_key.get(legacy_key)
        sp = _legacy_start_page(lb)
        if isinstance(sp, int) and sp > 0:
            sub_start_pages.append(sp)
        subsections.append(
            {
                "key": v2_key,
                "label_zh": label_zh,
                "start_page": sp,
                "matched_title_text": (
                    lb.get("matched_title_text") if isinstance(lb, dict) else None
                ),
                "status": _block_status_from_start(sp),
            }
        )

    att_title_page, att_title = _find_attachments_title_page(
        title_pp, after_page_1based=last_part_page
    )
    candidates: list[int] = []
    if isinstance(att_title_page, int) and att_title_page > 0:
        candidates.append(att_title_page)
    if sub_start_pages:
        candidates.append(min(sub_start_pages))
    att_start = min(candidates) if candidates else None

    blocks.append(
        {
            "key": "attachments",
            "label_zh": "附件",
            "start_page": att_start,
            "matched_title_text": att_title,
            "status": _block_status_from_start(att_start),
            "subsections": subsections,
        }
    )

    return {"schema_version": "2.0.0", "blocks": blocks}


def default_not_found_v2_blocks() -> list[dict[str, Any]]:
    """无 PDF 或失败时返回的占位 blocks。"""
    return [
        {
            "key": "project_basic_info",
            "label_zh": "项目基本信息表",
            "start_page": None,
            "matched_title_text": None,
            "status": "not_found",
        },
        {
            "key": "attachments",
            "label_zh": "附件",
            "start_page": None,
            "matched_title_text": None,
            "status": "not_found",
            "subsections": [
                {
                    "key": v2_key,
                    "label_zh": label_zh,
                    "start_page": None,
                    "matched_title_text": None,
                    "status": "not_found",
                }
                for _legacy_key, v2_key, label_zh in _ATTACHMENT_SUBSECTION_MAP
            ],
        },
    ]
