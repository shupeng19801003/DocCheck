"""Evidence：由 PDF 文字层推导页内矩形与字符区间（PyMuPDF）。"""

from __future__ import annotations

import re
from typing import Any


def normalize_match_text(s: str) -> str:
    """弱化空白差异，便于与页文本对齐。"""
    s = str(s or "")
    s = re.sub(r"[\s\u3000]+", " ", s)
    return s.strip()


def char_span_for_quote(page_text: str, quote: str) -> tuple[int, int] | None:
    """在当页扁平文本中查找 quote，返回半开区间 [start, end)。"""
    t = page_text or ""
    q = (quote or "").strip()
    if len(q) < 2:
        return None
    idx = t.find(q)
    if idx >= 0:
        return idx, idx + len(q)
    nq = normalize_match_text(q)
    nt = normalize_match_text(t)
    if len(nq) >= 4:
        j = nt.find(nq)
        if j >= 0:
            # 无法精确映射回原始下标时，用首段匹配作近似
            head = q[: min(40, len(q))]
            idx2 = t.find(head)
            if idx2 >= 0:
                return idx2, min(len(t), idx2 + len(q))
    head2 = q[:32].strip()
    if len(head2) >= 4:
        idx3 = t.find(head2)
        if idx3 >= 0:
            return idx3, min(len(t), idx3 + len(head2))
    return None


def _rect_to_dict(r: Any) -> dict[str, float]:
    return {"x0": float(r.x0), "y0": float(r.y0), "x1": float(r.x1), "y1": float(r.y1)}


def _bbox_norm_from_rect(r: Any, pw: float, ph: float) -> dict[str, float] | None:
    if pw <= 0 or ph <= 0:
        return None
    x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
    return {
        "x": max(0.0, min(1.0, x0 / pw)),
        "y": max(0.0, min(1.0, y0 / ph)),
        "w": max(0.0, min(1.0, (x1 - x0) / pw)),
        "h": max(0.0, min(1.0, (y1 - y0) / ph)),
    }


def geometry_for_page_quote(
    pdf_bytes: bytes,
    page_1based: int,
    quote: str,
    *,
    page_text: str | None = None,
) -> dict[str, Any] | None:
    """
    使用 PyMuPDF ``search_for`` + 字符区间；失败返回 None。

    返回字段：anchor_source, rect_pdf, bbox_norm, char_start, char_end, coord_space。
    """
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None

    q = (quote or "").strip()
    if page_1based < 1 or len(q) < 2:
        return None

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return None

    try:
        if page_1based > doc.page_count:
            return None
        page = doc.load_page(page_1based - 1)
        pw, ph = float(page.rect.width), float(page.rect.height)

        needles: list[str] = []
        if len(q) <= 240:
            needles.append(q)
        else:
            needles.append(q[:240])
        first_line = q.splitlines()[0].strip() if q.splitlines() else ""
        if len(first_line) >= 4 and first_line not in needles:
            needles.insert(0, first_line)
        compact = re.sub(r"[\s\u3000]+", "", q[:120])
        if len(compact) >= 6:
            needles.append(compact[:80])

        rects: list[Any] = []
        for nd in needles:
            if len(nd) < 2:
                continue
            try:
                found = page.search_for(nd[:500])
            except Exception:
                found = []
            if found:
                rects = list(found)
                break

        out: dict[str, Any] = {
            "anchor_source": "text_layer_fitz_search",
            "coord_space": "pdf_user_space",
        }

        if rects:
            u = rects[0]
            for r in rects[1:]:
                u |= r
            out["rect_pdf"] = _rect_to_dict(u)
            bn = _bbox_norm_from_rect(u, pw, ph)
            if bn:
                out["bbox_norm"] = bn

        if page_text is not None:
            span = char_span_for_quote(page_text, q)
            if span:
                out["char_start"], out["char_end"] = span[0], span[1]

        if "rect_pdf" not in out and "char_start" not in out:
            return None
        return out
    finally:
        try:
            doc.close()
        except Exception:
            pass
