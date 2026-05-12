"""completed 负载装配：满足 PRD §9.3 顶层键（与 Worker 内 `run_job_pipeline_sync` 配套）。"""

from __future__ import annotations

from typing import Any

from app.extract.models import (
    ExtractedApplicationProfile,
    FundsBlock,
    PersonsBlock,
    ProjectBlock,
)
from app.section_index_v2 import default_not_found_v2_blocks

# 未传入 meta_limitations 时的兜底说明（与 job_pipeline 默认 limitations 区分）
DEFAULT_LIMITATIONS_FALLBACK: list[str] = [
    "申报书抽取以启发式与可选 LLM 为主；复杂表格/OCR 可单独立项。",
    "matching_funds_consistency：启用对账后仍为启发式；版式复杂时可能 inconclusive。",
]


def _minimal_failed_extract_dict() -> dict[str, Any]:
    return ExtractedApplicationProfile(
        extraction_status="failed",
        extraction_methods=[],
        project=ProjectBlock(),
        persons=PersonsBlock(),
        topics=[],
        funds=FundsBlock(ambiguities=[]),
    ).to_response_dict()


def _default_not_found_mandatory_blocks() -> list[dict[str, Any]]:
    """无 `section_page_index` 时占位（v2 schema：项目基本信息表 + 附件子项）。"""
    return default_not_found_v2_blocks()


def build_completed_payload(
    *,
    job_id: str,
    schema_version: str,
    ruleset_id: str,
    ruleset_version: str,
    page_count: int,
    document_filename: str | None,
    model_name: str,
    section_page_index: dict[str, Any] | None = None,
    extracted_application_profile: dict[str, Any] | None = None,
    matching_funds_consistency: dict[str, Any] | None = None,
    integrity_commitment_review: dict[str, Any] | None = None,
    signature_stamp_audit: dict[str, Any] | None = None,
    business_license_scan_extractions: dict[str, Any] | None = None,
    items: list[dict[str, Any]] | None = None,
    summary: dict[str, Any] | None = None,
    meta_warnings: list[str] | None = None,
    meta_limitations: list[str] | None = None,
    catalog_schema_version: str | None = None,
    meta_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spi = section_page_index
    if spi is None:
        spi = {
            "schema_version": "2.0.0",
            "blocks": _default_not_found_mandatory_blocks(),
        }

    eap = (
        extracted_application_profile
        if extracted_application_profile is not None
        else _minimal_failed_extract_dict()
    )

    merged_items = list(items if items is not None else [])
    summ = summary
    if summ is None:
        summ = {
            "counts": {"通过": 0, "不通过": 0, "疑似有问题": 0, "关闭审查": 0},
            "by_category": [],
            "record_table_compat": {
                "passed_rule_count": 0,
                "failed_rule_count": 0,
                "supplement_material_rule_count": 0,
                "overall_note": "无 items",
            },
        }

    limitations = (
        list(meta_limitations)
        if meta_limitations is not None
        else list(DEFAULT_LIMITATIONS_FALLBACK)
    )
    meta: dict[str, Any] = {
        "page_count": page_count,
        "document_filename": document_filename,
        "limitations": limitations,
        "warnings": list(meta_warnings or []),
    }
    if catalog_schema_version:
        meta["catalog_schema_version"] = catalog_schema_version
    if meta_extra:
        for k, v in meta_extra.items():
            if v is not None:
                meta[k] = v

    return {
        "schema_version": schema_version,
        "job_id": job_id,
        "status": "completed",
        "ruleset_id": ruleset_id,
        "ruleset_version": ruleset_version,
        "items": merged_items,
        "summary": summ,
        "section_page_index": spi,
        "extracted_application_profile": eap,
        "matching_funds_consistency": matching_funds_consistency,
        "integrity_commitment_review": integrity_commitment_review,
        "signature_stamp_audit": signature_stamp_audit,
        "business_license_scan_extractions": (
            business_license_scan_extractions
            if isinstance(business_license_scan_extractions, dict)
            else {
                "schema_version": "1.0.0",
                "status": "absent",
                "warnings": [],
                "extractions": [],
            }
        ),
        "model": {"provider": "openai_compatible", "model_name": model_name},
        "meta": meta,
    }


def build_minimal_placeholder_completed(
    *,
    job_id: str,
    schema_version: str,
    ruleset_id: str,
    ruleset_version: str,
    page_count: int,
    document_filename: str | None,
    model_name: str,
) -> dict[str, Any]:
    """测试/演示用：无 PDF、无规则时的最小 completed（非生产路径）。"""
    return build_completed_payload(
        job_id=job_id,
        schema_version=schema_version,
        ruleset_id=ruleset_id,
        ruleset_version=ruleset_version,
        page_count=page_count,
        document_filename=document_filename,
        model_name=model_name,
        meta_limitations=[
            "演示/最小负载：未走完整流水线；必选块为占位、无 LLM 审查结果。",
        ],
    )


# 旧名兼容（PR-5 前外部脚本可能引用）
build_stub_completed = build_minimal_placeholder_completed

# 旧常量名（若有引用）
DEFAULT_LIMITATIONS_AFTER_OUTLINE = DEFAULT_LIMITATIONS_FALLBACK
