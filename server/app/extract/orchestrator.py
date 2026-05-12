"""抽取编排：启发式 → 表格经费补强 → 上层再合并 focus/LLM（与 §3.3 一致）。"""

from __future__ import annotations

import re
from typing import Any

from app.config import Settings
from app.extract.basic_info_table import (
    apply_basic_info_to_profile,
    parse_basic_info_table,
)
from app.extract.funds_table import enrich_funds_from_pdf_tables
from app.extract.heuristic import extract_application_profile_heuristic
from app.extract.models import ExtractedApplicationProfile, PersonRecord
from app.extract.persons_table import extract_team_person_lists_from_pdf

_CN_TOPICS = "一二三四五六七八九十"


def _parse_cn_int(s: str) -> int | None:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if len(s) == 1 and s in _CN_TOPICS:
        return _CN_TOPICS.index(s) + 1
    if s == "十":
        return 10
    if s.startswith("十") and len(s) == 2 and s[1] in _CN_TOPICS:
        return 10 + _CN_TOPICS.index(s[1]) + 1
    if s.endswith("十") and len(s) == 2 and s[0] in _CN_TOPICS:
        return (_CN_TOPICS.index(s[0]) + 1) * 10
    return None


def _parse_float_wan(s: str) -> float | None:
    s = re.sub(r"[,\s，]", "", s.strip())
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _topic_key(raw: str) -> str | None:
    raw = raw.strip()
    if raw.isdigit():
        return raw
    n = _parse_cn_int(raw)
    return str(n) if n is not None else None


def heuristic_topics_from_text(haystack: str) -> list[dict[str, Any]]:
    topics: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"课题\s*([0-9一二三四五六七八九十]{1,4})[:：]\s*([^\n]{2,120})",
        haystack,
    ):
        tid_raw, name = m.group(1), m.group(2).strip()
        tid = _topic_key(tid_raw)
        if not tid or tid in seen:
            continue
        seen.add(tid)
        name2 = re.split(r"\s{2,}|；|;", name, maxsplit=1)[0].strip()
        leader = None
        lm = re.search(
            r"(?:负责人|课题\s*负责|主持)\s*[:：]\s*([^\s\n；;]{2,20})",
            name,
        )
        if lm:
            leader = lm.group(1).strip()
        topics.append(
            {
                "topic_index": int(tid) if tid.isdigit() else None,
                "topic_id": tid,
                "name": name2[:200] or None,
                "leader_name": leader,
                "confidence": "low",
            }
        )
    return topics


