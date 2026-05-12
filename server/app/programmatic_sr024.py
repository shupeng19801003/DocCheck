"""SR-024 申报材料必备组成内容——**程序化启发式**（0 LLM）。

规口径：是否包含 **研究目标及内容、进度安排、研究团队、预算表及编制说明** 等基本组成。

**优先**使用 ``section_page_index``（必选十块定位，见 ``app.sections.MANDATORY_BINDINGS`` /
``outline.locate_mandatory_blocks_and_outline``）中各块的 ``status`` / ``page_range``：
块状态为 ``located`` 或 ``ambiguous`` 时视为该板块在 PDF 中已检出。

若某块 **not_found** 或未提供 SPI，则 **回退** 到 ``extracted_application_profile`` + 全文关键词
（与初版一致）。

整体：四项均为 **通过** → 整体通过；否则 **疑似有问题**。
"""

from __future__ import annotations

import re
from typing import Any, Literal

RR = Literal["通过", "疑似有问题"]


def _haystack_from_pages(page_texts: list[str], max_chars: int = 400_000) -> str:
    blob = "\n".join(t or "" for t in page_texts)
    if len(blob) > max_chars:
        return blob[:max_chars]
    return blob


def _rollup4(results: list[RR]) -> RR:
    if any(r != "通过" for r in results):
        return "疑似有问题"
    return "通过"


