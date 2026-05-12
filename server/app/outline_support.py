"""
板块定位辅助：目录页排除、标题候选行（PyMuPDF 字号），供 outline.py 使用。
"""

from __future__ import annotations

import math
import re
import statistics
from typing import Any


def norm_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def detect_toc_indices_0based(
    page_texts: list[str], *, max_scan_pages: int = 5
) -> set[int]:
    """
    前若干页中疑似「目录」页，定位打分时置 0 分（0-based 索引）。
    规则：标题含 目录/Contents；或典型 dot leader 页码；或整页大量「第n页」样式。
    """
    out: set[int] = set()
    n = len(page_texts)
    if n == 0:
        return out
    upto = min(max_scan_pages, n)
    dot_leader = re.compile(r"\.{3,}\s*\d+")
    page_marker = re.compile(r"第\s*\d+\s*页")
    for i in range(upto):
        t = page_texts[i] or ""
        if len(t.strip()) < 8:
            continue
        if "目录" in t or "目　录" in t or "Contents" in t or "CONTENTS" in t:
            out.add(i)
            continue
        if dot_leader.search(t):
            out.add(i)
            continue
        hits = len(page_marker.findall(t))
        if hits >= 6 and len(t) < 8000:
            out.add(i)
            continue
    return out


def detect_extended_toc_soft_penalty_indices(
    page_texts: list[str],
    *,
    min_dot_leaders: int = 4,
    max_page_chars: int = 14_000,
) -> set[int]:
    """全卷点线与页码混排密集型页乘性惩罚（弱化目录/索引类误命中）。"""
    dot_leader = re.compile(r"\.{3,}\s*\d+")
    out: set[int] = set()
    for i, t in enumerate(page_texts):
        if len(t or "") > max_page_chars:
            continue
        if len(dot_leader.findall(t or "")) >= min_dot_leaders:
            out.add(i)
    return out


def heading_signature_bonus(
    page_text: str,
    *,
    heading_hints: tuple[str, ...],
    title_lines: set[str] | None,
) -> float:
    """标题提示在「大字号候选行」命中 → 加权；正文裸命中 → 轻量加分。"""
    if not page_text or not page_text.strip():
        return 0.0
    tls = title_lines or set()
    bonus = 0.0
    for h in heading_hints:
        if not h or len(h) < 2:
            continue
        in_large = any(
            h in tl or tl in h for tl in tls if len(str(tl)) >= 2
        )
        if in_large:
            bonus += 1.55
        elif h in page_text:
            bonus += 0.9
    return min(bonus, 8.5)


def title_candidate_lines_per_page(
    pdf_bytes: bytes | None, n_pages: int
) -> list[set[str]]:
    """
    每页粗体/大字号行：该页 span 字号中位数 * 1.3 及以上视为标题候选。
    返回与 page_texts 等长的 list[set[规范化行文本]]；无 pdf 时全空集。
    """
    out: list[set[str]] = [set() for _ in range(max(0, n_pages))]
    if not pdf_bytes or n_pages <= 0:
        return out
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return out
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return out
    try:
        for i in range(min(n_pages, doc.page_count)):
            page = doc.load_page(i)
            d: dict[str, Any] = page.get_text("dict") or {}
            sizes: list[float] = []
            line_to_max: dict[str, float] = {}
            for block in d.get("blocks") or []:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines") or []:
                    spans = line.get("spans") or []
                    if not spans:
                        continue
                    buf: list[str] = []
                    mx = 0.0
                    for sp in spans:
                        try:
                            sz = float(sp.get("size") or 0.0)
                        except (TypeError, ValueError):
                            sz = 0.0
                        mx = max(mx, sz)
                        sizes.append(sz)
                        buf.append(str(sp.get("text") or ""))
                    line_txt = norm_line("".join(buf))
                    if len(line_txt) < 2 or len(line_txt) > 200:
                        continue
                    line_to_max[line_txt] = max(line_to_max.get(line_txt, 0.0), mx)
            if not sizes:
                continue
            med = float(statistics.median(sizes))
            thr = med * 1.3
            for line_txt, mx in line_to_max.items():
                if mx >= thr:
                    out[i].add(line_txt)
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return out


def score_section_page_line_wise(
    text: str,
    *,
    title_lines: set[str] | None,
    token_weights: tuple[tuple[str, float], ...],
) -> float:
    """
    token_weights: (token, weight) 列表，由 CatalogSection 展开。
    候选标题行命中时该行贡献 ×3（实施方案 §2.4）。
    """
    s = 0.0
    lines = text.splitlines() if text else []
    tl = title_lines or set()

    def mult_for_line(line: str) -> float:
        ln = norm_line(line)
        if not ln:
            return 1.0
        return 3.0 if ln in tl else 1.0

    for line in lines:
        m = mult_for_line(line)
        if m == 1.0:
            continue
        for tok, w in token_weights:
            if tok and tok in line:
                s += w * m

    for line in lines:
        m = mult_for_line(line)
        if m != 1.0:
            continue
        for tok, w in token_weights:
            if tok and tok in line:
                s += w * m

    # 跨行命中（整段文本有而单行无）
    for tok, w in token_weights:
        if tok and tok in text and all(tok not in line for line in lines):
            s += w

    denom = max(1.0, math.log10(max(len(text), 10)))
    return s / denom
