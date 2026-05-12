"""SR-021：企业资质首页公章视觉巡检 + 自筹/诚信/联合体结果复用（不重复扫图）。

- 联合体协议：仅以 SR-018 为据，本条不调用视觉；
- 自筹经费来源证明盖章：复用 ``matching_funds_consistency.checks`` 的视觉盖章结论；
- 诚信承诺：委派 ``integrity_commitment_review``（SR-019）。

``checklist_results[].evidence_locations``（schema 2.1+）：与全项 POI 对齐的列表，
含 ``page`` / ``quote`` / ``anchor_source``（及可选 ``pages``），便于前端跳页与高亮，
来源含 SPI 区间、matching 自筹页、诚信 ``matched_page``、资质巡检页观测等。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.catalog import repo_root
from app.extract.signature_stamp_vision import call_vision_for_signature_stamp_page
from app.matching_funds import _pages_from_section_blocks

# 「新一份附件」的常见标题线索（见于页首前几行）；用于在企业资质整块内切段，财务多页只检首页章。
_ATTACHMENT_START_HINTS: tuple[str, ...] = (
    "营业执照",
    "事业单位法人证书",
    "法人证书",
    "组织机构代码",
    "统一社会信用代码",
    "资质证书",
    "资质证明",
    "财务报表",
    "审计报告",
    "资产负债表",
    "利润表",
    "现金流量表",
    "现金流量",
    "财务状况",
    "财务情况说明",
    "资信证明",
    "纳税证明",
    "汇算清缴",
    "专项审计",
)


def _attachment_numbering_at_head(text_head: str) -> bool | None:
    """若页首形如「附件2、」或「附件 3．」等新起附件提示，视作新分段。"""
    if not text_head.strip():
        return None
    first = text_head.strip().splitlines()[0][:40]
    return bool(
        re.match(
            r"^(?:附件|Appendix)\s*[\d０-９一二三四五六七八九十]+?\s*[、.,．。:：）)]",
            first,
            flags=re.I,
        )
    )


def _looks_like_new_attachment_start(page_texts: list[str], page_no: int) -> bool:
    lines = []
    idx = page_no - 1
    if 0 <= idx < len(page_texts):
        lines = str(page_texts[idx] or "").splitlines()
    head = "\n".join(lines[:8])[:520]
    if not head.strip():
        return False
    an = _attachment_numbering_at_head(head)
    if an is True:
        return True
    # 任一强标题出现在页首小段内则分段（避免表中部的「资产负债表」误拆）
    if any(h in head[:320] for h in _ATTACHMENT_START_HINTS):
        return True
    return False


def segment_entity_qualification_pages(
    page_texts: list[str],
    pages_in_block: list[int],
) -> list[list[int]]:
    """将必选块区间内页序列切成多份材料段落；假定同段内为多页连续性。
    首段必须从块内最小页码开始。
    """
    pages = sorted(set(p for p in pages_in_block if isinstance(p, int) and p > 0))
    if not pages:
        return []
    segments: list[list[int]] = [[pages[0]]]
    for p in pages[1:]:
        if _looks_like_new_attachment_start(page_texts, p):
            segments.append([p])
        else:
            segments[-1].append(p)
    return segments


def _counts_toward_worst_from_item(it: dict[str, Any]) -> bool:
    return False if it.get("counts_toward_overall_worst") is False else True


def _reuse_source(it: dict[str, Any]) -> str | None:
    raw = str(it.get("reuse_source") or "").strip().lower().replace("-", "_")
    if raw in ("matching_funds_stamps", "integrity_bundle", "reference_sr018"):
        return raw
    if raw:
        # 容错：historical typo
        if "sr018" in raw or raw == "reference":
            return "reference_sr018"
    if bool(it.get("delegate_to_integrity")):
        return "integrity_bundle"
    return None


def _sort_pages_short_text_first(page_texts: list[str], pages: list[int]) -> list[int]:
    def key(p: int) -> tuple[int, int]:
        i = p - 1
        ln = 0
        if 0 <= i < len(page_texts):
            ln = len((page_texts[i] or "").strip())
        return (ln, p)

    return sorted(pages, key=key)


def _load_checklist(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("checklist_root_not_object")
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("checklist_items_empty")
    return raw


def resolve_checklist_path(path_str: str) -> Path:
    p = Path(path_str).expanduser()
    if p.is_absolute():
        return p
    return (repo_root() / p).resolve()


def _integrity_delegate_status(integrity_bundle: dict[str, Any] | None) -> tuple[str, str]:
    """(item_status, rationale)。"""
    b = integrity_bundle or {}
    st = str(b.get("status") or "")
    if st in ("skipped_no_pdf", "skipped_no_vision", "no_commitment_pages"):
        return (
            "uncertain",
            f"诚信承诺专项未执行或无页（integrity status={st}），本条无法委派认定。",
        )
    ur = b.get("unit_results") if isinstance(b.get("unit_results"), list) else []
    lr = b.get("leader_results") if isinstance(b.get("leader_results"), list) else []

    def _worst_unit() -> tuple[str, str]:
        names_missing = [
            str(x.get("expected_name"))
            for x in ur
            if isinstance(x, dict) and x.get("status") == "missing"
        ]
        if names_missing:
            return (
                "missing_seal",
                "单位诚信承诺存在缺失：" + "、".join(names_missing[:8])
                + ("…" if len(names_missing) > 8 else ""),
            )
        if any(isinstance(x, dict) and x.get("status") == "uncertain" for x in ur):
            return ("uncertain", "部分单位承诺书视觉匹配不确定，委派为疑似。")
        if not ur:
            return ("uncertain", "抽取无期望申报单位清单，委派无法认定公章覆盖。")
        return ("ok", "SR-019-001 单位侧均核验通过（委派）。")

    def _worst_leader() -> tuple[str, str]:
        names_missing = [
            str(x.get("expected_name"))
            for x in lr
            if isinstance(x, dict) and x.get("status") == "missing"
        ]
        if names_missing:
            return (
                "missing_signature",
                "负责人承诺书存在缺失：" + "、".join(names_missing[:8])
                + ("…" if len(names_missing) > 8 else ""),
            )
        if any(isinstance(x, dict) and x.get("status") == "uncertain" for x in lr):
            return ("uncertain", "部分负责人承诺书视觉不确定，委派为疑似。")
        if not lr:
            return ("uncertain", "抽取无项目负责人/课题负责人清单，委派无法认定签字。")
        return ("ok", "SR-019-002 负责人侧均核验通过（委派）。")

    seal_st, seal_why = _worst_unit()
    sig_st, sig_why = _worst_leader()

    priority = {"missing_seal": 3, "missing_signature": 3, "uncertain": 2, "ok": 1}
    keys = [(priority.get(seal_st, 0), seal_st), (priority.get(sig_st, 0), sig_st)]
    worst = max(keys, key=lambda t: t[0])[1]

    parts = [seal_why, sig_why]
    rationale = "；".join(parts)
    if worst in ("missing_seal", "missing_signature"):
        return worst, rationale
    if seal_st != "ok" or sig_st != "ok":
        return "uncertain", rationale
    return "ok", rationale


def _matching_funds_stamp_delegate(matching: dict[str, Any] | None) -> tuple[str, str]:
    """复用 ``stamps_present_per_unit`` / ``stamps_legitimate_per_unit``。"""
    if not isinstance(matching, dict) or matching.get("status") in (
        None,
        "skipped",
        "phase_pending",
    ):
        st = matching.get("status") if isinstance(matching, dict) else None
        return (
            "uncertain",
            f"课题配套对账未运行或不可用（matching status={st!r}），无法复用盖章结论。",
        )
    chk = matching.get("checks") if isinstance(matching.get("checks"), dict) else {}
    sp = chk.get("stamps_present_per_unit") if isinstance(chk.get("stamps_present_per_unit"), dict) else {}
    leg = chk.get("stamps_legitimate_per_unit") if isinstance(chk.get("stamps_legitimate_per_unit"), dict) else {}
    vv = sp.get("verdict")
    if vv == "mismatch":
        return (
            "missing_seal",
            "复用 matching_funds.checks.stamps_present_per_unit：存在未识别盖章的自筹经费来源证明页。",
        )
    if vv != "ok":
        return (
            "uncertain",
            f"自筹证明盖章检出不可用（stamps_present_per_unit.verdict={vv!r}）。",
        )

    liv = leg.get("verdict")
    if liv == "mismatch":
        return (
            "uncertain",
            "复用 stamps_legitimate_per_unit：存在章型或与单位不一致等可疑信号。",
        )
    if liv != "ok":
        return (
            "uncertain",
            f"自筹证明盖章合规性无法认定（stamps_legitimate_per_unit.verdict={liv!r}）。",
        )
    return (
        "ok",
        "复用 matching_funds 视觉核验：自筹经费来源证明盖章存在且合规信号通过。",
    )


def _safe_int_page(v: Any) -> int | None:
    try:
        p = int(v)
    except (TypeError, ValueError):
        return None
    return p if p > 0 else None


def _poi_evidence_location(
    page: int,
    quote: str,
    anchor_source: str,
    *,
    pages: list[int] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "page": max(1, int(page)),
        "quote": str(quote)[:400],
        "anchor_source": anchor_source,
    }
    if pages:
        uniq = sorted({int(p) for p in pages if _safe_int_page(p)})
        if uniq:
            row["pages"] = uniq
    return row


def _evidence_locations_spi_block(candidate_pages: list[int], *, spi_hint: str) -> list[dict[str, Any]]:
    pages = sorted({p for p in candidate_pages if _safe_int_page(p)})
    if not pages:
        return []
    pq = spi_hint[:380] if spi_hint else "必选块 SPI 区间"
    return [
        _poi_evidence_location(
            pages[0],
            pq,
            "section_page_index.spi_block",
            pages=pages,
        )
    ]


def _evidence_locations_matching_bundle(matching: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(matching, dict):
        return out
    cps = matching.get("commitment_source_pages")
    if isinstance(cps, list):
        pages = sorted({p for p in cps if _safe_int_page(p)})
        if pages:
            out.append(
                _poi_evidence_location(
                    pages[0],
                    "自筹经费来源证明索引页汇总（matching_funds_consistency.commitment_source_pages）",
                    "matching_funds_consistency.commitment_source_pages",
                    pages=pages,
                )
            )
    ext = matching.get("extracted") if isinstance(matching.get("extracted"), dict) else {}
    nar = ext.get("by_unit_from_narrative")
    if isinstance(nar, dict):
        sp = _safe_int_page(nar.get("source_page"))
        if sp:
            out.append(
                _poi_evidence_location(
                    sp,
                    "自筹经费来源文字描述段",
                    "matching_funds_consistency.extracted.by_unit_from_narrative",
                )
            )
    commits = ext.get("by_unit_from_commitments")
    if isinstance(commits, list):
        seen: set[int] = set()
        for c in commits[:14]:
            if not isinstance(c, dict):
                continue
            sp = _safe_int_page(c.get("source_page"))
            if not sp or sp in seen:
                continue
            seen.add(sp)
            un = str(c.get("unit_name") or "").strip()
            quote = (
                f"自筹经费来源证明标题页 · {un}" if un else "自筹经费来源证明页"
            )[:380]
            out.append(
                _poi_evidence_location(
                    sp,
                    quote,
                    "matching_funds_consistency.extracted.by_unit_from_commitments",
                )
            )
    return out[:16]


def _evidence_locations_integrity_bundle(bundle: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(bundle, dict):
        return out
    specs = (
        ("unit_results", "单位诚信承诺 · "),
        ("leader_results", "负责人诚信承诺 · "),
    )
    for key, prefix in specs:
        seq = bundle.get(key) if isinstance(bundle.get(key), list) else []
        for r in seq:
            if not isinstance(r, dict):
                continue
            mp = _safe_int_page(r.get("matched_page"))
            if not mp:
                continue
            nm = str(r.get("expected_name") or "").strip()
            quote = (
                prefix + nm
                if nm
                else prefix.rstrip(" · ")
            )[:380]
            out.append(
                _poi_evidence_location(
                    mp,
                    quote,
                    f"integrity_commitment_review.{key}",
                )
            )
    return out[:20]


def _evidence_locations_visual_pages(
    seal_pages: list[int],
    page_observations: dict[int, dict[str, Any]],
    *,
    heading: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    head = (heading or "SR-021 资质巡检")[:120]
    for p in sorted({x for x in seal_pages if _safe_int_page(x)}):
        obs = page_observations.get(int(p)) or {}
        notes = str(obs.get("notes") or "").strip()
        role = str(obs.get("page_role") or "").strip()
        if notes or role:
            bits = [f"{head}"]
            if role:
                bits.append(f"页角色:{role}")
            if notes:
                bits.append(notes[:240])
            quote = " · ".join(bits)[:400]
        else:
            quote = f"{head} · 目标页（视觉未调用或无 notes）"
        out.append(
            _poi_evidence_location(
                int(p),
                quote,
                "signature_stamp_audit.per_page_observations",
            )
        )
    return out[:24]


def _attach_checklist_evidence_locations(
    row: dict[str, Any],
    *,
    reuse_key: str | None,
    candidate_pages: list[int],
    seal_evaluation_pages: list[int] | None,
    matching_bundle: dict[str, Any] | None,
    integrity_bundle: dict[str, Any] | None,
    page_observations: dict[int, dict[str, Any]],
    spi_quote_hint: str,
) -> None:
    rk = reuse_key or ""
    if rk == "reference_sr018":
        quote = spi_quote_hint or "联合体协议 SPI 必选块区间（本条委派 SR-018，不重复扫图）。"
        row["evidence_locations"] = _evidence_locations_spi_block(candidate_pages, spi_hint=quote)
        return
    if rk == "integrity_bundle":
        row["evidence_locations"] = _evidence_locations_integrity_bundle(integrity_bundle)
        return
    if rk == "matching_funds_stamps":
        row["evidence_locations"] = _evidence_locations_matching_bundle(matching_bundle)
        return
    if str(row.get("source") or "") == "visual_scan":
        seals = seal_evaluation_pages if seal_evaluation_pages is not None else []
        lbl = str(row.get("label_zh") or "")
        row["evidence_locations"] = _evidence_locations_visual_pages(
            seals,
            page_observations,
            heading=lbl,
        )
        if not row["evidence_locations"] and candidate_pages:
            row["evidence_locations"] = _evidence_locations_spi_block(
                candidate_pages,
                spi_hint=f"{lbl} · SPI 候选页（暂无视觉巡检页清单）".strip(),
            )
        return
    # uncertain / skipped 等兜底
    if candidate_pages:
        row["evidence_locations"] = _evidence_locations_spi_block(
            candidate_pages,
            spi_hint=spi_quote_hint or "SR-021 候选 SPI 页",
        )
    else:
        row["evidence_locations"] = []


def _rollup_visual_signal(
    obs_for_pages: list[dict[str, Any]],
    *,
    attr: str,
    required: bool,
    missing_label: str,
) -> tuple[str | None, str]:
    if not required:
        return None, "本条目不要求该项。"
    if not obs_for_pages:
        return "uncertain", "无可用视觉观测（页未扫描或区间为空）。"
    trues = [o for o in obs_for_pages if o.get(attr) is True]
    if trues:
        return "ok", f"至少在 {len(trues)} 页识别到该项为真。"
    falses = [o for o in obs_for_pages if o.get(attr) is False]
    nulls = [o for o in obs_for_pages if o.get(attr) is None]
    if falses and not trues:
        return "missing", f"已扫页均未识别到{missing_label}（多为 false/null）。"
    if nulls and not trues:
        return "uncertain", f"视觉对{missing_label}多为无法判断。"
    return "uncertain", f"视觉对{missing_label}结论不明。"


def run_signature_stamp_audit(
    *,
    checklist_path_str: str,
    pdf_bytes: bytes | None,
    page_texts: list[str],
    section_page_index: dict[str, Any] | None,
    integrity_commitment_bundle: dict[str, Any] | None,
    matching_funds_consistency: dict[str, Any] | None,
    vision_enabled: bool,
    vision: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    写入 completed.signature_stamp_audit；供 SR-021 程序化结论引用。
    """
    base: dict[str, Any] = {
        "schema_version": "2.1.0",
        "status": "pending",
        "warnings": [],
        "checklist_items_defined": [],
        "entity_qual_segments": [],
        "pages_scanned": [],
        "per_page_observations": [],
        "checklist_results": [],
        "vision_pages_used": 0,
    }

    matching_bundle = matching_funds_consistency

    try:
        cpath = resolve_checklist_path(checklist_path_str)
        raw_ck = _load_checklist(cpath)
        ck_items = raw_ck["items"]
        base["checklist_schema_version"] = raw_ck.get("schema_version")
    except (OSError, ValueError, json.JSONDecodeError) as e:
        base["status"] = "skipped_checklist_invalid"
        base["warnings"].append(f"signature_stamp_checklist:{e}")
        return base

    if not pdf_bytes:
        base["status"] = "skipped_no_pdf"
        base["warnings"].append("signature_stamp_no_pdf")
        _placeholder_results_ck(base, ck_items)
        return base

    item_pages: dict[str, list[int]] = {}
    item_first_scan_pages: dict[str, list[int]] = {}
    entity_segments_preview: dict[str, list[list[int]]] = {}
    vl_union_pages: list[int] = []

    for it in ck_items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "").strip()
        if not iid:
            continue
        keys = tuple(
            str(x).strip()
            for x in (it.get("spi_block_keys") or [])
            if str(x).strip()
        )
        reuse = _reuse_source(it)
        first_only = bool(it.get("first_page_seal_per_attached_material"))
        counts_w = _counts_toward_worst_from_item(it)

        pages: list[int] = []
        if keys:
            pages = sorted(set(_pages_from_section_blocks(section_page_index, keys=keys)))

        item_pages[iid] = pages
        meta_row = {
            "id": iid,
            "label_zh": it.get("label_zh"),
            "spi_block_keys": list(keys),
            "reuse_source": reuse,
            "first_page_seal_per_attached_material": first_only,
            "counts_toward_overall_worst": counts_w,
            "candidate_pages_count": len(pages),
        }
        base["checklist_items_defined"].append(meta_row)

        # 不写视觉合并：委派 / SR-018 引用 / 自筹复用 matching
        if reuse in ("matching_funds_stamps", "integrity_bundle", "reference_sr018"):
            continue

        # 实体资质视觉：按需仅每份附件首页
        if not pages:
            item_first_scan_pages[iid] = []
            continue
        if first_only:
            segs = segment_entity_qualification_pages(page_texts, pages)
            entity_segments_preview[iid] = segs
            firsts = sorted({s[0] for s in segs})
            item_first_scan_pages[iid] = firsts
            vl_union_pages.extend(firsts)
        else:
            item_first_scan_pages[iid] = list(pages)
            vl_union_pages.extend(pages)

    base["entity_qual_segments"] = [
        {"item_id": k, "segments": [list(s) for s in v]}
        for k, v in sorted(entity_segments_preview.items(), key=lambda x: x[0])
    ]

    vl_unique = sorted(set(vl_union_pages))
    vl_unique_ordered = _sort_pages_short_text_first(page_texts, vl_unique)

    page_observations: dict[int, dict[str, Any]] = {}
    used = 0

    if not vision_enabled or not vision:
        base["warnings"].append("signature_stamp_vision_disabled")
    else:
        vs = vision
        api_key = str(vs.get("api_key") or "").strip()
        max_pages = max(0, int(vs.get("max_pages") or 0))
        if not api_key:
            base["warnings"].append("signature_stamp_vision_no_api_key")
        else:
            cap_warned = False
            for p in vl_unique_ordered:
                if max_pages <= 0:
                    base["warnings"].append(
                        "signature_stamp_max_pages_budget:0_disabled_or_unset"
                    )
                    break
                if used >= max_pages:
                    if not cap_warned:
                        base["warnings"].append(
                            f"signature_stamp_vision_budget_exhausted:{max_pages}"
                        )
                        cap_warned = True
                    break
                v = call_vision_for_signature_stamp_page(
                    pdf_bytes=pdf_bytes,
                    page_no_1based=p,
                    base_url=str(vs.get("base_url") or ""),
                    api_key=api_key,
                    model=str(vs.get("model") or ""),
                    timeout_s=float(vs.get("timeout_s") or 120.0),
                    max_retries=max(0, int(vs.get("max_retries") or 0)),
                    cache_db_path=vs.get("cache_db_path"),
                    ttl_success_days=int(vs.get("ttl_success_days") or 30),
                    ttl_fail_days=int(vs.get("ttl_fail_days") or 1),
                    dpi=int(vs.get("render_dpi") or vs.get("dpi") or 200),
                )
                used += 1
                obs_public = {
                    "page": p,
                    "result_source": v.get("result_source"),
                    "page_role": v.get("page_role"),
                    "has_red_official_seal": v.get("has_red_official_seal"),
                    "has_handwritten_signature": v.get("has_handwritten_signature"),
                    "notes": v.get("notes"),
                }
                page_observations[p] = obs_public

    scanned_sorted = sorted(page_observations.keys())
    base["pages_scanned"] = scanned_sorted
    base["per_page_observations"] = [page_observations[k] for k in scanned_sorted]
    base["vision_pages_used"] = used

    results: list[dict[str, Any]] = []
    for it in ck_items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "").strip()
        lbl = str(it.get("label_zh") or iid)
        req_seal = bool(it.get("require_official_seal"))
        req_sig = bool(it.get("require_handwritten_signature"))
        reuse = _reuse_source(it)
        counts_w = _counts_toward_worst_from_item(it)
        pages = item_pages.get(iid, [])
        first_scan_pages = sorted(set(item_first_scan_pages.get(iid, [])))

        if reuse == "reference_sr018":
            entry = {
                "check_id": f"CHK-SR021-{iid}",
                "id": iid,
                "label_zh": lbl,
                "status": "ok",
                "rationale": (
                    "联合体协议签章与签署时间要件由 SR-018 单列审查覆盖，"
                    "本条不重复调用盖章图像巡检。"
                ),
                "source": "reference_sr018_no_vision_rescan",
                "candidate_pages": pages,
                "counts_toward_overall_worst": counts_w,
            }
            _attach_checklist_evidence_locations(
                entry,
                reuse_key=reuse,
                candidate_pages=pages,
                seal_evaluation_pages=None,
                matching_bundle=matching_bundle,
                integrity_bundle=integrity_commitment_bundle,
                page_observations=page_observations,
                spi_quote_hint=f"{lbl} · 联合体协议 SPI 区间（委派 SR-018）",
            )
            results.append(entry)
            continue

        if reuse == "integrity_bundle":
            st, why = _integrity_delegate_status(integrity_commitment_bundle)
            entry = {
                "check_id": f"CHK-SR021-{iid}",
                "id": iid,
                "label_zh": lbl,
                "status": st,
                "rationale": why,
                "source": "reuse_integrity_commitment_bundle",
                "candidate_pages": pages,
                "counts_toward_overall_worst": counts_w,
            }
            _attach_checklist_evidence_locations(
                entry,
                reuse_key=reuse,
                candidate_pages=pages,
                seal_evaluation_pages=None,
                matching_bundle=matching_bundle,
                integrity_bundle=integrity_commitment_bundle,
                page_observations=page_observations,
                spi_quote_hint=lbl,
            )
            results.append(entry)
            continue

        if reuse == "matching_funds_stamps":
            st, why = _matching_funds_stamp_delegate(matching_bundle)
            entry = {
                "check_id": f"CHK-SR021-{iid}",
                "id": iid,
                "label_zh": lbl,
                "status": st,
                "rationale": why,
                "source": "reuse_matching_funds_stamps",
                "candidate_pages": pages,
                "counts_toward_overall_worst": counts_w,
            }
            _attach_checklist_evidence_locations(
                entry,
                reuse_key=reuse,
                candidate_pages=pages,
                seal_evaluation_pages=None,
                matching_bundle=matching_bundle,
                integrity_bundle=integrity_commitment_bundle,
                page_observations=page_observations,
                spi_quote_hint=lbl,
            )
            results.append(entry)
            continue

        if not pages:
            entry = {
                "check_id": f"CHK-SR021-{iid}",
                "id": iid,
                "label_zh": lbl,
                "status": "uncertain",
                "rationale": "SPI 未定位到企业资质证明必选块区间。",
                "source": "visual_scan",
                "candidate_pages": [],
                "counts_toward_overall_worst": counts_w,
            }
            _attach_checklist_evidence_locations(
                entry,
                reuse_key=None,
                candidate_pages=[],
                seal_evaluation_pages=None,
                matching_bundle=matching_bundle,
                integrity_bundle=integrity_commitment_bundle,
                page_observations=page_observations,
                spi_quote_hint=lbl,
            )
            results.append(entry)
            continue

        scan_targets = (
            first_scan_pages if bool(it.get("first_page_seal_per_attached_material")) else pages
        )
        obs_list = [page_observations[p] for p in scan_targets if p in page_observations]
        unscan = [p for p in scan_targets if p not in page_observations]

        seal_st, seal_note = _rollup_visual_signal(
            obs_list,
            attr="has_red_official_seal",
            required=req_seal,
            missing_label="红色公章",
        )
        sig_st, sig_note = _rollup_visual_signal(
            obs_list,
            attr="has_handwritten_signature",
            required=req_sig,
            missing_label="手写签名",
        )

        dims: dict[str, str] = {}
        dims["seal"] = seal_st if req_seal else "na"
        dims["signature"] = sig_st if req_sig else "na"

        unscan_note = ""
        if unscan:
            unscan_note = (
                "部分「每份附件首页」未扫（配额或未调用视觉）："
                + ",".join(str(x) for x in unscan[:18])
                + ("…" if len(unscan) > 18 else "")
            )

        if dims["seal"] == "na" and dims["signature"] == "na":
            overall = "ok"
            why = "本子项不要求章/签字核验。"
        else:
            s_seal = dims["seal"]
            s_sig = dims["signature"]
            if req_seal and req_sig and s_seal == "missing" and s_sig == "missing":
                overall = "missing_seal_and_signature"
            elif s_seal == "missing":
                overall = "missing_seal"
            elif s_sig == "missing":
                overall = "missing_signature"
            elif s_seal in ("uncertain", None) or s_sig in ("uncertain", None):
                overall = "uncertain"
            elif unscan_note and (s_seal != "ok" or s_sig != "ok"):
                overall = "uncertain"
            elif unscan_note and s_seal == "ok" and s_sig == "ok":
                overall = "uncertain"
            else:
                overall = "ok"

            detail_bits: list[str] = []
            seg_cnt = (
                len(entity_segments_preview[iid])
                if iid in entity_segments_preview
                else len(scan_targets)
            )
            if bool(it.get("first_page_seal_per_attached_material")):
                detail_bits.append(
                    f"企业资质整块分为约 {seg_cnt} 份材料，仅核验各份首页公章。"
                )
            if req_seal and seal_note:
                detail_bits.append(f"公章：{seal_note}")
            if req_sig and sig_note:
                detail_bits.append(f"签字：{sig_note}")
            if unscan_note:
                detail_bits.append(unscan_note)
            why = "；".join(detail_bits) if detail_bits else overall

        entry = {
            "check_id": f"CHK-SR021-{iid}",
            "id": iid,
            "label_zh": lbl,
            "status": overall,
            "rationale": why,
            "source": "visual_scan",
            "candidate_pages": pages,
            "seal_evaluation_pages": scan_targets,
            "dims": dims,
            "counts_toward_overall_worst": counts_w,
        }
        _attach_checklist_evidence_locations(
            entry,
            reuse_key=None,
            candidate_pages=pages,
            seal_evaluation_pages=scan_targets,
            matching_bundle=matching_bundle,
            integrity_bundle=integrity_commitment_bundle,
            page_observations=page_observations,
            spi_quote_hint=lbl,
        )
        results.append(entry)

    worst = _rollup_overall_status(results)
    base["overall_item_status"] = worst
    base["checklist_results"] = results
    base["status"] = "ok" if worst != "skipped" else "ok"
    return base


