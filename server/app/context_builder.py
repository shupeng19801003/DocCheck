"""按 section_page_index 必选块 + document_outline 优先选取页，再拼装 LLM 上下文。"""

from __future__ import annotations

from typing import Any

from app.review_llm import build_truncated_pdf_context


def _page_range_to_pages(lo: Any, hi: Any, cap: int) -> list[int]:
    try:
        a, b = int(lo), int(hi)
    except (TypeError, ValueError):
        return []
    if a < 1 or b < 1 or cap <= 0:
        return []
    lo2, hi2 = min(a, b), max(a, b)
    hi2 = min(hi2, cap)
    lo2 = max(1, lo2)
    return list(range(lo2, hi2 + 1))


def _expand_with_neighbors(pages: set[int], cap: int, pad: int = 1) -> set[int]:
    if cap <= 0 or not pages:
        return set()
    out: set[int] = set()
    for p in pages:
        for d in range(-pad, pad + 1):
            q = p + d
            if 1 <= q <= cap:
                out.add(q)
    return out


def collect_priority_pages_from_spi(
    section_page_index: dict[str, Any] | None, page_count: int
) -> list[int]:
    """从必选块 page_range 收集 1-based 页码（含轻微邻页扩展）。"""
    if not section_page_index or page_count <= 0:
        return []
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return []
    picked: set[int] = set()
    for b in blocks:
        if not isinstance(b, dict):
            continue
        pr = b.get("page_range")
        if isinstance(pr, dict):
            picked.update(
                _page_range_to_pages(pr.get("start"), pr.get("end"), page_count)
            )
    return sorted(_expand_with_neighbors(picked, page_count, pad=1))


# 课题 / 自筹与经费常见所在块（与第一阶段 focus 对齐）
TOPIC_FUNDS_FOCUS_BLOCK_KEYS: tuple[str, ...] = (
    "research_goals_content",
    "research_team",
    "commitment_letters",
    "self_funding_source",
)


def collect_pages_for_block_keys(
    section_page_index: dict[str, Any] | None,
    page_count: int,
    keys: tuple[str, ...],
) -> list[int]:
    """仅合并指定必选块 key 的 page_range（1-based，含 ±1 邻页）。"""
    if not section_page_index or page_count <= 0:
        return []
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return []
    want = set(keys)
    picked: set[int] = set()
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if str(b.get("key") or "") not in want:
            continue
        pr = b.get("page_range")
        if isinstance(pr, dict):
            picked.update(
                _page_range_to_pages(pr.get("start"), pr.get("end"), page_count)
            )
    return sorted(_expand_with_neighbors(picked, page_count, pad=1))


def concat_focus_blocks_text(
    page_texts: list[str],
    section_page_index: dict[str, Any] | None,
    *,
    keys: tuple[str, ...] = TOPIC_FUNDS_FOCUS_BLOCK_KEYS,
    max_chars: int = 32_000,
) -> str:
    """拼装课题/经费启发式抽取用聚焦正文。"""
    n = len(page_texts)
    pages = collect_pages_for_block_keys(section_page_index, n, keys)
    if not pages and n > 0:
        # 必选块均未定位时，仍从文首取若干页做课题/经费启发式（避免 focus 为空）
        cap = min(n, max(15, min(40, (max_chars // 900) or 20)))
        pages = list(range(1, cap + 1))
    if not pages:
        return ""
    blob = concat_selected_pages(page_texts, pages)
    if len(blob) <= max_chars:
        return blob
    return blob[:max_chars]


def collect_pages_from_outline(document_outline: dict[str, Any] | None, page_count: int) -> list[int]:
    """提纲中已定位章节 → 合并页集合（兜底覆盖漏检块）。"""
    if not document_outline or page_count <= 0:
        return []
    secs = document_outline.get("sections")
    if not isinstance(secs, list):
        return []
    picked: set[int] = set()
    for s in secs:
        if not isinstance(s, dict):
            continue
        if str(s.get("status") or "") != "located" and str(s.get("status") or "") != "ambiguous":
            continue
        pr = s.get("page_range")
        if isinstance(pr, dict):
            picked.update(
                _page_range_to_pages(pr.get("start"), pr.get("end"), page_count)
            )
    return sorted(_expand_with_neighbors(picked, page_count, pad=0))


def concat_selected_pages(page_texts: list[str], pages_1based: list[int]) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    for p in pages_1based:
        if p in seen or p < 1 or p > len(page_texts):
            continue
        seen.add(p)
        t = page_texts[p - 1] or ""
        parts.append(f"\n--- PDF 第{p} 页 ---\n{t}")
    return "".join(parts)


def build_section_prioritized_context(
    page_texts: list[str],
    *,
    section_page_index: dict[str, Any] | None,
    document_outline: dict[str, Any] | None,
    max_chars: int,
    head_tail_fill_ratio: float = 0.25,
) -> str:
    """
    优先送入必选块及相关提纲页的拼接正文；不足 `max_chars * head_tail_fill_ratio` 时用全文截断补足。
    """
    if not page_texts:
        return ""
    n = len(page_texts)
    from_spi = collect_priority_pages_from_spi(section_page_index, n)
    from_outline = collect_pages_from_outline(document_outline, n)
    cover_seed = sorted({p for p in (1, 2, min(3, n)) if 1 <= p <= n})

    merged: list[int] = []
    seen: set[int] = set()
    for p in (*cover_seed, *from_spi, *from_outline):
        if p not in seen and 1 <= p <= n:
            seen.add(p)
            merged.append(p)

    body = concat_selected_pages(page_texts, merged)
    floor = max(2000, int(max_chars * head_tail_fill_ratio))
    if len(body) >= floor or len(body) >= max_chars:
        if len(body) <= max_chars:
            return body
        return body[:max_chars] + "\n...[本节选截断]...\n"

    filler_budget = max(0, max_chars - len(body))
    filler = "\n...[以下为全文摘录补足]...\n" + build_truncated_pdf_context(
        page_texts, filler_budget
    )
    out = body + filler
    if len(out) <= max_chars:
        return out
    return out[:max_chars] + "\n...[合并截断]...\n"
