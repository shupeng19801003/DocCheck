"""SR-029 / SR-030 / SR-031：配套对账子项（程序化，0 LLM）。

- **SR-029**：各课题配套资金累加 vs 项目总配套（``topics_sum_vs_total``）。
- **SR-030**：各单位配套累加 vs 总配套（文字描述 / 盖章承诺书，``narrative_sum_vs_total``、``commitments_sum_vs_total``）。
- **SR-031**：对 **`extracted.by_unit_from_narrative`** 中列出的、**实际承担配套经费** 的单位，检查是否在
  ``by_unit_from_commitments``（盖章自筹来源证明标题解析）中命中；非全部参与单位都需提供证明。

依赖 ``matching_funds_consistency``；未运行对账时多为 **疑似有问题**。
"""

from __future__ import annotations

from typing import Any, Literal

from app.matching_funds import (
    _normalize_unit_name,
    _project_total_self_raised,
    _topics_self_raised,
    _unit_keys_match,
)


def _funding_unit_names_from_narrative_extracted(
    ext_blob: dict[str, Any],
) -> tuple[list[str], dict[str, Any]]:
    """从 ``by_unit_from_narrative.units`` 得到承担配套的单位清单（去重）；无则 returned names 为空。"""
    meta: dict[str, Any] = {}
    nar = ext_blob.get("by_unit_from_narrative")
    if not isinstance(nar, dict):
        return [], {**meta, "reason": "no_narrative_block"}
    sp = nar.get("source_page")
    if isinstance(sp, int):
        meta["narrative_source_page"] = sp
    units = nar.get("units")
    if not isinstance(units, list) or not units:
        return [], {**meta, "reason": "no_narrative_units"}
    out: list[str] = []
    seen: set[str] = set()
    for u in units:
        if not isinstance(u, dict):
            continue
        raw = u.get("unit_name")
        if raw is None or not str(raw).strip():
            continue
        name = str(raw).strip()
        nk = _normalize_unit_name(name)
        if not nk or nk in seen:
            continue
        seen.add(nk)
        out.append(name)
    if not out:
        return [], {**meta, "reason": "no_narrative_units"}
    meta["narrative_funding_unit_count"] = len(out)
    return out, meta


def _verdict_to_rr(verdict: str | None) -> tuple[Literal["通过", "不通过", "疑似有问题"], str]:
    v = (verdict or "").strip().lower()
    if v == "ok":
        return "通过", "与项目级总配套一致（在容差内）。"
    if v == "mismatch":
        return "不通过", "累加与项目级总配套不一致（超出容差）。"
    return "疑似有问题", "缺少数据或该项跳过，无法核验。"


def _rollup(
    results: list[Literal["通过", "不通过", "疑似有问题"]],
) -> Literal["通过", "不通过", "疑似有问题"]:
    if "不通过" in results:
        return "不通过"
    if "疑似有问题" in results:
        return "疑似有问题"
    return "通过"


