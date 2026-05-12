"""SR-001 主体资格：基于 ``extracted_application_profile`` 的程序化佐证（启发式，0 LLM）。

规则口径（与规则包 ``review_standard`` / ``specific_requirements`` 对齐）：
1. 具有独立法人资格 — 以统一社会信用代码 / **既往 9 位组织机构代码**（8 位本体码 + 1 位校验，末位可为 X）/
   单位性质 / 名称形态作弱证据；**军队系统单位**可按名称识别，不因缺码或占位码一律判疑；
2. 中国大陆境内注册的科研院所、高等学校和企业等 — 排除港澳台关键词 + 性质/名称是否落在允许集合；
3. 国家机关不得作为申报单位 — 牵头与参与单位名称命中强行政/司法/权力机关模式则判风险。

子项与总项均返回 ``review_result``（与 items 三态一致：通过 / 不通过 / 疑似有问题），
并带稳定 ``check_id`` 供前端或报表引用。
"""

from __future__ import annotations

import re
from typing import Any, Literal

Role = Literal["lead", "participant"]

# 与 basic_info_table._NATURE_TOKENS 对齐 + 常见扩展
_ELIGIBLE_NATURE_SUBSTR: frozenset[str] = frozenset(
    {
        "私营企业",
        "国有企业",
        "大专院校",
        "事业型研究单位",
        "事业型研究机构",
        "民营非企业",
        "外资企业",
        "中外合资",
        "集体企业",
        "科研院所",
    }
)

# 名称形态：通常具备登记主体资格（弱证据）
_NAME_ENTERPRISE_HINTS: tuple[str, ...] = (
    "有限责任公司",
    "股份有限公司",
    "有限公司",
    "股份公司",
    "集团公司",
    "集团有限公司",
)

_NAME_ACADEMIC_HINTS: tuple[str, ...] = (
    "大学",
    "学院",
    "科学研究院",
    "研究院",
    "研究所",
)

# 港澳台 / 境外弱信号（location 或名称）
_OVERSEAS_REGEX = re.compile(
    r"(香港|澳门|台湾|中国香港|中国台湾|中国澳门|Hong\s*Kong|Macao|Taiwan)",
    re.I,
)

# 强国家机关 / 党政机关 / 司法（命中且未明显被「大学/公司」消解时判不通过）
_GOV_BODY_REGEX = re.compile(
    r"(人民政府|人大常委会|人民代表大会常务委员会|人民政府办公厅|纪委监委|监察委员会"
    r"|人民法院|人民检察院|公安厅|财政厅|发展和改革委员会|发改委|科学技术厅|教育厅"
    r"|民政部|司法部|中央军委|街道办|街道办事处|乡镇政府|村民委员会|居民委员会)"
)

# 统一社会信用代码 18 位合法字符集（不含 I、O、S、V、Z）
_CREDIT_CODE_CHARS = frozenset("0123456789ABCDEFGHJKLMNPQRTUWXY")

# 2015 年前组织机构代码：8 位本体 + 1 位校验码（数字或字母 X）；例 332070267、79670031X
_LEGACY_ORG_CODE_RE = re.compile(r"^[0-9]{8}[0-9X]$")


def _unit_from_record(rec: dict[str, Any] | None, role: Role) -> dict[str, Any]:
    """展平为单位检查行。"""
    if not isinstance(rec, dict):
        rec = {}
    name = (rec.get("name") or "").strip()
    return {
        "role": role,
        "name": name,
        "nature": rec.get("nature"),
        "org_code": rec.get("org_code"),
        "location": rec.get("location"),
        "confidence": rec.get("confidence"),
        "source_page": rec.get("source_page"),
    }


def _collect_units(profile: dict[str, Any]) -> list[tuple[Role, dict[str, Any]]]:
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    out: list[tuple[Role, dict[str, Any]]] = []
    lor = proj.get("lead_organization_record")
    if isinstance(lor, dict) and (lor.get("name") or "").strip():
        out.append(("lead", _unit_from_record(lor, "lead")))
    else:
        lo = (proj.get("lead_organization") or "").strip()
        if lo:
            out.append(
                (
                    "lead",
                    {
                        "role": "lead",
                        "name": lo,
                        "nature": None,
                        "org_code": None,
                        "location": None,
                        "confidence": "low",
                        "source_page": None,
                    },
                )
            )
    units = proj.get("participating_units")
    if isinstance(units, list):
        for u in units:
            if isinstance(u, dict) and (u.get("name") or "").strip():
                out.append(("participant", _unit_from_record(u, "participant")))
    return out


def _has_valid_credit_code(org_code: str | None) -> bool:
    if not org_code or not isinstance(org_code, str):
        return False
    s = re.sub(r"[\s　]", "", org_code.strip().upper())
    return len(s) == 18 and all(c in _CREDIT_CODE_CHARS for c in s)


