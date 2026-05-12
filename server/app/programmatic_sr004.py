"""SR-004 项目/课题负责人资质审查（程序化，0 LLM）。

规则口径（与规则包 ``review_standard`` / ``specific_requirements`` 对齐）：
1. 具有高级职称（含副高）或博士学位
2. 原则上不超过 60 周岁（``birth_date >= 1966-01-01``，可由配置覆盖）
3. 每年用于项目/课题的工作时间不少于 6 个月
   - ``total_invested_months`` 来自表 6「投入本项目全时工作时间」（整个执行周期总月数）
   - 年数 = ``project.duration_months / 12``
   - 月均 = ``total_invested_months / 年数`` ≥ ``min_months_per_year`` 即通过

人员范围：``persons.project_leader`` + ``persons.topic_leaders[]``。
项目负责人在表 6 中通常以「项目负责人」角色出现并落到 ``general_participants``，
本模块按 ``name`` 在 ``general_participants`` 内查表回填工时。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

Role = Literal["project_leader", "topic_leader"]

DEFAULT_BIRTH_FLOOR = "1966-01-01"
DEFAULT_MIN_MONTHS_PER_YEAR = 6.0

_SENIOR_TITLE_KEYWORDS: tuple[str, ...] = (
    "教授", "研究员", "正高", "副高",
    "高级工程师", "高工", "副教授", "副研究员",
    "教授级", "高级", "正研究员",
)
_DOCTORATE_KEYWORDS: tuple[str, ...] = ("博士",)


def _parse_iso_date(s: str | None) -> date | None:
    if not s or not isinstance(s, str):
        return None
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def _has_senior_title(title: str | None) -> bool:
    if not title:
        return False
    t = title.strip()
    if not t or t in {"无", "暂无", "/", "-", "—"}:
        return False
    return any(k in t for k in _SENIOR_TITLE_KEYWORDS)


def _has_doctorate(degree: str | None) -> bool:
    if not degree:
        return False
    return any(k in degree for k in _DOCTORATE_KEYWORDS)


def _lookup_invested_months_by_name(
    name: str | None,
    persons_block: dict[str, Any],
) -> int | None:
    """跨桶按 name 查 ``total_invested_months``：优先项目负责人 → 课题 → 骨干 → 一般。"""
    if not name:
        return None
    target = name.strip()
    if not target:
        return None
    for key in ("project_leader", "topic_leaders", "backbone", "general_participants"):
        v = persons_block.get(key)
        if v is None:
            continue
        candidates = v if isinstance(v, list) else [v]
        for p in candidates:
            if not isinstance(p, dict):
                continue
            if (p.get("name") or "").strip() != target:
                continue
            tim = p.get("total_invested_months")
            if isinstance(tim, int) and tim >= 0:
                return tim
    return None


def _collect_targets(
    profile: dict[str, Any],
) -> list[tuple[Role, dict[str, Any]]]:
    persons = profile.get("persons") if isinstance(profile.get("persons"), dict) else {}
    out: list[tuple[Role, dict[str, Any]]] = []
    pl = persons.get("project_leader")
    if isinstance(pl, dict) and (pl.get("name") or "").strip():
        out.append(("project_leader", pl))
    tls = persons.get("topic_leaders")
    if isinstance(tls, list):
        for t in tls:
            if isinstance(t, dict) and (t.get("name") or "").strip():
                out.append(("topic_leader", t))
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


def build_sr004_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    *,
    birth_date_floor: str = DEFAULT_BIRTH_FLOOR,
    min_months_per_year: float = DEFAULT_MIN_MONTHS_PER_YEAR,
) -> dict[str, Any]:
    """生成 SR-004 程序化审查块（可挂到 ``rule_code == SR-004`` 的条目 ``programmatic_sr004``）。"""
    floor = _parse_iso_date(birth_date_floor) or _parse_iso_date(DEFAULT_BIRTH_FLOOR)
    assert floor is not None
    floor_str = floor.isoformat()

    profile = extracted_application_profile or {}
    persons = profile.get("persons") if isinstance(profile.get("persons"), dict) else {}
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    duration_months_raw = proj.get("duration_months")
    duration_months: int | None = (
        int(duration_months_raw)
        if isinstance(duration_months_raw, int) and duration_months_raw > 0
        else None
    )

    targets = _collect_targets(profile)

    check_standard = (
        f"项目/课题负责人须：①高级职称（含副高）或博士学位；②出生日期 ≥ {floor_str}；"
        f"③年均投入 ≥ {min_months_per_year} 个月。"
    )

    if not targets:
        return {
            "schema_version": "1.0.0",
            "check_standard": check_standard,
            "birth_date_floor": floor_str,
            "min_months_per_year": min_months_per_year,
            "duration_months": duration_months,
            "overall_check_id": "CHK-SR004-OVERALL",
            "overall_review_result": "未检",
            "notes": "未抽取到项目负责人或课题负责人，程序化项无法核验。",
            "checks": [
                {
                    "check_id": "CHK-SR004-TITLE_OR_DOCTORATE",
                    "title": "高级职称或博士学位",
                    "review_result": "未检",
                    "rationale": "无人员信息。",
                    "per_person": [],
                },
                {
                    "check_id": "CHK-SR004-AGE_LIMIT",
                    "title": f"出生日期 ≥ {floor_str}",
                    "review_result": "未检",
                    "rationale": "无人员信息。",
                    "per_person": [],
                },
                {
                    "check_id": "CHK-SR004-WORKING_MONTHS",
                    "title": f"年均投入 ≥ {min_months_per_year} 个月",
                    "review_result": "未检",
                    "rationale": "无人员信息。",
                    "per_person": [],
                },
            ],
        }

    title_rows: list[dict[str, Any]] = []
    title_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    age_rows: list[dict[str, Any]] = []
    age_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []
    months_rows: list[dict[str, Any]] = []
    months_parts: list[Literal["通过", "不通过", "疑似有问题"]] = []

    for role, p in targets:
        name = (p.get("name") or "").strip()
        role_label = "项目负责人" if role == "project_leader" else "课题负责人"

        # --- 子项 1: 高级职称 / 博士学位 ---
        title = p.get("title") if isinstance(p.get("title"), str) else None
        degree = p.get("degree") if isinstance(p.get("degree"), str) else None
        senior = _has_senior_title(title)
        doctor = _has_doctorate(degree)
        if senior or doctor:
            t_rr: Literal["通过", "不通过", "疑似有问题"] = "通过"
            t_why = (
                f"{role_label}{name}：满足"
                + ("高级职称" if senior else "")
                + (" / " if senior and doctor else "")
                + ("博士学位" if doctor else "")
                + f"（title={title!r}, degree={degree!r}）。"
            )
        elif not (title or degree):
            t_rr = "疑似有问题"
            t_why = f"{role_label}{name}：未抽取到 title / degree 字段。"
        else:
            t_rr = "不通过"
            t_why = (
                f"{role_label}{name}：title={title!r}、degree={degree!r}，"
                "未识别到「高级职称（含副高）或博士学位」。"
            )
        title_parts.append(t_rr)
        title_rows.append(
            {
                "role": role,
                "name": name,
                "title": title,
                "degree": degree,
                "review_result": t_rr,
                "rationale": t_why,
            }
        )

        # --- 子项 2: 年龄（出生日期 ≥ floor）---
        bd_raw = p.get("birth_date") if isinstance(p.get("birth_date"), str) else None
        bd = _parse_iso_date(bd_raw)
        if bd is None and bd_raw:
            a_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
            a_why = (
                f"{role_label}{name}：出生日期原文 {bd_raw!r} 无法解析为 YYYY-MM-DD，"
                "建议人工核对身份证件。"
            )
        elif bd is None:
            a_rr = "疑似有问题"
            a_why = f"{role_label}{name}：未抽取到出生日期字段。"
        elif bd >= floor:
            a_rr = "通过"
            a_why = (
                f"{role_label}{name}：出生日期 {bd.isoformat()} ≥ 截止日期 {floor_str}。"
            )
        else:
            a_rr = "不通过"
            a_why = (
                f"{role_label}{name}：出生日期 {bd.isoformat()} 早于 {floor_str}，"
                "形式上超过 60 周岁。"
            )
        age_parts.append(a_rr)
        age_rows.append(
            {
                "role": role,
                "name": name,
                "birth_date": bd_raw,
                "review_result": a_rr,
                "rationale": a_why,
            }
        )

        # --- 子项 3: 年均投入月数 ---
        own_total = p.get("total_invested_months")
        total_months = (
            own_total
            if isinstance(own_total, int) and own_total >= 0
            else _lookup_invested_months_by_name(name, persons)
        )
        per_year: float | None = None
        if total_months is None:
            m_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
            m_why = (
                f"{role_label}{name}：未抽取到「投入本项目全时工作时间」"
                "（表 6 缺该列或无对应行）。"
            )
        elif duration_months is None:
            m_rr = "疑似有问题"
            m_why = (
                f"{role_label}{name}：项目执行周期 duration_months 缺失，"
                f"无法由总月数 {total_months} 推算年均。"
            )
        else:
            years = duration_months / 12.0
            if years <= 0:
                m_rr = "疑似有问题"
                m_why = (
                    f"{role_label}{name}：duration_months={duration_months} 异常，"
                    "无法计算年均。"
                )
            else:
                per_year = total_months / years
                if per_year >= min_months_per_year:
                    m_rr = "通过"
                    m_why = (
                        f"{role_label}{name}：总投入 {total_months} 月 / "
                        f"{years:g} 年 = 年均 {per_year:.2f} 月 ≥ {min_months_per_year}。"
                    )
                else:
                    m_rr = "不通过"
                    m_why = (
                        f"{role_label}{name}：总投入 {total_months} 月 / "
                        f"{years:g} 年 = 年均 {per_year:.2f} 月 < {min_months_per_year}。"
                    )
        months_parts.append(m_rr)
        months_rows.append(
            {
                "role": role,
                "name": name,
                "total_invested_months": total_months,
                "duration_months": duration_months,
                "per_year_months": round(per_year, 2) if per_year is not None else None,
                "review_result": m_rr,
                "rationale": m_why,
            }
        )

    title_overall = _rollup(title_parts)
    age_overall = _rollup(age_parts)
    months_overall = _rollup(months_parts)

    checks = [
        {
            "check_id": "CHK-SR004-TITLE_OR_DOCTORATE",
            "title": "高级职称（含副高）或博士学位",
            "review_result": title_overall,
            "rationale": "对每位负责人 title / degree 做关键词匹配（教授/研究员/副高/高工/博士 等）。",
            "per_person": title_rows,
        },
        {
            "check_id": "CHK-SR004-AGE_LIMIT",
            "title": f"出生日期 ≥ {floor_str}",
            "review_result": age_overall,
            "rationale": (
                "对每位负责人 birth_date 与截止出生日期做日期比较；"
                "解析失败计为「疑似有问题」并写明原文。"
            ),
            "per_person": age_rows,
        },
        {
            "check_id": "CHK-SR004-WORKING_MONTHS",
            "title": f"年均投入 ≥ {min_months_per_year} 个月",
            "review_result": months_overall,
            "rationale": (
                "总投入月数（表 6）÷ (duration_months / 12) = 年均月数；"
                "缺总月数或缺执行周期均计为「疑似有问题」。"
            ),
            "per_person": months_rows,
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
        "check_standard": check_standard,
        "birth_date_floor": floor_str,
        "min_months_per_year": min_months_per_year,
        "duration_months": duration_months,
        "overall_check_id": "CHK-SR004-OVERALL",
        "overall_review_result": overall,
        "notes": (
            "程序化结论为辅助信号，依赖 title / degree / birth_date / 表 6 工时字段抽取质量；"
            "原文需人工与证书材料终审。"
        ),
        "checks": checks,
    }


def attach_sr004_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """将 SR-004 程序化块写入对应 item 顶层（conclusion/rationale/evidence/review_method/sub_checks）。"""
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-004", programmatic)
