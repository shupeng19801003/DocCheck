"""PDF 页数与纯文本（后续供抽取/定位使用）。"""

from __future__ import annotations

def pdf_page_count_and_text(pdf_bytes: bytes) -> tuple[int, list[str]]:
    """返回 (页数, 每页文本列表)。失败时页数为 0、文本为空。"""
    n, texts, _warnings = extract_pdf_for_pipeline(pdf_bytes, max_pages=None)
    return n, texts


def extract_pdf_for_pipeline(
    pdf_bytes: bytes,
    *,
    max_pages: int | None,
) -> tuple[int, list[str], list[str]]:
    """
    打开 PDF 并抽取文本；返回 (处理页数, 每页文本, 告警码)。
    - 加密且无法以空口令打开时：0, [], ['pdf_encrypted']。
    - max_pages 限制超出时截断并追加 'pdf_pages_truncated:…'。
    """
    warns: list[str] = []
    try:
        import fitz  # pymupdf
    except ImportError:
        return 0, [], ["pymupdf_unavailable"]

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return 0, [], ["pdf_open_failed"]

    try:
        if doc.is_encrypted:
            if not doc.authenticate(""):
                doc.close()
                return 0, [], ["pdf_encrypted"]
        orig = int(doc.page_count or 0)
        cap = orig
        if max_pages is not None and max_pages > 0:
            cap = min(orig, max_pages)
            if orig > max_pages:
                warns.append(f"pdf_pages_truncated:{cap}_of_{orig}")
        texts: list[str] = []
        for i in range(cap):
            texts.append(doc.load_page(i).get_text() or "")
        return cap, texts, warns
    finally:
        try:
            doc.close()
        except Exception:
            pass


def sniff_pdf(b: bytes) -> bool:
    return len(b) >= 5 and b[:5] == b"%PDF-"
