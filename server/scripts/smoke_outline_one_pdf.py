"""对单个 PDF 跑一次提纲定位（不启 HTTP）。

用法:
  python scripts/smoke_outline_one_pdf.py "D:/path/to/file.pdf"

第一阶段验收基线 PDF（冻结，见 docs/第一阶段-板块定位与基础抽取-实施方案.md §七）:
  D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.catalog import default_catalog_path, load_proposal_catalog
from app.extract import extract_application_profile_heuristic
from app.outline import locate_mandatory_blocks_and_outline
from app.pdf_extract import pdf_page_count_and_text


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python scripts/smoke_outline_one_pdf.py <PDF路径>", file=sys.stderr)
        return 2
    pdf_path = Path(sys.argv[1])
    if not pdf_path.is_file():
        print(f"文件不存在: {pdf_path}", file=sys.stderr)
        return 1
    b = pdf_path.read_bytes()
    n, texts = pdf_page_count_and_text(b)
    cat = load_proposal_catalog(default_catalog_path())
    spi, outline, warns = locate_mandatory_blocks_and_outline(
        page_texts=texts,
        catalog=cat,
        pdf_bytes=b,
    )
    extract = extract_application_profile_heuristic(page_texts=texts, pdf_bytes=b)
    ed = extract.to_response_dict()

    print("PDF:", pdf_path.name)
    print("page_count:", n, "total_chars:", sum(len(t) for t in texts))
    proj = ed.get("project") or {}
    print(
        "--- extract (heuristic) ---",
        "status=" + str(ed.get("extraction_status")),
        "methods=" + str(ed.get("extraction_methods")),
    )
    print("  project_name:", proj.get("project_name"))
    print("  lead_organization:", proj.get("lead_organization"))
    print("warnings:", warns)
    print("--- section_page_index (10 块) ---")
    for bl in spi["blocks"]:
        pr = bl.get("page_range")
        rng = None if pr is None else f"p{pr['start']}-{pr['end']}"
        title = bl.get("matched_title_text")
        print(
            f"  {bl['key']:<28} {bl['status']:<11} conf={bl['confidence']:<7} "
            f"pages={rng} title={title!r}"
        )
    secs = outline["sections"]
    print("document_outline sections:", len(secs))
    for s in secs[:15]:
        r = s["page_range"]
        print(f"  {s['section_id']}: p{r['start']}-{r['end']} ({s['status']})")
    if len(secs) > 15:
        print(f"  ... {len(secs) - 15} more")

    out_json = Path(__file__).resolve().parent / "_last_outline_sample.json"
    payload = {
        "section_page_index": spi,
        "document_outline": outline,
        "extracted_application_profile": ed,
    }
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nJSON 摘要已写入:", out_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
