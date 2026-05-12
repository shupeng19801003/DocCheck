"""SR-021 签字盖章：基于 ``signature_stamp_audit`` 程序化结论（不送审查 LLM）。"""

from __future__ import annotations

from typing import Any

from app.signature_stamp_audit import map_checklist_status_to_review_result
from app.programmatic_common import attach_programmatic_to_items_by_code


def _rollup_programmatic(rows: list[dict[str, Any]]) -> str:
    """仅统计 counts_toward_overall_worst 的子项及其 status。"""
    consider: list[dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("counts_toward_overall_worst") is False:
            continue
        consider.append(r)
    if not consider:
        return "疑似有问题"

    statuses = [str(x.get("status") or "uncertain") for x in consider]

    def is_missing(s: str) -> bool:
        return s.startswith("missing")

    if any(is_missing(s) for s in statuses):
        return "不通过"
    if any(s != "ok" for s in statuses):
        return "疑似有问题"
    return "通过"


def build_sr021_programmatic_review(
    signature_stamp_audit: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """由 ``completed.signature_stamp_audit`` 拼装 SR-021 程序化块。"""
    audit = signature_stamp_audit if isinstance(signature_stamp_audit, dict) else None
    if not audit:
        return None

    st_audit = str(audit.get("status") or "").strip().lower()
    if st_audit == "skipped_checklist_invalid":
        warns = audit.get("warnings")
        nw = warns[0] if isinstance(warns, list) and warns else "checklist_invalid"
        return {
            "rule_code": "SR-021",
            "overall_check_id": "CHK-SR021-OVERALL",
            "overall_review_result": "疑似有问题",
            "notes": str(nw),
            "checks": [
                {
                    "check_id": "CHK-SR021-CHECKLIST",
                    "title": "签章巡检",
                    "review_result": "疑似有问题",
                    "rationale": f"signature_stamp_audit 不可用：{nw}",
                }
            ],
        }

    crs = (
        audit.get("checklist_results")
        if isinstance(audit.get("checklist_results"), list)
        else []
    )
    checks: list[dict[str, Any]] = []
    for r in crs:
        if not isinstance(r, dict):
            continue
        iid = str(r.get("id") or "").strip()
        chk_id = str(r.get("check_id") or f"CHK-SR021-{iid}")
        lbl = str(r.get("label_zh") or iid)
        rr = map_checklist_status_to_review_result(str(r.get("status") or ""))
        why = str(r.get("rationale") or "").strip()
        chk: dict[str, Any] = {
            "check_id": chk_id,
            "title": lbl,
            "review_result": rr,
            "rationale": why or chk_id,
        }
        chk["counts_toward_overall_worst"] = (
            False if r.get("counts_toward_overall_worst") is False else True
        )
        if r.get("source"):
            chk["source"] = r.get("source")
        checks.append(chk)

    worst = _rollup_programmatic(list(crs) if crs else [])
    warns = audit.get("warnings")
    nw = warns[0] if isinstance(warns, list) and warns else None
    nb: dict[str, Any] = {
        "rule_code": "SR-021",
        "overall_check_id": "CHK-SR021-OVERALL",
        "overall_review_result": worst,
        "notes": nw or st_audit or None,
        "checks": checks,
    }
    return nb


def attach_sr021_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic_block: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    return attach_programmatic_to_items_by_code(
        merged_items, "SR-021", programmatic_block
    )