def build_sr029_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    matching_funds_consistency: dict[str, Any] | None,
) -> dict[str, Any]:
    """各课题配套之和 = 总配套。"""
    profile = extracted_application_profile or {}
    m_total, _ = _project_total_self_raised(profile)
    m_con = matching_funds_consistency if isinstance(matching_funds_consistency, dict) else None
    chk_block: dict[str, Any] = (
        m_con.get("checks") if m_con and isinstance(m_con.get("checks"), dict) else {}
    )

    base: dict[str, Any] = {
        "schema_version": "1.0.0",
        "rule_code": "SR-029",
        "check_standard": "各课题配套资金相加等于项目总配套经费。",
        "overall_check_id": "CHK-SR-029-OVERALL",
    }

    if not m_con or not chk_block:
        return {
            **base,
            "overall_review_result": "疑似有问题",
            "notes": "未运行配套对账或无 checks 结果。",
            "checks": [
                {
                    "check_id": "CHK-SR-029-TOPICS_SUM",
                    "title": "各课题配套之和 = 总配套",
                    "review_result": "疑似有问题",
                    "rationale": "配套对账未运行或无结果（请开启 FORMAL_REVIEW_ENABLE_MATCHING_FUNDS 并上传 PDF）。",
                }
            ],
        }

    t_check = chk_block.get("topics_sum_vs_total") if isinstance(chk_block, dict) else None
    if isinstance(t_check, dict):
        chk_rr, chk_why = _verdict_to_rr(str(t_check.get("verdict") or ""))
        if t_check.get("reason"):
            chk_why = str(t_check["reason"])
    else:
        chk_rr, chk_why = "疑似有问题", "配套对账缺少 topics_sum_vs_total 结果。"

    topics_rows = _topics_self_raised(profile)
    topic_sum = sum(
        float(x["amount_wan"])
        for x in topics_rows
        if x.get("amount_wan") is not None
    )
    chk = {
        "check_id": "CHK-SR-029-TOPICS_SUM",
        "title": "各课题配套之和 = 总配套",
        "review_result": chk_rr,
        "rationale": chk_why,
        "topics_sum_wan": topic_sum if topics_rows else None,
        "project_total_wan": m_total,
    }
    return {**base, "overall_review_result": chk_rr, "checks": [chk]}


def build_sr030_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    matching_funds_consistency: dict[str, Any] | None,
) -> dict[str, Any]:
    """各单位配套之和 = 总配套（文字/承诺书累加）。"""
    profile = extracted_application_profile or {}
    m_con = matching_funds_consistency if isinstance(matching_funds_consistency, dict) else None
    chk_block: dict[str, Any] = (
        m_con.get("checks") if m_con and isinstance(m_con.get("checks"), dict) else {}
    )

    base: dict[str, Any] = {
        "schema_version": "1.0.0",
        "rule_code": "SR-030",
        "check_standard": "各单位配套经费之和相加等于项目总配套经费。",
        "overall_check_id": "CHK-SR-030-OVERALL",
    }

    if not m_con or not chk_block:
        return {
            **base,
            "overall_review_result": "疑似有问题",
            "notes": "未运行配套对账。",
            "checks": [
                {
                    "check_id": "CHK-SR-030-UNITS_SUM",
                    "title": "各单位配套之和 = 总配套",
                    "review_result": "疑似有问题",
                    "rationale": "配套对账未运行或无结果。",
                }
            ],
        }

    nar = chk_block.get("narrative_sum_vs_total")
    com = chk_block.get("commitments_sum_vs_total")
    nar_v = nar.get("verdict") if isinstance(nar, dict) else None
    com_v = com.get("verdict") if isinstance(com, dict) else None

    r_list: list[Literal["通过", "不通过", "疑似有问题"]] = []
    parts: list[str] = []
    if isinstance(nar, dict) and nar_v and str(nar_v).lower() != "skipped":
        r1, w1 = _verdict_to_rr(str(nar_v))
        r_list.append(r1)
        parts.append(f"文字描述各家累加 vs 总数：{w1}")
    if isinstance(com, dict) and com_v and str(com_v).lower() != "skipped":
        r2, w2 = _verdict_to_rr(str(com_v))
        r_list.append(r2)
        parts.append(f"盖章承诺书各家累加 vs 总数：{w2}")

    if not r_list:
        chk_rr = "疑似有问题"
        chk_why = (
            "未发现可用的「文字描述」或「盖章承诺书」累加对账结果，无法核验各单位之和。"
        )
    else:
        chk_rr = _rollup(r_list)
        chk_why = "；".join(parts)

    chk = {
        "check_id": "CHK-SR-030-UNITS_SUM",
        "title": "各单位配套之和 = 总配套",
        "review_result": chk_rr,
        "rationale": chk_why,
        "narrative_verdict": nar_v,
        "commitments_verdict": com_v,
    }
    return {**base, "overall_review_result": chk_rr, "checks": [chk]}