def heuristic_funds_by_topic_from_text(haystack: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    pat_m = (
        r"课题\s*([0-9一二三四五六七八九十]+)\D{0,50}?"
        r"(?:配套|自筹配套|配套经费|承诺配套)[^\d.万]{0,25}"
        r"([\d.，,]{1,14})\s*(?:万元|万)?"
    )
    pat_total = (
        r"(?:子课题|课题)\s*(\d+)\D{0,60}?总经费\s*[:：]?\s*"
        r"([\d.，,]{1,14})\s*(?:万元|万)?"
    )
    pat_guo = (
        r"(?:子课题|课题)\s*(\d+)\D{0,60}?"
        r"(?:国拨|中央财政|中央\s*财政)[^\d.]{0,12}"
        r"([\d.，,]{1,14})\s*(?:万元|万)?"
    )
    pat_zi = (
        r"(?:子课题|课题)\s*(\d+)\D{0,60}?"
        r"自筹(?:经费)?[^\d.]{0,16}"
        r"([\d.，,]{1,14})\s*(?:万元|万)?"
    )

    for pat in (pat_m, pat_total, pat_guo, pat_zi):
        for m in re.finditer(pat, haystack, re.MULTILINE):
            tid = _topic_key(m.group(1))
            if not tid:
                continue
            amt = _parse_float_wan(m.group(2))
            if amt is None:
                continue
            row: dict[str, Any] = {"topic_id": tid, "confidence": "low"}
            if pat is pat_m:
                row["matching_funds"] = amt
            elif pat is pat_total:
                row["total"] = amt
            elif pat is pat_guo:
                row["central_fiscal"] = amt
            else:
                row["self_raised"] = amt
            rows.append(row)

    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        tid = str(r.get("topic_id") or "")
        if not tid:
            continue
        if tid not in merged:
            merged[tid] = {"topic_id": tid, "confidence": "low"}
        for k in ("matching_funds", "total", "central_fiscal", "self_raised"):
            if r.get(k) is not None:
                merged[tid][k] = r[k]
    return list(merged.values())


def merge_topics_funds_into_extracted_dict(
    extracted: dict[str, Any], haystack_focus: str
) -> None:
    """原位合并：仅在不更强信息时补全 topics / funds.by_topic。"""
    if not haystack_focus or not haystack_focus.strip():
        return
    topics_new = heuristic_topics_from_text(haystack_focus)
    funds_new = heuristic_funds_by_topic_from_text(haystack_focus)

    topics_old = extracted.get("topics")
    if not isinstance(topics_old, list):
        topics_old = []
    if topics_new:
        keyed: dict[str, dict[str, Any]] = {}
        for t in topics_old:
            if isinstance(t, dict) and t.get("topic_id") is not None:
                keyed[str(t["topic_id"])] = dict(t)
        for t in topics_new:
            tid = str(t.get("topic_id") or "")
            if not tid:
                continue
            if tid not in keyed:
                keyed[tid] = dict(t)
            else:
                base = keyed[tid]
                for kk in ("name", "leader_name", "topic_index"):
                    if base.get(kk) is None and t.get(kk) is not None:
                        base[kk] = t[kk]
        extracted["topics"] = list(keyed.values())
        methods = extracted.get("extraction_methods")
        if isinstance(methods, list) and "heuristic_topics_focus_v1" not in methods:
            methods.append("heuristic_topics_focus_v1")

    funds = extracted.get("funds")
    if not isinstance(funds, dict):
        funds = {}
        extracted["funds"] = funds
    by_old = funds.get("by_topic")
    if not isinstance(by_old, list):
        by_old = []

    if not funds_new:
        return

    merged_rows: dict[str, dict[str, Any]] = {}
    for row in by_old:
        if isinstance(row, dict) and row.get("topic_id") is not None:
            merged_rows[str(row["topic_id"])] = dict(row)

    for row in funds_new:
        tid = str(row.get("topic_id") or "")
        if not tid:
            continue
        if tid not in merged_rows:
            merged_rows[tid] = dict(row)
        else:
            base = merged_rows[tid]
            for k in ("matching_funds", "total", "central_fiscal", "self_raised"):
                if base.get(k) is None and row.get(k) is not None:
                    base[k] = row[k]

    funds["by_topic"] = list(merged_rows.values())
    amb = funds.get("ambiguities")
    if isinstance(amb, list):
        tag = "分项经费补充：研究团队/经费段启发式抽取"
        if tag not in amb:
            amb.append(tag)
    methods = extracted.get("extraction_methods")
    if isinstance(methods, list) and "heuristic_funds_by_topic_focus_v1" not in methods:
        methods.append("heuristic_funds_by_topic_focus_v1")


def _normalize_person_name_key(name: str | None) -> str:
    """姓名比对：去空白。"""
    return re.sub(r"\s+", "", (name or "").strip())


def _merge_project_leader_from_table6_rows(
    profile: ExtractedApplicationProfile,
    pl6_rows: list[PersonRecord],
) -> None:
    """表 6 中「项目负责人」行不参与 topic/backbone/general 桶，但含投入月数 — 回填 project_leader。"""
    cur = profile.persons.project_leader
    if cur is None or not pl6_rows:
        return
    key = _normalize_person_name_key(cur.name)
    if not key:
        return
    best_months: int | None = None
    best_serial = cur.serial_number
    for r in pl6_rows:
        if _normalize_person_name_key(r.name) != key:
            continue
        if r.total_invested_months is not None:
            best_months = (
                r.total_invested_months
                if best_months is None
                else max(best_months, r.total_invested_months)
            )
        if best_serial is None and r.serial_number is not None:
            best_serial = r.serial_number
    updates: dict[str, Any] = {}
    if cur.total_invested_months is None and best_months is not None:
        updates["total_invested_months"] = best_months
    if cur.serial_number is None and best_serial is not None:
        updates["serial_number"] = best_serial
    if updates:
        profile.persons.project_leader = cur.model_copy(update=updates)


def _merge_only_nulls(
    primary: ExtractedApplicationProfile,
    fallback: ExtractedApplicationProfile,
) -> None:
    """把启发式结果**仅**填到 primary 中仍为空 / None 的字段；不覆盖权威表已有值。"""
    p_proj, f_proj = primary.project, fallback.project
    for fld in ("project_name", "application_project_type", "lead_organization"):
        if getattr(p_proj, fld) in (None, "") and getattr(f_proj, fld):
            setattr(p_proj, fld, getattr(f_proj, fld))
    if not p_proj.participating_units and f_proj.participating_units:
        p_proj.participating_units = list(f_proj.participating_units)

    if primary.persons.project_leader is None and fallback.persons.project_leader:
        primary.persons.project_leader = fallback.persons.project_leader
    if not primary.persons.topic_leaders and fallback.persons.topic_leaders:
        primary.persons.topic_leaders = list(fallback.persons.topic_leaders)
    if not primary.persons.backbone and fallback.persons.backbone:
        primary.persons.backbone = list(fallback.persons.backbone)
    if not primary.persons.general_participants and fallback.persons.general_participants:
        primary.persons.general_participants = list(fallback.persons.general_participants)

    if not primary.topics and fallback.topics:
        primary.topics = list(fallback.topics)

    if primary.funds.project is None and fallback.funds.project is not None:
        primary.funds.project = fallback.funds.project
    if not primary.funds.by_topic and fallback.funds.by_topic:
        primary.funds.by_topic = list(fallback.funds.by_topic)


def run_application_profile_extraction(
    *,
    page_texts: list[str],
    pdf_bytes: bytes | None,
    _section_page_index: dict[str, Any] | None = None,
    _settings: Settings | None = None,
) -> ExtractedApplicationProfile:
    """
    主抽取入口：基本信息表（pdfplumber，p3-7）= 权威源；启发式仅补未填字段；
    再用 pdfplumber 经费分项表对剩余空位兜底。
    """
    profile = ExtractedApplicationProfile(
        extraction_status="partial",
        extraction_methods=[],
    )
    spi = _section_page_index if isinstance(_section_page_index, dict) else None

    if pdf_bytes:
        try:
            parsed = parse_basic_info_table(pdf_bytes)
        except Exception:
            parsed = {}
        if parsed:
            apply_basic_info_to_profile(profile, parsed)

        tl, bb, gp, pl6, _hitp = extract_team_person_lists_from_pdf(pdf_bytes, spi)
        if tl:
            profile.persons.topic_leaders = tl
        if bb:
            profile.persons.backbone = bb
        if gp:
            profile.persons.general_participants = gp
        if pl6:
            _merge_project_leader_from_table6_rows(profile, pl6)
        if tl or bb or gp or pl6:
            if (
                isinstance(profile.extraction_methods, list)
                and "research_team_persons_table_v1" not in profile.extraction_methods
            ):
                profile.extraction_methods.append("research_team_persons_table_v1")

    heuristic_profile = extract_application_profile_heuristic(
        page_texts=page_texts, pdf_bytes=pdf_bytes
    )
    for m in heuristic_profile.extraction_methods:
        if m not in profile.extraction_methods:
            profile.extraction_methods.append(m)
    _merge_only_nulls(profile, heuristic_profile)

    if pdf_bytes:
        pt_blob = "\n".join(page_texts)[:300000] if page_texts else None
        enrich_funds_from_pdf_tables(
            profile,
            pdf_bytes,
            section_page_index=spi,
            page_text_blob=pt_blob,
        )

    has_signal = bool(
        profile.project.project_name
        or profile.project.lead_organization
        or profile.project.participating_units
        or profile.persons.project_leader
        or profile.persons.topic_leaders
        or profile.persons.backbone
        or profile.persons.general_participants
        or profile.topics
        or profile.funds.project
    )
    profile.extraction_status = "partial" if has_signal else "failed"
    return profile
