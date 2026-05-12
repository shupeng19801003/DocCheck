"""
同步流水线：PDF → 提纲 → 抽取 → 配套对账 → LLM 审 SR → summary → completed。
供 asyncio.to_thread 调用，避免阻塞事件循环。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app.catalog import get_catalog_cached, resolve_catalog_path
from app.config import Settings
from app.context_builder import (
    build_section_prioritized_context,
    concat_focus_blocks_text,
)
from app.extract.models import ExtractedApplicationProfile
from app.extract.orchestrator import (
    merge_topics_funds_into_extracted_dict,
    run_application_profile_extraction,
)
from app.extract.extracted_merge import apply_llm_increment_to_extracted
from app.extract.llm_extractor import call_unified_profile_extraction_llm
from app.matching_funds import build_matching_funds_consistency
from app.outline import locate_mandatory_blocks_and_outline
from app.section_index_v2 import build_top_level_section_page_index
from app.pdf_extract import extract_pdf_for_pipeline
from app.review_llm import (
    apply_review_closed_overlay_to_merged_items,
    build_review_context_with_extracted_facts,
    merge_rule_definitions_with_review,
    parse_content_subject_codes_csv,
    prefill_closed_sr_rules,
    prefill_content_subject_reviews,
    run_llm_rule_batches,
)
from app.errors import JobCancelled, safe_error_str
from app.external.qichacha import enrich_profile_registration_dates
from app.rules_loader import try_load_default_rules
from app.rules_parameters import apply_ruleset_parameters_deepcopy
from app.payload.completed import build_completed_payload
from app.programmatic_sr001 import (
    attach_sr001_programmatic_to_items,
    build_sr001_programmatic_review,
)
from app.programmatic_sr002 import (
    attach_sr002_programmatic_to_items,
    build_sr002_programmatic_review,
)
from app.programmatic_sr004 import (
    attach_sr004_programmatic_to_items,
    build_sr004_programmatic_review,
)
from app.programmatic_sr013 import (
    attach_sr013_001_programmatic_to_items,
    attach_sr013_002_programmatic_to_items,
    build_sr013_001_programmatic_review,
    build_sr013_002_programmatic_review,
)
from app.programmatic_sr014 import (
    attach_sr014_programmatic_to_items,
    build_sr014_programmatic_review,
)
from app.programmatic_sr033 import (
    attach_sr033_programmatic_to_items,
    build_sr033_programmatic_review,
)
from app.programmatic_sr028_029 import (
    attach_sr028_programmatic_to_items,
    build_sr028_programmatic_review,
)
from app.programmatic_sr029_031 import (
    attach_sr029_programmatic_to_items,
    attach_sr030_programmatic_to_items,
    attach_sr031_programmatic_to_items,
    build_sr029_programmatic_review,
    build_sr030_programmatic_review,
    build_sr031_programmatic_review,
)
from app.programmatic_sr024 import (
    attach_sr024_programmatic_to_items,
    build_sr024_programmatic_review,
)
from app.integrity_commitment import (
    attach_sr019_001_programmatic_to_items,
    attach_sr019_002_programmatic_to_items,
    build_sr019_001_programmatic_review,
    build_sr019_002_programmatic_review,
    run_integrity_commitment_review,
)
from app.programmatic_sr021 import (
    attach_sr021_programmatic_to_items,
    build_sr021_programmatic_review,
)
from app.signature_stamp_audit import run_signature_stamp_audit
from app.extract.business_license_vision import run_business_license_scan_extractions
from app.evidence_enrich import enrich_review_items_evidence_poi
from app.summary_aggregate import build_summary_from_merged_items

_DEFAULT_LIMITATIONS: list[str] = [
    "extracted_application_profile：仍可接表格解析/OCR；课题与分项经费已由必选块聚焦启发式 + 可选 LLM 补全（M3）。",
    "matching_funds_consistency：承诺书金额为启发式抽取，复杂版式需在后续版本强化。",
    "LLM：正文按 section_page_index / 提纲裁剪后拼接，仍可能超长截断；结论仅供辅助，须人工终审。",
    "运维：多实例建议 Redis + 任务队列；FORMAL_REVIEW_REDIS_URL 仅占位；扫描件 OCR 可单独立项。",
]

# A 档：纯程序化审查，不进入 LLM 批次。结论由 attach_srXXX_programmatic_to_items 写入 item 顶层。
TIER_A_RULES: frozenset[str] = frozenset(
    {
        "SR-001",
        "SR-002",
        "SR-004",
        "SR-013-001",
        "SR-013-002",
        "SR-014",
        "SR-019-001",
        "SR-019-002",
        "SR-021",
        "SR-024",
        "SR-028",
        "SR-029",
        "SR-030",
        "SR-031",
        "SR-033",
    }
)


def _normalize_rule_code(rule: dict[str, Any]) -> str:
    return str(rule.get("rule_code") or rule.get("id") or "").strip().upper()


def run_job_pipeline_sync(
    settings: Settings,
    job_id: str,
    pdf_bytes: bytes | None,
    filename: str | None,
    rules_data: dict[str, Any] | None,
    *,
    ruleset_parameters: dict[str, Any] | None = None,
    review_prompt: str | None = None,
    cancel_requested: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    def _raise_if_cancelled() -> None:
        if cancel_requested is not None and cancel_requested():
            raise JobCancelled()

    t0 = time.perf_counter()
    meta_warnings: list[str] = []
    ruleset_id = "unknown"
    ruleset_version = "unknown"
    extract_llm_usage: dict[str, Any] | None = None

    rules_payload_in: dict[str, Any] | None = rules_data
    if rules_payload_in is None:
        rid, rver, rp = try_load_default_rules(settings.default_rules_path)
        ruleset_id, ruleset_version, rules_payload_in = rid, rver, rp
        if rules_payload_in is None:
            meta_warnings.append("default_rules_load_failed")

    else:
        ruleset_id = str(rules_payload_in.get("ruleset_id") or ruleset_id)
        ruleset_version = str(rules_payload_in.get("ruleset_version") or ruleset_version)

    rules_payload: dict[str, Any] | None = None
    if rules_payload_in is not None:
        rules_payload = apply_ruleset_parameters_deepcopy(
            rules_payload_in, ruleset_parameters
        )
    rule_items = (
        rules_payload.get("items") if isinstance(rules_payload, dict) else None
    )
    if not isinstance(rule_items, list):
        rule_items = []

    _raise_if_cancelled()

    limitations = list(_DEFAULT_LIMITATIONS)

    page_count = 0
    page_texts: list[str] = []
    if pdf_bytes:
        page_count, page_texts, pdf_w = extract_pdf_for_pipeline(
            pdf_bytes, max_pages=settings.max_pdf_pages
        )
        meta_warnings.extend(pdf_w)

    catalog_schema_version: str | None = None
    section_page_index = None
    document_outline = None

    if not pdf_bytes or page_count == 0:
        first_lim = (
            "PDF 已加密且无法以空口令打开；请先解密后上传。"
            if pdf_bytes and "pdf_encrypted" in meta_warnings
            else "未提供 PDF 或 PDF 无法解析（页数为 0）；LLM 与配套对账缺乏正文依据。"
        )
        limitations = [first_lim, *_DEFAULT_LIMITATIONS[1:]]
    elif page_texts:
        total_chars = sum(len(t.strip()) for t in page_texts)
        if total_chars < 80:
            meta_warnings.append("extracted_text_very_short")
            limitations.append(
                "正文过少：疑似扫描件或无效文字层；完整字段抽取建议接 OCR。"
            )
        try:
            cat_path = resolve_catalog_path(settings.proposal_catalog_path)
            catalog = get_catalog_cached(str(cat_path.resolve()))
            catalog_schema_version = catalog.schema_version
            section_page_index, document_outline, ow = (
                locate_mandatory_blocks_and_outline(
                    page_texts=page_texts,
                    catalog=catalog,
                    pdf_bytes=pdf_bytes,
                )
            )
            meta_warnings.extend(ow)
        except FileNotFoundError as e:
            limitations.append(f"章节词表不可用：{e}")
        except OSError as e:
            limitations.append(f"读取章节词表失败：{e}")
        except Exception as e:  # pragma: no cover
            limitations.append(f"提纲定位失败：{safe_error_str(e)}")

    extracted: ExtractedApplicationProfile
    if settings.enable_extraction:
        extracted = run_application_profile_extraction(
            page_texts=page_texts,
            pdf_bytes=pdf_bytes if pdf_bytes else None,
            _section_page_index=section_page_index
            if isinstance(section_page_index, dict)
            else None,
            _settings=settings,
        )
    else:
        extracted = ExtractedApplicationProfile(
            extraction_status="failed",
            extraction_methods=[],
        )
        limitations.append(
            "已按配置跳过申报书结构化抽取（FORMAL_REVIEW_ENABLE_EXTRACTION=0）。"
        )
    extracted_dict = extracted.to_response_dict()
    extracted_dict["_semantics_zh"] = {
        "页码位置": "completed.section_page_index.blocks：page_range（start/end，1-based）、primary_page（模型判定的主峰页）、page_range_zh（如「第3–5页」）。document_outline.sections 同样有页码字段。",
        "申报书基本信息": "completed.extracted_application_profile：project（项目类型/牵头单位/参与单位）、persons（项目负责人/课题负责人/骨干/一般参与人等）、topics（课题设置摘要）、funds（项目与各课题经费，万元口径见 funds.unit）。",
    }

    spi_dict = section_page_index if isinstance(section_page_index, dict) else None
    if settings.enable_extraction:
        focus_blob = concat_focus_blocks_text(page_texts, spi_dict, max_chars=36_000)
        merge_topics_funds_into_extracted_dict(extracted_dict, focus_blob)

        has_key = bool(settings.llm_api_key.strip())
        if (
            settings.enable_extract_llm_enrich
            and has_key
            and focus_blob
            and len(focus_blob.strip()) >= 120
        ):
            inc, inc_usage = call_unified_profile_extraction_llm(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                snippet=focus_blob,
                timeout_s=min(90.0, settings.llm_http_timeout_s),
                max_retries=max(0, settings.llm_max_retries),
            )
            extract_llm_usage = inc_usage
            if inc:
                apply_llm_increment_to_extracted(extracted_dict, inc)
                mth = extracted_dict.get("extraction_methods")
                if isinstance(mth, list) and "llm_focus_enrich_v1" not in mth:
                    mth.append("llm_focus_enrich_v1")
    else:
        has_key = bool(settings.llm_api_key.strip())

    if ruleset_id == "unknown" and ruleset_version == "unknown":
        limitations.append(
            f"默认规则包未加载：检查 {settings.default_rules_path!r} 或在请求中上传 rules"
        )

    if (
        settings.enable_extraction
        and settings.enable_qichacha_lookup
        and settings.qichacha_mcp_url.strip()
    ):
        try:
            qcc_warns = enrich_profile_registration_dates(
                extracted_dict,
                mcp_url=settings.qichacha_mcp_url,
                bearer=settings.qichacha_mcp_bearer,
                db_path=settings.qichacha_cache_db_path,
                tool_name=settings.qichacha_mcp_tool,
                timeout_s=settings.qichacha_http_timeout_s,
                ttl_success_days=settings.qichacha_cache_ttl_success_days,
                ttl_fail_days=settings.qichacha_cache_ttl_fail_days,
            )
            meta_warnings.extend(qcc_warns)
        except Exception as e:  # pragma: no cover - 防御性
            meta_warnings.append(f"qichacha_lookup_error:{safe_error_str(e)}")

    vision_settings: dict[str, Any] | None = None
    if settings.enable_commitment_vision and settings.llm_api_key.strip():
        vision_settings = {
            "enabled": True,
            "base_url": settings.llm_base_url,
            "api_key": settings.llm_api_key,
            "model": settings.vision_llm_model,
            "timeout_s": settings.vision_llm_http_timeout_s,
            "max_retries": max(0, settings.vision_llm_max_retries),
            "max_pages": max(0, settings.vision_llm_max_pages),
            "cache_db_path": settings.vision_cache_db_path or None,
            "ttl_success_days": settings.vision_cache_ttl_success_days,
            "ttl_fail_days": settings.vision_cache_ttl_fail_days,
            "render_dpi": settings.vision_llm_render_dpi,
        }

    matching = build_matching_funds_consistency(
        page_texts=page_texts,
        extracted_application_profile=extracted_dict,
        tolerance_wan=settings.matching_tolerance_wan,
        enabled=settings.enable_matching_funds,
        section_page_index=spi_dict,
        pdf_bytes=pdf_bytes,
        vision_settings=vision_settings,
    )
    if isinstance(matching, dict):
        v_meta = matching.get("vision") or {}
        v_warns = v_meta.get("warnings") if isinstance(v_meta, dict) else None
        if isinstance(v_warns, list):
            for w in v_warns:
                meta_warnings.append(str(w))

    integrity_bundle: dict[str, Any] = run_integrity_commitment_review(
        extracted_application_profile=extracted_dict,
        pdf_bytes=pdf_bytes,
        page_texts=page_texts,
        section_page_index=spi_dict,
        vision_enabled=bool(
            settings.enable_commitment_vision and settings.llm_api_key.strip()
        ),
        vision=vision_settings,
    )
    if isinstance(integrity_bundle.get("warnings"), list):
        for w in integrity_bundle["warnings"]:
            meta_warnings.append(str(w))

    vision_sr021: dict[str, Any] | None = None
    if settings.enable_signature_stamp_vision and settings.llm_api_key.strip():
        vision_sr021 = {
            "enabled": True,
            "base_url": settings.llm_base_url,
            "api_key": settings.llm_api_key,
            "model": settings.vision_llm_model,
            "timeout_s": settings.vision_llm_http_timeout_s,
            "max_retries": max(0, settings.vision_llm_max_retries),
            "max_pages": max(0, settings.signature_stamp_vision_max_pages),
            "cache_db_path": settings.vision_cache_db_path or None,
            "ttl_success_days": settings.vision_cache_ttl_success_days,
            "ttl_fail_days": settings.vision_cache_ttl_fail_days,
            "render_dpi": settings.vision_llm_render_dpi,
        }

    signature_stamp_audit = run_signature_stamp_audit(
        checklist_path_str=settings.sr021_signature_stamp_checklist_path,
        pdf_bytes=pdf_bytes,
        page_texts=page_texts,
        section_page_index=spi_dict if isinstance(spi_dict, dict) else None,
        integrity_commitment_bundle=integrity_bundle,
        matching_funds_consistency=matching if isinstance(matching, dict) else None,
        vision_enabled=bool(
            settings.enable_signature_stamp_vision
            and settings.llm_api_key.strip()
        ),
        vision=vision_sr021,
    )
    if isinstance(signature_stamp_audit.get("warnings"), list):
        for w in signature_stamp_audit["warnings"]:
            meta_warnings.append(str(w))

    vision_business_license: dict[str, Any] | None = None
    if settings.enable_business_license_vision and settings.llm_api_key.strip():
        vision_business_license = {
            "enabled": True,
            "base_url": settings.llm_base_url,
            "api_key": settings.llm_api_key,
            "model": settings.vision_llm_model,
            "timeout_s": settings.vision_llm_http_timeout_s,
            "max_retries": max(0, settings.vision_llm_max_retries),
            "max_pages": max(0, settings.business_license_vision_max_pages),
            "cache_db_path": settings.vision_cache_db_path or None,
            "ttl_success_days": settings.vision_cache_ttl_success_days,
            "ttl_fail_days": settings.vision_cache_ttl_fail_days,
            "render_dpi": settings.vision_llm_render_dpi,
        }

    business_license_bundle = run_business_license_scan_extractions(
        pdf_bytes=pdf_bytes,
        page_texts=page_texts,
        section_page_index=spi_dict if isinstance(spi_dict, dict) else None,
        vision_enabled=vision_business_license is not None,
        vision=vision_business_license,
        max_pages=max(0, settings.business_license_vision_max_pages),
    )
    if isinstance(business_license_bundle.get("warnings"), list):
        for w in business_license_bundle["warnings"]:
            meta_warnings.append(str(w))

    spi_for_ctx = spi_dict if isinstance(spi_dict, dict) else None
    outline_for_ctx = (
        document_outline if isinstance(document_outline, dict) else None
    )
    ctx = build_section_prioritized_context(
        page_texts,
        section_page_index=spi_for_ctx,
        document_outline=outline_for_ctx,
        max_chars=settings.llm_max_input_chars,
    )
    if settings.enable_extraction:
        ctx = build_review_context_with_extracted_facts(
            context_text=ctx,
            extracted_application_profile=extracted_dict,
        )

    content_codes = parse_content_subject_codes_csv(
        settings.content_subject_rule_codes
    )
    mode = (settings.content_subject_review_mode or "soft").strip().lower()
    if mode not in ("soft", "always_suspect", "off"):
        mode = "soft"
        meta_warnings.append("content_subject_mode_invalid_reset_soft")

    pre: dict[str, dict[str, Any]] = {}
    if settings.enable_sr_review:
        pre = {
            **prefill_content_subject_reviews(mode, content_codes),
            **prefill_closed_sr_rules(rule_items),
        }
    skip = frozenset(pre.keys()) | TIER_A_RULES
    items_for_llm = [
        r for r in rule_items if _normalize_rule_code(r) not in skip
    ]
    softening = settings.enable_content_subject_softening and mode == "soft"

    _raise_if_cancelled()

    llm_map: dict[str, dict[str, Any]] = {}
    lw: list[str] = []
    sr_llm_usage: dict[str, Any] = {}
    if settings.enable_sr_review:
        if has_key:
            llm_map, lw, sr_llm_usage = run_llm_rule_batches(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                context_text=ctx,
                rule_items=items_for_llm,
                batch_size=settings.llm_rules_batch_size,
                content_softening=softening,
                content_subject_codes=content_codes,
                http_timeout_s=settings.llm_http_timeout_s,
                max_retries=max(0, settings.llm_max_retries),
                max_concurrent_batches=settings.llm_max_concurrent_sr_batches,
                sr_user_prompt_addon=review_prompt,
                cancel_requested=cancel_requested,
            )
    else:
        meta_warnings.append("sr_review_disabled_by_config")
    meta_warnings.extend(lw)
    merged_llm = {**pre, **llm_map}
    if not has_key and settings.enable_sr_review:
        limitations.append("未配置 FORMAL_REVIEW_LLM_API_KEY：全部规则结论记为「疑似有问题」。")

    merged_items = merge_rule_definitions_with_review(
        rule_items,
        merged_llm,
        no_api_key=(not has_key) and settings.enable_sr_review,
        review_disabled_reason=(
            None
            if settings.enable_sr_review
            else "已按配置关闭 SR 模型审查（FORMAL_REVIEW_ENABLE_SR_REVIEW=0）。"
        ),
        programmatic_codes=TIER_A_RULES,
    )
    sr001_programmatic = build_sr001_programmatic_review(extracted_dict)
    merged_items = attach_sr001_programmatic_to_items(
        merged_items, sr001_programmatic
    )
    sr002_programmatic = build_sr002_programmatic_review(
        extracted_dict,
        deadline=settings.sr002_registration_deadline,
        business_license_bundle=business_license_bundle,
    )
    merged_items = attach_sr002_programmatic_to_items(
        merged_items, sr002_programmatic
    )
    sr004_programmatic = build_sr004_programmatic_review(
        extracted_dict,
        birth_date_floor=settings.sr004_birth_date_floor,
        min_months_per_year=settings.sr004_min_months_per_year,
    )
    merged_items = attach_sr004_programmatic_to_items(
        merged_items, sr004_programmatic
    )
    sr013_001_programmatic = build_sr013_001_programmatic_review(extracted_dict)
    merged_items = attach_sr013_001_programmatic_to_items(
        merged_items, sr013_001_programmatic
    )
    sr013_002_programmatic = build_sr013_002_programmatic_review(extracted_dict)
    merged_items = attach_sr013_002_programmatic_to_items(
        merged_items, sr013_002_programmatic
    )
    sr014_programmatic = build_sr014_programmatic_review(extracted_dict)
    merged_items = attach_sr014_programmatic_to_items(
        merged_items, sr014_programmatic
    )
    sr024_programmatic = build_sr024_programmatic_review(
        extracted_dict,
        page_texts,
        spi_dict if isinstance(spi_dict, dict) else None,
    )
    merged_items = attach_sr024_programmatic_to_items(
        merged_items, sr024_programmatic
    )
    sr028_programmatic = build_sr028_programmatic_review(
        extracted_dict,
        matching if isinstance(matching, dict) else None,
        tolerance_wan=settings.matching_tolerance_wan,
    )
    merged_items = attach_sr028_programmatic_to_items(
        merged_items, sr028_programmatic
    )
    sr029_programmatic = build_sr029_programmatic_review(
        extracted_dict,
        matching if isinstance(matching, dict) else None,
    )
    merged_items = attach_sr029_programmatic_to_items(
        merged_items, sr029_programmatic
    )
    sr030_programmatic = build_sr030_programmatic_review(
        extracted_dict,
        matching if isinstance(matching, dict) else None,
    )
    merged_items = attach_sr030_programmatic_to_items(
        merged_items, sr030_programmatic
    )
    sr031_programmatic = build_sr031_programmatic_review(
        extracted_dict,
        matching if isinstance(matching, dict) else None,
    )
    merged_items = attach_sr031_programmatic_to_items(
        merged_items, sr031_programmatic
    )
    sr033_programmatic = build_sr033_programmatic_review(extracted_dict)
    merged_items = attach_sr033_programmatic_to_items(
        merged_items, sr033_programmatic
    )
    sr019_001_programmatic = build_sr019_001_programmatic_review(integrity_bundle)
    merged_items = attach_sr019_001_programmatic_to_items(
        merged_items, sr019_001_programmatic
    )
    sr019_002_programmatic = build_sr019_002_programmatic_review(integrity_bundle)
    merged_items = attach_sr019_002_programmatic_to_items(
        merged_items, sr019_002_programmatic
    )
    sr021_programmatic = build_sr021_programmatic_review(signature_stamp_audit)
    merged_items = attach_sr021_programmatic_to_items(
        merged_items, sr021_programmatic
    )

    if settings.enable_evidence_poi_enrich:
        enrich_review_items_evidence_poi(
            merged_items,
            pdf_bytes=pdf_bytes if pdf_bytes else None,
            page_texts=page_texts,
            page_count=page_count,
            meta_warnings=meta_warnings,
            section_page_index=spi_dict if isinstance(spi_dict, dict) else None,
            matching_funds=matching if isinstance(matching, dict) else None,
            integrity_review=integrity_bundle if isinstance(integrity_bundle, dict) else None,
            signature_stamp_audit=(
                signature_stamp_audit
                if isinstance(signature_stamp_audit, dict)
                else None
            ),
        )

    if settings.enable_sr_review:
        merged_items = apply_review_closed_overlay_to_merged_items(
            merged_items, rule_items
        )

    summary = build_summary_from_merged_items(merged_items)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    meta_extra: dict[str, Any] = {
        "pipeline_elapsed_ms": elapsed_ms,
        "ruleset_parameters_applied": bool(ruleset_parameters),
        "llm_review_context_mode": "section_page_index_prioritized",
        "content_subject_review_mode": mode,
        "enable_extraction": settings.enable_extraction,
        "enable_sr_review": settings.enable_sr_review,
        "enable_matching_funds": settings.enable_matching_funds,
        "enable_commitment_vision": settings.enable_commitment_vision,
        "enable_signature_stamp_vision": settings.enable_signature_stamp_vision,
        "enable_business_license_vision": settings.enable_business_license_vision,
        "vision_llm_model": settings.vision_llm_model,
        "llm_max_input_chars": settings.llm_max_input_chars,
        "llm_max_concurrent_sr_batches": settings.llm_max_concurrent_sr_batches,
        "llm_usage": {
            "sr_review": sr_llm_usage if isinstance(sr_llm_usage, dict) else {},
            "extract_enrich": extract_llm_usage,
        },
        "programmatic_sr002_detail": sr002_programmatic,
    }

    section_page_index_v2 = build_top_level_section_page_index(
        page_texts=page_texts,
        pdf_bytes=pdf_bytes,
        legacy_section_page_index=spi_dict,
    )

    _raise_if_cancelled()

    return build_completed_payload(
        job_id=job_id,
        schema_version=settings.response_schema_version,
        ruleset_id=ruleset_id,
        ruleset_version=ruleset_version,
        page_count=page_count,
        document_filename=filename,
        model_name=settings.llm_model,
        section_page_index=section_page_index_v2,
        extracted_application_profile=extracted_dict,
        matching_funds_consistency=matching,
        integrity_commitment_review=integrity_bundle,
        signature_stamp_audit=signature_stamp_audit,
        business_license_scan_extractions=business_license_bundle,
        items=merged_items,
        summary=summary,
        meta_warnings=meta_warnings,
        meta_limitations=limitations,
        catalog_schema_version=catalog_schema_version,
        meta_extra=meta_extra,
    )
