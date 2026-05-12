"""审查完成后为 items[].evidence 补充页码证据与可选服务端几何（POI enrich）。"""

from __future__ import annotations

from typing import Any

from app.evidence_geom import char_span_for_quote, geometry_for_page_quote
from app.poi_policy import PROGRAMMATIC_RULE_SPI_KEYS


def _code(it: dict[str, Any]) -> str:
    return str(it.get("rule_code") or it.get("id") or "").strip().upper()


def _first_page_spi(
    spi: dict[str, Any] | None,
    keys: tuple[str, ...],
) -> tuple[int | None, str]:
    if not spi or not keys:
        return None, ""
    blocks = spi.get("blocks") if isinstance(spi.get("blocks"), list) else []
    for key in keys:
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if str(b.get("key") or "") != key:
                continue
            pr = b.get("page_range")
            if isinstance(pr, dict):
                try:
                    s = int(pr["start"])
                    if s >= 1:
                        label = str(b.get("label_zh") or key)
                        return s, label
                except (TypeError, ValueError, KeyError):
                    pass
            pp = b.get("primary_page")
            try:
                pm = int(pp)
                if pm >= 1:
                    return pm, str(b.get("label_zh") or key)
            except (TypeError, ValueError):
                pass
    return None, ""


def _clamp_evidence_page(ev: dict[str, Any], page_count: int) -> dict[str, Any]:
    try:
        pg = int(ev.get("page") or 0)
    except (TypeError, ValueError):
        pg = 0
    if page_count > 0 and pg > page_count:
        ev["page"] = page_count
        ev["page_clamped"] = True
    elif page_count > 0 and pg < 1:
        ev.pop("page", None)
    return ev


def _inject_programmatic_evidence(
    item: dict[str, Any],
    *,
    spi: dict[str, Any] | None,
    matching: dict[str, Any] | None,
    integrity: dict[str, Any] | None,
    sig_audit: dict[str, Any] | None,
    page_texts: list[str],
) -> list[dict[str, Any]]:
    code = _code(item)
    rm = str(item.get("review_method") or "")
    if rm != "programmatic":
        return []
    ec = item.get("evidence")
    if isinstance(ec, list) and len(ec) > 0:
        return []

    out: list[dict[str, Any]] = []

    if code == "SR-019-001" and integrity:
        for r in integrity.get("unit_results") or []:
            if not isinstance(r, dict):
                continue
            mp = r.get("matched_page")
            try:
                p = int(mp) if mp is not None else 0
            except (TypeError, ValueError):
                p = 0
            if p <= 0:
                continue
            nm = str(r.get("expected_name") or "").strip()
            out.append(
                {
                    "page": p,
                    "quote": (f"单位诚信承诺 · {nm}" if nm else "单位诚信承诺")[:280],
                    "anchor_source": "integrity_commitment_review.unit_results",
                }
            )
            if len(out) >= 5:
                break

    elif code == "SR-019-002" and integrity:
        for r in integrity.get("leader_results") or []:
            if not isinstance(r, dict):
                continue
            mp = r.get("matched_page")
            try:
                p = int(mp) if mp is not None else 0
            except (TypeError, ValueError):
                p = 0
            if p <= 0:
                continue
            nm = str(r.get("expected_name") or "").strip()
            out.append(
                {
                    "page": p,
                    "quote": (f"负责人诚信承诺 · {nm}" if nm else "负责人诚信承诺")[:280],
                    "anchor_source": "integrity_commitment_review.leader_results",
                }
            )
            if len(out) >= 5:
                break

    elif code in ("SR-028", "SR-029", "SR-030", "SR-031") and matching:
        cps = matching.get("commitment_source_pages")
        if isinstance(cps, list) and cps:
            try:
                p = int(cps[0])
                if p > 0:
                    out.append(
                        {
                            "page": p,
                            "quote": "配套经费自筹来源证明索引页（matching_funds_consistency）",
                            "anchor_source": "matching_funds_consistency.commitment_source_pages",
                        }
                    )
            except (TypeError, ValueError):
                pass
        ext = matching.get("extracted") if isinstance(matching.get("extracted"), dict) else {}
        nar = ext.get("by_unit_from_narrative")
        if isinstance(nar, dict):
            try:
                sp = int(nar.get("source_page") or 0)
            except (TypeError, ValueError):
                sp = 0
            if sp > 0:
                out.append(
                    {
                        "page": sp,
                        "quote": "自筹经费来源文字描述段（matching_funds_consistency）",
                        "anchor_source": "matching_funds_consistency.extracted.by_unit_from_narrative",
                    }
                )
        commits = ext.get("by_unit_from_commitments")
        if isinstance(commits, list):
            seen: set[int] = set()
            for c in commits[:6]:
                if not isinstance(c, dict):
                    continue
                try:
                    sp = int(c.get("source_page") or 0)
                except (TypeError, ValueError):
                    sp = 0
                if sp <= 0 or sp in seen:
                    continue
                seen.add(sp)
                un = str(c.get("unit_name") or "").strip()
                q = (
                    f"自筹来源证明标题页 · {un}" if un else "自筹经费来源证明页"
                )[:260]
                out.append(
                    {
                        "page": sp,
                        "quote": q,
                        "anchor_source": "matching_funds_consistency.extracted.by_unit_from_commitments",
                    }
                )
                if len(out) >= 5:
                    break

    elif code == "SR-021" and sig_audit:
        seen_p: set[int] = set()
        for r in sig_audit.get("checklist_results") or []:
            if not isinstance(r, dict):
                continue
            lbl = str(r.get("label_zh") or "").strip()
            pages = r.get("seal_evaluation_pages")
            if not isinstance(pages, list):
                pages = r.get("candidate_pages") if isinstance(r.get("candidate_pages"), list) else []
            cand: list[int] = []
            for x in pages:
                try:
                    pi = int(x)
                    if pi > 0:
                        cand.append(pi)
                except (TypeError, ValueError):
                    continue
            if not cand:
                continue
            for p in sorted(set(cand))[:3]:
                if p in seen_p:
                    continue
                seen_p.add(p)
                out.append(
                    {
                        "page": p,
                        "quote": (lbl[:220] + " · SR-021 巡检页")[:280],
                        "anchor_source": "signature_stamp_audit.checklist_results",
                    }
                )
            if len(out) >= 6:
                break

    # SPI 兜底
    if not out:
        keys = PROGRAMMATIC_RULE_SPI_KEYS.get(code)
        if keys:
            pg, lab = _first_page_spi(spi, keys)
            if pg and pg > 0:
                snippet = ""
                if 1 <= pg <= len(page_texts):
                    snippet = ((page_texts[pg - 1] or "")[:100]).replace("\n", " ").strip()
                quote = lab
                if snippet:
                    quote = f"{lab} · {snippet}…"
                out.append(
                    {
                        "page": pg,
                        "quote": quote[:400],
                        "anchor_source": "spi_block_primary_fallback",
                    }
                )

    return out[:8]