def _blocks_list(spi: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not spi or not isinstance(spi.get("blocks"), list):
        return []
    return [b for b in spi["blocks"] if isinstance(b, dict)]


def _block_by_key(spi: dict[str, Any] | None, key: str) -> dict[str, Any] | None:
    for b in _blocks_list(spi):
        if str(b.get("key") or "") == key:
            return b
    return None


def _spi_block_located(block: dict[str, Any] | None) -> bool:
    if not block:
        return False
    st = str(block.get("status") or "")
    return st in ("located", "ambiguous")


def _spi_location_phrase(block: dict[str, Any]) -> str:
    pr_zh = block.get("page_range_zh")
    if isinstance(pr_zh, str) and pr_zh.strip():
        return pr_zh.strip()
    pr = block.get("page_range")
    if isinstance(pr, dict):
        try:
            s, e = int(pr["start"]), int(pr["end"])
            if s > 0 and e > 0:
                return f"第{s}–{e}页" if s != e else f"第{s}页"
        except (TypeError, ValueError, KeyError):
            pass
    pp = block.get("primary_page")
    try:
        if pp is not None and int(pp) > 0:
            return f"主峰约第{int(pp)}页"
    except (TypeError, ValueError):
        pass
    return "已检出区间/页（详见 section_page_index）"


def _merge_rr(spi_first: tuple[RR, str] | None, fallback: tuple[RR, str]) -> tuple[RR, str]:
    if spi_first is not None:
        return spi_first
    return fallback


# --- SPI-first checks（键与 MANDATORY_BINDINGS 一致）---


def _spi_goals_content(spi: dict[str, Any] | None) -> tuple[RR, str] | None:
    b = _block_by_key(spi, "research_goals_content")
    if _spi_block_located(b) and b is not None:
        lab = str(b.get("label_zh") or "研究目标及内容")
        loc = _spi_location_phrase(b)
        st = str(b.get("status") or "")
        conf = str(b.get("confidence") or "")
        tail = f"，confidence={conf}" if conf else ""
        return "通过", (
            f"必选块「{lab}」已在 section_page_index 定位（{loc}，status={st}{tail}）。"
        )
    return None


def _spi_schedule(spi: dict[str, Any] | None) -> tuple[RR, str] | None:
    b = _block_by_key(spi, "progress_schedule")
    if _spi_block_located(b) and b is not None:
        lab = str(b.get("label_zh") or "进度安排")
        loc = _spi_location_phrase(b)
        st = str(b.get("status") or "")
        return (
            "通过",
            f"必选块「{lab}」已在 section_page_index 定位（{loc}，status={st}）。",
        )
    return None


def _spi_team(spi: dict[str, Any] | None) -> tuple[RR, str] | None:
    b = _block_by_key(spi, "research_team")
    if _spi_block_located(b) and b is not None:
        lab = str(b.get("label_zh") or "研究团队")
        loc = _spi_location_phrase(b)
        st = str(b.get("status") or "")
        return (
            "通过",
            f"必选块「{lab}」已在 section_page_index 定位（{loc}，status={st}）。",
        )
    return None


def _spi_budget(spi: dict[str, Any] | None) -> tuple[RR, str] | None:
    """预算相关：财务报告 / 项目基本信息表（常含经费表）任一命中即可。"""
    for key, default_label in (
        ("financial_report", "财务报告"),
        ("project_basic_info", "项目基本信息表"),
    ):
        b = _block_by_key(spi, key)
        if _spi_block_located(b) and b is not None:
            lab = str(b.get("label_zh") or default_label)
            loc = _spi_location_phrase(b)
            st = str(b.get("status") or "")
            return (
                "通过",
                f"必选块「{lab}」已在 section_page_index 定位（{loc}，status={st}）；"
                f"可作为预算表/经费信息载体（key={key}）。",
            )
    return None


# --- 回退：抽取 + 全文关键词 ---


def _fallback_goals_and_content(profile: dict[str, Any], hs: str) -> tuple[RR, str]:
    topics = profile.get("topics") if isinstance(profile.get("topics"), list) else []
    if any(isinstance(t, dict) and str(t.get("name") or "").strip() for t in topics):
        n = sum(
            1
            for t in topics
            if isinstance(t, dict) and str(t.get("name") or "").strip()
        )
        return "通过", f"抽取到课题名称（共 {n} 个课题含名称）。"

    if topics and any(isinstance(t, dict) for t in topics):
        return "通过", "抽取到课题设置（topics 非空，可作研究内容结构的弱信号）。"

    kws = ("研究目标", "研究内容", "技术路线", "研究方案", "主要研究内容", "科学技术问题")
    hit = sum(1 for k in kws if k in hs)
    if ("研究目标" in hs and "研究内容" in hs) or hit >= 2:
        return "通过", f"正文命中研究目标/内容等相关用语（关键词命中数约 {hit}）。"

    if "研究内容" in hs or "研究目标" in hs:
        return "疑似有问题", "仅见零散用语；必选块未定位且抽取/关键词不足。"

    return "疑似有问题", "必选块「研究目标及内容」未定位，且抽取/正文无足够信号。"


def _fallback_schedule(profile: dict[str, Any], hs: str) -> tuple[RR, str]:
    proj = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    if proj.get("duration_months") or (
        proj.get("execution_period") and str(proj.get("execution_period")).strip()
    ):
        return "通过", "抽取到实施周期/执行周期（duration_months 或 execution_period）。"

    if re.search(r"进度.{0,24}(安排|计划|表)", hs) or "里程碑" in hs or "实施周期" in hs:
        return "通过", "正文命中进度安排/里程碑/实施周期等表述。"

    if "进度" in hs and ("计划" in hs or "安排" in hs):
        return "通过", "正文同时出现「进度」与「计划/安排」类表述。"

    return "疑似有问题", "必选块「进度安排」未定位，且抽取/正文无足够信号。"


def _fallback_team(profile: dict[str, Any], hs: str) -> tuple[RR, str]:
    persons = profile.get("persons") if isinstance(profile.get("persons"), dict) else {}
    pl = (
        persons.get("project_leader")
        if isinstance(persons.get("project_leader"), dict)
        else {}
    )
    if str(pl.get("name") or "").strip():
        return "通过", "抽取到项目负责人姓名。"

    for key in ("topic_leaders", "backbone", "general_participants"):
        lst = persons.get(key)
        if isinstance(lst, list) and len(lst) > 0:
            return "通过", f"抽取到人员名单（{key} 非空）。"

    team_kws = ("研究团队", "课题负责人", "研究人员", "项目团队", "课题设置")
    if any(k in hs for k in team_kws):
        return "通过", "正文命中团队/课题负责人等相关用语。"

    return "疑似有问题", "必选块「研究团队」未定位，且抽取/正文无足够信号。"


def _fallback_budget(profile: dict[str, Any], hs: str) -> tuple[RR, str]:
    funds = profile.get("funds") if isinstance(profile.get("funds"), dict) else {}
    proj = funds.get("project") if isinstance(funds.get("project"), dict) else {}
    for k in ("total", "central_fiscal", "self_raised", "matching_funds"):
        v = proj.get(k)
        if v is not None:
            try:
                float(v)
                return "通过", f"抽取到项目级经费字段（project.{k}）。"
            except (TypeError, ValueError):
                pass

    by_topic = funds.get("by_topic") if isinstance(funds.get("by_topic"), list) else []
    if by_topic:
        return "通过", "抽取到课题级经费表（funds.by_topic 非空）。"

    if "预算表" in hs or "经费预算" in hs or ("预算" in hs and "编制说明" in hs):
        return "通过", "正文命中预算表/经费预算/编制说明等相关用语。"

    if "预算" in hs and ("说明" in hs or "万元" in hs):
        return "通过", "正文出现预算/经费相关表述（含金额单位线索）。"

    return (
        "疑似有问题",
        "必选块「财务报告/项目基本信息表」未定位，且抽取/正文无足够经费信号。",
    )


def build_sr024_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
    page_texts: list[str],
    section_page_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """第三参 ``section_page_index``：pipeline 中旧版 SPI（含 ``blocks[].key/status/page_range``）。"""
    profile = extracted_application_profile or {}
    spi = section_page_index if isinstance(section_page_index, dict) else None
    hs = _haystack_from_pages(page_texts)

    if not hs.strip():
        return {
            "schema_version": "1.1.0",
            "rule_code": "SR-024",
            "check_standard": "申报材料基本组成：目标/内容、进度、团队、预算（SPI 优先 + 回退）。",
            "overall_review_result": "疑似有问题",
            "overall_check_id": "CHK-SR024-OVERALL",
            "notes": "无可用 PDF 正文；若仅有扫描图亦可能导致块定位与关键词均失效。",
            "section_page_index_schema": (
                str(spi.get("schema_version") or "") if spi else None
            ),
            "checks": [
                {
                    "check_id": "CHK-SR024-EMPTY_PDF",
                    "title": "正文可用性",
                    "review_result": "疑似有问题",
                    "rationale": "页文本为空或过短，无法结合 section_page_index 与关键词核验。",
                }
            ],
        }

    r1 = _merge_rr(_spi_goals_content(spi), _fallback_goals_and_content(profile, hs))
    r2 = _merge_rr(_spi_schedule(spi), _fallback_schedule(profile, hs))
    r3 = _merge_rr(_spi_team(spi), _fallback_team(profile, hs))
    r4 = _merge_rr(_spi_budget(spi), _fallback_budget(profile, hs))

    overall = _rollup4([r1[0], r2[0], r3[0], r4[0]])
    checks: list[dict[str, Any]] = [
        {
            "check_id": "CHK-SR024-GOALS_CONTENT",
            "title": "研究目标及内容",
            "review_result": r1[0],
            "rationale": r1[1],
            "section_page_index_key": "research_goals_content",
        },
        {
            "check_id": "CHK-SR024-SCHEDULE",
            "title": "进度安排",
            "review_result": r2[0],
            "rationale": r2[1],
            "section_page_index_key": "progress_schedule",
        },
        {
            "check_id": "CHK-SR024-TEAM",
            "title": "研究团队",
            "review_result": r3[0],
            "rationale": r3[1],
            "section_page_index_key": "research_team",
        },
        {
            "check_id": "CHK-SR024-BUDGET",
            "title": "预算表及编制说明",
            "review_result": r4[0],
            "rationale": r4[1],
            "section_page_index_keys": ("financial_report", "project_basic_info"),
        },
    ]

    return {
        "schema_version": "1.1.0",
        "rule_code": "SR-024",
        "check_standard": "申报材料基本组成（必选块定位优先，失败则回退抽取/关键词）。",
        "overall_review_result": overall,
        "overall_check_id": "CHK-SR024-OVERALL",
        "section_page_index_schema": str(spi.get("schema_version") or "") if spi else None,
        "notes": (
            "优先使用 section_page_index 必选十块；未定位时回退抽取与全文关键词。"
            "ambiguous 块仍视为已检出，建议人工复核。"
        ),
        "checks": checks,
    }


def attach_sr024_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-024", programmatic)
