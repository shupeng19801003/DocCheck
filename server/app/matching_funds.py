"""配套经费承诺书 vs 申报书：定位 + 启发式金额解析 + 容差比对（M2 / F-5）。

F-5 设计要点（按用户 2026-05-10 给的明确口径）：
- **核对 1（topics_sum_vs_total）**：申报书各课题配套累加 ?= 项目级配套总数；
- **核对 2（narrative_sum_vs_total）**：自筹经费来源「文字描述」页里各家累加 ?= 项目级总数；
  自申报书无该文字描述时直接 skipped（视为非必检）；
- **核对 3（commitments_sum_vs_total）**：每家盖章「自筹经费来源证明」标题行金额累加 ?= 总数；
- **核对 4（narrative_vs_commitments_per_unit）**：文字描述各家金额 ?= 盖章证明各家金额（一一对比）。

抽取均为纯启发式正则（0 LLM 调用）：
- 文字描述形如：``本项目配套自筹经费为 3560 万元，由 浙江中控（500 万元）、广州大学（130 万元）……N 家……``
- 盖章证明每家一页，正文常为扫描件，但**标题行**带金额：
  ``自筹经费来源证明<N>-<单位名>（<金额> 万元）``
"""

from __future__ import annotations

import re
from typing import Any

_COMMITMENT_KEYWORDS = (
    "配套经费承诺书",
    "配套资金承诺",
    "自筹资金承诺",
    "单位承诺配套",
    "配套承诺",
    "自筹经费来源证明",
)

_CN_TOPICS = "一二三四五六七八九十"


def _topic_key_to_label(k: str) -> str:
    return f"课题{k}"


def _parse_cn_int(s: str) -> int | None:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if len(s) == 1 and s in _CN_TOPICS:
        return _CN_TOPICS.index(s) + 1
    if s == "十":
        return 10
    if s.startswith("十") and len(s) == 2 and s[1] in _CN_TOPICS:
        return 10 + _CN_TOPICS.index(s[1]) + 1
    if s.endswith("十") and len(s) == 2 and s[0] in _CN_TOPICS:
        return (_CN_TOPICS.index(s[0]) + 1) * 10
    return None


def _parse_float_wan(s: str) -> float | None:
    s = re.sub(r"[,\s，]", "", s.strip())
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


_COMMITMENT_SECTION_KEYS = (
    "commitment_letters",
    "matching_support_proof",
)


def _pages_from_section_blocks(
    section_page_index: dict[str, Any] | None,
    *,
    keys: tuple[str, ...] = _COMMITMENT_SECTION_KEYS,
) -> list[int]:
    """必选块定位给出的页码（1-based），含 page_range 全闭区间与 primary_page 邻页。"""
    if not isinstance(section_page_index, dict):
        return []
    blocks = section_page_index.get("blocks")
    if not isinstance(blocks, list):
        return []
    out: list[int] = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if str(b.get("key") or "") not in keys:
            continue
        pr = b.get("page_range")
        if isinstance(pr, dict):
            try:
                s_e = int(pr["start"]), int(pr["end"])
                for p in range(s_e[0], s_e[1] + 1):
                    out.append(p)
            except (TypeError, KeyError, ValueError):
                pass
        pp = b.get("primary_page")
        try:
            pm = int(pp)
            for dx in (-2, -1, 0, 1, 2):
                out.append(pm + dx)
        except (TypeError, ValueError):
            pass
    return sorted({p for p in out if p >= 1})


def _scan_commitment_keyword_pages(page_texts: list[str], pages_1based: list[int]) -> list[int]:
    hits: list[int] = []
    n = len(page_texts)
    for p in pages_1based:
        if not (1 <= p <= n):
            continue
        t = page_texts[p - 1]
        if not t.strip():
            continue
        if any(kw in t for kw in _COMMITMENT_KEYWORDS):
            hits.append(p)
    return sorted(set(hits))


def find_commitment_pages(
    page_texts: list[str],
    *,
    section_page_index: dict[str, Any] | None = None,
) -> list[int]:
    """定位含配套承诺关键字的页码（1-based）。优先扫描 ``commitment_letters`` / 配套证明板
    块页；再走全文关键字兜底；若在板块内有页但无关键字，仍返回板块页供后续表/启发式解析。
    """
    block_pages = _pages_from_section_blocks(section_page_index)
    h = _scan_commitment_keyword_pages(page_texts, block_pages)
    if h:
        return h

    # 全文扫描（与历史行为一致）
    global_h: list[int] = []
    for i, t in enumerate(page_texts):
        if not t.strip():
            continue
        if any(kw in t for kw in _COMMITMENT_KEYWORDS):
            global_h.append(i + 1)
    global_h = sorted(set(global_h))
    if global_h:
        return global_h

    if block_pages:
        return sorted(set(block_pages))
    return []


