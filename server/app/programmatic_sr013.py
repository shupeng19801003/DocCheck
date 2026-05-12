"""SR-013 课题设置审查（程序化，0 LLM）— 拆成两条：课题数量 / 参与单位上限。

- **SR-013-001**：项目下设课题是否超过 5 个（除特殊说明外）。
- **SR-013-002**：先识别项目类型，再核验参与单位（含牵头）总数是否超过类型上限：
  - 战略前沿技术类：≤ 6
  - 重大技术装备类：≤ 10
  - 重大示范验证类（含「应用示范」等关键词）：≤ 15

类型映射：``application_project_type`` / ``special_program`` / ``guide_direction`` / ``project_name``
联合关键词识别。SR-013-002 若识别不出类型 → 本条「疑似有问题」，不参与单位数比对。
"""

from __future__ import annotations

from typing import Any, Literal

ProjectType = Literal[
    "strategic_frontier",
    "major_equipment",
    "major_demonstration",
    "unknown",
]

MAX_TOPICS = 5

PARTICIPANT_LIMIT_BY_TYPE: dict[str, int] = {
    "strategic_frontier": 6,
    "major_equipment": 10,
    "major_demonstration": 15,
}

TYPE_LABEL_ZH: dict[str, str] = {
    "strategic_frontier": "战略前沿技术类",
    "major_equipment": "重大技术装备类",
    "major_demonstration": "重大示范验证类",
}

# 关键词按优先级排列（先匹中即定档）
_TYPE_KEYWORDS: tuple[tuple[ProjectType, tuple[str, ...]], ...] = (
    ("strategic_frontier", ("战略前沿", "前沿技术")),
    ("major_equipment", ("重大技术装备", "装备研制")),
    ("major_demonstration", ("重大示范", "示范验证", "应用示范")),
)


def _classify_project_type(profile: dict[str, Any]) -> tuple[ProjectType, str]:
    """返回 (类型 tag, 命中关键词 / 来源说明)。"""
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    bag = " ".join(
        str(proj.get(k) or "")
        for k in ("application_project_type", "special_program", "guide_direction", "project_name")
    )
    for tag, kws in _TYPE_KEYWORDS:
        for kw in kws:
            if kw in bag:
                return tag, kw
    return "unknown", ""


def build_sr013_001_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """SR-013-001：课题数 ≤ 5。"""
    profile = extracted_application_profile or {}
    topics = profile.get("topics") if isinstance(profile.get("topics"), list) else []
    topic_count = len(topics)

    if topic_count == 0:
        t_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        t_why = "未抽取到任何课题（topics 为空）。"
    elif topic_count <= MAX_TOPICS:
        t_rr = "通过"
        t_why = f"课题数 {topic_count} ≤ {MAX_TOPICS}。"
    else:
        t_rr = "不通过"
        t_why = f"课题数 {topic_count} > {MAX_TOPICS}。"

    return {
        "schema_version": "1.1.0",
        "rule_code": "SR-013-001",
        "check_standard": f"除特殊说明外，项目下设课题不超过 {MAX_TOPICS} 个。",
        "topic_count": topic_count,
        "overall_check_id": "CHK-SR013-001-OVERALL",
        "overall_review_result": t_rr,
        "notes": "仅依据 topics 列表长度；特殊说明豁免需人工终裁。",
        "checks": [
            {
                "check_id": "CHK-SR013-001-TOPIC_COUNT",
                "title": f"课题数 ≤ {MAX_TOPICS}",
                "review_result": t_rr,
                "rationale": t_why,
                "topic_count": topic_count,
            }
        ],
    }


def build_sr013_002_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """SR-013-002：参与单位（含牵头）总数 vs 类型上限。"""
    profile = extracted_application_profile or {}
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    units = (
        proj.get("participating_units")
        if isinstance(proj.get("participating_units"), list)
        else []
    )
    unit_count = len(units)

    type_tag, hit_kw = _classify_project_type(profile)

    base: dict[str, Any] = {
        "schema_version": "1.1.0",
        "rule_code": "SR-013-002",
        "check_standard": (
            "参与单位（含项目牵头申报单位）总数：战略前沿技术类 ≤6；"
            "重大技术装备类 ≤10；重大示范验证类 ≤15。"
        ),
        "participant_count": unit_count,
        "project_type": type_tag,
        "project_type_keyword_hit": hit_kw or None,
        "overall_check_id": "CHK-SR013-002-OVERALL",
    }

    if type_tag == "unknown":
        return {
            **base,
            "participant_limit": None,
            "overall_review_result": "疑似有问题",
            "notes": (
                "未能从 application_project_type / special_program / guide_direction 等字段"
                "识别项目类型，无法套用参与单位上限。"
            ),
            "checks": [
                {
                    "check_id": "CHK-SR013-002-PARTICIPANT_COUNT",
                    "title": "参与单位总数 vs 类型上限",
                    "review_result": "未检",
                    "rationale": "项目类型未识别，无法确定上限。",
                    "participant_count": unit_count,
                    "limit": None,
                }
            ],
        }

    type_label = TYPE_LABEL_ZH[type_tag]
    limit = PARTICIPANT_LIMIT_BY_TYPE[type_tag]

    if unit_count == 0:
        u_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        u_why = "未抽取到参与单位列表（participating_units 为空）。"
    elif unit_count <= limit:
        u_rr = "通过"
        u_why = (
            f"参与单位（含牵头）{unit_count} 家 ≤ {type_label} 上限 {limit} 家"
            f"（命中关键词「{hit_kw}」）。"
        )
    else:
        u_rr = "不通过"
        u_why = (
            f"参与单位（含牵头）{unit_count} 家 > {type_label} 上限 {limit} 家"
            f"（命中关键词「{hit_kw}」）。"
        )

    return {
        **base,
        "participant_limit": limit,
        "overall_review_result": u_rr,
        "notes": (
            "依赖 participating_units 抽取与关键词类型识别；特殊口径请人工复核。"
        ),
        "checks": [
            {
                "check_id": "CHK-SR013-002-PARTICIPANT_COUNT",
                "title": f"参与单位（含牵头）总数 ≤ {limit}（{type_label}）",
                "review_result": u_rr,
                "rationale": u_why,
                "participant_count": unit_count,
                "limit": limit,
            }
        ],
    }


def attach_sr013_001_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(
        merged_items, "SR-013-001", programmatic
    )


def attach_sr013_002_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(
        merged_items, "SR-013-002", programmatic
    )
