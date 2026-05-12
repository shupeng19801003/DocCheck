"""
启发式抽取：正则 + 可选 pdfplumber 表单元格文本合并。
难块（人员表、分课题经费）仅返回空数组并留待 LLM structured output。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from app.extract.funds_table import collect_pdf_table_text
from app.extract.models import (
    ExtractedApplicationProfile,
    FundsBlock,
    FundsProjectLevel,
    OrganizationRecord,
    PersonRecord,
    PersonsBlock,
    ProjectBlock,
)
from app.extract.numeric import parse_iso_date_fragment, parse_wan_amount

if TYPE_CHECKING:
    pass


def _norm_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _first_match(patterns: list[str], text: str) -> str | None:
    for pat in patterns:
        m = re.search(pat, text, re.MULTILINE | re.DOTALL)
        if m:
            v = _norm_line(m.group(1))
            if len(v) >= 2:
                return v
    return None


def _split_unit_list(s: str) -> list[str]:
    parts = re.split(r"[；;、,，\n]+", s)
    return [p.strip() for p in parts if len(p.strip()) >= 2]


def _context_after_markers(text: str, markers: list[str], width: int = 1600) -> str:
    best = ""
    for mk in markers:
        i = text.find(mk)
        if i < 0:
            continue
        seg = text[i : i + width]
        if len(seg) > len(best):
            best = seg
    return best


def _parse_foreigner_flag(s: str) -> bool | None:
    s2 = _norm_line(s).lower()
    if not s2:
        return None
    if any(x in s2 for x in ("外籍", "外国籍", "非中国籍", "境外")):
        if any(x in s2 for x in ("否", "无", "不是")):
            return False
        return True
    if "中国" in s2 and ("籍" in s2 or "国籍" in s2):
        return False
    if re.match(r"^(是|否|有|无)$", s2):
        return s2 in ("是", "有")
    return None


def _fill_person_meta(ctx: str) -> tuple[str | None, int | None, str | None, bool | None]:
    org = _first_match(
        [
            r"(?:所在单位|工作单位|单位名称)\s*[:：]\s*([^\n\r]{2,120})",
        ],
        ctx,
    )
    age_i: int | None = None
    am = re.search(r"年龄\s*[:：]\s*(\d{1,3})", ctx)
    if am:
        try:
            age_i = int(am.group(1))
        except ValueError:
            age_i = None
    birth = _first_match(
        [
            r"(?:出生日期|出生年月)\s*[:：]\s*([^\n\r]{4,28})",
        ],
        ctx,
    )
    fr: bool | None = None
    fm = re.search(r"是否外籍\s*[:：]\s*([^\n\r]{1,12})", ctx)
    if fm:
        fr = _parse_foreigner_flag(fm.group(1))
    nat = _first_match([r"国籍\s*[:：]\s*([^\n\r]{1,40})"], ctx)
    if fr is None and nat:
        fr = _parse_foreigner_flag(nat)
    return org, age_i, birth, fr


def _topic_leader_persons_heuristic(haystack: str) -> list[PersonRecord]:
    out: list[PersonRecord] = []
    seen: set[str] = set()
    for pat in (
        r"课题\s*([0-9一二三四五六七八九十]{1,3})\s*(?:负责|主持)人\s*[:：]\s*([^\s\n；;,，]{2,32})",
        r"子课题\s*(\d+)\s*(?:负责|主持)人\s*[:：]\s*([^\s\n；;,，]{2,32})",
    ):
        for m in re.finditer(pat, haystack):
            name = _norm_line(m.group(2))
            if len(name) < 2 or name in seen:
                continue
            seen.add(name)
            ctx = _context_after_markers(haystack, [name, m.group(0)[:40]], 900)
            org, age_i, birth, fr = (
                _fill_person_meta(ctx) if ctx else (None, None, None, None)
            )
            bd = parse_iso_date_fragment(birth) if birth else None
            out.append(
                PersonRecord(
                    name=name,
                    organization=org,
                    age=age_i,
                    birth_date=bd or birth,
                    is_foreigner=fr,
                    confidence="low",
                    source_section_id="TASK_DIVISION_TEAM",
                )
            )
    return out[:30]


def extract_application_profile_heuristic(
    *,
    page_texts: list[str],
    pdf_bytes: bytes | None,
) -> ExtractedApplicationProfile:
    methods: list[str] = ["heuristic_regex_v1"]

    if not page_texts or not any(t.strip() for t in page_texts):
        return ExtractedApplicationProfile(
            extraction_status="failed",
            extraction_methods=methods,
            project=ProjectBlock(),
            persons=PersonsBlock(),
            funds=FundsBlock(
                ambiguities=["无可用 PDF 正文，未执行抽取"],
            ),
        )

    body = "\n".join(page_texts)
    extra = ""
    if pdf_bytes:
        extra = collect_pdf_table_text(pdf_bytes, max_pages=20)
        if extra:
            methods.append("pdfplumber_table_text_v1")
    haystack = body + "\n" + extra

    pname = _first_match(
        [
            r"项目名称\s*[:：]\s*([^\n\r]+?)(?:\n|$)",
            r"课题名称\s*[:：]\s*([^\n\r]+?)(?:\n|$)",
        ],
        haystack,
    )
    lead = _first_match(
        [
            r"牵头申报单位\s*[:：]\s*([^\n\r]+)",
            r"项目牵头单位\s*[:：]\s*([^\n\r]+)",
            r"牵头单位\s*[:：]\s*([^\n\r]+)",
            r"申报单位\s*[:：]\s*([^\n\r]+)",
        ],
        haystack,
    )
    ptype = _first_match(
        [
            r"申报项目类型\s*[:：]\s*([^\n\r]+)",
            r"项目类型\s*[:：]\s*([^\n\r]+)",
        ],
        haystack,
    )
    part_line = _first_match(
        [
            r"参与单位\s*[:：]\s*([^\n\r]+(?:\n[^\n:：]{0,2}[^\n\r]+)*)",
        ],
        haystack,
    )
    participating: list[str] = []
    if part_line:
        participating = _split_unit_list(part_line.replace("\n", " "))[:30]

    leader_name = _first_match(
        [
            r"项目负责人\s*[:：]\s*([^\n\r]{2,30})",
            r"负责人\s*[:：\s]*姓名\s*[:：]\s*([^\n\r]{2,30})",
        ],
        haystack,
    )
    if leader_name and re.match(r"^\d+\s*$", leader_name.strip()):
        leader_name = None

    topic_leaders = _topic_leader_persons_heuristic(haystack)

    project_leader: PersonRecord | None = None
    if leader_name:
        pl_ctx = _context_after_markers(
            haystack, ["项目负责人", "项目（课题）负责人", leader_name], 1800
        )
        org_l, age_l, birth_l, fr_l = (
            _fill_person_meta(pl_ctx) if pl_ctx else (None, None, None, None)
        )
        bd_l = parse_iso_date_fragment(birth_l) if birth_l else None
        project_leader = PersonRecord(
            name=leader_name,
            organization=org_l,
            age=age_l,
            birth_date=bd_l or birth_l,
            is_foreigner=fr_l,
            confidence="low",
            source_section_id="COVER_AND_META",
        )

    # 经费：弱匹配「总经费」「国拨」「自筹」等（仅项目级粗值）
    total_v = _first_match(
        [r"总经费\s*[:：]?\s*([\d\.,，]+\s*万?元?)", r"经费总额\s*[:：]?\s*([\d\.,，]+)"],
        haystack,
    )
    guo_v = _first_match(
        [
            r"(?:中央财政|国拨|中央\s*财政)\s*经费?\s*[:：]?\s*([\d\.,，]+)",
        ],
        haystack,
    )
    zi_v = _first_match(
        [r"自筹\s*经费?\s*[:：]?\s*([\d\.,，]+)", r"自筹\s*[:：]\s*([\d\.,，]+)"],
        haystack,
    )
    amb: list[str] = [
        "表格多列/扫描件/非标准模板时启发式可能漏项；可开启 LLM 补全或后续接 OCR。",
    ]
    fproj = FundsProjectLevel(confidence="low")
    if total_v:
        fproj.total = parse_wan_amount(total_v)
    if guo_v:
        fproj.central_fiscal = parse_wan_amount(guo_v)
    if zi_v:
        fproj.self_raised = parse_wan_amount(zi_v)
    if fproj.total is None and fproj.central_fiscal is None and fproj.self_raised is None:
        fproj = None
    else:
        amb.append("项目级经费来自启发式匹配，需人工核对单位与口径")

    # 状态：有关键组织字段即 partial；仅空为 failed（上层已处理无 PDF）
    has_signal = any(
        [
            pname,
            lead,
            ptype,
            participating,
            project_leader,
            topic_leaders,
            fproj is not None,
        ]
    )
    status: str = "partial" if has_signal else "failed"
    if not has_signal:
        amb.append("未命中常见关键词模式；可能模板差异或为扫描件")

    profile = ExtractedApplicationProfile(
        extraction_status=status,
        extraction_methods=methods,
        project=ProjectBlock(
            project_name=pname,
            application_project_type=ptype,
            lead_organization=lead,
            participating_units=[
                OrganizationRecord(name=s, confidence="low") for s in participating
            ],
        ),
        persons=PersonsBlock(
            project_leader=project_leader,
            topic_leaders=topic_leaders,
        ),
        topics=[],
        funds=FundsBlock(
            project=fproj,
            by_topic=[],
            ambiguities=amb,
            funds_note="万元口径为约定缺省；若以元为单位须在后续版本由模板或 OCR 校准",
        ),
    )
    return profile