def _extra_text_from_pdf_tables(pdf_bytes: bytes | None, pages_1based: list[int]) -> str:
    """将承诺相关页中的表格单元拼成补充文本，改善扫描件/弱文字层下的金额命中。"""
    if not pdf_bytes or not pages_1based:
        return ""
    try:
        import io

        import pdfplumber
    except ImportError:
        return ""
    lines: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            max_i = len(pdf.pages) - 1
            for p1 in pages_1based:
                i = p1 - 1
                if i < 0 or i > max_i:
                    continue
                for tbl in pdf.pages[i].extract_tables() or []:
                    for row in tbl or []:
                        line = " ".join(str(c or "") for c in row)
                        if line.strip():
                            lines.append(line)
    except Exception:
        return ""
    return "\n".join(lines)


def _extract_topic_matching_from_text(blob: str) -> dict[str, float]:
    """从承诺书/说明中尽量抽取「课题X → 配套金额(万元)」。键为 '1','2' 或 '*'。"""
    out: dict[str, float] = {}

    pat_topic_cn = (
        r"课题\s*([0-9一二三四五六七八九十]+)\D{0,40}?"
        r"(?:配套|自筹配套|承诺配套)[^\d.]{0,15}([\d.]{1,14})"
    )
    for m in re.finditer(pat_topic_cn, blob, re.MULTILINE):
        raw_t, raw_a = m.group(1), m.group(2)
        tk = raw_t if raw_t.isdigit() else str(_parse_cn_int(raw_t) or "")
        amt = _parse_float_wan(raw_a)
        if tk and amt is not None:
            out[tk] = amt

    for m in re.finditer(
        r"(?:课题|子课题)\s*(\d+)\D{0,30}?配套[^/\d]{0,20}([\d.]{1,14})\s*(?:万元|万)?",
        blob,
        re.MULTILINE,
    ):
        tk, raw_a = m.group(1), m.group(2)
        amt = _parse_float_wan(raw_a)
        if amt is not None:
            out[tk] = amt

    loose = list(
        re.finditer(
            r"配套[\s，、；:：\-—–]{0,24}([\d.]{1,14})\s*万元",
            blob,
        )
    )
    if loose and not out:
        amt = _parse_float_wan(loose[0].group(1))
        if amt is not None:
            out["*"] = amt
    return out


def _app_topic_matching(ext: dict[str, Any]) -> dict[str, float | None]:
    """从 extracted_application_profile 读每课题配套（万元）。"""
    funds = ext.get("funds") or {}
    by_topic = funds.get("by_topic") or []
    out: dict[str, float | None] = {}
    for i, row in enumerate(by_topic):
        if not isinstance(row, dict):
            continue
        tid = row.get("topic_id")
        name = row.get("name")
        key = str(tid).strip() if tid not in (None, "") else None
        if not key and name:
            key = str(name).strip()[:40]
        if not key:
            key = str(i + 1)
        mf = row.get("matching_funds")
        if mf is None:
            mf = row.get("self_raised")
        try:
            out[str(key)] = float(mf) if mf is not None else None
        except (TypeError, ValueError):
            out[str(key)] = None
    return out


def _project_matching_total(ext: dict[str, Any]) -> float | None:
    funds = ext.get("funds") or {}
    proj = funds.get("project") or {}
    if not isinstance(proj, dict):
        return None
    v = proj.get("matching_funds")
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------
# F-5 新增抽取器（纯启发式）
# ----------------------------------------------------------------------

# 单位名 + （金额 万元）— 单位名允许含中文括号 / 中文字符
# 注意原文中括号是中文全角「（）」
_UNIT_AMOUNT_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9·\(\)（）]{4,40}?)\s*[（(]\s*([\d.]+)\s*万元?\s*[）)]"
)

# 文字描述段标题/线索（任一命中即认为本页含"自筹经费来源文字描述"）
_NARRATIVE_LEAD_RE = re.compile(
    r"(本项目配套自筹经费为\s*[\d.]+\s*万元.*?由)|(自筹经费来源证明[\s\S]{0,40}由[\s\S]{0,30}承担)"
)
_NARRATIVE_TOTAL_RE = re.compile(r"本项目配套自筹经费为\s*([\d.]+)\s*万元")