def _placeholder_results_ck(base: dict[str, Any], ck_items: list[Any]) -> None:
    out: list[dict[str, Any]] = []
    for it in ck_items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "").strip()
        out.append(
            {
                "check_id": f"CHK-SR021-{iid}",
                "id": iid,
                "label_zh": it.get("label_zh"),
                "status": "uncertain",
                "rationale": "skipped_no_pdf",
                "source": "none",
                "candidate_pages": [],
                "counts_toward_overall_worst": _counts_toward_worst_from_item(it),
                "evidence_locations": [],
            }
        )
    base["checklist_results"] = out


def _rollup_overall_status(rows: list[dict[str, Any]]) -> str:
    rows_eff = [
        r
        for r in rows
        if isinstance(r, dict)
        if r.get("counts_toward_overall_worst") is not False
    ]
    if not rows_eff:
        return "ok"
    order = {
        "missing_seal_and_signature": 5,
        "missing_seal": 4,
        "missing_signature": 4,
        "uncertain": 3,
        "ok": 2,
        "skipped": 1,
    }
    worst = "ok"
    for r in rows_eff:
        st = str(r.get("status") or "uncertain")
        if order.get(st, 3) > order.get(worst, 2):
            worst = st
    return worst


def map_checklist_status_to_review_result(status: str) -> str:
    s = status.strip().lower()
    if s.startswith("missing"):
        return "不通过"
    if s == "ok":
        return "通过"
    return "疑似有问题"
