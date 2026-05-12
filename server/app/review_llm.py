"""OpenAI 兼容 API：分批审查 SR → items[].conclusion / rationale / evidence。"""

from __future__ import annotations

import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Callable
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from app.errors import JobCancelled, safe_error_str
from app.llm_capabilities import get_llm_supports_json_object, set_llm_supports_json_object
from app.logging_setup import get_structlog_logger
from app.prompt_safety import SYSTEM_MATERIAL_BOUNDARY_ZH, wrap_document_excerpt

DEFAULT_CONTENT_SUBJECT_CODES = frozenset({"SR-025", "SR-026", "SR-027"})

# 缺省暂行关闭（当规则条目不包含 ``review_closed`` 键时沿用本集，见 ``rule_entry_review_closed``）。
CLOSED_REVIEW_RULE_CODES: frozenset[str] = frozenset(
    {
        "SR-003",
        "SR-005",
        "SR-006",
        "SR-007",
        "SR-008",
        "SR-009",
        "SR-010",
        "SR-011",
        "SR-012",
        "SR-022",
        "SR-023",
        "SR-032",
    }
)

_CLOSED_DEFAULT_RATIONALE = "本条暂行关闭，待后续版本启用；当前不作自动形式审查判定。"
_CLOSED_SPECIAL_RATIONALE: dict[str, str] = {
    "SR-005": (
        "本条（本次申请限项审查）暂行关闭，待后续版本启用；"
        "当前不作自动形式审查判定。"
    ),
    "SR-032": (
        "本条（签订任务合同书时原承诺配套资金总额是否减少）暂行关闭，待后续版本启用；"
        "当前不作自动形式审查判定。"
    ),
}


def _rule_code_norm(rule: dict[str, Any]) -> str:
    return str(rule.get("rule_code") or rule.get("id") or "").strip().upper()


def rule_entry_review_closed(rule: dict[str, Any], code_norm: str) -> bool:
    """是否服务侧按「关闭审查」处理。

    - 若规则含 ``review_closed`` 键：以布尔（或真值）为准；
    - 否则：``code_norm in CLOSED_REVIEW_RULE_CODES``（向后兼容旧规则包）。
    """
    if "review_closed" in rule:
        v = rule.get("review_closed")
        if isinstance(v, bool):
            return v
        return bool(v)
    return code_norm in CLOSED_REVIEW_RULE_CODES


def closed_review_prefill_payload(code_norm: str) -> dict[str, Any]:
    """关闭审查时写入 items 的结论块（与 ``prefill_closed_sr_rules`` / overlay 共用）。"""
    cc = code_norm.strip().upper()
    return {
        "conclusion": "关闭审查",
        "rationale": _CLOSED_SPECIAL_RATIONALE.get(cc, _CLOSED_DEFAULT_RATIONALE),
        "evidence": [],
        "review_method": "disabled",
    }