# 每家盖章承诺书标题行：自筹经费来源证明<N>-<单位名>（<金额> 万元）
_COMMIT_TITLE_RE = re.compile(
    r"自筹经费来源证明\s*(\d+)\s*[-—–]\s*([\u4e00-\u9fa5A-Za-z0-9·\(\)（）]{2,60}?)\s*[（(]\s*([\d.]+)\s*万元?\s*[）)]"
)


def _normalize_unit_name(name: str) -> str:
    """单位名规范化：去空白 / 半角括号→全角 / 去常见后缀变体差异。"""
    s = re.sub(r"\s+", "", name or "")
    s = s.replace("(", "（").replace(")", "）")
    return s


def _unit_keys_match(a: str, b: str) -> bool:
    """两边单位名对齐：完全相等 / 一方是另一方的前缀（≥6 字）/ 一方包含另一方（≥8 字）。"""
    na, nb = _normalize_unit_name(a), _normalize_unit_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 6 and long.startswith(short):
        return True
    if len(short) >= 8 and short in long:
        return True
    return False


_CJK_NEWLINE_RE = re.compile(r"([\u4e00-\u9fa5])\n+([\u4e00-\u9fa5])")


def _join_cjk_linebreaks(text: str) -> str:
    """PDF 抽文常见把单位名拆成「广\n州大学」；在两个 CJK 字符之间的换行去掉。

    保守起见只处理两侧都是 CJK 的情况，避免吃掉数字 / 标点 / 英文之间的换行。
    """
    if not text:
        return text
    prev = None
    cur = text
    while prev != cur:
        prev = cur
        cur = _CJK_NEWLINE_RE.sub(r"\1\2", cur)
    return cur


def extract_narrative_units(page_texts: list[str]) -> dict[str, Any] | None:
    """
    抽取"自筹经费来源（文字描述）"段：
    - 找含 ``本项目配套自筹经费为 X 万元，由 ... N 家 ... 承担。`` 的页
    - 用括号金额正则拆出 [(单位名, 金额)] 列表
    返回 ``{source_page, narrative_total_wan, units}``；找不到返回 None（视为该项缺失，跳过核对 2/4）。
    """
    for i, t in enumerate(page_texts):
        if not t or not _NARRATIVE_LEAD_RE.search(t):
            continue
        # 先把 PDF 折行造成的「广\n州大学」类换行去掉，避免单位名被截断
        normalized = _join_cjk_linebreaks(t)
        # 候选页：抽总数 + 抽 (单位, 金额) 序列
        total_m = _NARRATIVE_TOTAL_RE.search(normalized)
        narrative_total = float(total_m.group(1)) if total_m else None
        units: list[dict[str, Any]] = []
        # 截到"承担"前后，避免把后面段落的金额误捞
        body = normalized
        end_m = re.search(r"承担。", normalized)
        if end_m:
            body = normalized[: end_m.end()]
        for m in _UNIT_AMOUNT_RE.finditer(body):
            name = _normalize_unit_name(m.group(1))
            amt = _parse_float_wan(m.group(2))
            if not name or amt is None:
                continue
            # 跳过把"3560 万元"那种自身总数误识别为"单位"
            if "万元" in name or "本项目" in name or "配套" in name:
                continue
            units.append({"unit_name": name, "amount_wan": amt})
        if units:
            return {
                "source_page": i + 1,
                "narrative_total_wan": narrative_total,
                "units": units,
            }
    return None


def extract_commitment_units(page_texts: list[str]) -> list[dict[str, Any]]:
    """扫描全文，按标题行 ``自筹经费来源证明<N>-<单位名>（<金额> 万元）`` 抽出每家盖章页。

    返回按 N 排序的 ``[{index, unit_name, amount_wan, source_page}]``；找不到返回 ``[]``。
    """
    out: list[dict[str, Any]] = []
    for i, t in enumerate(page_texts):
        if not t or "自筹经费来源证明" not in t:
            continue
        for m in _COMMIT_TITLE_RE.finditer(t):
            try:
                idx = int(m.group(1))
            except (TypeError, ValueError):
                continue
            name = _normalize_unit_name(m.group(2))
            amt = _parse_float_wan(m.group(3))
            if not name or amt is None:
                continue
            out.append(
                {
                    "index": idx,
                    "unit_name": name,
                    "amount_wan": amt,
                    "source_page": i + 1,
                }
            )
    # 去重 + 按 index 排序（同一 index 取首次命中）
    seen: set[int] = set()
    deduped: list[dict[str, Any]] = []
    for r in sorted(out, key=lambda r: (r["index"], r["source_page"])):
        if r["index"] in seen:
            continue
        seen.add(r["index"])
        deduped.append(r)
    return deduped


