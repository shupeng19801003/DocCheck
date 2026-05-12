"""研究团队「参加人员基本情况表」（表 6 等）结构化抽取 — 工作计划 F-4。"""

from __future__ import annotations

import io
import re
from typing import Any

from app.extract.models import PersonRecord
from app.extract.numeric import (
    calc_age_from_birth,
    parse_checkbox_choice,
    parse_iso_date_fragment,
)


def dedupe_persons_by_identity(rows: list[PersonRecord]) -> list[PersonRecord]:
    seen: set[tuple[str, str, str]] = set()
    out: list[PersonRecord] = []
    for p in rows:
        key = (
            str(p.name or ""),
            str(p.birth_date or ""),
            str(p.organization or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _cell_txt(cell: Any) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", str(cell).replace("\n", " ").replace("\r", "")).strip()


def _joined_row_cells(row: list[Any]) -> str:
    return "".join(_cell_txt(c) for c in row)


def _joined_row_no_ws(row: list[Any]) -> str:
    return re.sub(r"\s+", "", _joined_row_cells(row))


def _header_field_indices(headers: list[str]) -> dict[str, int]:
    """将表头格子文案映射到我们关心的列下标。

    每列至多匹配一个键；按 ``aliases`` 顺序优先（更具体的别名先出现）。
    """
    keys: dict[str, int] = {}
    used_cols: set[int] = set()
    aliases: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("serial_number", ("序号",)),
        ("name", ("姓名",)),
        ("gender", ("性别",)),
        ("birth_date", ("出生日期", "出生年月")),
        ("id_type", ("证件类型",)),
        ("id_number", ("证件号码", "证件编号")),
        ("title_zhicheng", ("专业技术职称", "职称")),
        ("duty", ("职务",)),
        ("degree", ("最高学位", "学位")),
        ("hours", ("全时工作时间", "投入本项目", "投入工时", "工时", "人月")),
        ("role_in_project", ("在项目中的角色",)),
        ("topic_assignment", ("所属任务", "所属课题")),
        ("salary_note", ("工资性收入",)),
        ("work_unit", ("工作单位",)),
        ("nationality", ("国籍",)),
        ("major", ("专业",)),
    )
    for i, h in enumerate(headers):
        hn = re.sub(r"\s+", "", h)
        if not hn or i in used_cols:
            continue
        for key, needles in aliases:
            if key in keys:
                continue
            if any(n in hn for n in needles):
                keys[key] = i
                used_cols.add(i)
                break
    return keys


def classify_role_bucket(role_raw: str) -> str:
    """按「在项目中的角色」归入 课题负责人 / 骨干 / 一般参与人 / **项目负责人（单独收集）**。

    返回 ``"skip"`` 时表示该行角色为「项目负责人」：不进入 ``topic_leaders/backbone/general``，
    由 ``parse_team_person_table`` 第五返回值单独交给编排器并入 ``project_leader``。
    """
    r = str(role_raw or "").strip().replace(" ", "")
    if not r:
        return "general"
    if r == "项目负责人":
        return "skip"
    if "课题负责人" in r or ("负责人" in r and "课题" in r):
        return "topic_leader"
    if "项目骨干" in r or ("骨干" in r and "行政" not in r):
        return "backbone"
    return "general"


def row_dict_from_table_row(
    row: list[Any],
    col_idx: dict[str, int],
    *,
    source_page: int | None,
) -> dict[str, Any]:
    """从一行表格单元提取原始字段字典。"""

    def pick(key: str) -> str | None:
        j = col_idx.get(key)
        if j is None or j >= len(row):
            return None
        t = _cell_txt(row[j]).strip()
        return t if t else None

    serial_raw = pick("serial_number")
    serial_int: int | None = None
    if serial_raw:
        m = re.search(r"(\d{1,4})", serial_raw)
        if m:
            try:
                serial_int = int(m.group(1))
            except ValueError:
                serial_int = None

    rd: dict[str, Any] = {
        "serial_number": serial_int,
        "name": pick("name"),
        "gender": pick("gender"),
        "birth_date_raw": pick("birth_date"),
        "id_type": pick("id_type"),
        "id_number_raw": pick("id_number"),
        "title_zhicheng": pick("title_zhicheng"),
        "duty": pick("duty"),
        "degree": pick("degree"),
        "major": pick("major"),
        "hours": pick("hours"),
        "role_in_project": pick("role_in_project"),
        "topic_assignment": pick("topic_assignment"),
        "work_unit": pick("work_unit"),
        "nationality": pick("nationality"),
        "source_page": source_page,
    }
    return rd


def _parse_invested_months(raw: str | None) -> int | None:
    """表 6「投入本项目全时工作时间」列 → 整数月数；无法解析返回 None。"""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    m = re.search(r"(\d{1,3})", s)
    if not m:
        return None
    try:
        v = int(m.group(1))
    except ValueError:
        return None
    if v < 0 or v > 600:
        return None
    return v


def _infer_region_foreign(
    id_type: str | None, nationality: str | None
) -> tuple[bool | None, str | None]:
    combo = str(nationality or "") + str(id_type or "")
    if not combo.strip():
        return None, None
    if any(x in combo for x in ("港澳",)):
        return True, "港澳"
    if any(x in combo for x in ("台湾", "臺")):
        return True, "台湾"
    if any(x in combo for x in ("外籍", "外国", "护照", "PASSPORT", "passport")):
        return True, "外籍"
    if any(x in combo for x in ("身份证",)):
        return False, "内地"
    return None, None


def build_person_record_from_row_dict(rd: dict[str, Any]) -> PersonRecord | None:
    nm = rd.get("name")
    if not isinstance(nm, str) or not nm.strip():
        return None
    bd_raw = rd.get("birth_date_raw")
    bd = parse_iso_date_fragment(str(bd_raw)) if bd_raw else None
    is_foreign, region = _infer_region_foreign(rd.get("id_type"), rd.get("nationality"))
    pg = rd.get("source_page")
    title_z = parse_checkbox_choice(rd.get("title_zhicheng"))
    pr = PersonRecord(
        serial_number=rd.get("serial_number")
        if isinstance(rd.get("serial_number"), int)
        else None,
        name=nm.strip(),
        organization=str(rd["work_unit"]).strip()
        if isinstance(rd.get("work_unit"), str) and rd["work_unit"].strip()
        else None,
        birth_date=bd,
        age=(calc_age_from_birth(bd) if bd else None),
        is_foreigner=is_foreign if is_foreign is not None else None,
        region=region if region in ("内地", "港澳", "台湾", "外籍") else None,
        role_in_topic=rd.get("role_in_project"),
        nationality=str(rd["nationality"]).strip()
        if isinstance(rd.get("nationality"), str) and rd["nationality"].strip()
        else None,
        degree=parse_checkbox_choice(rd.get("degree")),
        title=title_z,
        total_invested_months=_parse_invested_months(rd.get("hours")),
        confidence="high",
        source_page=int(pg)
        if isinstance(pg, int) or (isinstance(pg, str) and str(pg).isdigit())
        else None,
        source_section_id="PERSON_BASIC_TABLE_V1",
    )
    return pr


def parse_team_person_table(
    rows: list[list[Any]],
    *,
    source_page: int | None,
    initial_col_idx: dict[str, int] | None = None,
) -> tuple[
    list[PersonRecord],
    list[PersonRecord],
    list[PersonRecord],
    dict[str, int],
    list[PersonRecord],
]:
    """从 pdfplumber 二维行列表解析三支人员列表。

    支持多页延续：调用方可传入上一页解析后的 ``col_idx``；本次未自带表头但 ``initial_col_idx``
    可用时，按其继续抽数据行。返回末尾包含本表使用的最终 ``col_idx``，便于继续传递。

    第五项 ``project_leader_rows``：「在项目中的角色」为项目负责人时单独收集（仍可解析工时月数），
    供编排器并入 ``persons.project_leader``，避免与其它桶重复。
    """
    topic_leaders: list[PersonRecord] = []
    backbone: list[PersonRecord] = []
    general: list[PersonRecord] = []
    project_leader_rows: list[PersonRecord] = []
    col_idx: dict[str, int] = dict(initial_col_idx or {})

    i = 0
    while i < len(rows):
        r = rows[i]
        cells = [_cell_txt(c) for c in r]
        joined = _joined_row_no_ws(r)
        if "姓名" in joined and "在项目中的角色" in joined:
            col_idx = _header_field_indices(cells)
            i += 1
            continue
        if col_idx.get("name") is not None and col_idx.get(
            "role_in_project"
        ) is not None:
            rd_raw = row_dict_from_table_row(r, col_idx, source_page=source_page)
            pr = build_person_record_from_row_dict(rd_raw)
            role_text = rd_raw.get("role_in_project") or ""
            bucket = classify_role_bucket(str(role_text))
            if pr is None:
                pass
            elif bucket == "skip":
                project_leader_rows.append(pr)
            elif bucket == "topic_leader":
                topic_leaders.append(pr)
            elif bucket == "backbone":
                backbone.append(pr)
            else:
                general.append(pr)
        i += 1

    return topic_leaders, backbone, general, col_idx, project_leader_rows


#: 研究团队板块表格扫描的向前/向后窗口（页）。表 6 在大型多课题项目中常跨 20+ 页。
_RESEARCH_TEAM_PAGE_LOOKAHEAD = 40
_RESEARCH_TEAM_PAGE_LOOKBEHIND = 3


def _pages_0based_for_research_team(section_page_index: dict[str, Any] | None) -> list[int]:
    """研究团队 / 表 6 候选页（0-based）。

    SPI 给出的 `research_team` 通常仅是「研究团队」标题所在页（start==end），实际表 6
    可向后跨数十页。这里宽松向后扩窗，避免漏抽。后续多页表的延续逻辑由调用方处理。
    """
    fallback = list(range(75, 200))
    if not isinstance(section_page_index, dict):
        return fallback
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return fallback
    for b in blocks:
        if not isinstance(b, dict) or b.get("key") != "research_team":
            continue
        prng = b.get("page_range")
        if isinstance(prng, dict):
            try:
                s = int(prng["start"]) - 1
                e = int(prng["end"]) - 1
                lo = max(0, s - _RESEARCH_TEAM_PAGE_LOOKBEHIND)
                hi = e + _RESEARCH_TEAM_PAGE_LOOKAHEAD + 1
                return list(range(lo, hi))
            except (TypeError, KeyError, ValueError):
                pass
        pp = b.get("primary_page")
        try:
            p0 = int(pp) - 1
            lo = max(0, p0 - _RESEARCH_TEAM_PAGE_LOOKBEHIND)
            hi = p0 + _RESEARCH_TEAM_PAGE_LOOKAHEAD + 1
            return list(range(lo, hi))
        except (TypeError, ValueError):
            break
    return fallback


def _table_has_staff_header(tbl: list[list[Any]]) -> bool:
    for probe in tbl[:8]:
        jn = _joined_row_no_ws(probe)
        if "姓名" in jn and "在项目中的角色" in jn:
            return True
    return False


def extract_team_person_lists_from_pdf(
    pdf_bytes: bytes,
    section_page_index: dict[str, Any] | None = None,
) -> tuple[list[PersonRecord], list[PersonRecord], list[PersonRecord], list[PersonRecord], list[int]]:
    """扫 PDF（研究团队板块附近），合并命中的多张表的所有数据行。

    返回 ``(topic_leaders, backbone, general, project_leader_table6_rows, hit_pages)``。
    """
    try:
        import pdfplumber
    except ImportError:
        return [], [], [], [], []

    tl_acc: list[PersonRecord] = []
    bb_acc: list[PersonRecord] = []
    gen_acc: list[PersonRecord] = []
    pl6_acc: list[PersonRecord] = []
    hit_pages: list[int] = []

    cand = _pages_0based_for_research_team(section_page_index)
    cand = sorted({p for p in cand if p >= 0})

    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            n = len(pdf.pages)
            #: 跨页延续用：上一次扫到表头的 col_idx 与列总数
            last_col_idx: dict[str, int] = {}
            last_col_count: int = 0
            for p in cand:
                if p >= n:
                    continue
                page = pdf.pages[p]
                tables = page.extract_tables() or []
                for tbl in tables:
                    if not tbl or len(tbl) < 2:
                        continue
                    has_header = _table_has_staff_header(tbl)
                    cont_idx: dict[str, int] | None = None
                    if not has_header:
                        # 尝试作为延续表：列数一致 + 上次有 col_idx
                        if last_col_idx and last_col_count > 0:
                            row_widths = [len(r or []) for r in tbl[:5]]
                            if row_widths and max(row_widths) == last_col_count:
                                cont_idx = last_col_idx
                            else:
                                continue
                        else:
                            continue
                    tl, bb, ge, used_idx, pl6 = parse_team_person_table(
                        tbl, source_page=p + 1, initial_col_idx=cont_idx
                    )
                    if has_header and used_idx:
                        last_col_idx = used_idx
                        widths = [len(r or []) for r in tbl[:5]]
                        last_col_count = max(widths) if widths else 0
                    if not (tl or bb or ge or pl6):
                        continue
                    hit_pages.append(p + 1)
                    tl_acc.extend(tl)
                    bb_acc.extend(bb)
                    gen_acc.extend(ge)
                    pl6_acc.extend(pl6)
    except Exception:
        return (
            dedupe_persons_by_identity(tl_acc),
            dedupe_persons_by_identity(bb_acc),
            dedupe_persons_by_identity(gen_acc),
            dedupe_persons_by_identity(pl6_acc),
            sorted(set(hit_pages)),
        )

    return (
        dedupe_persons_by_identity(tl_acc),
        dedupe_persons_by_identity(bb_acc),
        dedupe_persons_by_identity(gen_acc),
        dedupe_persons_by_identity(pl6_acc),
        sorted(set(hit_pages)),
    )
