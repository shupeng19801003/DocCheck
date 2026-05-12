"""诚信承诺书（单位盖章 / 负责人签字）：期望名单抽取 + 视觉扫描 + SR-019 程序化结论。"""

from __future__ import annotations

import re
from typing import Any

from app.extract.integrity_commitment_vision import call_vision_for_integrity_page
from app.matching_funds import _normalize_unit_name, _pages_from_section_blocks, _unit_keys_match
from app.programmatic_common import attach_programmatic_to_items_by_code


def _norm_person_key(name: str) -> str:
    s = re.sub(r"[\s\u3000]+", "", (name or "").strip())
    return s.lower() if s.isascii() else s


def _person_names_match(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    na, nb = _norm_person_key(a), _norm_person_key(b)
    if na == nb:
        return True
    return na in nb or nb in na


def build_integrity_expectations(
    extracted_application_profile: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """从申报书抽取需提交诚信承诺书的单位与个人（去重）。"""
    warns: list[str] = []
    profile = extracted_application_profile or {}
    project = profile.get("project") if isinstance(profile.get("project"), dict) else {}
    persons = profile.get("persons") if isinstance(profile.get("persons"), dict) else {}
    topics = profile.get("topics") if isinstance(profile.get("topics"), list) else []

    units_out: list[dict[str, Any]] = []
    seen_u: set[str] = set()

    lead = str(project.get("lead_organization") or "").strip()
    if lead:
        k = _normalize_unit_name(lead)
        if k and k not in seen_u:
            seen_u.add(k)
            units_out.append(
                {"name": lead, "role": "lead", "norm_key": k}
            )

    part = project.get("participating_units")
    if isinstance(part, list):
        for o in part:
            if not isinstance(o, dict):
                continue
            n = str(o.get("name") or "").strip()
            if not n:
                continue
            k = _normalize_unit_name(n)
            if not k or k in seen_u:
                continue
            seen_u.add(k)
            units_out.append({"name": n, "role": "participating", "norm_key": k})

    leaders_out: list[dict[str, Any]] = []
    seen_p: set[str] = set()

    pl = persons.get("project_leader")
    if isinstance(pl, dict):
        nm = str(pl.get("name") or "").strip()
        if nm:
            pk = _norm_person_key(nm)
            if pk and pk not in seen_p:
                seen_p.add(pk)
                leaders_out.append(
                    {
                        "name": nm,
                        "role": "project_leader",
                        "topic_id": None,
                        "norm_key": pk,
                    }
                )

    tls = persons.get("topic_leaders")
    if isinstance(tls, list):
        for p in tls:
            if not isinstance(p, dict):
                continue
            nm = str(p.get("name") or "").strip()
            if not nm:
                continue
            pk = _norm_person_key(nm)
            if not pk or pk in seen_p:
                continue
            seen_p.add(pk)
            leaders_out.append(
                {
                    "name": nm,
                    "role": "topic_leader",
                    "topic_id": None,
                    "norm_key": pk,
                }
            )

    # 若表侧无课题负责人名单，用 topics[].leader_name 补全
    if not any(x.get("role") == "topic_leader" for x in leaders_out):
        for t in topics:
            if not isinstance(t, dict):
                continue
            nm = str(t.get("leader_name") or "").strip()
            if not nm:
                continue
            pk = _norm_person_key(nm)
            if not pk or pk in seen_p:
                continue
            seen_p.add(pk)
            leaders_out.append(
                {
                    "name": nm,
                    "role": "topic_leader",
                    "topic_id": str(t.get("topic_id") or "").strip() or None,
                    "norm_key": pk,
                }
            )

    if not units_out and lead == "":
        warns.append("integrity_expectation_no_lead_unit")
    if not leaders_out:
        warns.append("integrity_expectation_no_leaders")

    bundle = {
        "schema_version": "1.0.0",
        "units": units_out,
        "leaders": leaders_out,
    }
    return bundle, warns


def _sort_pages_for_scan(page_texts: list[str], pages: list[int]) -> list[int]:
    """优先扫描文字层较短的页（多为纯图片附件）。"""

    def key(p: int) -> tuple[int, int]:
        i = p - 1
        ln = 0
        if 0 <= i < len(page_texts):
            ln = len((page_texts[i] or "").strip())
        return (ln, p)

    return sorted(pages, key=key)


def _fallback_pages_by_keyword(page_texts: list[str], keyword: str) -> list[int]:
    out: list[int] = []
    for i, t in enumerate(page_texts):
        if keyword in (t or ""):
            out.append(i + 1)
    return sorted(set(out))


def run_integrity_commitment_review(
    *,
    extracted_application_profile: dict[str, Any] | None,
    pdf_bytes: bytes | None,
    page_texts: list[str],
    section_page_index: dict[str, Any] | None,
    vision_enabled: bool,
    vision: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    产出写入 completed 顶层的 ``integrity_commitment_review`` 块，并供 SR-019 程序化引用。

    ``vision`` 须含：base_url, api_key, model, timeout_s, max_retries, max_pages,
    cache_db_path, ttl_success_days, ttl_fail_days, dpi（与配套视觉一致）。
    """
    expectations, exp_warns = build_integrity_expectations(extracted_application_profile)
    units = expectations.get("units") or []
    leaders = expectations.get("leaders") or []

    base: dict[str, Any] = {
        "schema_version": "1.0.0",
        "status": "pending",
        "expectations": expectations,
        "warnings": list(exp_warns),
        "pages_scanned": [],
        "page_observations": [],
        "vision_pages_used": 0,
        "unit_results": [],
        "leader_results": [],
    }

    if not pdf_bytes:
        base["status"] = "skipped_no_pdf"
        base["warnings"].append("integrity_no_pdf_bytes")
        _fill_results_rollups(base, units, leaders)
        return base

    pages = sorted(
        set(_pages_from_section_blocks(section_page_index, keys=("commitment_letters",)))
    )
    if not pages:
        pages = _fallback_pages_by_keyword(page_texts, "诚信承诺")
    if not pages:
        base["status"] = "no_commitment_pages"
        base["warnings"].append("integrity_no_commitment_letter_section")
        _fill_results_rollups(base, units, leaders)
        return base

    if not vision_enabled or not vision:
        base["status"] = "skipped_no_vision"
        base["warnings"].append("integrity_vision_disabled_or_unconfigured")
        _fill_results_rollups(base, units, leaders)
        return base

    vs = vision
    api_key = str(vs.get("api_key") or "").strip()
    if not api_key:
        base["status"] = "skipped_no_vision"
        base["warnings"].append("integrity_vision_no_api_key")
        _fill_results_rollups(base, units, leaders)
        return base

    max_pages = max(0, int(vs.get("max_pages") or 0))
    ordered = _sort_pages_for_scan(page_texts, pages)
    observations: list[dict[str, Any]] = []
    scanned: list[int] = []
    used = 0

    for p in ordered:
        if used >= max_pages:
            base["warnings"].append(f"integrity_vision_max_pages:{max_pages}")
            break
        v = call_vision_for_integrity_page(
            pdf_bytes=pdf_bytes,
            page_no_1based=p,
            base_url=str(vs.get("base_url") or ""),
            api_key=api_key,
            model=str(vs.get("model") or ""),
            timeout_s=float(vs.get("timeout_s") or 120.0),
            max_retries=max(0, int(vs.get("max_retries") or 0)),
            cache_db_path=vs.get("cache_db_path"),
            ttl_success_days=int(vs.get("ttl_success_days") or 30),
            ttl_fail_days=int(vs.get("ttl_fail_days") or 1),
            dpi=int(vs.get("render_dpi") or vs.get("dpi") or 200),
        )
        used += 1
        scanned.append(p)
        obs = {
            "page": p,
            "result_source": v.get("result_source"),
            "doc_kind": v.get("doc_kind"),
            "visible_unit_name": v.get("visible_unit_name"),
            "visible_person_name": v.get("visible_person_name"),
            "has_red_official_seal": v.get("has_red_official_seal"),
            "has_handwritten_signature": v.get("has_handwritten_signature"),
            "notes": v.get("notes"),
        }
        observations.append(obs)

    base["pages_scanned"] = scanned
    base["page_observations"] = observations
    base["vision_pages_used"] = used
    base["status"] = "ok"

    _match_units_and_leaders(base, units, leaders)
    return base


def _fill_results_rollups(
    base: dict[str, Any],
    units: list[dict[str, Any]],
    leaders: list[dict[str, Any]],
) -> None:
    """无扫描时仍为每个期望生成占位结果，便于前端表格展示。"""

    ur: list[dict[str, Any]] = []
    for u in units:
        ur.append(
            {
                "expected_name": u.get("name"),
                "role": u.get("role"),
                "status": "uncertain",
                "matched_page": None,
                "rationale": "未执行视觉扫描或无法定位诚信承诺书板块。",
            }
        )
    lr: list[dict[str, Any]] = []
    for x in leaders:
        lr.append(
            {
                "expected_name": x.get("name"),
                "role": x.get("role"),
                "topic_id": x.get("topic_id"),
                "status": "uncertain",
                "matched_page": None,
                "rationale": "未执行视觉扫描或无法定位诚信承诺书板块。",
            }
        )
    base["unit_results"] = ur
    base["leader_results"] = lr


def _match_units_and_leaders(
    base: dict[str, Any],
    units: list[dict[str, Any]],
    leaders: list[dict[str, Any]],
) -> None:
    observations = base.get("page_observations") or []

    unit_rows: list[dict[str, Any]] = []
    for u in units:
        name = str(u.get("name") or "")
        ok_page: int | None = None
        ok_reason = ""
        for obs in observations:
            if obs.get("doc_kind") != "unit_integrity":
                continue
            if obs.get("has_red_official_seal") is not True:
                continue
            vu = obs.get("visible_unit_name")
            if isinstance(vu, str) and vu.strip() and _unit_keys_match(vu, name):
                ok_page = int(obs["page"])
                ok_reason = f"第{ok_page}页识别为单位诚信承诺书且可见公章，单位名与期望可匹配。"
                break
        if ok_page is not None:
            unit_rows.append(
                {
                    "expected_name": name,
                    "role": u.get("role"),
                    "status": "ok",
                    "matched_page": ok_page,
                    "rationale": ok_reason,
                }
            )
        else:
            fuzzy: int | None = None
            # 仅当期望单位仅 1 家时，允许「有公章的单位诚信页但章文未解析」的弱匹配
            if len(units) == 1:
                for obs in observations:
                    if obs.get("doc_kind") != "unit_integrity":
                        continue
                    if obs.get("has_red_official_seal") is not True:
                        continue
                    fuzzy = int(obs["page"])
                    break
            if fuzzy is not None:
                unit_rows.append(
                    {
                        "expected_name": name,
                        "role": u.get("role"),
                        "status": "uncertain",
                        "matched_page": fuzzy,
                        "rationale": (
                            f"第{fuzzy}页疑似单位诚信承诺书且有公章，但视觉未给出可核对单位名与「{name}」一致。"
                        ),
                    }
                )
            else:
                unit_rows.append(
                    {
                        "expected_name": name,
                        "role": u.get("role"),
                        "status": "missing",
                        "matched_page": None,
                        "rationale": (
                            f"在已扫描的诚信承诺书板块页中，未发现「{name}」对应且含公章的单位诚信承诺书页。"
                        ),
                    }
                )

    leader_rows: list[dict[str, Any]] = []
    for x in leaders:
        nm = str(x.get("name") or "")
        ok_page: int | None = None
        ok_reason = ""
        for obs in observations:
            if obs.get("doc_kind") != "personal_integrity":
                continue
            if obs.get("has_handwritten_signature") is not True:
                continue
            vp = obs.get("visible_person_name")
            if isinstance(vp, str) and vp.strip() and _person_names_match(vp, nm):
                ok_page = int(obs["page"])
                ok_reason = f"第{ok_page}页识别为个人诚信承诺书且可见手写签名，姓名与期望可匹配。"
                break
        if ok_page is not None:
            leader_rows.append(
                {
                    "expected_name": nm,
                    "role": x.get("role"),
                    "topic_id": x.get("topic_id"),
                    "status": "ok",
                    "matched_page": ok_page,
                    "rationale": ok_reason,
                }
            )
            continue
        fuzzy_p: int | None = None
        if len(leaders) == 1:
            for obs in observations:
                if obs.get("doc_kind") != "personal_integrity":
                    continue
                if obs.get("has_handwritten_signature") is not True:
                    continue
                fuzzy_p = int(obs["page"])
                break
        if fuzzy_p is not None:
            leader_rows.append(
                {
                    "expected_name": nm,
                    "role": x.get("role"),
                    "topic_id": x.get("topic_id"),
                    "status": "uncertain",
                    "matched_page": fuzzy_p,
                    "rationale": (
                        f"第{fuzzy_p}页疑似个人诚信承诺书且有签名，但视觉姓名与「{nm}」无法确认一致。"
                    ),
                }
            )
        else:
            leader_rows.append(
                {
                    "expected_name": nm,
                    "role": x.get("role"),
                    "topic_id": x.get("topic_id"),
                    "status": "missing",
                    "matched_page": None,
                    "rationale": f"在已扫描页中未发现「{nm}」对应且含手写签名的个人诚信承诺书页。",
                }
            )

    base["unit_results"] = unit_rows
    base["leader_results"] = leader_rows


def _rollup_conclusion(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "疑似有问题"
    statuses = [r.get("status") for r in rows]
    if all(s == "ok" for s in statuses):
        return "通过"
    if any(s == "missing" for s in statuses):
        return "不通过"
    return "疑似有问题"


def build_sr019_001_programmatic_review(
    integrity_bundle: dict[str, Any] | None,
) -> dict[str, Any]:
    """SR-019-001 单位诚信承诺书（盖章）。"""
    b = integrity_bundle or {}
    ur = b.get("unit_results") if isinstance(b.get("unit_results"), list) else []
    st = str(b.get("status") or "")

    checks: list[dict[str, Any]] = []
    for r in ur:
        if not isinstance(r, dict):
            continue
        rr = r.get("status")
        chk = {
            "check_id": f"CHK-SR019001-U-{len(checks)}",
            "title": f"单位诚信承诺：{r.get('expected_name')}",
            "review_result": (
                "通过"
                if rr == "ok"
                else ("不通过" if rr == "missing" else "疑似有问题")
            ),
            "rationale": str(r.get("rationale") or ""),
            "matched_page": r.get("matched_page"),
        }
        checks.append(chk)

    if st in ("skipped_no_pdf", "skipped_no_vision", "no_commitment_pages"):
        overall = "疑似有问题"
        notes = f"诚信承诺书审查依赖 PDF 与视觉；当前 status={st}。"
    elif st == "ok" and not ur:
        overall = "疑似有问题"
        notes = "抽取未识别任何申报单位，无法核对单位承诺书。"
    else:
        overall = _rollup_conclusion(
            [{"status": x.get("status")} for x in ur if isinstance(x, dict)]
        )
        notes = None

    out: dict[str, Any] = {
        "schema_version": "1.0.0",
        "rule_code": "SR-019-001",
        "check_standard": "项目(课题)牵头及参与单位均须提供盖章的诚信承诺书（视觉核验）。",
        "overall_review_result": overall,
        "integrity_status": st,
        "checks": checks,
        "notes": notes,
    }
    if not checks:
        out["checks"] = [
            {
                "check_id": "CHK-SR019001-SUMMARY",
                "title": "单位诚信承诺书（盖章）",
                "review_result": overall,
                "rationale": notes or "详见 completed.integrity_commitment_review。",
            }
        ]
    return out


def build_sr019_002_programmatic_review(
    integrity_bundle: dict[str, Any] | None,
) -> dict[str, Any]:
    """SR-019-002 负责人诚信承诺书（签字）。"""
    b = integrity_bundle or {}
    lr = b.get("leader_results") if isinstance(b.get("leader_results"), list) else []
    st = str(b.get("status") or "")

    checks: list[dict[str, Any]] = []
    for r in lr:
        if not isinstance(r, dict):
            continue
        rr = r.get("status")
        chk = {
            "check_id": f"CHK-SR019002-P-{len(checks)}",
            "title": f"负责人诚信承诺：{r.get('expected_name')}",
            "review_result": (
                "通过"
                if rr == "ok"
                else ("不通过" if rr == "missing" else "疑似有问题")
            ),
            "rationale": str(r.get("rationale") or ""),
            "matched_page": r.get("matched_page"),
        }
        checks.append(chk)

    if st in ("skipped_no_pdf", "skipped_no_vision", "no_commitment_pages"):
        overall = "疑似有问题"
        notes = f"诚信承诺书审查依赖 PDF 与视觉；当前 status={st}。"
    elif st == "ok" and not lr:
        overall = "疑似有问题"
        notes = "抽取未识别项目负责人/课题负责人名单，无法核对个人承诺书。"
    else:
        overall = _rollup_conclusion(
            [{"status": x.get("status")} for x in lr if isinstance(x, dict)]
        )
        notes = None

    out: dict[str, Any] = {
        "schema_version": "1.0.0",
        "rule_code": "SR-019-002",
        "check_standard": "项目负责人及各课题负责人须提供本人签字的诚信承诺书（视觉核验）。",
        "overall_review_result": overall,
        "integrity_status": st,
        "checks": checks,
        "notes": notes,
    }
    if not checks:
        out["checks"] = [
            {
                "check_id": "CHK-SR019002-SUMMARY",
                "title": "负责人诚信承诺书（签字）",
                "review_result": overall,
                "rationale": notes or "详见 completed.integrity_commitment_review。",
            }
        ]
    return out


def attach_sr019_001_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    return attach_programmatic_to_items_by_code(
        merged_items, "SR-019-001", programmatic
    )


def attach_sr019_002_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    return attach_programmatic_to_items_by_code(
        merged_items, "SR-019-002", programmatic
    )