def prefill_closed_sr_rules(
    rule_items: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """暂行关闭的 SR：merge 前与 content_subject 预填合并；不送 LLM。

    ``rule_items`` 为 ``None`` 时行为与历史一致：对 ``CLOSED_REVIEW_RULE_CODES`` 全额预填。
    传入实际 ``items`` 时：仅对其中 ``rule_entry_review_closed`` 为真的条目预填。
    """
    if rule_items is None:
        code_set: frozenset[str] | set[str] = CLOSED_REVIEW_RULE_CODES
    else:
        closed_keys: list[str] = []
        for r in rule_items:
            cn = _rule_code_norm(r)
            if cn and rule_entry_review_closed(r, cn):
                closed_keys.append(cn)
        code_set = frozenset(closed_keys)
    out: dict[str, dict[str, Any]] = {}
    for code in code_set:
        cc = str(code).strip().upper()
        out[cc] = closed_review_prefill_payload(cc)
    return out


def apply_review_closed_overlay_to_merged_items(
    merged_items: list[dict[str, Any]],
    rule_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """程序化 attach 之后覆盖「关闭审查」，避免 A 档程序化写回结论。

    仅当 ``enable_sr_review`` 时由流水线调用（见 ``job_pipeline``）。
    """
    by_code: dict[str, dict[str, Any]] = {}
    for r in rule_items:
        cn = _rule_code_norm(r)
        if cn:
            by_code[cn] = r
    for it in merged_items:
        code = str(it.get("rule_code") or it.get("id") or "").strip().upper()
        ru = by_code.get(code)
        if not ru or not rule_entry_review_closed(ru, code):
            continue
        pay = closed_review_prefill_payload(code)
        it["conclusion"] = pay["conclusion"]
        it["rationale"] = pay["rationale"]
        it["evidence"] = list(pay.get("evidence") or [])
        it["review_method"] = str(pay.get("review_method") or "disabled")
        it["sub_checks"] = None
        it["review_closed"] = True
    return merged_items


def parse_content_subject_codes_csv(raw: str) -> frozenset[str]:
    if not raw or not raw.strip():
        return DEFAULT_CONTENT_SUBJECT_CODES
    out: set[str] = set()
    for part in raw.replace(";", ",").split(","):
        c = part.strip().upper()
        if c:
            out.add(c)
    return frozenset(out) if out else DEFAULT_CONTENT_SUBJECT_CODES


def prefill_content_subject_reviews(
    mode: str, codes: frozenset[str]
) -> dict[str, dict[str, Any]]:
    """
    PRD §10.2：`always_suspect` / `off` 时对内容类条目不送长篇 LLM。
    mode: soft | always_suspect | off
    """
    if mode == "soft" or not codes:
        return {}
    msg_always = (
        "PRD §10.2：项目内容类条目主观性强，已按策略默认记为「疑似有问题」并作提示；"
        "建议人工结合指南终裁（未调用模型对全文判别）。"
    )
    msg_off = (
        "内容类条目已按配置跳过自动判别（FORMAL_REVIEW_CONTENT_SUBJECT_MODE=off）；"
        "如需审查请启用 soft/always_suspect 或人工处理。"
    )
    out: dict[str, dict[str, Any]] = {}
    if mode == "always_suspect":
        rationale = msg_always
    elif mode == "off":
        rationale = msg_off
    else:
        return {}
    for code in codes:
        cc = code.strip().upper()
        if not cc:
            continue
        out[cc] = {
            "conclusion": "疑似有问题",
            "rationale": rationale,
            "evidence": [],
        }
    return out


def build_truncated_pdf_context(page_texts: list[str], max_chars: int) -> str:
    if not page_texts:
        return ""
    parts: list[str] = []
    for i, t in enumerate(page_texts):
        marker = f"\n--- PDF 第{i + 1} 页 ---\n"
        parts.append(marker + (t or ""))
    blob = "".join(parts)
    if len(blob) <= max_chars:
        return blob
    head = max_chars // 2
    tail = max_chars - head
    return blob[:head] + "\n...[中间省略]...\n" + blob[-tail:]


def _parse_json_object(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}\s*", raw)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {}


def _is_retryable_llm(exc: BaseException) -> bool:
    if isinstance(exc, (APIConnectionError, APITimeoutError, RateLimitError)):
        return True
    name = type(exc).__name__
    return "Timeout" in name or "ConnectError" in name


def build_review_context_with_extracted_facts(
    *,
    context_text: str,
    extracted_application_profile: dict[str, Any] | None,
) -> str:
    """
    第一阶段 §3.7：在拼接好的 PDF 上下文前注入已抽取的结构化字段，减轻 SR 误判。
    """
    if not extracted_application_profile:
        return context_text
    prof = {
        k: v
        for k, v in extracted_application_profile.items()
        if not str(k).startswith("_")
    }
    project = prof.get("project") if isinstance(prof.get("project"), dict) else {}
    persons = prof.get("persons") if isinstance(prof.get("persons"), dict) else {}
    topics = prof.get("topics")
    if not isinstance(topics, list):
        topics = []
    funds = prof.get("funds") if isinstance(prof.get("funds"), dict) else {}
    facts: dict[str, Any] = {
        "project_name": project.get("project_name"),
        "application_project_type": project.get("application_project_type"),
        "lead_organization": project.get("lead_organization"),
        "participating_units": project.get("participating_units"),
        "project_leader": persons.get("project_leader"),
        "topic_count": len(topics),
        "topics": [
            {"id": t.get("topic_id"), "name": t.get("name")}
            for t in topics
            if isinstance(t, dict)
        ],
        "funds_project": funds.get("project"),
        "funds_by_topic": funds.get("by_topic"),
    }
    head = (
        "【已抽取关键事实（程序抽取结果，请与下文材料摘录交叉核对；优先采信可复核字段）】\n"
        + json.dumps(facts, ensure_ascii=False, indent=2)
    )
    return head + "\n\n" + context_text


def _usage_tokens(resp: Any) -> tuple[int | None, int | None]:
    u = getattr(resp, "usage", None)
    if u is None:
        return None, None
    return getattr(u, "prompt_tokens", None), getattr(u, "completion_tokens", None)


def _apply_rows_to_batch_out(
    rows: Any,
    *,
    content_softening: bool,
    content_subject_codes: frozenset[str],
) -> dict[str, dict[str, Any]]:
    batch_out: dict[str, dict[str, Any]] = {}
    if not isinstance(rows, list):
        return batch_out
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("rule_code") or "").strip()
        if not code:
            continue
        con = str(row.get("conclusion") or "疑似有问题").strip()
        if con not in ("通过", "不通过", "疑似有问题"):
            con = "疑似有问题"
        if (
            content_softening
            and code.upper() in {c.upper() for c in content_subject_codes}
            and con == "不通过"
        ):
            con = "疑似有问题"
            row["rationale"] = (
                str(row.get("rationale") or "")
                + " [SR-025～027 默认软策略：不输出「不通过」，请人工结合指南终裁]"
            ).strip()
        ev = row.get("evidence")
        if not isinstance(ev, list):
            ev = []
        clean_ev: list[dict[str, Any]] = []
        for e in ev[:5]:
            if not isinstance(e, dict):
                continue
            pg = e.get("page")
            try:
                pg_i = int(pg) if pg is not None else 0
            except (TypeError, ValueError):
                pg_i = 0
            quote = str(e.get("quote") or "")[:500]
            if pg_i > 0 and quote:
                clean_ev.append({"page": pg_i, "quote": quote})
        batch_out[code] = {
            "conclusion": con,
            "rationale": str(row.get("rationale") or "")[:4000],
            "evidence": clean_ev,
        }
    return batch_out


def _run_one_rule_batch(
    *,
    client: OpenAI,
    model: str,
    sy: str,
    context_text: str,
    batch: list[dict[str, Any]],
    content_softening: bool,
    content_subject_codes: frozenset[str],
    max_retries: int,
    batch_id: str,
    prefer_json_object: bool,
) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, Any]]:
    """单批次 SR 审查；返回 (条目, warns, usage 单行)。"""
    warns: list[str] = []
    batch_out: dict[str, dict[str, Any]] = {}
    want_codes = {
        str(r.get("rule_code") or r.get("id") or "").strip().upper()
        for r in batch
    }
    want_codes.discard("")
    usage_row: dict[str, Any] = {
        "batch_id": batch_id,
        "model": model,
        "rules_in_batch": len(batch),
        "latency_ms": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "result_source": "error",
    }

    payload = [
        {
            "rule_code": r.get("rule_code") or r.get("id"),
            "category": r.get("category"),
            "review_standard": r.get("review_standard"),
            "specific_requirements": r.get("specific_requirements"),
        }
        for r in batch
    ]
    user = (
        "以下为申报书材料摘录（事实上下文）及待审查规则。\n"
        f"{wrap_document_excerpt(context_text)}\n\n"
        f"待审查规则（JSON，非材料正文）：\n{json.dumps(payload, ensure_ascii=False)}\n\n"
        '请输出 JSON：{"results":[...]}，results 与待审查规则一一对应（相同 rule_code）。'
    )

    plain_tail = (
        "\n【输出约束】你只输出单个 JSON 对象且勿使用 markdown/"
        "代码围栏；顶层必有 results（数组）；不得输出其它说明文字。"
    )

    attempt = 0
    result_source = "json_object"
    wall_t0 = time.perf_counter()
    while True:
        try:
            t0 = time.perf_counter()
            use_j = prefer_json_object and get_llm_supports_json_object()
            sys_msg = sy + plain_tail if not use_j else sy
            if use_j:
                try:
                    resp = client.chat.completions.create(
                        model=model,
                        temperature=0,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": sys_msg},
                            {"role": "user", "content": user},
                        ],
                    )
                    result_source = "json_object"
                except BadRequestError:
                    set_llm_supports_json_object(False)
                    warns.append("llm_json_object_unsupported_fallback_plain")
                    resp = client.chat.completions.create(
                        model=model,
                        temperature=0,
                        messages=[
                            {"role": "system", "content": sy + plain_tail},
                            {"role": "user", "content": user},
                        ],
                    )
                    result_source = "plain_prompt_fallback"
                except APIStatusError as e:
                    if getattr(e, "status_code", None) == 400 and (
                        "response_format" in str(e).lower()
                        or "json_object" in str(e).lower()
                    ):
                        set_llm_supports_json_object(False)
                        warns.append("llm_json_object_400_fallback_plain")
                        resp = client.chat.completions.create(
                            model=model,
                            temperature=0,
                            messages=[
                                {"role": "system", "content": sy + plain_tail},
                                {"role": "user", "content": user},
                            ],
                        )
                        result_source = "plain_prompt_fallback"
                    else:
                        raise
            else:
                resp = client.chat.completions.create(
                    model=model,
                    temperature=0,
                    messages=[
                        {"role": "system", "content": sy + plain_tail},
                        {"role": "user", "content": user},
                    ],
                )
                result_source = "plain_prompt"

            pt, ct = _usage_tokens(resp)
            raw = resp.choices[0].message.content or "{}"
            data = _parse_json_object(raw)
            rows = data.get("results")

            parsed = _apply_rows_to_batch_out(
                rows if isinstance(rows, list) else None,
                content_softening=content_softening,
                content_subject_codes=content_subject_codes,
            )
            parsed_norm: dict[str, dict[str, Any]] = {}
            for k, v in parsed.items():
                ku = str(k).strip().upper()
                if ku:
                    parsed_norm[ku] = v

            got = set(parsed_norm)
            if not isinstance(rows, list) or rows == []:
                warns.append(f"llm_batch_parse_issue:{batch_id}:missing_results")
                result_source = "parse_error"
            elif want_codes and got != want_codes:
                result_source = "parse_error"
                warns.append(f"llm_batch_parse_issue:{batch_id}:incomplete_rule_codes")

            batch_out = {}
            for r in batch:
                code_raw = str(r.get("rule_code") or r.get("id") or "").strip()
                if not code_raw:
                    continue
                hit = parsed_norm.get(code_raw.upper())
                if hit:
                    batch_out[code_raw] = hit

            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            usage_row.update(
                {
                    "latency_ms": elapsed_ms,
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "result_source": result_source,
                }
            )

            for r in batch:
                code_raw = str(r.get("rule_code") or r.get("id") or "").strip()
                if code_raw and code_raw not in batch_out:
                    batch_out[code_raw] = {
                        "conclusion": "疑似有问题",
                        "rationale": (
                            "[result_source=parse_error] 模型输出无法解析为完整 results，"
                            "请人工核对规则与材料。"
                        ),
                        "evidence": [],
                    }
            break
        except Exception as e:
            attempt += 1
            if attempt <= max_retries and _is_retryable_llm(e):
                warns.append(f"llm_batch_retry:{attempt}:{type(e).__name__}")
                # 429 (RateLimitError) 是 TPM 窗口限制，必须 sleep 过完整 60s 窗口；
                # 其他可重试错误（连接/超时）走短退避
                if isinstance(e, RateLimitError):
                    backoff_s = 60.0 + 5.0 * attempt
                else:
                    # 指数退避 + 少量 jitter，减轻并发雷鸣
                    backoff_s = min(8.0, 0.5 * (2**attempt)) + random.uniform(0, 0.3)
                time.sleep(backoff_s)
                continue
            warns.append(f"llm_batch_failed:{safe_error_str(e)}")
            usage_row["result_source"] = "error"
            usage_row["latency_ms"] = int((time.perf_counter() - wall_t0) * 1000)
            for r in batch:
                code = str(r.get("rule_code") or r.get("id") or "")
                if code and code not in batch_out:
                    batch_out[code] = {
                        "conclusion": "疑似有问题",
                        "rationale": f"本条批次调用失败，未获模型输出：{safe_error_str(e)}"[
                            :1200
                        ],
                        "evidence": [],
                    }
            break
    return batch_out, warns, usage_row


