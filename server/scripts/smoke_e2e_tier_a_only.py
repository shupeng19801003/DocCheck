"""A 档专用 E2E：仅校验 SR-001/002/004/013/014 程序化结论。

为了把"只测 A 档"做实：
- 关闭 B 档 LLM 审查（``FORMAL_REVIEW_ENABLE_SR_REVIEW=0``）：B 档 9 条会得到
  "已按配置关闭 SR 模型审查" 的占位结论，``review_method="llm"``。
- 保留抽取（``FORMAL_REVIEW_ENABLE_EXTRACTION=1``，默认）：让
  ``extracted_application_profile`` 真实落字段，A 档程序化才有依据。
- 关闭对账（``FORMAL_REVIEW_ENABLE_MATCHING_FUNDS=0``）与承诺书视觉，缩短端到端时间。

用法:
    python scripts/smoke_e2e_tier_a_only.py
    python scripts/smoke_e2e_tier_a_only.py <其它PDF路径>

未传路径时默认（可用 FORMAL_REVIEW_E2E_BASELINE_PDF 覆盖）:
    D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf

输出（每次运行新建文件，不覆盖）:
    docs/_test_output/e2e_tier_a_<PDF stem>_<YYYYMMDD_HHMMSS>.json   (完整 11 个顶层键)
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ---- 必须在 import app 之前设置 ----
os.environ.setdefault("FORMAL_REVIEW_ENABLE_SR_REVIEW", "0")
os.environ.setdefault("FORMAL_REVIEW_ENABLE_MATCHING_FUNDS", "0")
os.environ.setdefault("FORMAL_REVIEW_ENABLE_COMMITMENT_VISION", "0")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402

TIER_A = ("SR-001", "SR-002", "SR-004", "SR-013-001", "SR-013-002", "SR-014")

_DEFAULT_BASELINE_PDF = (
    r"D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
)


def _default_pdf_path() -> Path:
    raw = os.environ.get("FORMAL_REVIEW_E2E_BASELINE_PDF", "").strip()
    return Path(raw or _DEFAULT_BASELINE_PDF).expanduser()


def main() -> int:
    if len(sys.argv) >= 2 and str(sys.argv[1]).strip():
        pdf_path = Path(sys.argv[1]).expanduser()
    else:
        pdf_path = _default_pdf_path()
    if not pdf_path.is_file():
        print(f"PDF 不存在: {pdf_path}", file=sys.stderr)
        return 1

    get_settings.cache_clear()
    s = get_settings()
    print(
        f"[cfg] base_url={s.llm_base_url} model={s.llm_model} key_set={bool(s.llm_api_key)}\n"
        f"[cfg] enable_extraction={s.enable_extraction} enable_sr_review={s.enable_sr_review} "
        f"enable_matching_funds={s.enable_matching_funds} enable_commitment_vision={s.enable_commitment_vision}"
    )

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
        last: dict = {}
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
    final_path = out_dir / f"e2e_tier_a_{pdf_path.stem}_{ts}.json"
    final_path.write_text(json.dumps(last, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[out] 完整响应已写入: {final_path}")

    if last.get("status") != "completed":
        print(f"[result] 非 completed: {json.dumps(last, ensure_ascii=False)[:400]}")
        return 1

    items = last.get("items") or []
    items_by_code = {it.get("rule_code"): it for it in items if isinstance(it, dict)}

    print("\n=== A 档 5 条程序化结论 ===")
    for code in TIER_A:
        it = items_by_code.get(code) or {}
        method = it.get("review_method")
        concl = it.get("conclusion")
        rationale = (it.get("rationale") or "").replace("\n", " ")
        if len(rationale) > 240:
            rationale = rationale[:240] + "…"
        sub_n = len(it.get("sub_checks") or []) if it.get("sub_checks") else 0
        print(f"\n[{code}] method={method} conclusion={concl} sub_checks={sub_n}")
        print(f"   rationale: {rationale}")

    eap = last.get("extracted_application_profile") or {}
    proj = eap.get("project") or {}
    persons = eap.get("persons") or {}
    print("\n=== 抽取关键字段（用于核对 A 档判定依据）===")
    lor = proj.get("lead_organization_record") or {}
    print(
        f"  lead: name={lor.get('name')!r} nature={lor.get('nature')!r} "
        f"org_code={lor.get('org_code')!r} reg_date={lor.get('registration_date')!r}"
    )
    pl = persons.get("project_leader") or {}
    print(
        f"  PL: name={pl.get('name')!r} title={pl.get('title')!r} degree={pl.get('degree')!r} "
        f"birth_date={pl.get('birth_date')!r} months={pl.get('total_invested_months')!r}"
    )
    tls = persons.get("topic_leaders") or []
    print(f"  topic_leaders: n={len(tls)}")
    print(f"  topics: n={len(eap.get('topics') or [])}")
    print(
        f"  participating_units: n={len(proj.get('participating_units') or [])} "
        f"project_type={proj.get('application_project_type')!r}"
    )

    meta = last.get("meta") or {}
    print(f"\n[meta.pipeline_elapsed_ms] {meta.get('pipeline_elapsed_ms')}")
    print(f"[meta.warnings] {meta.get('warnings')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
