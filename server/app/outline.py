"""
必选十块定位：基于 proposal-section-catalog 的关键词 / 标题提示按页打分。
不涉及 LLM。绑定表见 app.sections.MANDATORY_BINDINGS（与词表 1.2.0 一致）。

G-5：目录判定前.scan 延伸至前 12 页；全卷点线/标题签名加权等辅助函数留在
``outline_support`` 供迭代与离线实验调用（本节打分保持兼容金标）。
"""

from __future__ import annotations

from typing import Any

from app.catalog import CatalogSection, ProposalCatalog
from app.outline_support import (
    detect_toc_indices_0based,
    score_section_page_line_wise,
    title_candidate_lines_per_page,
)
from app.sections import MANDATORY_BINDINGS

# 命中强度：标题提示 > 别名 > 关键词
_WEIGHT_HINT = 4.0
_WEIGHT_ALIAS = 3.0
_WEIGHT_KW = 1.2

# 至少达到该分数才认为「有信号」（短页 + 长度归一后峰值可降至 ~1.8，见基线 PDF 诚信承诺书页）
_MIN_SCORE_LOCATED = 1.72
# 与第二名相对差距低于此比例且分页相差大 → ambiguous（简化版）
_AMBIGUITY_RATIO = 0.17
# 名次很接近但主峰与次峰在同一「附件簇」内（页距短）→ 仍视为已定位
_NEIGHBOR_PEAK_MAX_GAP = 22


def _token_weights(sec: CatalogSection) -> tuple[tuple[str, float], ...]:
    tw: list[tuple[str, float]] = []
    for h in sec.match_heading_hints:
        if h:
            tw.append((h, _WEIGHT_HINT))
    for a in sec.aliases:
        if a:
            tw.append((a, _WEIGHT_ALIAS))
    for k in sec.match_keywords_zh:
        if k:
            tw.append((k, _WEIGHT_KW))
    return tuple(tw)


def _scores_per_page_weighted(
    page_texts: list[str],
    sec: CatalogSection,
    *,
    excluded_0based: set[int],
    title_lines_per_page: list[set[str]],
) -> list[float]:
    tw = _token_weights(sec)
    scores: list[float] = []
    for i, t in enumerate(page_texts):
        if i in excluded_0based:
            scores.append(0.0)
            continue
        tls = title_lines_per_page[i] if i < len(title_lines_per_page) else set()
        scores.append(
            score_section_page_line_wise(t, title_lines=tls, token_weights=tw)
        )
    return scores


def score_page_for_section(text: str, section: CatalogSection) -> float:
    """单行页打分（长度归一）；无目录排除 / 无标题候选加权，供外部简单调用。"""
    if not text or not text.strip():
        return 0.0
    tw = _token_weights(section)
    return score_section_page_line_wise(text, title_lines=None, token_weights=tw)


def _expand_range_around_peak(
    scores: list[float], peak_idx: int, peak_val: float
) -> tuple[int, int]:
    """返回 0-based 的 [start, end] inclusive。peak_val 为 0 时返回 (0,0)。"""
    n = len(scores)
    if n == 0 or peak_val <= 0:
        return (0, 0)
    thr = max(0.38 * peak_val, 1.0)
    lo, hi = peak_idx, peak_idx
    while lo > 0 and scores[lo - 1] >= thr:
        lo -= 1
    while hi < n - 1 and scores[hi + 1] >= thr:
        hi += 1
    return (lo, hi)


def _pick_matched_title(page_text: str, section: CatalogSection) -> str | None:
    if not page_text:
        return None
    for h in section.match_heading_hints:
        if h and h in page_text:
            return h
    for a in section.aliases:
        if a and a in page_text:
            return a
    for k in section.match_keywords_zh:
        if k and k in page_text:
            return k
    return None


def human_page_range_zh(start_1based: int, end_1based: int) -> str:
    """1-based 页码区间的中文字符串（与 PRD「第 n 页」一致）。"""
    a, b = int(start_1based), int(end_1based)
    if a <= 0 or b <= 0:
        return ""
    if a == b:
        return f"第{a}页"
    lo, hi = min(a, b), max(a, b)
    return f"第{lo}–{hi}页"


def _confidence_tier(best: float, second: float) -> str:
    if best >= 8.0 and (second <= 0 or (best - second) / best > 0.25):
        return "high"
    if best >= _MIN_SCORE_LOCATED + 1.0:
        return "medium"
    return "low"


def _block_status(
    best: float,
    second: float,
    peak_idx: int,
    second_idx: int,
    n_pages: int,
) -> str:
    if best < _MIN_SCORE_LOCATED:
        return "not_found"
    if n_pages <= 1:
        return "located"
    if second >= _MIN_SCORE_LOCATED and peak_idx != second_idx:
        rel = (best - second) / best if best > 0 else 0.0
        gap_pages = abs(peak_idx - second_idx)
        if rel < _AMBIGUITY_RATIO and gap_pages >= 2:
            if gap_pages <= _NEIGHBOR_PEAK_MAX_GAP:
                return "located"
            return "ambiguous"
    return "located"