def _project_total_self_raised(ext: dict[str, Any]) -> tuple[float | None, int | None]:
    """项目级配套：优先 funds.project.matching_funds，其次 self_raised；返回 (值, 来源页)。"""
    funds = ext.get("funds") or {}
    proj = funds.get("project") if isinstance(funds.get("project"), dict) else {}
    v = proj.get("matching_funds")
    if v is None:
        v = proj.get("self_raised")
    try:
        val = float(v) if v is not None else None
    except (TypeError, ValueError):
        val = None
    src_page = proj.get("source_page") if isinstance(proj.get("source_page"), int) else None
    return val, src_page


def _topics_self_raised(ext: dict[str, Any]) -> list[dict[str, Any]]:
    """从 funds.by_topic 抽出 [{topic_id, name, amount_wan}]。"""
    funds = ext.get("funds") or {}
    by_topic = funds.get("by_topic") or []
    out: list[dict[str, Any]] = []
    for i, row in enumerate(by_topic):
        if not isinstance(row, dict):
            continue
        v = row.get("matching_funds")
        if v is None:
            v = row.get("self_raised")
        try:
            amt = float(v) if v is not None else None
        except (TypeError, ValueError):
            amt = None
        out.append(
            {
                "topic_id": str(row.get("topic_id") or i + 1),
                "name": row.get("name"),
                "amount_wan": amt,
            }
        )
    return out


def _check_sum_vs_total(
    sum_value: float | None, total: float | None, tolerance_wan: float
) -> dict[str, Any]:
    if sum_value is None or total is None:
        return {
            "sum": sum_value,
            "total": total,
            "delta": None,
            "verdict": "skipped",
            "reason": "缺少累加项或项目总数",
        }
    delta = round(sum_value - total, 4)
    return {
        "sum": sum_value,
        "total": total,
        "delta": delta,
        "verdict": "ok" if abs(delta) <= tolerance_wan else "mismatch",
    }


def _commit_amount_for_match(c: dict[str, Any]) -> float | None:
    """对比时的"配套金额"取数顺序：盖章件实际金额 > 标题行声称额 > 启发式 amount_wan。"""
    for k in ("stamped_amount_wan", "title_claimed_amount", "amount_wan"):
        v = c.get(k)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    return None


def _check_per_unit(
    narrative_units: list[dict[str, Any]] | None,
    commitment_units: list[dict[str, Any]] | None,
    tolerance_wan: float,
) -> dict[str, Any]:
    """文字描述 vs 盖章承诺书：按单位名一一比对。"""
    if not narrative_units or not commitment_units:
        return {
            "verdict": "skipped",
            "reason": "缺少文字描述或盖章承诺书数据",
            "matched": 0,
            "mismatched": [],
            "only_in_narrative": [],
            "only_in_commitments": [],
        }
    matched = 0
    mismatched: list[dict[str, Any]] = []
    only_n: list[dict[str, Any]] = []
    only_c: list[dict[str, Any]] = []
    used_c: set[int] = set()
    for n in narrative_units:
        hit_idx = -1
        for j, c in enumerate(commitment_units):
            if j in used_c:
                continue
            if _unit_keys_match(n["unit_name"], c["unit_name"]):
                hit_idx = j
                break
        if hit_idx < 0:
            only_n.append(n)
            continue
        used_c.add(hit_idx)
        c = commitment_units[hit_idx]
        c_amount = _commit_amount_for_match(c)
        if c_amount is None:
            only_n.append(n)
            continue
        delta = round(n["amount_wan"] - c_amount, 4)
        if abs(delta) <= tolerance_wan:
            matched += 1
        else:
            mismatched.append(
                {
                    "unit_name": n["unit_name"],
                    "narrative_amount_wan": n["amount_wan"],
                    "commitment_amount_wan": c_amount,
                    "delta": delta,
                    "commitment_source_page": c.get("source_page"),
                }
            )
    for j, c in enumerate(commitment_units):
        if j not in used_c:
            only_c.append(c)
    verdict = "ok" if not mismatched and not only_n and not only_c else "mismatch"
    return {
        "verdict": verdict,
        "matched": matched,
        "mismatched": mismatched,
        "only_in_narrative": only_n,
        "only_in_commitments": only_c,
    }


