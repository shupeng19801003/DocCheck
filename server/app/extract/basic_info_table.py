"""
基本信息表（项目基本信息表）权威解析器。

用 pdfplumber 直接结构化解析「项目基本信息表」（基线 PDF 中位于 p3-p5），输出申报书的
**权威**字段：项目元信息、牵头单位 + 25 家参与单位（含单位性质 / 组织机构代码）、5 个
课题（含课题级经费三档）、项目负责人姓名 / 出生日期等。

调用方（orchestrator）应先调用本模块拿到权威 profile，然后再让 heuristic / LLM 填补
**仅缺失**的字段（如骨干 / 一般参与人员明细在研究团队页 p83+）。
"""

from __future__ import annotations

import io
import re
from typing import Any

from app.extract.models import (
    ExtractedApplicationProfile,
    FundsBlock,
    FundsByTopic,
    FundsProjectLevel,
    OrganizationRecord,
    PersonRecord,
    TopicRecord,
)
from app.extract.numeric import (
    calc_age_from_birth,
    normalize_topic_id,
    parse_checkbox_choice,
    parse_iso_date_fragment,
    parse_wan_amount,
)


_PROJECT_TYPE_CHECKBOX_MAP: tuple[tuple[str, str], ...] = (
    ("应用示范", "应用示范"),
    ("重大共性关键技术", "重大共性关键技术"),
    ("基础前沿", "重大基础前沿"),
    ("国际合作", "国际科技合作"),
    ("国际科技合作", "国际科技合作"),
    ("青年科学家", "青年科学家项目"),
    ("青年项目", "青年科学家项目"),
    ("创新人才", "创新人才类"),
)

#: 所属重点专项的 row label 候选（按出现频率排序）
_SPECIAL_PROGRAM_LABELS: tuple[str, ...] = (
    "所属重点专项", "所属专项", "重点专项名称", "专项名称",
    "所属重大专项", "所属类别",
)
#: 指南方向的 row label 候选
_GUIDE_DIRECTION_LABELS: tuple[str, ...] = (
    "指南方向", "指南任务方向", "指南任务", "申报指南方向", "指南条目",
)
#: cover/intro 文本兜底：匹配 「"X"重点专项"Y"指南」或 「『X』重点专项『Y』指南」
_RE_SPECIAL_GUIDE_NARRATIVE = re.compile(
    r"[“\"『「]\s*([^“”\"『」]{2,40}?)\s*[”\"』」]\s*重点专项\s*"
    r"[“\"『「]\s*([^“”\"『」]{4,80}?)\s*[”\"』」]\s*指南"
)

_NATURE_TOKENS: tuple[str, ...] = (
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
)

# 组织机构代码：8~20 位字母数字（去除空白后；USCC 实际为 18 位）
_ORG_CODE_RE = re.compile(r"^[0-9A-HJ-NP-Z]{8,20}$")
#: 用于在整行拼合文本中搜索（非锚定全串）：优先 18 位 USCC，否则 9–10 位旧组织机构代码
_ORG_CODE_USCC_SCAN = re.compile(r"(?<![0-9A-Z])([0-9A-HJ-NP-Z]{18})(?![0-9A-Z])")
_ORG_CODE_LEGACY_SCAN = re.compile(r"(?<![0-9A-Z])([0-9A-HJ-NP-Z]{9,10})(?![0-9A-Z])")
# 经费数字：≥ 1 位整数 + 可选小数
_AMOUNT_RE = re.compile(r"^\d{1,7}(?:\.\d{1,4})?$")


def _flatten(cell: Any) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", "", str(cell).replace("\n", "").replace("\r", ""))


def _flatten_keep_space(cell: Any) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", str(cell).replace("\n", " ")).strip()


_CN_RANGE = r"\u4e00-\u9fff\u3000-\u303f\uff00-\uffef"
_RE_CN_SPACE_CN = re.compile(rf"(?<=[{_CN_RANGE}])[ \t]+(?=[{_CN_RANGE}])")


