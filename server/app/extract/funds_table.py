"""PDF 表格经费线索（pdfplumber），补充启发式项目级 / 分课题经费。"""

from __future__ import annotations

import io
import re
from typing import TYPE_CHECKING, Any

from app.extract.models import ExtractedApplicationProfile, FundsByTopic, FundsProjectLevel
from app.extract.numeric import normalize_topic_id, parse_wan_amount

if TYPE_CHECKING:
    pass

# 小于该值的「万元」数字视为章节序号噪声（如 1.1），非真实经费
_MIN_TOPIC_FUND_WAN = 10.0
_MIN_PROJECT_FUND_WAN = 50.0

_TOPIC_ROW = re.compile(
    r"(?:课题|子课题)\s*([0-9一二三四五六七八九十百千两]+)[^\d]{0,12}([\d\.,，]{2,})",
    re.MULTILINE,
)


def collect_pdf_table_text(
    pdf_bytes: bytes,
    *,
    pages_0based: list[int] | None = None,
    max_pages: int | None = None,
) -> str:
    """汇总 pdfplumber 表格单元格为单行文本，供经费/课题正则扫描。"""
    try:
        import pdfplumber
    except ImportError:
        return ""
    rows: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            n_pages = len(pdf.pages)
            if pages_0based is not None:
                page_idx_iter = [i for i in pages_0based if 0 <= i < n_pages]
            else:
                lim = n_pages if max_pages is None else min(max_pages, n_pages)
                page_idx_iter = range(lim)
            for i in page_idx_iter:
                page = pdf.pages[i]
                for table in page.extract_tables() or []:
                    for row in table:
                        if not row:
                            continue
                        line = " ".join(str(c or "").strip() for c in row if c)
                        if line:
                            rows.append(line)
    except Exception:
        return ""
    return "\n".join(rows)


def _funds_hint_pages_0based(section_page_index: dict[str, Any] | None) -> list[int] | None:
    """项目基本信息块 ±2 页（1-based → 0-based），用于避免全卷扫表淹没汇总行。"""
    if not section_page_index or not isinstance(section_page_index, dict):
        return None
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return None
    pages_1b: set[int] = set()
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if b.get("key") != "project_basic_info":
            continue
        pr = b.get("page_range")
        if not isinstance(pr, dict):
            continue
        try:
            s = int(pr["start"])
            e = int(pr["end"])
        except (TypeError, ValueError, KeyError):
            continue
        s_e = max(1, s - 2)
        e_e = e + 2
        for p in range(s_e, e_e + 1):
            pages_1b.add(p)
    if not pages_1b:
        return None
    return sorted({p - 1 for p in pages_1b})


def enrich_funds_from_pdf_tables(
    profile: ExtractedApplicationProfile,
    pdf_bytes: bytes,
    *,
    section_page_index: dict[str, Any] | None = None,
    page_text_blob: str | None = None,
) -> None:
    """
    在原 profile 上原地补充：① 项目级空字段时从表文再扫；② 尝试填充分课题 by_topic。
    优先扫描「项目基本信息」板块周边页；无(spi)或筛后无文字时回退全卷（有 max_pages 时仍受 orchestrator 约束）。
    """
    hint = _funds_hint_pages_0based(section_page_index)
    blob_hint = collect_pdf_table_text(pdf_bytes, pages_0based=hint)
    blob_full = collect_pdf_table_text(pdf_bytes)
    if blob_hint.strip():
        # 提示页优先写在前，全文表文殿后，避免仅提示窗内无「总经费」行且不再回退全文
        extra = (blob_hint + "\n" + blob_full).strip()
    else:
        extra = blob_full

    if page_text_blob and str(page_text_blob).strip():
        extra = (extra + "\n" + str(page_text_blob).strip())[:500000]

    if not extra.strip():
        return

    methods = list(profile.extraction_methods)
    if "pdfplumber_funds_table_v1" not in methods:
        methods.append("pdfplumber_funds_table_v1")
        profile.extraction_methods = methods

    blob = extra
    f = profile.funds

    # —— 项目级：仅在缺失时从表区补全（与 heuristic 相同弱模式）——
    proj = f.project
    if proj is None:
        proj = FundsProjectLevel(confidence="low")
        f.project = proj
    if proj.total is None:
        for pat in (
            r"总经费\s*[:：]?\s*([\d\.,，]+\s*万?元?)",
            r"经费总额\s*[:：]?\s*([\d\.,，]+)",
            r"总需求\s*([\d\.,，]+)\s*万元",
            r"(?:总经费|经费总额|预算总额)\s*[:：]?\s*([\d\.,，万]+)",
        ):
            m = re.search(pat, blob)
            if m:
                v = parse_wan_amount(m.group(1))
                if v is not None and v >= _MIN_PROJECT_FUND_WAN:
                    proj.total = v
                    break
    if proj.central_fiscal is None:
        for pat in (
            r"(?:中央财政|国拨|中央\s*财政)\s*经费?\s*[:：]?\s*([\d\.,，]+)",
            r"申请中央财政专项经费\s*([\d\.,，]+)\s*万元",
            r"中央财政专项经费\s*([\d\.,，]+)",
            r"其中申请中央财政专项经费\s*([\d\.,，]+)",
        ):
            m = re.search(pat, blob)
            if m:
                v = parse_wan_amount(m.group(1))
                if v is not None and v >= _MIN_PROJECT_FUND_WAN:
                    proj.central_fiscal = v
                    break
    if proj.self_raised is None:
        for pat in (
            r"配套的自筹经费为\s*([\d\.,，]+)\s*万元",
            r"自筹经费\s*为\s*([\d\.,，]+)\s*万元",
            r"(?:自筹\s*经费?|自筹)\s*[:：为]?\s*([\d\.,，]+)\s*万元",
            r"(?:自筹\s*经费?|自筹)\s*[:：]?\s*([\d\.,，]+)",
            r"单位自筹\s*([\d\.,，]+)",
        ):
            m = re.search(pat, blob)
            if m:
                v = parse_wan_amount(m.group(1))
                if v is not None and v >= _MIN_PROJECT_FUND_WAN:
                    proj.self_raised = v
                    break

    # —— 分课题：按行模式扫一遍，merge 进 by_topic ——
    if not f.by_topic:
        f.by_topic = []

    keyed: dict[str, FundsByTopic] = {}
    for row in f.by_topic:
        if row.topic_id:
            keyed[row.topic_id] = row

    for m in _TOPIC_ROW.finditer(blob):
        tid_raw = m.group(1)
        tid = normalize_topic_id(tid_raw)
        if not tid or not tid.isdigit():
            continue
        amt = parse_wan_amount(m.group(2))
        if amt is None or amt < _MIN_TOPIC_FUND_WAN:
            continue
        if tid not in keyed:
            keyed[tid] = FundsByTopic(topic_id=tid, confidence="low")
        row = keyed[tid]
        if row.total is None:
            row.total = amt

    if keyed:
        f.by_topic = list(keyed.values())
        f.ambiguities.append(
            "分课题经费行来自 pdfplumber 表格启发式，版式差异时请核对万元口径",
        )
