# -*- coding: utf-8 -*-
"""Export SR rules from `2026 年项目形式审查规则及管理表.xlsx` → docs/*.json."""

from __future__ import annotations

import json
from pathlib import Path

from openpyxl import load_workbook

XLSX = Path(r"D:\项目资料\能源实验室\项目文档审核\2026 年项目形式审查规则及管理表.xlsx")
SHEET = "审查规则清单"
OUT_DIR = Path(__file__).resolve().parents[1] / "docs"


def severity_from_disposition(text: object) -> str:
    if not isinstance(text, str):
        return "unknown"
    t = text.strip()
    if "形式审查不通过" in t or t == "形式审查不通过":
        return "hard_fail"
    if "补充" in t and "修改" in t:
        return "supplement"
    return "unknown"


def norm(v: object) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return s


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(XLSX, data_only=True)
    ws = wb[SHEET]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()

    header = rows[0]
    assert header[0] == "规则编号"

    items: list[dict] = []
    ui_rules: list[dict] = []

    for ridx, row in enumerate(rows[1:], start=2):
        code = norm(row[0]) if len(row) > 0 else ""
        if not code or not code.startswith("SR-"):
            continue

        category = norm(row[1])
        review_type = norm(row[2])
        review_standard = norm(row[3])
        specifics = norm(row[4])
        disposition = norm(row[5]) if len(row) > 5 else ""
        focus = norm(row[6]) if len(row) > 6 else ""
        human_result = norm(row[7]) if len(row) > 7 else ""

        sev = severity_from_disposition(disposition)
        n = len(items) + 1

        item = {
            "id": code,
            "rule_code": code,
            "category": category,
            "review_type": review_type,
            "review_standard": review_standard,
            "specific_requirements": specifics,
            "excel_disposition": disposition,
            "severity": sev,
            "review_focus": focus or None,
            "excel_human_result_column": human_result or None,
            "source": {
                "management_workbook": XLSX.name,
                "sheet": SHEET,
                "row": ridx,
            },
            "check_profile": {
                "mode": "hybrid",
                "programmatic": {"type": "none", "hint": None},
                "llm_focus": (
                    "结合 review_standard 与 specific_requirements，"
                    "在申报书 PDF 中检索证据并给出三态结论（通过/不通过/疑似有问题）。"
                ),
            },
            "section_hints": [],
        }
        items.append(item)

        subtitle = review_standard
        if len(subtitle) > 160:
            subtitle = subtitle[:160] + "…"

        ui_rules.append(
            {
                "rule_id": code,
                "sort_order": n,
                "enabled_default": True,
                "category": category,
                "review_type": review_type,
                "display_title": review_type or code,
                "display_subtitle": subtitle,
                "severity": sev,
                "excel_disposition": disposition,
                "review_focus": focus or None,
                "operator_note": (
                    "「疑似有问题」表示自动结论可信度不足，需人工复核。"
                ),
            }
        )

    rules_doc = {
        "ruleset_id": "2026年项目形式审查规则及管理表",
        "ruleset_version": "2026-01",
        "$comment": "由 _tools/extract_sr_mgmt_rules.py 自管理表「审查规则清单」导出，为默认机器审查规则包（SR-001 起）。",
        "items": items,
    }

    ui_doc = {
        "schema_version": "1.0.0",
        "ruleset_id": rules_doc["ruleset_id"],
        "ruleset_version": rules_doc["ruleset_version"],
        "rules": ui_rules,
    }

    OUT_DIR.joinpath("formal-review-rules-SR-2026.json").write_text(
        json.dumps(rules_doc, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    OUT_DIR.joinpath("review-rules-ui-list.json").write_text(
        json.dumps(ui_doc, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("wrote", len(items), "SR rules to", OUT_DIR)


if __name__ == "__main__":
    main()