def locate_mandatory_blocks_and_outline(
    *,
    page_texts: list[str],
    catalog: ProposalCatalog,
    pdf_bytes: bytes | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """
    返回 (section_page_index, document_outline, warnings)。
    页码均为 **1-based**，与 PRD 一致。
    传入 pdf_bytes 时启用目录页排除与标题候选行加权。
    """
    warnings: list[str] = []
    by_id = catalog.by_id()
    n = len(page_texts)

    toc_excl: set[int] = set()
    title_pp: list[set[str]] = [set() for _ in range(n)]
    if pdf_bytes:
        toc_excl = detect_toc_indices_0based(page_texts, max_scan_pages=12)
        if toc_excl:
            pages_1 = ", ".join(str(i + 1) for i in sorted(toc_excl))
            warnings.append(f"toc_pages_excluded_from_scoring: {pages_1}")
        title_pp = title_candidate_lines_per_page(pdf_bytes, n)

    # —— 必选十块 ——
    blocks: list[dict[str, Any]] = []
    for key, label_zh, cat_id in MANDATORY_BINDINGS:
        sec = by_id.get(cat_id)
        if sec is None:
            blocks.append(
                {
                    "key": key,
                    "label_zh": label_zh,
                    "catalog_section_id": cat_id,
                    "page_range": None,
                    "primary_page": None,
                    "page_range_zh": None,
                    "spans": None,
                    "matched_title_text": None,
                    "confidence": "low",
                    "status": "not_found",
                    "notes": f"catalog 中缺少 section_id={cat_id}",
                }
            )
            warnings.append(f"mandatory_block_missing_catalog:{cat_id}")
            continue

        scores = _scores_per_page_weighted(
            page_texts,
            sec,
            excluded_0based=toc_excl,
            title_lines_per_page=title_pp,
        )
        if not scores:
            peak_idx, best = 0, 0.0
            second_idx, second = 0, 0.0
        else:
            peak_idx = max(range(n), key=lambda i: scores[i])
            best = scores[peak_idx]
            # 次高峰（不同页）
            second_idx = peak_idx
            second = 0.0
            for i, sc in enumerate(scores):
                if i != peak_idx and sc > second:
                    second = sc
                    second_idx = i

        st = _block_status(best, second, peak_idx, second_idx, n)
        conf = _confidence_tier(best, second)

        if st == "not_found":
            blocks.append(
                {
                    "key": key,
                    "label_zh": label_zh,
                    "catalog_section_id": cat_id,
                    "page_range": None,
                    "primary_page": None,
                    "page_range_zh": None,
                    "spans": None,
                    "matched_title_text": None,
                    "confidence": "low",
                    "status": "not_found",
                    "notes": "未在词表关键词/标题提示下检出足够信号（可能为扫描件或无对应章节）",
                }
            )
            continue

        if st == "ambiguous":
            lo, hi = _expand_range_around_peak(scores, peak_idx, best)
            p0, p1 = lo + 1, hi + 1
            blocks.append(
                {
                    "key": key,
                    "label_zh": label_zh,
                    "catalog_section_id": cat_id,
                    "page_range": {
                        "start": p0,
                        "end": p1,
                    },
                    "primary_page": peak_idx + 1,
                    "page_range_zh": human_page_range_zh(p0, p1),
                    "spans": None,
                    "matched_title_text": _pick_matched_title(
                        page_texts[peak_idx], sec
                    ),
                    "confidence": "low",
                    "status": "ambiguous",
                    "notes": "多页出现相近强度命中，范围取主峰邻域；建议人工核对",
                }
            )
            warnings.append(f"ambiguous_section:{key}")
            continue

        lo, hi = _expand_range_around_peak(scores, peak_idx, best)
        p0, p1 = lo + 1, hi + 1
        blocks.append(
            {
                "key": key,
                "label_zh": label_zh,
                "catalog_section_id": cat_id,
                "page_range": {"start": p0, "end": p1},
                "primary_page": peak_idx + 1,
                "page_range_zh": human_page_range_zh(p0, p1),
                "spans": None,
                "matched_title_text": _pick_matched_title(page_texts[peak_idx], sec),
                "confidence": conf,
                "status": "located",
                "notes": None,
            }
        )

    section_page_index = {
        "schema_version": "1.2.0",
        "blocks": blocks,
    }

    # —— 扩展提纲：词表中每一节 ——
    outline_sections: list[dict[str, Any]] = []
    for sec in catalog.sections:
        scores = _scores_per_page_weighted(
            page_texts,
            sec,
            excluded_0based=toc_excl,
            title_lines_per_page=title_pp,
        )
        if not scores:
            continue
        peak_idx = max(range(n), key=lambda i: scores[i])
        best = scores[peak_idx]
        if best < _MIN_SCORE_LOCATED:
            continue
        second = 0.0
        second_idx = peak_idx
        for i, sc in enumerate(scores):
            if i != peak_idx and sc > second:
                second = sc
                second_idx = i
        lo, hi = _expand_range_around_peak(scores, peak_idx, best)
        ost = _block_status(best, second, peak_idx, second_idx, n)
        if ost == "ambiguous":
            ost_out = "ambiguous"
            cf = "low"
        else:
            ost_out = "located"
            cf = _confidence_tier(best, second)
        o0, o1 = lo + 1, hi + 1
        outline_sections.append(
            {
                "section_id": sec.section_id,
                "display_name": sec.display_name,
                "matched_title_text": _pick_matched_title(page_texts[peak_idx], sec),
                "page_range": {"start": o0, "end": o1},
                "primary_page": peak_idx + 1,
                "page_range_zh": human_page_range_zh(o0, o1),
                "confidence": cf,
                "status": ost_out,
            }
        )

    document_outline = {
        "schema_version": "1.2.0",
        "sections": outline_sections,
    }

    return section_page_index, document_outline, warnings