def _enrich_one_evidence_row(
    ev: dict[str, Any],
    *,
    pdf_bytes: bytes | None,
    page_texts: list[str],
    page_count: int,
    min_page_chars_for_geom: int,
    allow_geometry: bool,
) -> None:
    pg = ev.get("page")
    try:
        p = int(pg) if pg is not None else 0
    except (TypeError, ValueError):
        p = 0
    quote = str(ev.get("quote") or "").strip()
    if p < 1 or not quote:
        ev.setdefault("resolution_hint", "client_search_fallback")
        return

    txt = ""
    if 1 <= p <= len(page_texts):
        txt = page_texts[p - 1] or ""

    span = char_span_for_quote(txt, quote)
    if span and "char_start" not in ev:
        ev["char_start"], ev["char_end"] = span[0], span[1]

    if not allow_geometry or not pdf_bytes:
        ev.setdefault(
            "resolution_hint",
            "client_search_fallback" if "bbox_norm" not in ev else "anchors_present",
        )
        return

    if len(txt.strip()) < min_page_chars_for_geom:
        ev.setdefault("resolution_hint", "sparse_text_layer_skip_bbox")
        return

    if "bbox_norm" in ev or "rect_pdf" in ev:
        return

    geo = geometry_for_page_quote(pdf_bytes, p, quote, page_text=txt)
    if geo:
        src = geo.get("anchor_source", "text_layer_fitz_search")
        for k in ("anchor_source", "coord_space", "rect_pdf", "bbox_norm", "char_start", "char_end"):
            if k in geo:
                ev[k] = geo[k]
        ev["anchor_source"] = src


def enrich_review_items_evidence_poi(
    items: list[dict[str, Any]],
    *,
    pdf_bytes: bytes | None,
    page_texts: list[str],
    page_count: int,
    meta_warnings: list[str],
    section_page_index: dict[str, Any] | None,
    matching_funds: dict[str, Any] | None,
    integrity_review: dict[str, Any] | None,
    signature_stamp_audit: dict[str, Any] | None,
    min_page_chars_for_geom: int = 28,
    enable_pdf_geometry: bool = True,
) -> list[dict[str, Any]]:
    """
    就地补充 ``items[].evidence`` POI；不改变 ``conclusion``。

    ``meta_warnings`` 含 ``extracted_text_very_short`` 时仍可计算 ``char_*``，
    但跳过「整页过小」页的 PDF 矩形搜索以控成本。
    """
    sparse_book = any(
        w == "extracted_text_very_short"
        or (isinstance(w, str) and w.startswith("extracted_text_very_short"))
        for w in (meta_warnings or [])
    )

    spi = section_page_index if isinstance(section_page_index, dict) else None
    mch = matching_funds if isinstance(matching_funds, dict) else None
    integ = integrity_review if isinstance(integrity_review, dict) else None
    sig = signature_stamp_audit if isinstance(signature_stamp_audit, dict) else None

    for it in items:
        if not isinstance(it, dict):
            continue
        if (
            str(it.get("review_method") or "") == "disabled"
            and str(it.get("conclusion") or "") == "关闭审查"
        ):
            continue

        injected = _inject_programmatic_evidence(
            it,
            spi=spi,
            matching=mch,
            integrity=integ,
            sig_audit=sig,
            page_texts=page_texts,
        )
        if injected:
            it["evidence"] = injected

        evs = it.get("evidence")
        if not isinstance(evs, list):
            continue
        new_ev: list[dict[str, Any]] = []
        for raw in evs[:12]:
            if not isinstance(raw, dict):
                continue
            ev = dict(raw)
            _clamp_evidence_page(ev, page_count)

            pq = str(ev.get("quote") or "").strip()
            prm = None
            try:
                prm = int(ev.get("page"))
            except (TypeError, ValueError):
                prm = None
            # 缺失 quote 时用 rationale 前缀兜底，便于仍能搜上下文
            if not pq and prm and 1 <= prm <= len(page_texts):
                head = ((page_texts[prm - 1] or "")[:120]).replace("\n", " ").strip()
                if head:
                    ev["quote"] = head
                    pq = head

            allow_geom = enable_pdf_geometry and not sparse_book
            _enrich_one_evidence_row(
                ev,
                pdf_bytes=pdf_bytes,
                page_texts=page_texts,
                page_count=page_count,
                min_page_chars_for_geom=min_page_chars_for_geom,
                allow_geometry=allow_geom,
            )
            new_ev.append(ev)

        it["evidence"] = new_ev

    return items