def run_llm_rule_batches(
    *,
    base_url: str,
    api_key: str,
    model: str,
    context_text: str,
    rule_items: list[dict[str, Any]],
    batch_size: int,
    content_softening: bool,
    content_subject_codes: frozenset[str],
    http_timeout_s: float,
    max_retries: int,
    max_concurrent_batches: int = 1,
    sr_user_prompt_addon: str | None = None,
    cancel_requested: Callable[[], bool] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, Any]]:
    """
    返回：(rule_code -> 审查结果, warnings, llm_usage 摘要)。
    """
    log = get_structlog_logger("formal_review.sr")
    warns: list[str] = []
    out: dict[str, dict[str, Any]] = {}
    usage_batches: list[dict[str, Any]] = []

    def _raise_if_cancelled() -> None:
        if cancel_requested is not None and cancel_requested():
            raise JobCancelled()

    if not api_key.strip():
        warns.append("llm_review_skipped_no_api_key")
        return out, warns, {"model": model, "review_batches": []}

    client = OpenAI(
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        timeout=http_timeout_s,
    )
    mini_batches: list[list[dict[str, Any]]] = []
    buf: list[dict[str, Any]] = []
    for r in rule_items:
        buf.append(r)
        if len(buf) >= batch_size:
            mini_batches.append(buf)
            buf = []
    if buf:
        mini_batches.append(buf)

    sy = (
        "你是「国家重点研发计划」申报材料形式审查助手。你只根据用户给的 PDF 文本摘录判断，禁止编造材料中不存在的事实。"
        "结论必须是三者之一字符串：「通过」「不通过」「疑似有问题」。"
        "证据需在提供的页码范围内引用短摘录（quote），并给出 page（整数，1-based）。"
        "输出必须是 JSON 对象，键 results 为数组；每项含 rule_code、conclusion、rationale、evidence（数组，元素含 page、quote）。\n"
        + SYSTEM_MATERIAL_BOUNDARY_ZH
    )
    add = (sr_user_prompt_addon or "").strip()
    if add:
        sy += "\n\n【调用方追加审查侧重点】\n" + add[:6000]

    prefer_j = get_llm_supports_json_object()
    workers = max(1, int(max_concurrent_batches))
    if workers <= 1 or len(mini_batches) <= 1:
        for i, batch in enumerate(mini_batches):
            _raise_if_cancelled()
            part, w, ur = _run_one_rule_batch(
                client=client,
                model=model,
                sy=sy,
                context_text=context_text,
                batch=batch,
                content_softening=content_softening,
                content_subject_codes=content_subject_codes,
                max_retries=max_retries,
                batch_id=f"sr_{i}",
                prefer_json_object=prefer_j,
            )
            prefer_j = get_llm_supports_json_object()
            out.update(part)
            warns.extend(w)
            usage_batches.append(ur)
            log.info(
                "sr_batch",
                batch_id=ur.get("batch_id"),
                latency_ms=ur.get("latency_ms"),
                result_source=ur.get("result_source"),
                prompt_tokens=ur.get("prompt_tokens"),
                completion_tokens=ur.get("completion_tokens"),
                rules=len(batch),
            )
    else:
        n_workers = min(workers, len(mini_batches))
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            indexed = list(enumerate(mini_batches))
            futs = {}
            for i, b in indexed:
                _raise_if_cancelled()
                fut = pool.submit(
                    _run_one_rule_batch,
                    client=client,
                    model=model,
                    sy=sy,
                    context_text=context_text,
                    batch=b,
                    content_softening=content_softening,
                    content_subject_codes=content_subject_codes,
                    max_retries=max_retries,
                    batch_id=f"sr_{i}",
                    prefer_json_object=prefer_j,
                )
                futs[fut] = i
            for fut in as_completed(futs):
                part, w, ur = fut.result()
                out.update(part)
                warns.extend(w)
                usage_batches.append(ur)
                log.info(
                    "sr_batch",
                    batch_id=ur.get("batch_id"),
                    latency_ms=ur.get("latency_ms"),
                    result_source=ur.get("result_source"),
                )

    tp = sum(b.get("prompt_tokens") or 0 for b in usage_batches if b.get("prompt_tokens"))
    tc = sum(b.get("completion_tokens") or 0 for b in usage_batches if b.get("completion_tokens"))
    agg = {
        "model": model,
        "review_batches": usage_batches,
        "total_prompt_tokens_est": tp or None,
        "total_completion_tokens_est": tc or None,
        "supports_json_object": get_llm_supports_json_object(),
    }
    return out, warns, agg