def build_sr031_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    matching_funds_consistency: dict[str, Any] | None,
) -> dict[str, Any]:
    """文字描述所列配套单位：是否在盖章承诺书解析结果中命中。"""
    _ = extracted_application_profile  # 须核对单位名单以 by_unit_from_narrative 为准，不用申报书单位表
    m_con = matching_funds_consistency if isinstance(matching_funds_consistency, dict) else None

    base: dict[str, Any] = {
        "schema_version": "1.1.0",
        "rule_code": "SR-031",
        "check_standard": (
            "对「自筹经费来源」文字描述中列出的承担配套单位，核对是否均有盖章自筹来源证明解析命中。"
        ),
        "overall_check_id": "CHK-SR-031-OVERALL",
    }

    if not m_con:
        return {
            **base,
            "overall_review_result": "疑似有问题",
            "checks": [
                {
                    "check_id": "CHK-SR-031-UNIT_PROOFS",
                    "title": "配套经费证明材料（文字描述所列单位）",
                    "review_result": "疑似有问题",
                    "rationale": "配套对账未运行，无法核对承诺书解析结果。",
                }
            ],
        }

    ext_blob = m_con.get("extracted") if isinstance(m_con.get("extracted"), dict) else {}
    commits = ext_blob.get("by_unit_from_commitments")
    if not isinstance(commits, list):
        commits = []

    expected, nar_meta = _funding_unit_names_from_narrative_extracted(ext_blob)

    if not expected:
        chk_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        why_tail = "缺失或为空"
        if isinstance(nar_meta, dict) and nar_meta.get("reason") == "no_narrative_block":
            why_tail = "缺失"
        elif isinstance(nar_meta, dict) and nar_meta.get("reason") == "no_narrative_units":
            why_tail = "无各单位拆分明细"
        chk_why = (
            "未能从配套对账结果中的「自筹经费来源」文字描述（extracted.by_unit_from_narrative）"
            f"确定承担配套资金的单位名单（{why_tail}），无法自动核对证明材料。"
        )
        chk = {
            "check_id": "CHK-SR-031-UNIT_PROOFS",
            "title": "配套经费证明材料（文字描述所列单位）",
            "review_result": chk_rr,
            "rationale": chk_why,
            "expected_unit_names_from_narrative": [],
            "narrative_context": nar_meta,
            "parsed_commitments_count": len(commits),
        }
        return {**base, "overall_review_result": chk_rr, "checks": [chk]}

    if not commits:
        chk_rr = "不通过"
        chk_why = (
            "未发现可解析的盖章自筹经费来源证明页；"
            f"文字描述中列出的 {len(expected)} 家配套承担单位须各有对应证明材料。"
        )
    else:
        missing: list[str] = []
        for name in expected:
            hit = False
            for c in commits:
                if not isinstance(c, dict):
                    continue
                un = c.get("unit_name")
                if un and _unit_keys_match(name, str(un)):
                    hit = True
                    break
            if not hit:
                missing.append(name)
        if missing:
            chk_rr = "不通过"
            chk_why = (
                "以下在「自筹经费来源」文字描述中承担配套的单位，"
                f"未在承诺书标题解析结果中命中：{'、'.join(missing)}。"
            )
        else:
            chk_rr = "通过"
            chk_why = (
                f"文字描述所列 {len(expected)} 家配套承担单位均在配套承诺解析结果中命中"
                f"（共解析 {len(commits)} 条承诺书记录）。"
            )

    chk = {
        "check_id": "CHK-SR-031-UNIT_PROOFS",
        "title": "配套经费证明材料（文字描述所列单位）",
        "review_result": chk_rr,
        "rationale": chk_why,
        "expected_unit_names_from_narrative": expected,
        "narrative_context": nar_meta,
        "expected_units_count": len(expected),
        "parsed_commitments_count": len(commits),
    }
    return {**base, "overall_review_result": chk_rr, "checks": [chk]}


def attach_sr029_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-029", programmatic)


def attach_sr030_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-030", programmatic)


def attach_sr031_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-031", programmatic)