def _check_title_vs_stamped_per_unit(
    commitment_units: list[dict[str, Any]] | None,
    tolerance_wan: float,
) -> dict[str, Any]:
    """每家承诺书：「标题行声称额」vs「盖章件实际额」。

    - 同时缺失（如天津麒麟扫描页无标题行）：单条 skipped，不计入失败；
    - 仅缺一侧：报 missing_one_side，整体 partial；
    - 双侧都有但金额不一致：mismatch（关键风险：标题虚报 vs 实际签署不符）。
    """
    if not commitment_units:
        return {"verdict": "skipped", "reason": "无承诺书数据", "rows": []}
    rows: list[dict[str, Any]] = []
    has_compare = False
    has_mismatch = False
    has_missing = False
    for c in commitment_units:
        title = c.get("title_claimed_amount")
        stamped = c.get("stamped_amount_wan")
        unit_name = c.get("unit_name")
        page = c.get("source_page")
        if title is None and stamped is None:
            rows.append(
                {
                    "unit_name": unit_name,
                    "source_page": page,
                    "title_claimed_amount": None,
                    "stamped_amount_wan": None,
                    "delta": None,
                    "verdict": "skipped",
                    "reason": "无标题行文本，亦未取到盖章件金额（如扫描件全图）",
                }
            )
            continue
        if title is None or stamped is None:
            has_missing = True
            rows.append(
                {
                    "unit_name": unit_name,
                    "source_page": page,
                    "title_claimed_amount": title,
                    "stamped_amount_wan": stamped,
                    "delta": None,
                    "verdict": "missing_one_side",
                    "reason": (
                        "缺少标题行金额，盖章件未取到金额对比" if title is None
                        else "缺少盖章件金额（视觉抽取失败或被关闭）"
                    ),
                }
            )
            continue
        has_compare = True
        try:
            delta = round(float(title) - float(stamped), 4)
        except (TypeError, ValueError):
            delta = None
        ok = delta is not None and abs(delta) <= tolerance_wan
        if not ok:
            has_mismatch = True
        rows.append(
            {
                "unit_name": unit_name,
                "source_page": page,
                "title_claimed_amount": title,
                "stamped_amount_wan": stamped,
                "delta": delta,
                "verdict": "ok" if ok else "mismatch",
            }
        )
    if has_mismatch:
        verdict = "mismatch"
    elif has_compare and not has_missing:
        verdict = "ok"
    elif has_compare and has_missing:
        verdict = "partial"
    else:
        verdict = "skipped"
    return {"verdict": verdict, "rows": rows}


def _check_stamps_present(commitment_units: list[dict[str, Any]] | None) -> dict[str, Any]:
    """每家承诺书：是否能识别出盖章。视觉未启用 / 视觉调用失败 → skipped。"""
    if not commitment_units:
        return {"verdict": "skipped", "reason": "无承诺书数据", "rows": []}
    rows: list[dict[str, Any]] = []
    have_signal = False
    missing_count = 0
    for c in commitment_units:
        v = c.get("vision") if isinstance(c.get("vision"), dict) else None
        has = v.get("has_stamp") if v else None
        rs = v.get("result_source") if v else None
        rows.append(
            {
                "unit_name": c.get("unit_name"),
                "source_page": c.get("source_page"),
                "has_stamp": has,
                "vision_result_source": rs,
            }
        )
        if has is True:
            have_signal = True
        elif has is False:
            have_signal = True
            missing_count += 1
    if not have_signal:
        return {"verdict": "skipped", "reason": "视觉未启用或全部页推理失败", "rows": rows}
    return {
        "verdict": "mismatch" if missing_count > 0 else "ok",
        "missing_count": missing_count,
        "rows": rows,
    }


