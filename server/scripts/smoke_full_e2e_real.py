"""完整端到端真实 LLM 测试：上传指定 PDF → 等待 completed → 落盘报告。

用法:
    python scripts/smoke_full_e2e_real.py <PDF路径>

需环境变量：SILICONFLOW_API_KEY 或 FORMAL_REVIEW_LLM_API_KEY。

第一阶段验收基线 PDF（冻结，见 docs/第一阶段-板块定位与基础抽取-实施方案.md §七）:
    D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf

落盘（每次运行新建文件，不覆盖）::
    docs/_test_output/e2e_<PDF主名>_<YYYYMMDD_HHMMSS>.json
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python scripts/smoke_full_e2e_real.py <PDF>", file=sys.stderr)
        return 2
    pdf_path = Path(sys.argv[1])
    if not pdf_path.is_file():
        print(f"PDF 不存在: {pdf_path}", file=sys.stderr)
        return 1

    get_settings.cache_clear()
    s = get_settings()
    print(f"[cfg] base_url={s.llm_base_url} model={s.llm_model} key_set={bool(s.llm_api_key)}")

    pdf_bytes = pdf_path.read_bytes()
    print(f"[pdf] {pdf_path.name} {len(pdf_bytes)/1024/1024:.1f} MB")

    out_dir = ROOT.parent / "docs" / "_test_output"
    out_dir.mkdir(parents=True, exist_ok=True)

    with TestClient(app, raise_server_exceptions=True) as client:
        t0 = time.time()
        r = client.post(
            "/v1/formal-review/jobs",
            files={"document": (pdf_path.name, pdf_bytes, "application/pdf")},
        )
        if r.status_code != 202:
            print(f"[post] FAIL {r.status_code} {r.text[:500]}")
            return 1
        job_id = r.json()["job_id"]
        print(f"[post] job_id={job_id} 202 in {time.time()-t0:.1f}s")

        max_wait = 600
        deadline = time.time() + max_wait
        last = {}
        while time.time() < deadline:
            gr = client.get(f"/v1/formal-review/jobs/{job_id}")
            last = gr.json()
            st = last.get("status")
            elapsed = time.time() - t0
            print(f"[poll {elapsed:5.1f}s] status={st}")
            if st in ("completed", "failed"):
                break
            time.sleep(3)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    final_path = out_dir / f"e2e_{pdf_path.stem}_{ts}.json"
    final_path.write_text(json.dumps(last, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[out] 完整响应已写入: {final_path}")

    if last.get("status") != "completed":
        print(f"[result] 非 completed: {json.dumps(last, ensure_ascii=False)[:400]}")
        return 1

    summ = last.get("summary", {}).get("counts") or {}
    print(f"[summary.counts] {summ}")
    items = last.get("items") or []
    print(f"[items] count={len(items)}  by_conclusion=", {
        c: sum(1 for x in items if x.get("conclusion") == c)
        for c in ("通过", "不通过", "疑似有问题", "关闭审查")
    })
    mch = last.get("matching_funds_consistency") or {}
    print(f"[matching_funds] status={mch.get('status')} commit_pages={mch.get('commitment_source_pages')}")

    spi = last.get("section_page_index") or {}
    print("[section_page_index]")
    for b in spi.get("blocks") or []:
        pr = b.get("page_range")
        print(f"  {b.get('key'):28} {b.get('status'):10} {pr}")

    meta = last.get("meta") or {}
    print(f"[meta.warnings] {meta.get('warnings')}")
    print(f"[meta.pipeline_elapsed_ms] {meta.get('pipeline_elapsed_ms')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