def _has_valid_legacy_org_code(org_code: str | None) -> bool:
    """9 位旧版组织机构代码（非 18 位统一码）；末位校验可为 X。"""
    if not org_code or not isinstance(org_code, str):
        return False
    s = re.sub(r"[\s　\-－]", "", org_code.strip().upper())
    if len(s) != 9:
        return False
    return bool(_LEGACY_ORG_CODE_RE.match(s))


def _org_code_accepted_for_legal_person(org_code: str | None) -> bool:
    """18 位统一社会信用代码或 9 位组织机构代码，满足其一即可作为登记主体形态的强佐证。"""
    return _has_valid_credit_code(org_code) or _has_valid_legacy_org_code(org_code)


def _looks_pla_related_organization(name: str) -> bool:
    """名称上可识别的军队序列单位（不适用一般工商主体的信用代码核验口径）。"""
    n = (name or "").strip()
    if not n:
        return False
    if "中国人民解放军" in n:
        return True
    if "中国人民武装警察部队" in n:
        return True
    return False


def _nature_eligible(nature: str | None) -> bool:
    if not nature:
        return False
    return any(t in nature for t in _ELIGIBLE_NATURE_SUBSTR)


def _name_academic_or_enterprise(name: str) -> bool:
    if not name:
        return False
    if any(h in name for h in _NAME_ENTERPRISE_HINTS):
        return True
    if any(h in name for h in _NAME_ACADEMIC_HINTS):
        return True
    return False


def _looks_government_organ_name(name: str) -> bool:
    if not name:
        return False
    # 学校/公司名中偶含「科技厅协作」等较少见，先要求强模式命中
    if _GOV_BODY_REGEX.search(name):
        # 避免「XX大学法学院」类：含大学且模式落在学院相关则放宽
        if "大学" in name and "学院" in name:
            return False
        if any(x in name for x in _NAME_ENTERPRISE_HINTS):
            return False
        return True
    return False


def _region_flagged(name: str, location: str | None) -> bool:
    blob = f"{name or ''} {location or ''}"
    return bool(_OVERSEAS_REGEX.search(blob))


def _rollup_local(
    parts: list[Literal["通过", "不通过", "疑似有问题"]],
) -> Literal["通过", "不通过", "疑似有问题", "未检"]:
    if not parts:
        return "未检"
    if "不通过" in parts:
        return "不通过"
    if "疑似有问题" in parts:
        return "疑似有问题"
    return "通过"