def merge_rule_definitions_with_review(
    rule_items: list[dict[str, Any]],
    llm_by_code: dict[str, dict[str, Any]],
    *,
    no_api_key: bool,
    review_disabled_reason: str | None = None,
    programmatic_codes: frozenset[str] | set[str] | None = None,
) -> list[dict[str, Any]]:
    """合并规则定义与 LLM 审查结果，产出 items[i]。

    ``programmatic_codes`` 中的规则不会写入 LLM 文案——后续 ``attach_srXXX_programmatic_to_items``
    将以程序化结果覆盖 ``conclusion / rationale / evidence / review_method / sub_checks``。
    在 LLM 不可用（``no_api_key``）时非 A 档记为疑似；**整表 SR 关闭**（``review_disabled_reason``）
    时 B/C 档结论为「关闭审查」，不宜与材料疑点混淆。
    """
    prog_codes = frozenset(programmatic_codes) if programmatic_codes else frozenset()
    merged: list[dict[str, Any]] = []
    for r in rule_items:
        code_raw = str(r.get("rule_code") or r.get("id") or "")
        code_norm = code_raw.strip().upper()
        slim = {
            "id": r.get("id"),
            "rule_code": code_raw,
            "category": r.get("category"),
            "review_type": r.get("review_type"),
            "review_standard": r.get("review_standard"),
            "specific_requirements": r.get("specific_requirements"),
            "excel_disposition": r.get("excel_disposition"),
            "severity": r.get("severity"),
            "review_focus": r.get("review_focus"),
            "sub_checks": None,
        }
        sbk = r.get("section_block_key")
        if isinstance(sbk, str) and sbk.strip():
            slim["section_block_key"] = sbk.strip()
        if "review_closed" in r:
            slim["review_closed"] = bool(r.get("review_closed"))
        is_programmatic = code_norm in prog_codes
        if is_programmatic:
            # 程序化档：占位结论将在 attach 阶段被覆盖
            slim["conclusion"] = "疑似有问题"
            slim["rationale"] = "等待程序化审查结果填充。"
            slim["evidence"] = []
            slim["review_method"] = "programmatic"
            merged.append(slim)
            continue
        slim["review_method"] = "llm"
        if no_api_key:
            slim["conclusion"] = "疑似有问题"
            slim["rationale"] = "FORMAL_REVIEW_LLM_API_KEY 未配置，跳过模型审查。"
            slim["evidence"] = []
            merged.append(slim)
            continue
        if review_disabled_reason:
            slim["conclusion"] = "关闭审查"
            slim["rationale"] = review_disabled_reason
            slim["evidence"] = []
            merged.append(slim)
            continue
        hit = llm_by_code.get(code_raw)
        if not hit:
            slim["conclusion"] = "疑似有问题"
            slim["rationale"] = "模型未返回该条结论（解析失败或未覆盖）。"
            slim["evidence"] = []
        else:
            slim["conclusion"] = hit.get("conclusion", "疑似有问题")
            slim["rationale"] = hit.get("rationale", "")
            slim["evidence"] = hit.get("evidence") or []
            rm_hit = hit.get("review_method")
            if isinstance(rm_hit, str) and rm_hit.strip():
                slim["review_method"] = rm_hit.strip()
        merged.append(slim)
    return merged