def _strip_inner_cn_spaces(s: str | None) -> str | None:
    """去除中文字之间的多余空格（pdfplumber 把 cell 内换行→空格留下的污染）。

    保留 ASCII / 数字之间的空格，避免破坏「2018 07 — 2021 06」这类原文片段。
    """
    if not s:
        return s
    out = _RE_CN_SPACE_CN.sub("", s)
    return out.strip()


def _row_text(row: list[Any]) -> str:
    return "".join(_flatten(c) for c in row)


def _open_tables(pdf_bytes: bytes, pages_0based: list[int]) -> list[tuple[int, list[list[Any]]]]:
    out: list[tuple[int, list[list[Any]]]] = []
    try:
        import pdfplumber
    except ImportError:
        return out
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for i in pages_0based:
                if not (0 <= i < len(pdf.pages)):
                    continue
                for tbl in pdf.pages[i].extract_tables() or []:
                    if tbl:
                        out.append((i + 1, tbl))
    except Exception:
        return out
    return out


def _detect_project_type(text: str) -> str | None:
    """从「项目类型」单元格的勾选符识别（■ / ☑ / ✓ 等表示选中，□ 表示未选）。

    形如「□基础前沿□重大共性关键技术■应用示范研究□其他」中，每个 ■/□ 都标注它**后面**
    那一项的勾选状态，所以我们扫所有「■<chinese>+」段。
    """
    if not text:
        return None
    selected = re.findall(r"[■☑✓✔√]\s*([^□☐■☑✓✔√\s]+)", text)
    if not selected:
        return None
    joined = " ".join(s.strip() for s in selected)
    for needle, mapped in _PROJECT_TYPE_CHECKBOX_MAP:
        if needle in joined:
            return mapped
    return None


def _kv_after(row: list[Any], label: str) -> str | None:
    """在一行中找到含 label 的 cell，返回其后第一个非空 cell（去空白后）。"""
    n = len(row)
    for i, c in enumerate(row):
        if not c:
            continue
        if label in _flatten(c):
            for j in range(i + 1, n):
                v = _flatten_keep_space(row[j])
                if v:
                    return v
    return None


