"""
必选板块绑定：与 `docs/proposal-section-catalog.json` 中 `section_id` 一致。

第一阶段（实施方案 §2.1）：**10 块**，由 `outline.locate_mandatory_blocks_and_outline` 与
`app.payload.completed` 共同引用，禁止重复定义。
"""

from __future__ import annotations

# (api_key, 中文展示名, catalog_section_id)
MANDATORY_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("project_basic_info", "项目基本信息表", "COVER_AND_META"),
    ("research_goals_content", "研究目标及内容", "RESEARCH_GOALS_CONTENT"),
    ("applicant_research_base", "申报单位及参与单位研究基础", "APPLICANT_RESEARCH_BASE"),
    ("progress_schedule", "进度安排", "SCHEDULE_AND_PROGRESS"),
    ("research_team", "研究团队", "TASK_DIVISION_TEAM"),
    ("cooperation_agreement", "联合申报协议", "JOINT_APPLICATION_AGREEMENT"),
    ("entity_qualification", "企业资质证明", "ENTITY_QUALIFICATION"),
    ("financial_report", "财务报告", "FINANCIAL_REPORT"),
    ("self_funding_source", "自筹经费来源证明", "SELF_FUNDING_SOURCE"),
    ("commitment_letters", "诚信承诺书", "INTEL_COMMITMENT_LETTERS"),
)
