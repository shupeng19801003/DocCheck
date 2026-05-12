# -*- coding: utf-8 -*-
"""One-off exporter: Excel 形式审查要点 -> `docs/formal-review-rules-2026.json`（FR，L1 对照用）。

默认审查规则包请以管理表导出为准：`_tools/extract_sr_mgmt_rules.py` -> `formal-review-rules-SR-2026.json`。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from openpyxl import load_workbook

XLSX = Path(r"D:\项目资料\能源实验室\项目文档审核\形式审查要点【2026】.xlsx")
OUT_DIR = Path(__file__).resolve().parents[1] / "docs"


def slug(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"\s+", "_", s)
    s = re.sub(r"[（）()/、，。；：√\[\]「」]", "", s)
    return s[:80] if len(s) > 80 else s


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(XLSX, data_only=True)
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()

    header_idx = None
    for i, row in enumerate(rows):
        if row and row[0] == "类别":
            header_idx = i
            break
    if header_idx is None:
        raise SystemExit("header row not found")

    # Cols (0-based): A类别 B审查事项 C指南要求 D工作方案核对 E处置结论 F勾选
    cat_col = 0
    sub_col = 1
    guide_col = 2
    scheme_col = 3
    disposition_col = 4

    items: list[dict] = []
    ui_rows: list[dict] = []
    last_cat = ""
    seq = 0

    def push(
        *,
        cat: str,
        sub_title: str,
        guide_text: object,
        scheme_text: object,
        disposition_hint: object = None,
        checklisted: object = None,
    ) -> None:
        nonlocal seq
        gt = guide_text if guide_text is not None else ""
        st = scheme_text if scheme_text is not None else ""
        if isinstance(gt, str):
            gt = gt.strip()
        if isinstance(st, str):
            st = st.strip()
        if isinstance(gt, str) and gt == "" and isinstance(st, str) and st == "":
            return
        seq += 1
        safe_title = sub_title.strip() if sub_title and str(sub_title).strip() else f"条目{seq}"
        item_id = f"FR2026-{seq:03d}_{slug(cat)}_{slug(safe_title)}"
        disposition = disposition_hint.strip() if isinstance(disposition_hint, str) else None
        listed = False
        if checklisted == "√" or checklisted is True:
            listed = True

        rule_item = {
            "id": item_id,
            "category": cat.strip(),
            "title": safe_title,
            "source": {"ruleset_id": "形式审查要点【2026】", "spreadsheet_sheet": ws.title},
            "guide_requirement": gt,
            "workscheme_alignment": st,
            "excel_disposition_hint": disposition,
            "excel_checklisted": listed,
            "check_profile": {
                "mode": "hybrid",
                "programmatic": {"type": "none", "hint": None},
                "llm_focus": "对照 guide_requirement 与申报书 PDF 中与该要点相关的章节与附件材料做证据抽取与一致性判断",
            },
            "section_hints": [],
        }
        items.append(rule_item)
        subtitle = (
            (gt[:120] + "…")
            if isinstance(gt, str) and len(gt) > 120
            else gt
        )
        if (not subtitle or str(subtitle).strip() == "") and isinstance(st, str) and st.strip():
            subtitle = st[:160] + ("…" if len(st) > 160 else "")

        ui_rows.append(
            {
                "rule_id": item_id,
                "sort_order": seq,
                "enabled_default": True,
                "category": cat.strip(),
                "display_title": safe_title,
                "display_subtitle": subtitle,
                "excel_disposition_hint": disposition,
                "excel_checklisted": listed,
                "operator_note": "「疑似有问题」表示自动结论可信度不足，需人工复核。",
            }
        )

    for row in rows[header_idx + 2 :]:
        if not row or all(c is None or str(c).strip() == "" for c in row[:6]):
            continue
        cat_cell = row[cat_col] if cat_col < len(row) else None
        if cat_cell and str(cat_cell).strip():
            last_cat = str(cat_cell).strip()
        sub_cell = row[sub_col] if sub_col < len(row) else None
        guide = row[guide_col] if guide_col < len(row) else None
        scheme = row[scheme_col] if scheme_col < len(row) else None
        disposition = row[disposition_col] if disposition_col < len(row) else None
        check_mark = row[5] if len(row) > 5 else None

        sub_title = ""
        if sub_cell and str(sub_cell).strip():
            sub_title = str(sub_cell).strip()
        else:
            # 无子列标题时，用指南首行片段做标题
            if isinstance(guide, str) and guide.strip():
                sub_title = guide.strip().split("。")[0][:40]
            elif isinstance(scheme, str) and scheme.strip():
                sub_title = scheme.strip().split("。")[0][:40]

        push(
            cat=last_cat or "未分类",
            sub_title=sub_title,
            guide_text=guide,
            scheme_text=scheme,
            disposition_hint=disposition,
            checklisted=check_mark,
        )

    rules_doc = {
        "ruleset_id": "形式审查要点【2026】",
        "ruleset_version": "2026-01",
        "$comment": "由 extract_rules_from_xlsx.py 自 Excel 导出；实现侧可增补 section_hints",
        "items": items,
    }

    ui_doc = {
        "schema_version": "1.0.0",
        "ruleset_id": rules_doc["ruleset_id"],
        "ruleset_version": rules_doc["ruleset_version"],
        "rules": sorted(ui_rows, key=lambda x: x["sort_order"]),
    }

    OUT_DIR.joinpath("formal-review-rules-2026.json").write_text(
        json.dumps(rules_doc, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    OUT_DIR.joinpath("review-rules-ui-list.json").write_text(
        json.dumps(ui_doc, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("wrote", len(items), "items to", OUT_DIR)


if __name__ == "__main__":
    main()