def _project_meta_from_p3(table: list[list[Any]], page_no: int) -> dict[str, Any]:
    """从 p3 大表里抽：项目名称 / 类型 / 经费需求 / 执行周期 / 牵头单位 / 项目负责人。"""
    meta: dict[str, Any] = {}
    for row in table:
        if not row:
            continue
        first = _flatten(row[0])
        rest = _flatten_keep_space(" ".join(_flatten_keep_space(c) for c in row[1:]))
        joined = _flatten(_row_text(row))
        # 单行 K-V（单 label 在 col 0，value 在 col 2）
        if first == "项目名称" and "project_name" not in meta:
            meta["project_name"] = _strip_inner_cn_spaces(rest.strip()) or None
        elif first == "项目类型" and "application_project_type" not in meta:
            t = _detect_project_type(joined)
            if t:
                meta["application_project_type"] = t
        elif first == "经费需求":
            tot = re.search(r"总需求\s*([\d.,，]+)", joined)
            cf = re.search(r"中央财政[^\d]*([\d.,，]+)", joined)
            if tot:
                meta["funds_total"] = parse_wan_amount(tot.group(1))
            if cf:
                meta["funds_central_fiscal"] = parse_wan_amount(cf.group(1))
        elif first == "执行周期":
            meta["execution_period"] = rest.strip() or None
            mm = re.search(r"共\s*(\d{1,3})\s*月", joined)
            if mm:
                meta["duration_months"] = int(mm.group(1))
        elif first == "推荐单位" or first.startswith("推荐"):
            v = _kv_after(row, "推荐单位") or rest
            if v:
                meta.setdefault("recommended_by", v.strip().split(" ")[0])
        # —— 所属（重点）专项 / 指南方向：label 命中即取后一非空 cell ——
        if "special_program" not in meta:
            for label in _SPECIAL_PROGRAM_LABELS:
                if label in joined:
                    v = _kv_after(row, label)
                    if v:
                        meta["special_program"] = _strip_inner_cn_spaces(v.strip())
                        break
        if "guide_direction" not in meta:
            for label in _GUIDE_DIRECTION_LABELS:
                if label in joined:
                    v = _kv_after(row, label)
                    if v:
                        meta["guide_direction"] = _strip_inner_cn_spaces(v.strip())
                        break

    # —— 兜底：cover 文本里通常有「"网络空间安全"重点专项"1.2 工业控制系统..."指南」叙述 ——
    if "special_program" not in meta or "guide_direction" not in meta:
        all_text = " ".join(_flatten_keep_space(c) for row in table for c in row)
        m = _RE_SPECIAL_GUIDE_NARRATIVE.search(all_text)
        if m:
            sp_g, gd_g = m.group(1).strip(), m.group(2).strip()
            if "special_program" not in meta and sp_g:
                meta["special_program"] = _strip_inner_cn_spaces(sp_g)
            if "guide_direction" not in meta and gd_g:
                meta["guide_direction"] = _strip_inner_cn_spaces(gd_g)

    # —— 项目申报单位 block：扫多行 ——
    lead_name = lead_nature = lead_addr = lead_loc = lead_code = lead_zip = None
    for row in table:
        if not row:
            continue
        if lead_name is None:
            lead_name = _kv_after(row, "单位名称")
        if lead_nature is None:
            lead_nature = _kv_after(row, "单位性质")
        if lead_loc is None:
            lead_loc = _kv_after(row, "单位所在地")
        if lead_code is None:
            v = _kv_after(row, "组织机构代码") or _kv_after(row, "统一社会信用代码")
            if v:
                cleaned = re.sub(r"\s+", "", v)
                if _ORG_CODE_RE.match(cleaned):
                    lead_code = cleaned
                else:
                    m = _ORG_CODE_USCC_SCAN.search(cleaned) or _ORG_CODE_LEGACY_SCAN.search(cleaned)
                    if m:
                        lead_code = m.group(1)
        if lead_addr is None:
            lead_addr = _kv_after(row, "通信地址")
        if lead_zip is None:
            lead_zip = _kv_after(row, "邮政编码")

    if lead_name and lead_nature in (None, "") and lead_nature == lead_name:
        # 防御：若 _kv_after 把同一 cell 当成两边
        lead_nature = None

    if lead_name:
        clean_lead = _strip_inner_cn_spaces(lead_name.strip()) or lead_name.strip()
        meta["lead_organization_record"] = OrganizationRecord(
            name=clean_lead,
            nature=_strip_inner_cn_spaces(lead_nature.strip()) if lead_nature else None,
            org_code=lead_code if lead_code else None,
            location=_strip_inner_cn_spaces(lead_loc.strip()) if lead_loc else None,
            address=_strip_inner_cn_spaces(lead_addr.strip()) if lead_addr else None,
            postal_code=lead_zip.strip() if lead_zip else None,
            source_page=page_no,
            confidence="high",
        )
        meta["lead_organization"] = clean_lead

    # —— 项目负责人：姓名 + 出生日期 + 所在单位 ——
    leader_name = None
    leader_birth = None
    leader_org = None
    leader_degree = None
    leader_title = None
    leader_nationality = None
    in_leader_block = False
    for row in table:
        if not row:
            continue
        head = _flatten(row[0])
        if "项目负责人" in head or "项目|负责|人" in head or "负责人" == head[:3]:
            in_leader_block = True
        elif head and "联系人" in head:
            in_leader_block = False
        if not in_leader_block:
            continue
        if leader_name is None:
            v = _kv_after(row, "姓 名") or _kv_after(row, "姓名")
            if v and 1 < len(v) <= 12:
                leader_name = v.strip()
        if leader_birth is None:
            v = _kv_after(row, "出生日期") or _kv_after(row, "出生年月")
            if v:
                leader_birth = parse_iso_date_fragment(v) or v.strip()
        if leader_org is None:
            v = _kv_after(row, "所在单位")
            if v:
                leader_org = v.strip()
        if leader_degree is None:
            v = _kv_after(row, "最高学位") or _kv_after(row, "学位")
            if v:
                leader_degree = v.strip()
        if leader_title is None:
            v = _kv_after(row, "职称") or _kv_after(row, "专业技术职务") or _kv_after(row, "专业技术职称")
            if v:
                leader_title = v.strip()
        if leader_nationality is None:
            v = _kv_after(row, "国籍")
            if v:
                leader_nationality = v.strip()

    if leader_name:
        age_v = calc_age_from_birth(leader_birth) if leader_birth else None
        clean_leader_org = _strip_inner_cn_spaces(leader_org) if leader_org else None
        meta["project_leader"] = PersonRecord(
            name=_strip_inner_cn_spaces(leader_name) or leader_name,
            organization=clean_leader_org
            or (_strip_inner_cn_spaces(leader_org.strip()) if leader_org else None),
            age=age_v,
            birth_date=leader_birth,
            is_foreigner=False,  # 基本信息表不列外籍时默认 False；国籍字段可覆盖语义
            region="内地",
            nationality=leader_nationality,
            degree=parse_checkbox_choice(leader_degree),
            title=parse_checkbox_choice(leader_title),
            confidence="high",
            source_page=page_no,
            source_section_id="COVER_AND_META",
        )

    return meta


