#!/usr/bin/env python3
"""
阶段 A1：对运行中的形式审查服务做 HTTP 冒烟（需本机已 `uvicorn app.main:app`）。

环境变量：
  FORMAL_REVIEW_SMOKE_BASE_URL   默认 http://127.0.0.1:8080
  FORMAL_REVIEW_SMOKE_PDF        可选，指定 PDF 路径；未指定则使用内存最小样例
  FORMAL_REVIEW_E2E_POLL_TIMEOUT 轮询最长秒数，默认 300

退出码：0 成功；1 失败；2 无 PDF 且无法生成
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _minimal_pdf_from_repo() -> bytes:
    tests_dir = ROOT / "tests"
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))
    from smoke_pdf import minimal_formal_review_pdf_bytes

    return minimal_formal_review_pdf_bytes()


def _pdf_bytes(path: str | None) -> bytes:
    if path and Path(path).is_file():
        return Path(path).read_bytes()
    return _minimal_pdf_from_repo()


def main() -> int:
    ap = argparse.ArgumentParser(description="形式审查 HTTP 冒烟")
    ap.add_argument(
        "--base-url",
        default=os.environ.get("FORMAL_REVIEW_SMOKE_BASE_URL", "http://127.0.0.1:8080"),
    )
    ap.add_argument("--pdf", default=os.environ.get("FORMAL_REVIEW_SMOKE_PDF"))
    ap.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("FORMAL_REVIEW_E2E_POLL_TIMEOUT", "300")),
    )
    args = ap.parse_args()

    try:
        pdf = _pdf_bytes(args.pdf)
    except Exception as e:
        print("无法读取或生成 PDF:", e, file=sys.stderr)
        return 2

    base = args.base_url.rstrip("/")
    timeout = httpx.Timeout(args.timeout + 30.0, connect=30.0)
    try:
        with httpx.Client(base_url=base, timeout=timeout) as client:
            try:
                r = client.post(
                    "/v1/formal-review/jobs",
                    files={"document": ("smoke.pdf", pdf, "application/pdf")},
                )
            except httpx.RequestError as e:
                print("请求失败（服务是否已启动？）:", e, file=sys.stderr)
                return 1

            if r.status_code != 202:
                print("POST 非 202:", r.status_code, r.text[:1500], file=sys.stderr)
                return 1

            job_id = r.json().get("job_id")
            print("job_id:", job_id)
            if not job_id:
                return 1

            deadline = time.monotonic() + args.timeout
            last: dict = {}
            while time.monotonic() < deadline:
                gr = client.get(f"/v1/formal-review/jobs/{job_id}")
                if gr.status_code != 200:
                    print("GET", gr.status_code, gr.text[:800], file=sys.stderr)
                    return 1
                last = gr.json()
                st = last.get("status")
                print("  status:", st)
                if st in ("completed", "failed"):
                    break
                time.sleep(0.3)
    except httpx.RequestError as e:
        print("请求失败（服务是否已启动？）:", e, file=sys.stderr)
        return 1

    if last.get("status") != "completed":
        print(
            "未完成或失败:",
            json.dumps(last, ensure_ascii=False)[:4000],
            file=sys.stderr,
        )
        return 1

    meta = last.get("meta") or {}
    print("meta.llm_review_context_mode:", meta.get("llm_review_context_mode"))
    print("meta.pipeline_elapsed_ms:", meta.get("pipeline_elapsed_ms"))
    mch = last.get("matching_funds_consistency") or {}
    print("matching_funds_consistency.status:", mch.get("status"))
    print("items count:", len(last.get("items") or []))
    print("结论: completed，冒烟通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
