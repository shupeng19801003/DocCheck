"""兼容旧导入：`apply_llm_increment_to_extracted` 已迁至 `extracted_merge`。"""

from app.extract.extracted_merge import apply_llm_increment_to_extracted

__all__ = ["apply_llm_increment_to_extracted"]
