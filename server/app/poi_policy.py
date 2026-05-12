"""程序化审查项 → 旧版 SPI 块 key 列表（用于缺省证据页）。"""

from __future__ import annotations

# 每项：按顺序找第一个在 SPI 中可解析出页码的块
PROGRAMMATIC_RULE_SPI_KEYS: dict[str, tuple[str, ...]] = {
    "SR-001": ("project_basic_info",),
    "SR-002": ("entity_qualification", "project_basic_info"),
    "SR-004": ("research_team", "project_basic_info"),
    "SR-013-001": ("research_goals_content", "project_basic_info"),
    "SR-013-002": ("research_goals_content", "applicant_research_base"),
    "SR-014": ("research_team", "project_basic_info"),
    "SR-019-001": ("commitment_letters",),
    "SR-019-002": ("commitment_letters",),
    "SR-021": ("entity_qualification", "cooperation_agreement", "self_funding_source"),
    "SR-024": (
        "research_goals_content",
        "progress_schedule",
        "research_team",
        "financial_report",
    ),
    "SR-028": ("self_funding_source", "project_basic_info"),
    "SR-029": ("self_funding_source", "project_basic_info"),
    "SR-030": ("self_funding_source", "project_basic_info"),
    "SR-031": ("self_funding_source", "project_basic_info"),
    "SR-033": ("progress_schedule", "project_basic_info"),
}
