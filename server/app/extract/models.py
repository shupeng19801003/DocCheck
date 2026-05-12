"""extracted_application_profile — PRD / 第一阶段实施方案 §3.1 契约（Pydantic）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Confidence = Literal["high", "medium", "low"]
ExtractionStatus = Literal["complete", "partial", "failed"]
RegionCn = Literal["内地", "港澳", "台湾", "外籍"]
RegistrationSource = Literal["qichacha", "manual", "unknown"]


class OrganizationRecord(BaseModel):
    """单位完整结构：用于牵头单位、参与单位（学校级，不含院系）。"""

    model_config = ConfigDict(extra="ignore")

    name: str
    nature: str | None = None  # 私营企业 / 大专院校 / 国有企业 / 事业型研究单位 / ...
    org_code: str | None = None  # 统一社会信用代码 / 组织机构代码（去除换行/空格）
    location: str | None = None  # 单位所在地（仅项目申报单位/牵头单位）
    address: str | None = None  # 通信地址
    postal_code: str | None = None
    registration_date: str | None = None  # YYYY-MM-DD（外查补全）
    registration_source: RegistrationSource = "unknown"
    source_page: int | None = None
    confidence: Confidence = "low"


class PersonRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    #: 表 6「序号」列，便于人工核对
    serial_number: int | None = None
    name: str | None = None
    organization: str | None = None
    age: int | None = None
    birth_date: str | None = None
    is_foreigner: bool | None = None
    region: RegionCn | None = None
    role_in_topic: str | None = None
    confidence: Confidence = "low"
    source_page: int | None = None
    #: 内部溯源（非 §3.1 必填展示字段）
    source_section_id: str | None = None
    #: 最高学位
    degree: str | None = None
    #: 专业技术职称（仅「专业技术职称」列，不含职务）
    title: str | None = None
    #: 国籍（与 region 区分：region 为内地/港澳台/外籍归纳）
    nationality: str | None = None
    #: 投入本项目全时工作时间（月）— 表 6「投入工时」列原义为整个执行周期总月数
    total_invested_months: int | None = None


class ProjectBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    project_name: str | None = None
    application_project_type: str | None = None
    #: 所属（重点）专项，如「网络空间安全」「先进制造与机器人」
    special_program: str | None = None
    #: 指南方向（含编号），如「1.2 工业控制系统安全保护技术应用示范」
    guide_direction: str | None = None
    lead_organization: str | None = None  # 牵头单位名称（学校级）
    lead_organization_record: OrganizationRecord | None = None  # 牵头单位完整结构
    participating_units: list[OrganizationRecord] = Field(default_factory=list)
    duration_months: int | None = None
    execution_period: str | None = None  # 原文，如 "2018年07月 — 2021年06月"
    recommended_by: str | None = None  # 推荐单位


class PersonsBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    project_leader: PersonRecord | None = None
    topic_leaders: list[PersonRecord] = Field(default_factory=list)
    backbone: list[PersonRecord] = Field(default_factory=list)
    general_participants: list[PersonRecord] = Field(default_factory=list)


class TopicRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    topic_id: str = ""
    topic_index: int | None = None
    name: str | None = None
    leader_name: str | None = None
    lead_organization: str | None = None
    confidence: Confidence = "low"
    source_page: int | None = None


class FundsAmount(BaseModel):
    """项目级或单课题经费档（万元，单位见 FundsBlock.unit）。"""

    model_config = ConfigDict(extra="ignore")

    total: float | None = None
    central_fiscal: float | None = None
    self_raised: float | None = None
    confidence: Confidence = "low"


class FundsProjectLevel(FundsAmount):
    #: 与配套对账等扩展字段保留
    matching_funds: float | None = None


class FundsByTopic(FundsAmount):
    topic_id: str = ""
    name: str | None = None
    matching_funds: float | None = None


class FundsBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    unit: str = "万元"
    currency: str | None = "CNY"
    project: FundsProjectLevel | None = None
    by_topic: list[FundsByTopic] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    funds_note: str | None = None


class ExtractedApplicationProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.2.1"
    extraction_status: ExtractionStatus = "failed"
    extraction_methods: list[str] = Field(default_factory=list)
    project: ProjectBlock = Field(default_factory=ProjectBlock)
    persons: PersonsBlock = Field(default_factory=PersonsBlock)
    topics: list[TopicRecord] = Field(default_factory=list)
    funds: FundsBlock = Field(default_factory=FundsBlock)

    def to_response_dict(self) -> dict:
        return self.model_dump(mode="json", exclude_none=False)
