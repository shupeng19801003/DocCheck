"""将 LLM 增量合并进 `extracted_application_profile` 字典（由原 llm_enrich_profile 迁至此处）。"""

from __future__ import annotations

from typing import Any

from app.extract.numeric import (
    calc_age_from_birth,
    normalize_topic_id,
    parse_checkbox_choice,
    parse_iso_date_fragment,
)

_ALLOWED_PROJECT_TYPES = frozenset(
    {
        "重大共性关键技术",
        "应用示范",
        "重大基础前沿",
        "国际科技合作",
        "青年科学家项目",
        "创新人才类",
    }
)


def _float_maybe(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int_maybe(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _merge_optional(dst: dict[str, Any], src: dict[str, Any], keys: tuple[str, ...]) -> None:
    for k in keys:
        if k not in src or src[k] is None:
            continue
        if dst.get(k) not in (None, "", []):
            continue
        dst[k] = src[k]


def _person_from_partial(d: dict[str, Any]) -> dict[str, Any]:
    bd_raw = d.get("birth_date")
    if bd_raw is None and d.get("birth_ym") is not None:
        bd_raw = d.get("birth_ym")
    bd_iso: str | None = None
    if bd_raw is not None:
        bd_iso = parse_iso_date_fragment(str(bd_raw))
        if not bd_iso:
            s = str(bd_raw).strip()
            if len(s) >= 10 and s[4] == "-" and s[7] == "-":
                bd_iso = s[:10]
    age = (
        calc_age_from_birth(bd_iso)
        if bd_iso
        else _int_maybe(d.get("age"))
    )
    region = d.get("region")
    if region is None and d.get("is_foreigner") is False:
        region = "内地"
    sn_raw = d.get("serial_number")
    sn = _int_maybe(sn_raw) if sn_raw is not None else None
    return {
        "serial_number": sn,
        "name": d.get("name"),
        "organization": d.get("organization"),
        "age": age,
        "birth_date": bd_iso if bd_iso else bd_raw,
        "is_foreigner": d.get("is_foreigner"),
        "region": region,
        "role_in_topic": d.get("role_in_topic"),
        "degree": parse_checkbox_choice(d.get("degree")),
        "title": parse_checkbox_choice(d.get("title")),
        "nationality": d.get("nationality"),
        "total_invested_months": _int_maybe(d.get("total_invested_months")),
        "confidence": "low",
        "source_section_id": str(d.get("source_section_id") or "LLM_FOCUS"),
        "source_page": d.get("source_page"),
    }


def _merge_person_dict_inplace(dst: dict[str, Any] | None, inc: dict[str, Any]) -> dict[str, Any]:
    """补全项目负责人等单对象。"""
    base = dict(dst) if isinstance(dst, dict) else {}
    inc_p = _person_from_partial(inc)
    _merge_optional(
        base,
        inc_p,
        (
            "serial_number",
            "name",
            "organization",
            "age",
            "birth_date",
            "is_foreigner",
            "region",
            "role_in_topic",
            "degree",
            "title",
            "nationality",
            "total_invested_months",
        ),
    )
    base.setdefault("confidence", "low")
    base.setdefault("source_section_id", inc_p["source_section_id"])
    return base


def _merge_person_list(
    dst: list[Any], inc_rows: list[Any], *, cap: int = 500
) -> list[dict[str, Any]]:
    keyed: dict[str, dict[str, Any]] = {}
    for row in dst:
        if not isinstance(row, dict):
            continue
        pn = row.get("name")
        sk = _norm_person_key(str(pn) if pn else "")
        if sk:
            keyed[sk] = dict(row)

    for row in inc_rows:
        if not isinstance(row, dict):
            continue
        p = _person_from_partial(row)
        pn = p.get("name")
        sk = _norm_person_key(str(pn) if pn else "")
        if not sk:
            continue
        if sk not in keyed:
            keyed[sk] = p
        else:
            _merge_optional(
                keyed[sk],
                p,
                (
                    "serial_number",
                    "organization",
                    "age",
                    "birth_date",
                    "is_foreigner",
                    "region",
                    "role_in_topic",
                    "degree",
                    "title",
                    "nationality",
                    "total_invested_months",
                ),
            )
            if not keyed[sk].get("name") and pn:
                keyed[sk]["name"] = pn

    out = list(keyed.values())
    return out[:cap]


def _norm_person_key(name: str) -> str:
    return name.strip()


def apply_llm_increment_to_extracted(ext: dict[str, Any], inc: dict[str, Any]) -> None:
    """将 LLM 增量合并进 ext（原位）。"""
    inc_use = dict(inc)
    apt = inc_use.get("application_project_type")
    if apt is not None and str(apt).strip() not in _ALLOWED_PROJECT_TYPES:
        inc_use["application_project_type"] = None

    proj = ext.setdefault("project", {})
    if isinstance(proj, dict):
        _merge_optional(
            proj,
            inc_use,
            ("application_project_type", "lead_organization"),
        )
        pu = inc_use.get("participating_units")
        if isinstance(pu, list) and pu:
            cur = proj.get("participating_units")
            # 权威源（基本信息表）已经填了 OrganizationRecord 列表时，不允许 LLM 覆盖或追加
            cur_has_records = (
                isinstance(cur, list)
                and cur
                and isinstance(cur[0], dict)
                and (cur[0].get("name") or cur[0].get("nature") or cur[0].get("org_code"))
            )
            if not cur_has_records:
                names = [str(x).strip() for x in pu if str(x).strip()]
                proj["participating_units"] = [
                    {
                        "name": n,
                        "nature": None,
                        "org_code": None,
                        "location": None,
                        "address": None,
                        "postal_code": None,
                        "registration_date": None,
                        "registration_source": "unknown",
                        "source_page": None,
                        "confidence": "low",
                    }
                    for n in names
                ]

    persons = ext.setdefault("persons", {})
    if not isinstance(persons, dict):
        persons = {}
        ext["persons"] = persons

    pl = inc_use.get("project_leader")
    if isinstance(pl, dict) and pl:
        old_pl = persons.get("project_leader")
        persons["project_leader"] = _merge_person_dict_inplace(
            old_pl if isinstance(old_pl, dict) else None,
            pl,
        )

    for key in ("topic_leaders", "backbone", "general_participants"):
        rows = inc_use.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        old_l = persons.get(key)
        if not isinstance(old_l, list):
            old_l = []
        persons[key] = _merge_person_list(old_l, rows)

    topics = inc_use.get("topics")
    old_topics_have_high = isinstance(ext.get("topics"), list) and any(
        isinstance(t, dict) and str(t.get("confidence") or "").lower() == "high"
        for t in ext.get("topics") or []
    )
    if isinstance(topics, list) and topics and not old_topics_have_high:
        keyed: dict[str, dict[str, Any]] = {}
        old = ext.get("topics")
        if isinstance(old, list):
            for t in old:
                if isinstance(t, dict) and t.get("topic_id") is not None:
                    ntid = normalize_topic_id(t.get("topic_id"))
                    if ntid and ntid.isdigit():
                        keyed[ntid] = dict(t)
        for t in topics:
            if not isinstance(t, dict):
                continue
            tid = t.get("topic_id")
            if tid is None:
                continue
            ts = normalize_topic_id(tid)
            if not ts or not ts.isdigit():
                continue
            row = {
                "topic_id": ts,
                "topic_index": int(ts) if ts.isdigit() else None,
                "name": t.get("name"),
                "leader_name": t.get("leader_name"),
                "lead_organization": t.get("lead_organization"),
                "confidence": "low",
            }
            if ts not in keyed:
                keyed[ts] = row
            else:
                b = keyed[ts]
                for kk in ("name", "leader_name", "lead_organization", "topic_index"):
                    if b.get(kk) is None and row.get(kk) is not None:
                        b[kk] = row[kk]
        ext["topics"] = list(keyed.values())

    pf = inc_use.get("project_funds")
    if isinstance(pf, dict):
        funds = ext.setdefault("funds", {})
        if not isinstance(funds, dict):
            funds = {}
            ext["funds"] = funds
        fproj = funds.get("project")
        if not isinstance(fproj, dict):
            fproj = {"confidence": "low"}
            funds["project"] = fproj
        for src_k, dst_k in (
            ("total", "total"),
            ("central_fiscal", "central_fiscal"),
            ("self_raised", "self_raised"),
        ):
            v = _float_maybe(pf.get(src_k))
            if v is not None and fproj.get(dst_k) is None:
                fproj[dst_k] = v

    fbt = inc_use.get("funds_by_topic")
    funds_for_check = ext.get("funds") if isinstance(ext.get("funds"), dict) else {}
    by_topic_existing = funds_for_check.get("by_topic") if isinstance(funds_for_check, dict) else None
    by_topic_have_high = isinstance(by_topic_existing, list) and any(
        isinstance(r, dict) and str(r.get("confidence") or "").lower() == "high"
        for r in by_topic_existing or []
    )
    if isinstance(fbt, list) and fbt and not by_topic_have_high:
        funds = ext.setdefault("funds", {})
        if not isinstance(funds, dict):
            funds = {}
            ext["funds"] = funds
        keyed_rows: dict[str, dict[str, Any]] = {}
        by_old = funds.get("by_topic")
        if isinstance(by_old, list):
            for row in by_old:
                if isinstance(row, dict) and row.get("topic_id") is not None:
                    sk = normalize_topic_id(row.get("topic_id"))
                    if sk and sk.isdigit():
                        keyed_rows[sk] = dict(row)
        for row in fbt:
            if not isinstance(row, dict):
                continue
            tid = row.get("topic_id")
            if tid is None:
                continue
            sk = normalize_topic_id(tid)
            if not sk or not sk.isdigit():
                continue
            if sk not in keyed_rows:
                keyed_rows[sk] = {"topic_id": sk, "confidence": "low"}
            tgt = keyed_rows[sk]
            nm = row.get("name")
            if nm and not tgt.get("name"):
                tgt["name"] = nm
            for fk in ("total", "central_fiscal", "self_raised", "matching_funds"):
                v = _float_maybe(row.get(fk))
                if v is not None and tgt.get(fk) is None:
                    tgt[fk] = v
        funds["by_topic"] = list(keyed_rows.values())