def _check_stamps_legitimate(commitment_units: list[dict[str, Any]] | None) -> dict[str, Any]:
    """每家承诺书：盖章是否合规（章型 ∈ {法人章, 公章} 且章上单位名与承诺单位一致）。

    A 档实现：仅做信号汇总，不做强行裁定（章型由模型猜测，存在误差）。
    issues 列表里把可疑项给审查人员复核。
    """
    if not commitment_units:
        return {"verdict": "skipped", "reason": "无承诺书数据", "rows": []}
    rows: list[dict[str, Any]] = []
    have_signal = False
    issue_count = 0
    for c in commitment_units:
        v = c.get("vision") if isinstance(c.get("vision"), dict) else None
        if not v:
            rows.append(
                {
                    "unit_name": c.get("unit_name"),
                    "source_page": c.get("source_page"),
                    "stamp_type_guess": None,
                    "stamp_text": None,
                    "stamp_match_unit_name": None,
                    "issue": None,
                }
            )
            continue
        if v.get("has_stamp") is None:
            rows.append(
                {
                    "unit_name": c.get("unit_name"),
                    "source_page": c.get("source_page"),
                    "stamp_type_guess": v.get("stamp_type_guess"),
                    "stamp_text": v.get("stamp_text"),
                    "stamp_match_unit_name": v.get("stamp_match_unit_name"),
                    "issue": None,
                }
            )
            continue
        have_signal = True
        issues: list[str] = []
        if v.get("has_stamp") is False:
            issues.append("无盖章")
        else:
            stype = v.get("stamp_type_guess")
            if stype and stype not in ("法人章", "公章"):
                issues.append(f"章型可疑（{stype}）")
            if v.get("stamp_match_unit_name") is False:
                issues.append("章上单位名与承诺单位不一致")
        if issues:
            issue_count += 1
        rows.append(
            {
                "unit_name": c.get("unit_name"),
                "source_page": c.get("source_page"),
                "stamp_type_guess": v.get("stamp_type_guess"),
                "stamp_text": v.get("stamp_text"),
                "stamp_match_unit_name": v.get("stamp_match_unit_name"),
                "issue": "；".join(issues) if issues else None,
            }
        )
    if not have_signal:
        return {"verdict": "skipped", "reason": "视觉未启用或全部页推理失败", "rows": rows}
    return {
        "verdict": "mismatch" if issue_count > 0 else "ok",
        "issue_count": issue_count,
        "rows": rows,
    }


def _overall_status(checks: dict[str, dict[str, Any]]) -> str:
    """聚合 4 项 check：mismatch>0 → mismatch；全 ok → ok；全 skipped → skipped；混合 → partial。"""
    verdicts = [c.get("verdict") for c in checks.values()]
    if any(v == "mismatch" for v in verdicts):
        return "mismatch"
    if all(v == "skipped" for v in verdicts):
        return "skipped"
    if any(v == "skipped" for v in verdicts):
        return "partial"
    return "ok"


def _empty_skeleton(tolerance_wan: float, status: str, notes: str) -> dict[str, Any]:
    return {
        "schema_version": "1.2.0",
        "status": status,
        "tolerance_wan": tolerance_wan,
        "extracted": {
            "project_total_self_raised": None,
            "by_topic_from_basic_info": [],
            "by_unit_from_narrative": None,
            "by_unit_from_commitments": [],
        },
        "checks": {},
        "commitment_source_pages": None,
        "per_topic": [],
        "rollup": {
            "sum_commitment_topics": None,
            "project_level_from_application": None,
            "delta": None,
            "verdict": status,
        },
        "vision": {
            "enabled": False,
            "model": None,
            "pages_called": 0,
            "warnings": [],
        },
        "notes": notes,
    }


