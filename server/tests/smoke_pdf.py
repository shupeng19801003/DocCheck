"""阶段 A：生成用于 HTTP 端到端冒烟的最小可读 PDF（不依赖磁盘样例文件）。"""
from __future__ import annotations


def minimal_formal_review_pdf_bytes() -> bytes:
    """
    一页纯文本向量 PDF：含项目名称、承诺书关键词与分项配套，供 outline / matching 有稳定信号。
    """
    try:
        import fitz  # PyMuPDF
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("需要 PyMuPDF（requirements.txt）") from e

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)  # A4 pt
    text = (
        "项目名称：DocCheck形式审查冒烟样例（阶段A）\n\n"
        "一、研究团队\n课题1：子课题冒烟测试课题\n"
        "二、配套经费承诺书\n"
        "课题1配套经费50万元；\n"
        "自筹资金足额到位。\n"
    )
    try:
        page.insert_text((72, 100), text, fontsize=11)
    except Exception:
        fallback = (
            "Title: DocCheck smoke PDF\n\n"
            "配套经费承诺书\n课题1配套50万元\n"
        )
        page.insert_text((72, 100), fallback, fontsize=11)
    out = doc.tobytes(deflate=True, garbage=4)
    doc.close()
    return out
