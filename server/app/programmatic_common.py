"""程序化审查公共助手：将 ``build_srXXX_programmatic_review`` 产出的块写入 items[i] 顶层。

A 档（SR-001/002/004/013/014/024/028/029/030/031/033）由该助手统一定论：

- ``conclusion`` ← ``programmatic_block.overall_review_result``（"未检" 归并到 "疑似有问题"）
- ``rationale`` ← 由 ``checks[]`` 拼装的可读说明（含字段缺失原因，便于人工核对/运维改进）
- ``evidence`` ← 空列表（程序化审查不引用页码 quote）
- ``review_method`` ← ``"programmatic"``
- ``sub_checks`` ← 仅当 conclusion ∈ {"不通过", "疑似有问题"} 时透传 ``checks[]``

不再写入 ``programmatic_srXXX`` 顶层并列字段（PR-SR 单结论改造）。
"""

from __future__ import annotations

from typing import Any

# 暴露给前端的最终三态（"未检" 折叠为 "疑似有问题"，但 rationale 会带"未检测"提示）
_FINAL_CONCLUSIONS: frozenset[str] = frozenset({"通过", "不通过", "疑似有问题"})


def _normalize_conclusion(overall: Any) -> str:
    if isinstance(overall, str) and overall in _FINAL_CONCLUSIONS:
        return overall
    return "疑似有问题"


def _build_rationale_from_block(block: dict[str, Any]) -> str:
    """根据程序化块的 overall + checks 拼出一条人类可读的 rationale。"""
    overall = block.get("overall_review_result")
    checks = block.get("checks") if isinstance(block.get("checks"), list) else []
    notes = block.get("notes")

    if overall == "通过":
        titles = [str(c.get("title") or "").strip() for c in checks if isinstance(c, dict)]
        titles = [t for t in titles if t]
        if titles:
            return "程序化核验通过：" + "、".join(titles) + "。"
        return "程序化核验通过。"

    if overall == "未检":
        # 通常是字段缺失导致无法核验；保留 notes 作为运维改进信号
        head = "程序化项无法核验（结论=未检，归并为「疑似有问题」）。"
        if notes:
            return head + " " + str(notes)
        return head

    # 不通过 / 疑似有问题：聚合所有"非通过"子项的 rationale
    parts: list[str] = []
    for c in checks:
        if not isinstance(c, dict):
            continue
        rr = c.get("review_result")
        if rr in {"不通过", "疑似有问题", "未检"}:
            title = str(c.get("title") or "").strip()
            why = str(c.get("rationale") or "").strip()
            if title and why:
                parts.append(f"[{title}：{rr}] {why}")
            elif why:
                parts.append(f"[{rr}] {why}")
            elif title:
                parts.append(f"[{title}：{rr}]")

    if not parts:
        if notes:
            return str(notes)
        return f"程序化核验结论为「{overall}」，但无可读的子项说明。"
    return "；".join(parts)


def apply_programmatic_to_item(
    item: dict[str, Any],
    programmatic_block: dict[str, Any] | None,
) -> dict[str, Any]:
    """将程序化块装配到单个 item 顶层（就地修改并返回）。

    若 ``programmatic_block`` 为 None / 非 dict，仅设置 ``review_method`` 与
    "疑似有问题" 占位，不抛错。
    """
    if not isinstance(programmatic_block, dict):
        item["conclusion"] = "疑似有问题"
        item["rationale"] = "程序化审查未产生结果（block 为空）。"
        item["evidence"] = []
        item["review_method"] = "programmatic"
        item["sub_checks"] = None
        return item

    overall_raw = programmatic_block.get("overall_review_result")
    conclusion = _normalize_conclusion(overall_raw)
    item["conclusion"] = conclusion
    item["rationale"] = _build_rationale_from_block(programmatic_block)
    item["evidence"] = []
    item["review_method"] = "programmatic"

    checks = programmatic_block.get("checks") if isinstance(programmatic_block.get("checks"), list) else None
    if conclusion in {"不通过", "疑似有问题"} and checks:
        item["sub_checks"] = checks
    else:
        item["sub_checks"] = None

    return item


def attach_programmatic_to_items_by_code(
    merged_items: list[dict[str, Any]],
    rule_code: str,
    programmatic_block: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """通用 attach 实现：定位 ``rule_code`` 一致的 item 并写入顶层结论/方法/子项。

    返回新列表（浅拷贝命中行），保持现有 attach 函数的纯净语义。
    """
    if not programmatic_block:
        return merged_items
    target = rule_code.strip().upper()
    out: list[dict[str, Any]] = []
    for it in merged_items:
        if not isinstance(it, dict):
            out.append(it)
            continue
        code = str(it.get("rule_code") or it.get("id") or "").strip().upper()
        if code == target:
            row = dict(it)
            apply_programmatic_to_item(row, programmatic_block)
            out.append(row)
        else:
            out.append(it)
    return out