def _topics_from_table(tables: list[tuple[int, list[list[Any]]]]) -> list[tuple[TopicRecord, FundsByTopic]]:
    """
    扫所有候选表，抓「分解」开头的连续 5 行（或更多）课题行。
    每行结构：[label?, '01', '课题名', '牵头单位', '负责人', '总经费', '', '专项经费']
    """
    out: list[tuple[TopicRecord, FundsByTopic]] = []
    seen_ids: set[str] = set()
    for page_no, tbl in tables:
        for row in tbl:
            if not row:
                continue
            # 行的第一个非空小整数 cell 即为课题序号（01, 02, ...）
            cells = [_flatten(c) for c in row]
            cells_kept = [_flatten_keep_space(c) for c in row]
            idx_pos = -1
            for i, c in enumerate(cells):
                if re.match(r"^0?[1-9]$", c) or re.match(r"^[1-5]$", c):
                    idx_pos = i
                    break
            if idx_pos < 0:
                continue
            tid_raw = cells[idx_pos]
            tid = normalize_topic_id(tid_raw)
            if not tid or not tid.isdigit() or tid in seen_ids:
                continue
            tail = cells_kept[idx_pos + 1 :]
            tail = [t for t in tail if t]
            if len(tail) < 4:
                continue
            # 必须长得像课题行：name 长度 ≥ 6 中文 / 牵头单位 ≥ 4 / 至少两个数值
            name = tail[0].strip()
            lead_org = tail[1].strip() if len(tail) > 1 else None
            leader = tail[2].strip() if len(tail) > 2 else None
            nums = [t for t in tail[3:] if _AMOUNT_RE.match(_flatten(t))]
            if len(name) < 4 or not lead_org or not leader or len(nums) < 2:
                continue
            total = parse_wan_amount(nums[0])
            central = parse_wan_amount(nums[1])
            seen_ids.add(tid)
            clean_name = _strip_inner_cn_spaces(name) or name
            clean_lead_org = _strip_inner_cn_spaces(lead_org) if lead_org else lead_org
            clean_leader = _strip_inner_cn_spaces(leader) if leader else leader
            t_rec = TopicRecord(
                topic_id=tid,
                topic_index=int(tid),
                name=clean_name,
                leader_name=clean_leader,
                lead_organization=clean_lead_org,
                confidence="high",
                source_page=page_no,
            )
            f_rec = FundsByTopic(
                topic_id=tid,
                name=clean_name,
                total=total,
                central_fiscal=central,
                self_raised=(round(total - central, 4) if total is not None and central is not None else None),
                confidence="high",
            )
            out.append((t_rec, f_rec))
    out.sort(key=lambda x: int(x[0].topic_id) if x[0].topic_id.isdigit() else 999)
    return out


