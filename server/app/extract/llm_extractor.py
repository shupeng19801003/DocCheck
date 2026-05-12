"""单次 LLM 结构化抽取（实施方案 §3.3～3.5，与启发式结果合并）。"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from app.llm_capabilities import get_llm_supports_json_object, set_llm_supports_json_object
from app.prompt_safety import SYSTEM_MATERIAL_BOUNDARY_ZH, wrap_document_excerpt

_PLAIN_TAIL = (
    "\n【输出约束】只输出单个 JSON 对象，勿用 markdown/"
    "代码围栏；不要用自然语言前缀。"
)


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


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (APIConnectionError, APITimeoutError, RateLimitError)):
        return True
    name = type(exc).__name__
    return "Timeout" in name or "ConnectError" in name


def call_unified_profile_extraction_llm(
    *,
    base_url: str,
    api_key: str,
    model: str,
    snippet: str,
    timeout_s: float,
    max_retries: int,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """
    返回：(增量 dict 供 ``apply_llm_increment_to_extracted``，usage 单行)。

    ``json_object`` 不可用时自动降级纯 prompt JSON；服务端也会读全局探测标志。
    """
    if not api_key.strip() or len(snippet.strip()) < 80:
        return None, None

    client = OpenAI(
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        timeout=timeout_s,
    )
    sy = (
        "你是科研项目管理助手，只能从给定申报书节选抽取信息；无法判断的字段填 null；禁止编造。\n"
        "输出一个 JSON 对象（键均为英文字母），字段说明：\n"
        "- application_project_type: 严格从下列枚举中选一个字符串，无法判断时为 null：\n"
        '  ["重大共性关键技术","应用示范","重大基础前沿","国际科技合作","青年科学家项目","创新人才类"]\n'
        "  判断口径：「重大示范类项目」「应用示范」「示范应用」→ \"应用示范\"；\n"
        "  「关键技术研究」「共性关键技术」→ \"重大共性关键技术\"；\n"
        "  「基础前沿」「前沿探索」→ \"重大基础前沿\"。\n"
        "- lead_organization: string|null\n"
        "- participating_units: string[]\n"
        "- project_leader: {name, organization, age(整数|null，可省略，服务端会按 birth_date 重算), "
        "birth_date(YYYY-MM-DD 或原文|null), is_foreigner(布尔|null), "
        'region(字符串，必须从 ["内地","港澳","台湾","外籍"] 选一个|null)}\n'
        "- topic_leaders, backbone, general_participants: 与 project_leader 同结构的数组\n"
        "- topics: [{topic_id, name, leader_name, lead_organization}]\n"
        "- project_funds: {total, central_fiscal, self_raised} 数值单位为万元\n"
        "- funds_by_topic: [{topic_id, name, total, central_fiscal, self_raised, matching_funds}] 万元\n"
        "缺项用 null 或空数组。\n"
        + SYSTEM_MATERIAL_BOUNDARY_ZH
    )
    user = (
        "请仅依据以下节选申报书正文抽取字段。\n"
        f"{wrap_document_excerpt(snippet[:24000])}"
    )
    usage_out: dict[str, Any] = {
        "call": "unified_profile_extract_enrich",
        "model": model,
        "latency_ms": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "result_source": "error",
    }
    attempt = 0
    while True:
        try:
            t0 = time.perf_counter()
            use_j = get_llm_supports_json_object()
            sys_body = sy + (_PLAIN_TAIL if not use_j else "")
            kwargs: dict[str, Any] = dict(
                model=model,
                temperature=0,
                messages=[
                    {"role": "system", "content": sys_body},
                    {"role": "user", "content": user},
                ],
            )
            if use_j:
                try:
                    kwargs["response_format"] = {"type": "json_object"}
                    resp = client.chat.completions.create(**kwargs)
                    src = "json_object"
                except (BadRequestError, APIStatusError) as e:
                    if isinstance(e, APIStatusError) and getattr(e, "status_code", None) != 400:
                        raise
                    set_llm_supports_json_object(False)
                    kwargs.pop("response_format", None)
                    kwargs["messages"] = [
                        {"role": "system", "content": sy + _PLAIN_TAIL},
                        {"role": "user", "content": user},
                    ]
                    resp = client.chat.completions.create(**kwargs)
                    src = "plain_prompt_fallback"
            else:
                kwargs.pop("response_format", None)
                resp = client.chat.completions.create(**kwargs)
                src = "plain_prompt"

            u = getattr(resp, "usage", None)
            usage_out["prompt_tokens"] = getattr(u, "prompt_tokens", None) if u else None
            usage_out["completion_tokens"] = getattr(u, "completion_tokens", None) if u else None
            raw = resp.choices[0].message.content or "{}"
            data = _parse_json_object(raw)
            usage_out["latency_ms"] = int((time.perf_counter() - t0) * 1000)
            if data:
                usage_out["result_source"] = src
                return data, usage_out
            usage_out["result_source"] = "parse_error"
            return None, usage_out
        except Exception as e:
            attempt += 1
            if attempt > max_retries or not _is_retryable(e):
                usage_out["result_source"] = "error"
                return None, usage_out
            continue