def build_sr001_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """生成 SR-001 程序化审查块（可挂到对应 ``items[]`` 条目的 ``programmatic_sr001``）。

    ``overall_review_result`` 为与子项同样的三态 + ``未检``（无可用单位名称时）。
    """
    profile = extracted_application_profile or {}
    units = _collect_units(profile)

    if not units:
        return {
            "schema_version": "1.0.0",
            "check_standard": (
                "项目牵头申报单位和参与单位应为中国大陆境内注册的科研院所、高等学校和企业等；"
                "国家机关不得作为申报单位。"
            ),
            "overall_check_id": "CHK-SR001-OVERALL",
            "overall_review_result": "未检",
            "notes": "未抽取到牵头单位或参与单位名称，程序化项无法核验。",
            "checks": [
                {
                    "check_id": "CHK-SR001-LEGAL_PERSON",
                    "title": "具有独立法人资格",
                    "review_result": "未检",
                    "rationale": "无单位信息。",
                    "per_unit": [],
                },
                {
                    "check_id": "CHK-SR001-MAINLAND_ELIGIBLE",
                    "title": "中国大陆境内注册的科研院所、高等学校和企业等",
                    "review_result": "未检",
                    "rationale": "无单位信息。",
                    "per_unit": [],
                },
                {
                    "check_id": "CHK-SR001-NO_STATE_ORGAN_APPLICANT",
                    "title": "国家机关不得作为申报单位",
                    "review_result": "未检",
                    "rationale": "无牵头单位名称。",
                    "per_unit": [],
                },
            ],
        }

    # --- 1) 独立法人（弱证据）---
    legal_rows: list[dict[str, Any]] = []
    legal_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    for role, u in units:
        name = u.get("name") or ""
        code_ok = _org_code_accepted_for_legal_person(u.get("org_code"))
        pla = _looks_pla_related_organization(name)
        nat_ok = _nature_eligible(u.get("nature"))
        name_ok = _name_academic_or_enterprise(name)
        if pla:
            rr = "通过"
            why = (
                "军队系统单位：可不按一般工商主体强制校验统一社会信用代码；"
                "常见无对外登记码、占位码或仅军队主管序列登记，请以对口管理要求与材料为准。"
            )
        elif code_ok:
            rr = "通过"
            why = (
                "存在统一社会信用代码或有效形态的 "
                "组织机构代码（18 位统一码或既往 9 位代码），推定为登记主体。"
            )
        elif nat_ok or name_ok:
            rr = "疑似有问题"
            why = (
                "有单位性质或名称形态佐证，但未抽取到可用的统一社会信用代码或既往 9 位组织机构代码，"
                "无法独立确证法人资格。"
            )
        else:
            rr = "疑似有问题"
            why = (
                "缺少统一社会信用代码/有效组织机构代码且性质/名称不足以推定法人资格。"
            )
        legal_parts.append(rr)
        legal_rows.append(
            {
                "role": role,
                "name": name,
                "review_result": rr,
                "rationale": why,
            }
        )
    legal_overall: Literal["通过", "不通过", "疑似有问题", "未检"] = _rollup_local(
        legal_parts
    )

    # --- 2) 大陆 + 允许类型 ---
    type_rows: list[dict[str, Any]] = []
    type_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    for role, u in units:
        name = u.get("name") or ""
        loc = u.get("location")
        nat = u.get("nature")
        if _region_flagged(name, loc if isinstance(loc, str) else None):
            rr = "不通过"
            why = "名称或所在地出现港澳台/境外相关表述。"
            type_parts.append(rr)
        elif _nature_eligible(nat):
            rr = "通过"
            why = f"单位性质「{nat}」落在允许的组织类型表述内。"
            type_parts.append(rr)
        elif _name_academic_or_enterprise(name):
            rr = "疑似有问题"
            why = "仅凭名称推断为高校/院所/企业类，建议与证照材料核对。"
            type_parts.append(rr)
        else:
            rr = "疑似有问题"
            why = "无法从抽取字段判断是否属于科研院所、高等学校或企业等允许类型。"
            type_parts.append(rr)
        type_rows.append(
            {
                "role": role,
                "name": name,
                "review_result": rr,
                "rationale": why,
            }
        )
    type_overall = _rollup_local(type_parts)

    # --- 3) 国家机关不得作为申报单位（牵头与参与单位均纳入判定）---
    organ_rows: list[dict[str, Any]] = []
    organ_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    for role, u in units:
        name = u.get("name") or ""
        role_label = "牵头单位" if role == "lead" else "参与单位"
        govt = _looks_government_organ_name(name)
        if govt:
            rr = "不通过"
            why = f"{role_label}名称高度疑似国家机关或党政机关/司法序列，形式上不符合「不得作为申报单位」。"
        elif not name.strip():
            rr = "疑似有问题"
            why = f"{role_label}名称为空。"
        else:
            rr = "通过"
            why = f"{role_label}名称未命中常见国家机关高风险模式。"
        organ_parts.append(rr)
        organ_rows.append(
            {
                "role": role,
                "name": name,
                "review_result": rr,
                "rationale": why,
            }
        )
    organ_overall = _rollup_local(organ_parts)

    checks = [
        {
            "check_id": "CHK-SR001-LEGAL_PERSON",
            "title": "具有独立法人资格",
            "review_result": legal_overall,
            "rationale": "基于统一社会信用代码与单位性质的启发式核验，非法律效力认定。",
            "per_unit": legal_rows,
        },
        {
            "check_id": "CHK-SR001-MAINLAND_ELIGIBLE",
            "title": "中国大陆境内注册的科研院所、高等学校和企业等",
            "review_result": type_overall,
            "rationale": "港澳台关键词 + 抽取「单位性质」与名称形态的联合判断。",
            "per_unit": type_rows,
        },
        {
            "check_id": "CHK-SR001-NO_STATE_ORGAN_APPLICANT",
            "title": "国家机关不得作为申报单位",
            "review_result": organ_overall,
            "rationale": "牵头单位与参与单位名称均与常见机关/司法序列模式比对，任一命中即不通过。",
            "per_unit": organ_rows,
        },
    ]

    overall_bits: list[Literal["通过", "不通过", "疑似有问题"]] = []
    for c in checks:
        cr = c["review_result"]
        if cr in ("通过", "不通过", "疑似有问题"):
            overall_bits.append(cr)
    overall: Literal["通过", "不通过", "疑似有问题", "未检"]
    if not overall_bits:
        overall = "未检"
    elif "不通过" in overall_bits:
        overall = "不通过"
    elif "疑似有问题" in overall_bits:
        overall = "疑似有问题"
    else:
        overall = "通过"

    return {
        "schema_version": "1.0.0",
        "check_standard": (
            "项目牵头申报单位和参与单位应为中国大陆境内注册的科研院所、高等学校和企业等；"
            "国家机关不得作为申报单位。"
        ),
        "overall_check_id": "CHK-SR001-OVERALL",
        "overall_review_result": overall,
        "notes": (
            "程序化结论为辅助信号，不排除 OCR/表格错列；最终以人工与证照材料为准。"
        ),
        "checks": checks,
    }


def attach_sr001_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """将 SR-001 程序化块写入对应 item 顶层（conclusion/rationale/evidence/review_method/sub_checks）。"""
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-001", programmatic)