def _participating_units_from_tables(
    tables: list[tuple[int, list[list[Any]]]]
) -> list[OrganizationRecord]:
    """
    扫所有候选表，从「参与单位」标题行后开始抓行；每行用启发式找 (name, nature, code) 三列。
    跨页（p4 → p5）合并。
    """
    out: list[OrganizationRecord] = []
    started = False
    seen_idx: set[int] = set()
    for page_no, tbl in tables:
        for row in tbl:
            if not row:
                continue
            txt = _row_text(row)
            if not started:
                if "参与单位" in txt and "单位名称" in txt:
                    started = True
                continue
            # 终止条件：汇总行
            if "任务（课题）数" in txt or "所有单位数" in txt:
                started = False
                continue
            cells = [_flatten_keep_space(c) for c in row]
            cells_compact = [_flatten(c) for c in row]
            # 找序号（1~99）
            idx_pos = -1
            for i, c in enumerate(cells_compact):
                if re.match(r"^\d{1,3}$", c):
                    n = int(c)
                    if 1 <= n <= 999 and n not in seen_idx:
                        idx_pos = i
                        break
            if idx_pos < 0:
                continue
            unit_idx = int(cells_compact[idx_pos])
            tail = cells[idx_pos + 1 :]
            tail_compact = cells_compact[idx_pos + 1 :]
            # name = 第一个长度 > 3 的 cell（且非性质 token）
            name = None
            nature = None
            code = None
            for v, vc in zip(tail, tail_compact):
                if not vc:
                    continue
                # 性质判定
                if nature is None:
                    matched_nature = next((nt for nt in _NATURE_TOKENS if nt in vc), None)
                    if matched_nature:
                        nature = matched_nature
                        continue
                # 组织机构代码：单元格全串严格匹配
                if code is None and _ORG_CODE_RE.match(vc):
                    code = vc
                    continue
                # 组织机构代码：单元格内嵌（前后允许中文/标点）
                if code is None:
                    m = _ORG_CODE_USCC_SCAN.search(vc) or _ORG_CODE_LEGACY_SCAN.search(vc)
                    if m:
                        code = m.group(1)
                        continue
                # name：第一个非性质、非代码、非数字的足够长的 cell
                if name is None and len(vc) >= 3 and not _AMOUNT_RE.match(vc):
                    name = v.strip()
                    continue
            # 兜底：若每格都没命中，再扫整行拼合串
            if code is None:
                joined = "".join(tail_compact)
                m = _ORG_CODE_USCC_SCAN.search(joined) or _ORG_CODE_LEGACY_SCAN.search(joined)
                if m:
                    code = m.group(1)
            if not name:
                continue
            seen_idx.add(unit_idx)
            out.append(
                OrganizationRecord(
                    name=_strip_inner_cn_spaces(name) or name,
                    nature=_strip_inner_cn_spaces(nature) if nature else nature,
                    org_code=code,
                    source_page=page_no,
                    confidence="high",
                )
            )
    out.sort(key=lambda r: r.source_page or 0)
    return out


