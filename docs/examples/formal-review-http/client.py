#!/usr/bin/env python3
"""
形式审查 HTTP 客户端示例（标准库 urllib，无需 pip install requests）

用法:
  cd server && python ../docs/examples/formal-review-http/client.py /path/to/file.pdf

环境变量（可选）:
  FORMAL_REVIEW_HTTP_BASE=http://127.0.0.1:8080
  FORMAL_REVIEW_HTTP_API_KEY=   # 服务端开启 API Keys 时填写
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def _base() -> str:
    return os.environ.get("FORMAL_REVIEW_HTTP_BASE", "http://127.0.0.1:8080").rstrip("/")


def _api_key() -> str:
    return (os.environ.get("FORMAL_REVIEW_HTTP_API_KEY") or "").strip()


def _req_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Accept": "application/json"}
    if extra:
        h.update(extra)
    k = _api_key()
    if k:
        h["X-API-Key"] = k
    return h


def _multipart_encode(fields: dict[str, tuple[str | None, bytes, str]]) -> tuple[str, bytes]:
    """minimal multipart/form-data encoding for file + strings."""
    boundary = f"----doccheck-{uuid.uuid4().hex}"
    crlf = b"\r\n"
    parts: list[bytes] = []
    for name, (filename, data, ctype) in fields.items():
        parts.append(f"--{boundary}".encode())
        cd = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            cd += f'; filename="{filename}"'
        parts.append(cd.encode())
        parts.append(f"Content-Type: {ctype}".encode())
        parts.append(b"")
        parts.append(data)
    parts.append(f"--{boundary}--".encode())
    parts.append(b"")
    body = crlf.join(parts)
    ctype = f"multipart/form-data; boundary={boundary}"
    return ctype, body


def create_job_multipart(pdf_path: Path, rules_json_path: Path | None = None) -> dict[str, Any]:
    pdf_bytes = pdf_path.read_bytes()
    fields: dict[str, tuple[str | None, bytes, str]] = {
        "document": (pdf_path.name, pdf_bytes, "application/pdf"),
    }
    params = os.environ.get("FORMAL_REVIEW_RULESET_PARAMETERS_JSON") or ""
    if params.strip():
        fields["ruleset_parameters"] = (None, params.strip().encode("utf-8"), "text/plain; charset=utf-8")
    if rules_json_path and rules_json_path.is_file():
        fields["rules"] = (
            rules_json_path.name,
            rules_json_path.read_bytes(),
            "application/json",
        )

    ctype, body = _multipart_encode(fields)
    req = Request(
        f"{_base()}/v1/formal-review/jobs",
        data=body,
        method="POST",
        headers=_req_headers({"Content-Type": ctype}),
    )
    with urlopen(req, timeout=300) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def get_job(job_id: str) -> dict[str, Any]:
    jid = quote(job_id, safe="")
    req = Request(f"{_base()}/v1/formal-review/jobs/{jid}", headers=_req_headers())
    with urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def poll_until_done(job_id: str, interval: float = 2.5, max_wait: float = 1200.0) -> dict[str, Any]:
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        j = get_job(job_id)
        st = j.get("status")
        if st in ("completed", "failed"):
            return j
        time.sleep(interval)
    raise TimeoutError(f"poll timeout after {max_wait}s")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    pdf = Path(sys.argv[1]).resolve()
    if not pdf.is_file():
        print("PDF not found:", pdf, file=sys.stderr)
        return 1

    rules = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None

    try:
        created = create_job_multipart(pdf, rules)
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print("HTTP", e.code, body, file=sys.stderr)
        return 1
    except URLError as e:
        print("URL error:", e.reason, file=sys.stderr)
        return 1

    job_id = created.get("job_id")
    print("queued:", json.dumps(created, ensure_ascii=False))
    if not isinstance(job_id, str):
        return 1

    try:
        final = poll_until_done(job_id)
    except TimeoutError as e:
        print(e, file=sys.stderr)
        return 1

    status = final.get("status")
    if status == "failed":
        print("failed:", json.dumps(final.get("error"), ensure_ascii=False))
        return 1

    summary = final.get("summary") or {}
    counts = summary.get("counts") if isinstance(summary, dict) else None
    print("completed:", "job_id=", final.get("job_id"), "summary.counts=", json.dumps(counts, ensure_ascii=False))
    meta = final.get("meta") or {}
    uploaded = meta.get("uploaded_pdf") if isinstance(meta, dict) else None
    if uploaded:
        print("uploaded_pdf.sha256:", uploaded.get("sha256"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
