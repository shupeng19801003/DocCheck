"""SR-002 注册时间：基于申报档案 ``registration_date`` + 可选 **盖章营业执照扫描识别** 的程序化校验（0 文本 SR LLM）。

规则口径（与规则包 ``review_standard`` / ``specific_requirements`` 对齐）：
- 申报单位（牵头 + 全部参与）注册时间须早于配置的截止日期 ``deadline``
  （默认 2025-01-01，可由 ``FORMAL_REVIEW_SR002_REGISTRATION_DEADLINE`` 覆盖）。
- **高校、科研院所、事业单位（含事业型研究单位）、军队单位**不适用工商注册时间与截止日比对，
  本条对相关单位 **默认通过**（不读取 ``registration_date``）。

数据来源（优先级）：
- **企业类（非豁免）**：若在单位名称可匹配的营业执照扫描件上识别到 **红色公章**（``has_red_official_seal``），
  则 **优先** 采用视觉模型给出的 **成立日期**（``establishment_date``）与截止日比对；**不得**仅凭未盖章执照上的日期定案。
- 否则：沿用 ``extracted_application_profile`` 中 ``registration_date``（常为企查查 / 表格抽取）。
- ``business_license_scan_extractions`` JSON 载荷另附：统一社会信用代码、类型、营业期限、是否过期等（供归档与风险提示）。

三态：
- ``通过`` / ``不通过`` / ``疑似有问题``（豁免类型同上）。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from app.extract.business_license_vision import pick_license_record_for_unit_name
from app.programmatic_sr001 import _looks_pla_related_organization

Role = Literal["lead", "participant"]

DEFAULT_DEADLINE = "2025-01-01"

# 名称中含以下形态且含「公司」类后缀时，仍按企业做注册时间审查（高校校办企业等）
_ENTERPRISE_NAME_MARKERS: tuple[str, ...] = (
    "有限责任公司",
    "股份有限公司",
    "有限公司",
    "股份公司",
    "集团有限公司",
    "集团公司",
)


def _looks_like_enterprise_name(name: str) -> bool:
    return bool(name) and any(m in name for m in _ENTERPRISE_NAME_MARKERS)


def _sr002_exempt_registration_review(
    name: str,
    nature: str | None,
) -> tuple[bool, str]:
    """若需豁免注册时间审查，返回 (True, 说明)；否则 (False, "")。"""
    nm = (name or "").strip()
    nat = (nature or "").strip()
    if not nm:
        return False, ""

    if _looks_pla_related_organization(nm):
        return (
            True,
            "军队单位不适用工商注册时间与截止日比对，SR-002 本条默认通过。",
        )

    if "大专院校" in nat:
        return True, "单位为高校（单位性质含「大专院校」），SR-002 本条默认通过。"
    if "科研院所" in nat:
        return True, "单位为科研院所，SR-002 本条默认通过。"
    if "事业型研究单位" in nat or "事业型研究机构" in nat:
        return True, "单位为事业型研究单位/机构，SR-002 本条默认通过。"
    if "事业单位" in nat:
        return True, "单位为事业单位（单位性质），SR-002 本条默认通过。"

    if "大学" in nm and not _looks_like_enterprise_name(nm):
        return True, "高等院校（名称形态），SR-002 本条默认通过。"

    for token in ("科学研究院", "研究院", "研究所"):
        if token in nm and not _looks_like_enterprise_name(nm):
            return True, "研究院所（名称形态），SR-002 本条默认通过。"
    return False, ""


def _parse_iso_date(s: str | None) -> date | None:
    if not s or not isinstance(s, str):
        return None
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def _collect_units(profile: dict[str, Any]) -> list[tuple[Role, dict[str, Any]]]:
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    out: list[tuple[Role, dict[str, Any]]] = []
    lor = proj.get("lead_organization_record")
    if isinstance(lor, dict) and (lor.get("name") or "").strip():
        out.append(("lead", lor))
    else:
        lo = (proj.get("lead_organization") or "").strip()
        if lo:
            out.append(("lead", {"name": lo}))
    units = proj.get("participating_units")
    if isinstance(units, list):
        for u in units:
            if isinstance(u, dict) and (u.get("name") or "").strip():
                out.append(("participant", u))
    return out


def _rollup(
    parts: list[Literal["通过", "不通过", "疑似有问题"]],
) -> Literal["通过", "不通过", "疑似有问题", "未检"]:
    if not parts:
        return "未检"
    if "不通过" in parts:
        return "不通过"
    if "疑似有问题" in parts:
        return "疑似有问题"
    return "通过"


def _license_rows(bundle: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(bundle, dict):
        return []
    xs = bundle.get("extractions")
    if not isinstance(xs, list):
        return []
    return [x for x in xs if isinstance(x, dict)]


def _snapshot_license(lic: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "source_page",
        "company_name",
        "company_type",
        "unified_social_credit_code",
        "establishment_date",
        "operating_period_raw",
        "operating_period_end_date",
        "license_expired",
        "license_expiry_note",
        "has_red_official_seal",
        "is_business_license",
        "notes",
        "result_source",
    )
    return {k: lic.get(k) for k in keys}


def build_sr002_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    *,
    deadline: str = DEFAULT_DEADLINE,
    business_license_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成 SR-002 程序化审查块（可挂到 ``rule_code == SR-002`` 的条目 ``programmatic_sr002``）。"""
    deadline_date = _parse_iso_date(deadline) or _parse_iso_date(DEFAULT_DEADLINE)
    assert deadline_date is not None
    deadline_str = deadline_date.isoformat()

    profile = extracted_application_profile or {}
    units = _collect_units(profile)
    lic_extractions = _license_rows(business_license_bundle)

    check_standard = (
        f"申报单位（牵头与全部参与）注册时间须早于 {deadline_str}。"
    )

    if not units:
        return {
            "schema_version": "1.1.0",
            "check_standard": check_standard,
            "deadline": deadline_str,
            "overall_check_id": "CHK-SR002-OVERALL",
            "overall_review_result": "未检",
            "notes": "未抽取到牵头单位或参与单位名称，程序化项无法核验。",
            "checks": [
                {
                    "check_id": "CHK-SR002-REGISTRATION_BEFORE_CUTOFF",
                    "title": f"注册时间早于 {deadline_str}",
                    "review_result": "未检",
                    "rationale": "无单位信息。",
                    "per_unit": [],
                },
            ],
        }

    rows: list[dict[str, Any]] = []
    parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    for role, u in units:
        name = (u.get("name") or "").strip()
        role_label = "牵头单位" if role == "lead" else "参与单位"
        raw_date = u.get("registration_date")
        source_raw = u.get("registration_source")
        source_profile = (
            source_raw.strip() if isinstance(source_raw, str) and source_raw.strip() else None
        )
        nature = u.get("nature")
        nature_s = nature.strip() if isinstance(nature, str) else None

        lic_match = (
            pick_license_record_for_unit_name(name, lic_extractions)
            if lic_extractions
            else None
        )

        exempt, exempt_why = _sr002_exempt_registration_review(name, nature_s)
        if exempt:
            rr = "通过"
            why = exempt_why
            parts.append(rr)
            rows.append(
                {
                    "role": role,
                    "name": name,
                    "registration_source": source_profile,
                    "review_result": rr,
                    "rationale": why,
                    "registration_date": (
                        raw_date if isinstance(raw_date, str) and raw_date.strip() else None
                    ),
                    "effective_registration_source": None,
                    "registration_date_used_for_sr002": None,
                    "business_license_snapshot": (
                        _snapshot_license(lic_match) if lic_match else None
                    ),
                }
            )
            continue

        notes_bl: list[str] = []
        stamped_ok = False
        license_est: date | None = None
        if lic_match and lic_match.get("has_red_official_seal") is True:
            stamped_ok = True
            if lic_match.get("is_business_license") is False:
                stamped_ok = False
                notes_bl.append(
                    "匹配页视觉判定非典型营业执照版式，不采信执照成立日期。"
                )
            else:
                license_est = _parse_iso_date(
                    lic_match.get("establishment_date")
                    if isinstance(lic_match.get("establishment_date"), str)
                    else None
                )
                if license_est is None:
                    stamped_ok = False
                    notes_bl.append("执照含公章视图但成立日期不可解析，改依档案登记日期。")
        elif lic_match and lic_match.get("has_red_official_seal") is False:
            notes_bl.append(
                "匹配到执照扫描但未识别红色公章：不采信执照成立日期；"
                "改依表格/企查查登记日期。"
            )

        fallback_parsed = _parse_iso_date(raw_date if isinstance(raw_date, str) else None)

        if stamped_ok and license_est is not None:
            eff_parsed = license_est
            eff_source = "business_license_scan"
        else:
            eff_parsed = fallback_parsed
            eff_source = source_profile if fallback_parsed is not None else None
            if eff_parsed is not None and eff_source is None:
                eff_source = "profile"

        if lic_match and lic_match.get("license_expired") is True:
            notes_bl.append(
                str(lic_match.get("license_expiry_note") or "执照营业期限可能已届满（风险提示）。")
            )

        hint = "; ".join(notes_bl)

        if eff_parsed is None:
            rr = "疑似有问题"
            why_core = (
                f"{role_label}缺少可用的成立/注册日期：档案 registration_date={raw_date!r}；"
                "盖章营业执照路径不可用。"
            )
            why = why_core + (f" {hint}" if hint else "") + " 建议核对执照或开启企查查回填。"
        elif eff_parsed < deadline_date:
            rr = "通过"
            src_note = (
                "盖章营业执照识别（VL）"
                if eff_source == "business_license_scan"
                else (eff_source or "unknown")
            )
            pg = ""
            if eff_source == "business_license_scan" and lic_match and lic_match.get("source_page"):
                pg = f"；执照页码 {lic_match.get('source_page')}"
            why = (
                f"{role_label}成立/注册日期 {eff_parsed.isoformat()} 早于截止日期 {deadline_str}"
                f"（SR-002 采纳来源：{src_note}{pg}）。"
            )
            if hint:
                why = f"{why} {hint}"
        else:
            rr = "不通过"
            src_note = (
                "盖章营业执照识别（VL）"
                if eff_source == "business_license_scan"
                else (eff_source or "unknown")
            )
            pg = ""
            if eff_source == "business_license_scan" and lic_match and lic_match.get("source_page"):
                pg = f"；执照页码 {lic_match.get('source_page')}"
            why = (
                f"{role_label}成立/注册日期 {eff_parsed.isoformat()} 不早于截止日期 {deadline_str}"
                f"（采纳来源：{src_note}{pg}）。"
            )
            if hint:
                why = f"{why} {hint}"

        parts.append(rr)
        rows.append(
            {
                "role": role,
                "name": name,
                "registration_source": eff_source if eff_source else source_profile,
                "review_result": rr,
                "rationale": why,
                "registration_date": (
                    fallback_parsed.isoformat() if fallback_parsed else raw_date
                ),
                "effective_registration_source": eff_source,
                "registration_date_used_for_sr002": (
                    eff_parsed.isoformat() if eff_parsed else None
                ),
                "business_license_snapshot": (
                    _snapshot_license(lic_match) if lic_match else None
                ),
            }
        )

    overall = _rollup(parts)

    checks = [
        {
            "check_id": "CHK-SR002-REGISTRATION_BEFORE_CUTOFF",
            "title": f"注册时间早于 {deadline_str}",
            "review_result": overall,
            "rationale": (
                "比对成立/注册日期与截止日期：营业执照扫描加盖公章且可读成立日期时优先采纳 VL 识别；"
                "否则沿用档案及企查查。高校、科研院所、事业单位、军队单位默认不适用本条。"
            ),
            "per_unit": rows,
        },
    ]

    return {
        "schema_version": "1.1.0",
        "check_standard": check_standard,
        "deadline": deadline_str,
        "overall_check_id": "CHK-SR002-OVERALL",
        "overall_review_result": overall,
        "business_license_extractions_ref": (
            {"status": (business_license_bundle or {}).get("status")}
            if isinstance(business_license_bundle, dict)
            else None
        ),
        "notes": (
            "per_unit.effective_registration_source 标明 SR-002 采纳来源；"
            "执照全量条目见 completed.business_license_scan_extractions。"
        ),
        "checks": checks,
    }


def attach_sr002_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """将 SR-002 程序化块写入对应 item 顶层（conclusion/rationale/evidence/review_method/sub_checks）。"""
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-002", programmatic)