def parse_basic_info_table(
    pdf_bytes: bytes,
    *,
    candidate_pages_0based: list[int] | None = None,
) -> dict[str, Any]:
    """
    入口：返回字典 {project, lead_org_record, project_leader, topics, funds_by_topic,
    funds_project_total/central, participating_units, source_pages}。
    `candidate_pages_0based` 为 None 时默认扫 p3-p7（0-based 2-6），覆盖基本信息表常见跨页范围。
    """
    if candidate_pages_0based is None:
        candidate_pages_0based = [2, 3, 4, 5, 6]
    tables = _open_tables(pdf_bytes, candidate_pages_0based)
    if not tables:
        return {}
    # 项目元 / 牵头单位 / 项目负责人：通常在第一张表（最大）
    meta_table = max(tables, key=lambda kv: len(kv[1]))
    meta = _project_meta_from_p3(meta_table[1], meta_table[0])
    topics_pairs = _topics_from_table(tables)
    units = _participating_units_from_tables(tables)
    return {
        **meta,
        "topics": [t for t, _ in topics_pairs],
        "funds_by_topic": [f for _, f in topics_pairs],
        "participating_units": units,
        "source_pages": sorted({p for p, _ in tables}),
    }


def apply_basic_info_to_profile(
    profile: ExtractedApplicationProfile,
    parsed: dict[str, Any],
) -> None:
    """把 parse_basic_info_table 的结果**权威性**写入 profile（原地）。"""
    if not parsed:
        return

    methods = list(profile.extraction_methods)
    if "basic_info_table_v1" not in methods:
        methods.append("basic_info_table_v1")
        profile.extraction_methods = methods

    # —— project block ——
    proj = profile.project
    if parsed.get("project_name"):
        proj.project_name = parsed["project_name"]
    if parsed.get("application_project_type"):
        proj.application_project_type = parsed["application_project_type"]
    if parsed.get("special_program"):
        proj.special_program = parsed["special_program"]
    if parsed.get("guide_direction"):
        proj.guide_direction = parsed["guide_direction"]
    if parsed.get("execution_period"):
        proj.execution_period = parsed["execution_period"]
    if parsed.get("duration_months") is not None:
        proj.duration_months = parsed["duration_months"]
    if parsed.get("recommended_by"):
        proj.recommended_by = parsed["recommended_by"]
    if parsed.get("lead_organization"):
        proj.lead_organization = parsed["lead_organization"]
    if parsed.get("lead_organization_record"):
        proj.lead_organization_record = parsed["lead_organization_record"]
    units: list[OrganizationRecord] = parsed.get("participating_units") or []
    if units:
        proj.participating_units = units

    # —— project leader ——
    pl = parsed.get("project_leader")
    if isinstance(pl, PersonRecord):
        # 已有的非空字段保留；表抽取的字段优先填空 + 覆盖 confidence=high
        cur = profile.persons.project_leader
        if cur is None:
            profile.persons.project_leader = pl
        else:
            for fld in (
                "name",
                "organization",
                "birth_date",
                "is_foreigner",
                "region",
                "age",
                "degree",
                "title",
                "nationality",
            ):
                v = getattr(pl, fld)
                if v not in (None, ""):
                    setattr(cur, fld, v)
            cur.confidence = "high"
            if cur.source_section_id is None:
                cur.source_section_id = "COVER_AND_META"

    # —— topics（覆盖：基本信息表是唯一权威源）——
    if parsed.get("topics"):
        profile.topics = list(parsed["topics"])

    # —— funds（项目级 + 课题级，覆盖）——
    f = profile.funds or FundsBlock()
    if parsed.get("funds_total") is not None or parsed.get("funds_central_fiscal") is not None:
        proj_lvl = f.project or FundsProjectLevel(confidence="high")
        if parsed.get("funds_total") is not None:
            proj_lvl.total = parsed["funds_total"]
        if parsed.get("funds_central_fiscal") is not None:
            proj_lvl.central_fiscal = parsed["funds_central_fiscal"]
        if (
            proj_lvl.total is not None
            and proj_lvl.central_fiscal is not None
            and proj_lvl.self_raised is None
        ):
            proj_lvl.self_raised = round(proj_lvl.total - proj_lvl.central_fiscal, 4)
        proj_lvl.confidence = "high"
        f.project = proj_lvl
    if parsed.get("funds_by_topic"):
        f.by_topic = list(parsed["funds_by_topic"])
    profile.funds = f
