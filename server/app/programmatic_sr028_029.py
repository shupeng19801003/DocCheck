"""SR-028 配套与国拨比例（程序化，0 LLM）。

**先识别项目类型**，再仅在「重大技术装备类 / 重大示范验证类」下核验比例：
- **重大技术装备类**：配套 ÷ 国拨 ≥ **5:1**
- **重大示范验证类**：配套 ÷ 国拨 ≥ **6:1**

其他类型（如战略前沿技术类）→ **不适用**，记 **通过**。类型无法识别 → **疑似有问题**。

课题累加、单位累加、证明材料见 **SR-029 / SR-030 / SR-031**。
"""

from __future__ import annotations

from typing import Any, Literal

from app.matching_funds import _project_total_self_raised
from app.programmatic_sr013 import TYPE_LABEL_ZH, _classify_project_type, ProjectType

_RATIO_MAJOR_EQUIPMENT = 5.0
_RATIO_MAJOR_DEMONSTRATION = 6.0


def _project_types_with_ratio() -> frozenset[ProjectType]:
    return frozenset({"major_equipment", "major_demonstration"})


def _min_ratio_for_type(type_tag: ProjectType) -> float:
    if type_tag == "major_equipment":
        return _RATIO_MAJOR_EQUIPMENT
    if type_tag == "major_demonstration":
        return _RATIO_MAJOR_DEMONSTRATION
    raise ValueError(f"no ratio rule for type {type_tag!r}")


def _central_fiscal_wan(ext: dict[str, Any]) -> float | None:
    funds = ext.get("funds") or {}
    proj = funds.get("project") if isinstance(funds.get("project"), dict) else {}
    v = proj.get("central_fiscal")
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ratio_title(min_ratio: float, type_label_zh: str) -> str:
    g = int(min_ratio) if min_ratio == int(min_ratio) else min_ratio
    return f"配套与国拨比例 ≥ {g}:1（{type_label_zh}）"


def _build_ratio_check(
    profile: dict[str, Any],
    *,
    min_ratio: float,
    type_label_zh: str,
) -> tuple[dict[str, Any], Literal["通过", "不通过", "疑似有问题"]]:
    central = _central_fiscal_wan(profile)
    m_total, _ = _project_total_self_raised(profile)
    ratio_val: float | None = None
    if central is None or central <= 0:
        chk_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        chk_why = "国拨经费（central_fiscal）缺失或为 0，无法核验配套比例。"
    elif m_total is None:
        chk_rr = "疑似有问题"
        chk_why = "项目级配套经费（matching_funds/self_raised）缺失，无法核验比例。"
    else:
        ratio_val = m_total / central
        if m_total + 1e-9 >= min_ratio * central:
            chk_rr = "通过"
            chk_why = (
                f"配套 {m_total} 万元 ÷ 国拨 {central} 万元 ≈ {ratio_val:.4f}，"
                f"满足不低于 {min_ratio:g}:1（{type_label_zh}）。"
            )
        else:
            chk_rr = "不通过"
            chk_why = (
                f"配套 {m_total} 万元 ÷ 国拨 {central} 万元 ≈ {ratio_val:.4f}，"
                f"低于 {min_ratio:g}:1（{type_label_zh}）。"
            )

    chk = {
        "check_id": "CHK-SR-028-RATIO_FOR_KIND",
        "title": _ratio_title(min_ratio, type_label_zh),
        "review_result": chk_rr,
        "rationale": chk_why,
        "matching_wan": m_total,
        "central_fiscal_wan": central,
        "ratio_matching_per_central": ratio_val,
        "required_min_ratio_n_to_1": min_ratio,
    }
    return chk, chk_rr


def build_sr028_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    matching_funds_consistency: dict[str, Any] | None,
    *,
    tolerance_wan: float,
) -> dict[str, Any]:
    del matching_funds_consistency  # 本条不依赖配套对账
    profile = extracted_application_profile or {}
    type_tag, hit_kw = _classify_project_type(profile)
    type_label = TYPE_LABEL_ZH.get(type_tag, type_tag)

    check_standard = (
        "重大技术装备类：配套÷国拨 ≥ 5:1；重大示范验证类：≥ 6:1；"
        "仅核验申报书抽取的国拨与项目级配套。"
    )
    base: dict[str, Any] = {
        "schema_version": "3.0.0",
        "rule_code": "SR-028",
        "check_standard": check_standard,
        "project_type": type_tag,
        "project_type_keyword_hit": hit_kw or None,
        "matching_tolerance_wan": tolerance_wan,
        "overall_check_id": "CHK-SR-028-OVERALL",
        "notes": "课题/单位累加与证明材料见 SR-029～SR-031。",
    }

    kind_check = {
        "check_id": "CHK-SR-028-PROJECT_KIND",
        "title": "项目类型识别",
        "review_result": "通过",
        "rationale": f"识别为「{type_label}」（关键词「{hit_kw or '—'}」）。",
    }

    if type_tag == "unknown":
        kind_unknown = {
            **kind_check,
            "review_result": "疑似有问题",
            "rationale": (
                "未能从申报书字段识别重大技术装备类或重大示范验证类，无法套用本条比例。"
            ),
        }
        return {
            **base,
            "overall_review_result": "疑似有问题",
            "checks": [kind_unknown],
        }

    if type_tag not in _project_types_with_ratio():
        cur = type_label
        return {
            **base,
            "overall_review_result": "通过",
            "checks": [
                {
                    **kind_check,
                    "rationale": f"识别为「{cur}」（关键词「{hit_kw}」）。",
                },
                {
                    "check_id": "CHK-SR-028-NA_SCOPE",
                    "title": "规则适用范围",
                    "review_result": "通过",
                    "rationale": (
                        "本条仅适用于重大技术装备类、重大示范验证类的配套与国拨比例；"
                        f"当前为「{cur}」，本条不适用。"
                    ),
                },
            ],
        }

    min_ratio = _min_ratio_for_type(type_tag)
    lbl = TYPE_LABEL_ZH[type_tag]
    ratio_chk, overall = _build_ratio_check(profile, min_ratio=min_ratio, type_label_zh=lbl)
    checks_out = [
        {
            **kind_check,
            "rationale": f"识别为「{lbl}」（关键词「{hit_kw}」），适用配套比例不低于 {min_ratio:g}:1。",
        },
        ratio_chk,
    ]
    return {**base, "overall_review_result": overall, "checks": checks_out}


def attach_sr028_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-028", programmatic)