def build_matching_funds_consistency(
    *,
    page_texts: list[str],
    extracted_application_profile: dict[str, Any],
    tolerance_wan: float,
    enabled: bool = True,
    section_page_index: dict[str, Any] | None = None,
    pdf_bytes: bytes | None = None,
    vision_settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    PRD 附录 A.3 + 视觉增强（schema 1.2.0）。

    新增参数 ``vision_settings``：dict，例 ``{
        "enabled": True, "base_url": ..., "api_key": ..., "model": ...,
        "timeout_s": 180.0, "max_retries": 1, "max_pages": 30,
        "cache_db_path": "commitment_vision_cache.db",
        "ttl_success_days": 30, "ttl_fail_days": 1, "render_dpi": 200,
    }``；为 None / enabled=False 时仅做启发式抽取。
    """
    if not enabled:
        sk = _empty_skeleton(
            tolerance_wan,
            "phase_pending",
            (
                "FORMAL_REVIEW_ENABLE_MATCHING_FUNDS=0：课题级配套经费对账未运行（phase_pending）；"
                "开启后再比对承诺书与申报书。"
            ),
        )
        return sk

    base: dict[str, Any] = _empty_skeleton(tolerance_wan, "skipped", "")

    if not page_texts or not any(x.strip() for x in page_texts):
        base["notes"] = "无 PDF 文本，跳过配套对账。"
        return base

    # === F-5 基础数据抽取 ===
    proj_total, proj_total_page = _project_total_self_raised(extracted_application_profile)
    topics = _topics_self_raised(extracted_application_profile)
    narrative = extract_narrative_units(page_texts)  # None 表示无文字描述段
    commits_raw = extract_commitment_units(page_texts)  # [] 表示无盖章承诺书

    # === 视觉增强：每家承诺书 → {title_claimed_amount, stamped_amount_wan, vision: {...}} ===
    vision_warnings: list[str] = []
    vision_enabled_effective = False
    vision_pages_called = 0
    vision_model_used: str | None = None
    if vision_settings and vision_settings.get("enabled"):
        try:
            from app.extract.commitment_vision import enrich_commitments_with_vision

            enriched, vw = enrich_commitments_with_vision(
                commits_raw,
                pdf_bytes=pdf_bytes,
                base_url=str(vision_settings.get("base_url") or ""),
                api_key=str(vision_settings.get("api_key") or ""),
                model=str(vision_settings.get("model") or ""),
                timeout_s=float(vision_settings.get("timeout_s") or 180.0),
                max_retries=int(vision_settings.get("max_retries") or 1),
                max_pages=int(vision_settings.get("max_pages") or 30),
                cache_db_path=vision_settings.get("cache_db_path") or None,
                ttl_success_days=int(vision_settings.get("ttl_success_days") or 30),
                ttl_fail_days=int(vision_settings.get("ttl_fail_days") or 1),
                dpi=int(vision_settings.get("render_dpi") or 200),
                page_texts=page_texts,
                section_page_index=section_page_index,
            )
            commits = enriched
            vision_warnings.extend(vw)
            vision_enabled_effective = True
            vision_model_used = str(vision_settings.get("model") or "") or None
            vision_pages_called = sum(
                1 for c in commits if isinstance(c.get("vision"), dict)
                and c["vision"].get("result_source") in ("ok", "parse_error", "error")
            )
        except Exception as e:  # pragma: no cover - 防御性
            vision_warnings.append(f"commitment_vision_unhandled:{type(e).__name__}")
            commits = [
                {
                    "index": c.get("index"),
                    "unit_name": c.get("unit_name"),
                    "title_claimed_amount": c.get("amount_wan"),
                    "stamped_amount_wan": None,
                    "source_page": c.get("source_page"),
                    "vision": None,
                }
                for c in commits_raw
            ]
    else:
        # 未启用视觉：仍补齐字段形状，方便下游统一访问
        commits = [
            {
                "index": c.get("index"),
                "unit_name": c.get("unit_name"),
                "title_claimed_amount": c.get("amount_wan"),
                "stamped_amount_wan": None,
                "source_page": c.get("source_page"),
                "vision": None,
            }
            for c in commits_raw
        ]

    base["extracted"] = {
        "project_total_self_raised": (
            {"value": proj_total, "source_page": proj_total_page}
            if proj_total is not None
            else None
        ),
        "by_topic_from_basic_info": topics,
        "by_unit_from_narrative": narrative,
        "by_unit_from_commitments": commits,
    }
    base["vision"] = {
        "enabled": vision_enabled_effective,
        "model": vision_model_used,
        "pages_called": vision_pages_called,
        "warnings": vision_warnings,
    }

    # === 6 项核对 ===
    checks: dict[str, dict[str, Any]] = {}

    # 核对 1：申报书各课题配套累加 vs 项目级总数
    topic_amounts = [t["amount_wan"] for t in topics if t.get("amount_wan") is not None]
    topic_sum = sum(topic_amounts) if topic_amounts else None
    checks["topics_sum_vs_total"] = _check_sum_vs_total(topic_sum, proj_total, tolerance_wan)

    # 核对 2：文字描述各家累加 vs 项目级总数（无文字描述段则 skipped）
    if narrative:
        n_sum = sum(u["amount_wan"] for u in narrative["units"])
        checks["narrative_sum_vs_total"] = _check_sum_vs_total(
            n_sum, proj_total, tolerance_wan
        )
    else:
        checks["narrative_sum_vs_total"] = {
            "sum": None,
            "total": proj_total,
            "delta": None,
            "verdict": "skipped",
            "reason": "未发现自筹经费来源文字描述段",
        }

    # 核对 3：盖章承诺书各家累加 vs 项目级总数（金额优先取盖章件实际额，回退到标题行）
    if commits:
        c_amounts = [_commit_amount_for_match(c) for c in commits]
        c_amounts_valid = [v for v in c_amounts if v is not None]
        c_sum = sum(c_amounts_valid) if c_amounts_valid else None
        checks["commitments_sum_vs_total"] = _check_sum_vs_total(
            c_sum, proj_total, tolerance_wan
        )
    else:
        checks["commitments_sum_vs_total"] = {
            "sum": None,
            "total": proj_total,
            "delta": None,
            "verdict": "skipped",
            "reason": "未发现盖章自筹经费来源证明页",
        }

    # 核对 4：文字描述 vs 盖章承诺书 一一对比
    n_units = narrative["units"] if narrative else None
    checks["narrative_vs_commitments_per_unit"] = _check_per_unit(
        n_units, commits, tolerance_wan
    )

    # 核对 5：每家承诺书「标题行声称额」vs「盖章件实际额」
    checks["title_amount_vs_stamped_amount_per_unit"] = _check_title_vs_stamped_per_unit(
        commits, tolerance_wan
    )

    # 核对 6/7：盖章存在性 / 盖章合规度（依赖视觉）
    checks["stamps_present_per_unit"] = _check_stamps_present(commits)
    checks["stamps_legitimate_per_unit"] = _check_stamps_legitimate(commits)

    base["checks"] = checks
    base["status"] = _overall_status(checks)

    # === 兼容老字段（避免破坏读取者） ===
    c_pages_legacy = sorted({c["source_page"] for c in commits if c.get("source_page")}) if commits else (
        find_commitment_pages(page_texts, section_page_index=section_page_index) or []
    )
    base["commitment_source_pages"] = c_pages_legacy or None

    legacy_blob = "\n".join(
        page_texts[p - 1] for p in c_pages_legacy if 0 <= p - 1 < len(page_texts)
    )
    tbl_blob = _extra_text_from_pdf_tables(pdf_bytes, c_pages_legacy)
    if tbl_blob.strip():
        legacy_blob += "\n" + tbl_blob
    legacy_topic_map = _extract_topic_matching_from_text(legacy_blob)

    if legacy_topic_map:
        # 旧 per_topic / rollup 沿用旧逻辑（若有命中），便于 SR 审查上下文复用
        legacy_app_map = _app_topic_matching(extracted_application_profile)
        legacy_per_topic: list[dict[str, Any]] = []
        for tk in sorted(legacy_topic_map.keys(), key=lambda x: (len(x), x)):
            label = "未分项（全文模糊匹配）" if tk == "*" else _topic_key_to_label(tk)
            fc = legacy_topic_map[tk]
            fa = legacy_app_map.get(tk)
            d = (fc - fa) if fa is not None else None
            v = (
                "match"
                if d is not None and abs(d) <= tolerance_wan
                else ("unknown" if d is None else "mismatch")
            )
            legacy_per_topic.append(
                {
                    "topic_id": tk,
                    "topic_label": label,
                    "from_commitment": fc,
                    "from_application": fa,
                    "delta": d,
                    "verdict": v,
                }
            )
        legacy_sum_c = sum(legacy_topic_map[k] for k in legacy_topic_map if k != "*")
        legacy_proj = proj_total
        legacy_delta = (legacy_sum_c - legacy_proj) if legacy_proj is not None else None
        base["per_topic"] = legacy_per_topic
        base["rollup"] = {
            "sum_commitment_topics": legacy_sum_c,
            "project_level_from_application": legacy_proj,
            "delta": legacy_delta,
            "verdict": (
                "ok"
                if legacy_delta is not None
                and abs(legacy_delta) <= tolerance_wan * max(len(legacy_topic_map), 1)
                else "inconclusive"
            ),
        }

    base["notes"] = (
        f"F-5 新逻辑：项目级总数={proj_total}（万元），容差 ±{tolerance_wan}；\n"
        f"文字描述段：{'命中 p' + str(narrative['source_page']) + '，' + str(len(narrative['units'])) + ' 家' if narrative else '未发现（核对 2/4 跳过）'}；\n"
        f"盖章自筹经费来源证明：{len(commits)} 家（页面 {c_pages_legacy or '无'}）；\n"
        f"视觉模型：{vision_model_used or '未启用'}；调用页数={vision_pages_called}；\n"
        f"核对结论：{ {k: v.get('verdict') for k, v in checks.items()} }。"
    )
    return base

