"""由 items[].conclusion 汇总 summary（PRD §10.3）。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def _disposition_buckets(excel_disp: Any) -> tuple[bool, bool]:
    s = str(excel_disp or "")
    hard = "形式审查不通过" in s or "不通过" == s.strip()
    supp = "补充" in s or "修改" in s
    return hard, supp


def build_summary_from_merged_items(merged_items: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"通过": 0, "不通过": 0, "疑似有问题": 0, "关闭审查": 0}

    cats: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in merged_items:
        con = it.get("conclusion")
        if con not in counts:
            con = "疑似有问题"
        counts[con] += 1
        cat = str(it.get("category") or "未分类")
        cats[cat].append(it)

    by_category: list[dict[str, Any]] = []
    for cat in sorted(cats.keys()):
        rows = cats[cat]
        enabled = len(rows)
        hard_fail_rule_count = 0
        supplement_rule_count = 0
        for r in rows:
            h, s = _disposition_buckets(r.get("excel_disposition"))
            if h:
                hard_fail_rule_count += 1
            if s:
                supplement_rule_count += 1
        rc = {"通过": 0, "不通过": 0, "疑似有问题": 0, "关闭审查": 0}
        for r in rows:
            c = r.get("conclusion")
            if c not in rc:
                c = "疑似有问题"
            rc[c] += 1
        by_category.append(
            {
                "category": cat,
                "enabled_rule_count": enabled,
                "hard_fail_rule_count": hard_fail_rule_count,
                "supplement_rule_count": supplement_rule_count,
                "result_counts": rc,
            }
        )

    return {
        "counts": counts,
        "by_category": by_category,
        "record_table_compat": {
            "passed_rule_count": counts["通过"],
            "failed_rule_count": counts["不通过"],
            "supplement_material_rule_count": counts["疑似有问题"],
            "overall_note": "自动统计，仅反映本次请求启用的规则子集与模型输出，不与人工形式审查结论强制一致",
        },
    }
