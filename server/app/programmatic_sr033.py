"""SR-033 承担年限（程序化，0 LLM）。

先 **项目类别**，再核对 ``duration_months`` 是否落在规定区间：
- 战略前沿技术类、重大技术装备类：**36–48** 月（3–4 年）
- 重大示范验证类：**48–60** 月（4–5 年）

申报书列出的第 2、3 点（合理性、与内容匹配、可完成性等）**不自动审查**。
"""

from __future__ import annotations

from typing import Any, Literal

from app.programmatic_sr013 import TYPE_LABEL_ZH, _classify_project_type

RR = Literal["通过", "不通过", "疑似有问题"]

_RANGE_MONTHS: dict[str, tuple[int, int]] = {
    "strategic_frontier": (36, 48),
    "major_equipment": (36, 48),
    "major_demonstration": (48, 60),
}


def _rollup2(a: RR, b: RR) -> RR:
    if "不通过" in (a, b):
        return "不通过"
    if "疑似有问题" in (a, b):
        return "疑似有问题"
    return "通过"


def build_sr033_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """承担年限：仅挂 ``rule_code == SR-033``。"""
    profile = extracted_application_profile or {}
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    dm_raw = proj.get("duration_months")
    duration_months: int | None = (
        int(dm_raw) if isinstance(dm_raw, (int, float)) and int(dm_raw) > 0 else None
    )

    type_tag, hit_kw = _classify_project_type(profile)

    base: dict[str, Any] = {
        "schema_version": "3.0.0",
        "rule_code": "SR-033",
        "check_standard": (
            "先识别项目类别，再按类别核对实施年限（月）；主观项不审。"
        ),
        "project_type": type_tag,
        "project_type_keyword_hit": hit_kw or None,
        "duration_months": duration_months,
        "overall_check_id": "CHK-SR033-OVERALL",
        "notes": (
            "仅程序化核对规定年限区间；「年限合理、与内容匹配」等不自动审。"
        ),
    }

    if type_tag == "unknown":
        chk_a: dict[str, Any] = {
            "check_id": "CHK-SR033-PROJECT_KIND",
            "title": "项目类别识别",
            "review_result": "疑似有问题",
            "rationale": (
                "未能从申报书字段识别为「战略前沿技术类 / 重大技术装备类 / 重大示范验证类」之一，"
                "无法选择对应年限区间。"
            ),
        }
        chk_b: dict[str, Any] = {
            "check_id": "CHK-SR033-DURATION_FOR_KIND",
            "title": "实施年限与类别要求",
            "review_result": "疑似有问题",
            "rationale": (
                "类别未定时不对 duration_months 做强判定；"
                + (
                    f"当前抽取 duration_months={duration_months}。"
                    if duration_months is not None
                    else "当前未抽取到 duration_months。"
                )
            ),
            "duration_months": duration_months,
            "allowed_months_min": None,
            "allowed_months_max": None,
        }
        return {
            **base,
            "overall_review_result": "疑似有问题",
            "checks": [chk_a, chk_b],
        }

    lo, hi = _RANGE_MONTHS[type_tag]
    label = TYPE_LABEL_ZH[type_tag]
    chk_a = {
        "check_id": "CHK-SR033-PROJECT_KIND",
        "title": "项目类别识别",
        "review_result": "通过",
        "rationale": (
            f"识别为「{label}」（关键词命中：「{hit_kw}」）；"
            f"适用年限区间为 {lo//12}–{hi//12} 年（{lo}–{hi} 个月）。"
        ),
        "classified_kind": type_tag,
    }

    if duration_months is None:
        rr: RR = "疑似有问题"
        why = (
            f"已识别为「{label}」，但 project.duration_months 缺失；"
            "请核对基本信息表中实施周期/月数抽取。"
        )
    elif lo <= duration_months <= hi:
        rr = "通过"
        why = (
            f"duration_months={duration_months} 个月，落在「{label}」要求的 "
            f"{lo}–{hi} 个月内。"
        )
    else:
        rr = "不通过"
        why = (
            f"duration_months={duration_months} 个月，不在「{label}」要求的 "
            f"{lo}–{hi} 个月（{lo//12}–{hi//12} 年）内。"
        )

    chk_b: dict[str, Any] = {
        "check_id": "CHK-SR033-DURATION_FOR_KIND",
        "title": "实施年限与类别要求",
        "review_result": rr,
        "rationale": why,
        "duration_months": duration_months,
        "allowed_months_min": lo,
        "allowed_months_max": hi,
        "classified_kind": type_tag,
    }

    overall = _rollup2("通过", rr)
    return {**base, "overall_review_result": overall, "checks": [chk_a, chk_b]}


def attach_sr033_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-033", programmatic)
