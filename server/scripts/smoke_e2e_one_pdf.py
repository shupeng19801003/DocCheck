#!/usr/bin/env python3
"""
用指定 PDF 跑一次与阶段 A 一致的 HTTP 冒烟（TestClient）。

- **默认**：patch `run_llm_rule_batches` / profile enrich，mock LLM（快、无费用）。
- **真实 LLM**：命令行 ``--real-llm``，或环境变量 ``FORMAL_REVIEW_E2E_REAL_LLM=1``（须已配置
  ``FORMAL_REVIEW_LLM_API_KEY`` 或可回退读取的 ``SILICONFLOW_API_KEY`` 等，见 README）。

**结果 JSON**：默认写入 ``server/out/formal_review_smoke/{PDF主名}_{job_id}.json``（可通过
``--out-dir`` / ``--out-json`` 指定）。

用法（在 server 目录）:
  python scripts/smoke_e2e_one_pdf.py
  python scripts/smoke_e2e_one_pdf.py "D:/路径/其它申报书.pdf"
  python scripts/smoke_e2e_one_pdf.py --real-llm
  python scripts/smoke_e2e_one_pdf.py --out-json D:/temp/last.json

未写 PDF 路径时，默认使用基线申报书（与项目文档、金标实测一致）::

  D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf

可通过环境变量 ``FORMAL_REVIEW_E2E_BASELINE_PDF`` 覆盖默认路径。

可选环境变量:
  FORMAL_REVIEW_E2E_POLL_TIMEOUT   轮询最长秒数（默认 mock 600；真实 LLM 默认 1200）
  FORMAL_REVIEW_E2E_REAL_LLM=1     与 --real-llm 等价
  FORMAL_REVIEW_E2E_BASELINE_PDF    省略 PDF 参数时的默认文件

退出码: 0 成功；1 失败；2 参数/文件/配置错误
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_TESTS = _ROOT / "tests"
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

# 未指定 PDF 时：与 docs/README、基线实测同一文件（可用 FORMAL_REVIEW_E2E_BASELINE_PDF 覆盖）
_DEFAULT_BASELINE_PDF = (
    r"D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
)


def _default_baseline_pdf_path() -> Path:
    raw = os.environ.get("FORMAL_REVIEW_E2E_BASELINE_PDF", "").strip()
    return Path(raw or _DEFAULT_BASELINE_PDF).expanduser()


def _has_llm_key() -> bool:
    from app.config import Settings, get_settings

    get_settings.cache_clear()
    return bool(Settings().llm_api_key.strip())


def _default_poll_timeout_s(*, real_llm: bool) -> float:
    raw = os.environ.get("FORMAL_REVIEW_E2E_POLL_TIMEOUT", "").strip()
    if raw:
        return float(raw)
    return 1200.0 if real_llm else 600.0


def _write_result_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    from fastapi.testclient import TestClient

    from app.main import app
    import test_smoke_e2e as tee

    ap = argparse.ArgumentParser(description="单 PDF 形式审查 HTTP 冒烟（TestClient）")
    ap.add_argument(
        "pdf",
        nargs="?",
        default=None,
        type=str,
        help=(
            "PDF 路径；省略则使用 FORMAL_REVIEW_E2E_BASELINE_PDF "
            f"或默认基线（{_DEFAULT_BASELINE_PDF!r}）"
        ),
    )
    ap.add_argument(
        "--real-llm",
        action="store_true",
        help="不做 LLM mock，走真实 OpenAI 兼容接口（需 API Key）",
    )
    ap.add_argument(
        "--out-dir",
        type=str,
        default=str(_ROOT / "out" / "formal_review_smoke"),
        help="completed 结果 JSON 输出目录（默认 server/out/formal_review_smoke）",
    )
    ap.add_argument(
        "--out-json",
        type=str,
        default="",
        help="结果 JSON 完整路径（若指定则覆盖 --out-dir 的自动命名）",
    )
    ap.add_argument(
        "--no-save",
        action="store_true",
        help="不落盘结果 JSON（仅打印摘要）",
    )
    args = ap.parse_args()

    env_real = os.environ.get("FORMAL_REVIEW_E2E_REAL_LLM", "").strip() == "1"
    use_real_llm = bool(args.real_llm or env_real)
    if use_real_llm and not _has_llm_key():
        print(
            "未检测到可用的 LLM API Key（FORMAL_REVIEW_LLM_API_KEY 或 SILICONFLOW_API_KEY 等）。"
            "真实 LLM 模式无法调用模型。",
            file=sys.stderr,
        )
        return 2

    pdf_path = (
        Path(args.pdf).expanduser()
        if (args.pdf and str(args.pdf).strip())
        else _default_baseline_pdf_path()
    )
    if not pdf_path.is_file():
        print(
            "PDF 不存在（请传入路径或配置 FORMAL_REVIEW_E2E_BASELINE_PDF）: ",
            pdf_path,
            file=sys.stderr,
        )
        return 2
    pdf_bytes = pdf_path.read_bytes()

    max_wait = _default_poll_timeout_s(real_llm=use_real_llm)
    gold = tee._load_golden()

    last: dict = {}
    job_id: str | None = None
    with ExitStack() as stack:
        if not use_real_llm:
            stack.enter_context(
                patch(
                    "app.job_pipeline.call_unified_profile_extraction_llm",
                    return_value=(None, None),
                )
            )
            stack.enter_context(
                patch(
                    "app.job_pipeline.run_llm_rule_batches",
                    return_value=({}, [], {"review_batches": []}),
                )
            )
        with TestClient(app, raise_server_exceptions=True) as client:
            files = {"document": (pdf_path.name, pdf_bytes, "application/pdf")}
            r = client.post("/v1/formal-review/jobs", files=files)
            if r.status_code != 202:
                print("POST 失败", r.status_code, r.text[:2000], file=sys.stderr)
                return 1
            job_id = r.json().get("job_id")
            print("job_id:", job_id)
            print("llm_mode:", "real" if use_real_llm else "mock")
            last = tee._poll_job(client, job_id, max_wait_s=max_wait)

    if not args.no_save and job_id:
        if args.out_json.strip():
            out_path = Path(args.out_json.strip()).expanduser()
        else:
            out_dir = Path(args.out_dir).expanduser().resolve()
            out_path = out_dir / f"{pdf_path.stem}_{job_id}.json"
        _write_result_json(out_path, last)
        print("结果 JSON:", out_path.resolve())

    if last.get("status") != "completed":
        print("未 completed:", json.dumps(last, ensure_ascii=False)[:6000], file=sys.stderr)
        return 1

    try:
        tee._assert_golden_completed(last, gold)
    except AssertionError as e:
        print("金标断言失败:", e, file=sys.stderr)
        print(json.dumps(last, ensure_ascii=False)[:4000])
        return 1

    meta = last.get("meta") or {}
    print("page_count (meta):", meta.get("page_count"))
    print("llm_review_context_mode:", meta.get("llm_review_context_mode"))
    print("pipeline_elapsed_ms:", meta.get("pipeline_elapsed_ms"))
    mch = last.get("matching_funds_consistency") or {}
    print("matching_funds_consistency.status:", mch.get("status"))
    print("PDF 冒烟 + 金标通过:", pdf_path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
