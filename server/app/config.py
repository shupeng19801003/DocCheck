from functools import lru_cache
import os

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# 与 OpenAI 默认区分，用于「仅配了硅基流动 Key」时的自动配对（见 Settings 校验器）
_DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"
_DEFAULT_OPENAI_MODEL = "gpt-4.1-mini"
_SILICONFLOW_BASE = "https://api.siliconflow.cn/v1"
# 模型名须与控制台「模型广场」一致，可通过 FORMAL_REVIEW_LLM_MODEL 覆盖
_SILICONFLOW_DEFAULT_MODEL = "Qwen/Qwen2.5-72B-Instruct"


def _siliconflow_env_key_matches_api_key(api_key: str) -> bool:
    ak = api_key.strip()
    if not ak:
        return False
    return any(
        os.environ.get(n, "").strip() == ak
        for n in (
            "SILICONFLOW_API_KEY",
            "SILICON_CLOUD_API_KEY",
            "SILICON_FLOW_API_KEY",
        )
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="FORMAL_REVIEW_",
        extra="ignore",
    )

    llm_base_url: str = _DEFAULT_OPENAI_BASE
    llm_api_key: str = ""
    llm_model: str = _DEFAULT_OPENAI_MODEL
    job_ttl_seconds: int = 1800
    default_rules_path: str = "docs/formal-review-rules-SR-2026.json"
    proposal_catalog_path: str = ""
    response_schema_version: str = "1.0.0"
    max_upload_bytes: int = 80 * 1024 * 1024
    #: 单份 PDF 抽取/审查所用的最大页数（超出部分不载入，并写入 meta.warnings）
    max_pdf_pages: int = 600
    #: CORS：逗号分隔的 Origin 列表；空字符串表示不注册 CORSMiddleware
    cors_allow_origins: str = ""
    #: 非空时要求请求头 `X-API-Key` 为下列之一（逗号分隔）；空则关闭鉴权
    api_keys: str = ""
    #: POST /jobs 与 POST /jobs/by-hash 的 slowapi 限流，如 ``60/minute``；空字符串关闭
    rate_limit_jobs: str = "60/minute"
    #: true 时 stderr 使用 structlog JSON 事件行
    structured_logs: bool = False
    matching_tolerance_wan: float = 0.01
    #: 送入 LLM 的拼接正文上限（字符；对齐 32k 级窗口，见实施方案 §5.3 / §八）
    llm_max_input_chars: int = 28_000
    llm_rules_batch_size: int = 6
    #: SR 规则批次并发上限（1=串行；>1 时多批次并行调用审查 LLM）
    #: 4 在 SiliconFlow 默认 TPM 30k–50k 下会瞬时打爆 → 2 更稳；高配额账号可手动调高
    llm_max_concurrent_sr_batches: int = 2
    #: SR-025～027 不把「不通过」作为硬结论（仅 CONTENT_SUBJECT_REVIEW_MODE=soft 时参与后处理）
    enable_content_subject_softening: bool = True
    #: OpenAI SDK HTTP 超时（秒）
    llm_http_timeout_s: float = 120.0
    #: 可恢复网络类错误时的重试次数（不含首次）
    llm_max_retries: int = 2

    #: PRD §10.2：soft | always_suspect | off
    content_subject_review_mode: str = "soft"
    content_subject_rule_codes: str = "SR-025,SR-026,SR-027"

    #: 同进程并发 job 上限（超限排队）
    max_concurrent_jobs: int = 2

    #: 流水线：是否执行申报书结构化抽取（启发式 + 表格补强；关则 `extracted_application_profile` 为空壳）
    enable_extraction: bool = True
    #: 流水线：是否调用 SR 审查 LLM（关则全部规则记为「疑似」并注明已跳过）
    enable_sr_review: bool = True
    #: 课题配套经费 vs 承诺函对账（关则 `matching_funds_consistency.status=phase_pending`）
    enable_matching_funds: bool = True
    #: 对课题/经费聚焦段再调用一次 LLM 结构化补全（依赖 enable_extraction；另计费；默认开）
    enable_extract_llm_enrich: bool = True

    #: 企查查（QCC）MCP：注册时间外查（仅在 enable_qichacha_lookup=True 且二者非空时启用）
    qichacha_mcp_url: str = "https://agent.qcc.com/mcp/company/stream"
    qichacha_mcp_bearer: str = ""
    qichacha_mcp_tool: str = "get_company_registration_info"
    qichacha_cache_db_path: str = "qichacha_cache.db"
    qichacha_http_timeout_s: float = 12.0
    qichacha_cache_ttl_success_days: int = 3650  # 成立日期为稳态字段，默认 ~10 年
    qichacha_cache_ttl_fail_days: int = 1
    #: 默认启用：本地缓存命中即免外呼；外呼仅在 ``qichacha_mcp_bearer`` 配置后实际发生
    enable_qichacha_lookup: bool = True

    #: SR-002 注册时间审查截止日期（YYYY-MM-DD）：单位 registration_date 须早于此日期
    sr002_registration_deadline: str = "2025-01-01"

    #: SR-004 项目/课题负责人最早出生日期（YYYY-MM-DD）：早于此日期视为超龄
    sr004_birth_date_floor: str = "1966-01-01"
    #: SR-004 每年用于项目/课题的工作时间最低月数
    sr004_min_months_per_year: float = 6.0

    #: 上传 PDF 持久化目录（按 SHA-256 内容哈希落盘去重）
    upload_storage_dir: str = "uploads"
    #: 过期清理：超过该天数未访问的 PDF + 元数据将被删除（≤0 表示不自动清理）
    upload_retention_days: int = 7

    #: 配套资金承诺书：视觉 LLM（盖章 + 实际金额）。模型须支持 image_url 输入
    enable_commitment_vision: bool = True
    vision_llm_model: str = "Qwen/Qwen3-VL-30B-A3B-Instruct"
    #: 单次 job 内允许调用视觉 LLM 的最大承诺书页数（防止一次跑爆配额）
    vision_llm_max_pages: int = 30
    #: 视觉 LLM HTTP 超时（秒）；视觉模型推理偏慢，单页给到 180s
    vision_llm_http_timeout_s: float = 180.0
    #: 网络/限流类错误自动重试次数（不含首次）
    vision_llm_max_retries: int = 1
    #: 渲染 PDF 页 → PNG 的 DPI；视觉 LLM 对 200dpi 的政府文书识别效果较好
    vision_llm_render_dpi: int = 200
    #: 视觉缓存（按图像 SHA-256 + 模型名落库）；空 = 不持久化
    vision_cache_db_path: str = "commitment_vision_cache.db"
    vision_cache_ttl_success_days: int = 30
    vision_cache_ttl_fail_days: int = 1

    #: SR-021 资质等附件盖章巡检：独立页预算（与承诺书视觉分开）
    enable_signature_stamp_vision: bool = True
    signature_stamp_vision_max_pages: int = 24
    #: 企业营业执照扫描：视觉结构化抽取（供 SR-002 与归档；共用 vision 模型与缓存库）
    enable_business_license_vision: bool = True
    business_license_vision_max_pages: int = 16
    sr021_signature_stamp_checklist_path: str = (
        "docs/sr021-signature-stamp-checklist.json"
    )
    #: 审查完成后为 items[].evidence 回补页码/摘录与可选矩形（服务端几何）
    enable_evidence_poi_enrich: bool = True

    @model_validator(mode="after")
    def _llm_api_key_from_unprefixed_env(self):
        """系统环境变量中未加 FORMAL_ 前缀时，回退读取硅基流动等常见 Key。"""
        if self.llm_api_key.strip():
            return self
        for name in (
            "SILICONFLOW_API_KEY",
            "SILICON_CLOUD_API_KEY",
            "SILICON_FLOW_API_KEY",
        ):
            v = os.environ.get(name, "").strip()
            if v:
                self.llm_api_key = v
                break
        return self

    @model_validator(mode="after")
    def _siliconflow_defaults_when_sf_key_used(self):
        """
        若 API Key 与常见「无前缀硅基变量」一致，且仍为 OpenAI 默认 base/model，
        则自动改为硅基流动 OpenAI 兼容端点（仍可用 FORMAL_REVIEW_LLM_* 显式覆盖）。
        """
        if not self.llm_api_key.strip():
            return self
        matched = _siliconflow_env_key_matches_api_key(self.llm_api_key)
        if not matched:
            return self
        if self.llm_base_url.rstrip("/") == _DEFAULT_OPENAI_BASE.rstrip("/"):
            self.llm_base_url = _SILICONFLOW_BASE
        if self.llm_model == _DEFAULT_OPENAI_MODEL:
            self.llm_model = _SILICONFLOW_DEFAULT_MODEL
        return self

    @model_validator(mode="after")
    def _webmon_siliconflow_env_aliases(self):
        """
        与 ``webmon`` 监测脚本示例（``webmon_common.get_siliconflow_config``）对齐：
        使用 ``SILICONFLOW_BASE_URL``、``SILICONFLOW_MODEL_L3`` / ``SILICONFLOW_MODEL_L2`` 等无前缀变量。

        若进程环境中已设置 ``FORMAL_REVIEW_LLM_BASE_URL`` 或 ``FORMAL_REVIEW_LLM_MODEL``（含 .env），
        则不覆盖对应项，以免破坏显式配置。
        """
        if not _siliconflow_env_key_matches_api_key(self.llm_api_key):
            return self
        bu = os.environ.get("SILICONFLOW_BASE_URL", "").strip()
        if bu and "FORMAL_REVIEW_LLM_BASE_URL" not in os.environ:
            self.llm_base_url = bu.rstrip("/")
        formal_model = os.environ.get("FORMAL_REVIEW_LLM_MODEL")
        if formal_model is None or str(formal_model).strip() == "":
            for k in ("SILICONFLOW_MODEL_L3", "SILICONFLOW_MODEL", "SILICONFLOW_MODEL_L2"):
                mv = os.environ.get(k, "").strip()
                if mv:
                    self.llm_model = mv
                    break
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """单元测试或进程中修改环境变量后，刷新 `get_settings()` 的 lru_cache。"""
    get_settings.cache_clear()
