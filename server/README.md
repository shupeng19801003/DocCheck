# 形式审查服务（Python）

依据 `docs/形式审查服务-PRD.md`，当前 **FastAPI + Worker（M1+M2）**：

## 第一阶段验收基线（冻结）

与 **`docs/第一阶段-板块定位与基础抽取-实施方案.md` §七** 一致，团队回归与人工冒烟默认使用该申报书（路径按本机实际调整）：

| 项 | 约定 |
|----|------|
| **基线 PDF** | `D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf`（约 257 页，文字层） |
| **仅提纲 / 十块定位** | `python scripts/smoke_outline_one_pdf.py "<PDF路径>"` |
| **HTTP 全链路 + 真实 LLM + 落盘** | `python scripts/smoke_full_e2e_real.py "<PDF路径>"` |
| **金标单测（待 PR-1/3 落地后启用）** | `python -m unittest discover -s tests -p "test_target_pdf_*.py" -v`（当前测试文件可能尚未提交） |

**全链路落盘：** 运行 `smoke_full_e2e_real.py` 时，完整响应写入仓库 **`docs/_test_output/`**，文件名为 **`e2e_<PDF主名>_<YYYYMMDD_HHMMSS>.json`**（每次运行新建，不覆盖）。仅 A 档脚本 `smoke_e2e_tier_a_only.py` 为 **`e2e_tier_a_<主名>_<时间戳>.json`**。详见 **`docs/技术架构与流程说明-2026-05-10.md`** §7。

总开发顺序见仓库根目录 **`docs/开发升级计划.md`**；协作入口说明见 **`../CLAUDE.md`**（与 DocCheck 仓根相对）。

---


- **默认 SR**：不传 multipart `rules` 时读 **`FORMAL_REVIEW_DEFAULT_RULES_PATH`**（相对**仓库根**，默认 `docs/formal-review-rules-SR-2026.json`）。
- **PDF**：`section_page_index`（**必选十块**，词表 `docs/proposal-section-catalog.json` **1.2.0**）+ `document_outline`；**`extracted_application_profile`** 为启发式（+ 可选 pdfplumber 表文本）。
- **M2**：**`matching_funds_consistency`**（承诺书页定位 + 课题级金额启发式对账 + 汇总）；**`items[]`** 为 **OpenAI 兼容 Chat Completions** 分批审查（需 **`FORMAL_REVIEW_LLM_API_KEY`**，未配置则全部 **「疑似有问题」**）；**`summary`**（`counts` / `by_category` / `record_table_compat`）。
  - **`section_page_index` / `document_outline`**：`page_range`、`primary_page`、`page_range_zh`（PDF **1-based** 页码）；必选块均未命中时在 `meta.limitations/warnings` 中仍可能有提示。
  - **`extracted_application_profile`**：项目类型、单位、负责人/课题负责人/骨干等、课题与经费结构见附录模型；节选内可读 **`_semantics_zh`** 字段说明路径。默认开启 **聚焦段 LLM 结构化补全**（`FORMAL_REVIEW_ENABLE_EXTRACT_LLM_ENRICH` 默认 true，需 Key，增加一次 LLM 调用费用）；若关闭则设 **`FORMAL_REVIEW_ENABLE_EXTRACT_LLM_ENRICH=0`**。
- **Worker**：同步流水线在 **`asyncio.to_thread`** 中执行，避免阻塞事件循环；异常 → `failed`。
- **可调**：`FORMAL_REVIEW_MATCHING_TOLERANCE_WAN`、`FORMAL_REVIEW_LLM_MAX_INPUT_CHARS`、`FORMAL_REVIEW_LLM_RULES_BATCH_SIZE`、`FORMAL_REVIEW_ENABLE_CONTENT_SUBJECT_SOFTENING`（SR-025～027 不输出「不通过」）。
- **限流（slowapi）**：`FORMAL_REVIEW_RATE_LIMIT_JOBS`（默认 `60/minute`，空字符串关闭）作用于 **`POST /v1/formal-review/jobs`** 与 **`POST /v1/formal-review/jobs/by-hash`**；超额返回 **429** 与 **`Retry-After`**；有 **`X-API-Key`** 时按 Key 哈希分桶（否则按 IP）。与 **`FORMAL_REVIEW_API_KEYS`** 可同时使用。
- **结构化日志**：`FORMAL_REVIEW_STRUCTURED_LOGS=true` 时 stderr 输出 **structlog** JSON 行事件。
- **提示词**：multipart 表单 **`prompt`** / by-hash **`body.prompt`** 会并入 SR 审查 **system** 的补充段（不改变材料定界）。
- **LLM 用量**：completed 载荷 **`meta.llm_usage`**：`sr_review`（`review_batches`、`total_*_tokens_est`、`supports_json_object`）与 **`extract_enrich`**（可选聚焦段结构化补全）。启动时对 **`response_format=json_object`** 做轻探测，不支持则自动降级并在批次中标注 **`plain_prompt_fallback`**。

## 模块（`app/`）

本地开发目录下可能出现的 **`*.db`（如 `qichacha_cache.db`、`commitment_vision_cache.db`）** 为 SQLite 缓存，**勿提交**（仓根 `.gitignore` 已列）；**`server/out/`** 为脚本/冒烟落盘目录，同上。

| 包/文件 | 作用 |
|---------|------|
| `job_pipeline.py` | 同步流水线（PDF→提纲→抽取→对账→LLM→summary） |
| `matching_funds.py` | 配套承诺书定位与对账 |
| `review_llm.py` | 分批 LLM 审 SR |
| `summary_aggregate.py` | `summary` 汇总 |
| `job_worker.py` | async 入口：rules JSON 校验、`to_thread`、失败兜底；`worker_stub.py` 仅为兼容旧导入名 |
| 其它 | `catalog` / `outline` / `extract` / `rules_loader` / `completed_payload` |

### 功能开关（流水线阶段）

| 环境变量 | 含义 | 默认 |
|---------|------|------|
| `FORMAL_REVIEW_ENABLE_EXTRACTION` | 是否执行申报书结构化抽取（启发式 + 表文本）；关则 `extracted_application_profile` 近似空壳 | `true` |
| `FORMAL_REVIEW_ENABLE_SR_REVIEW` | 是否调用 SR 审查 LLM；关则规则多为「疑似有问题」并注明已跳过 | `true` |
| `FORMAL_REVIEW_ENABLE_MATCHING_FUNDS` | 是否做课题配套 vs 承诺函对账；关则 `matching_funds_consistency.status=phase_pending` | `true` |

另见文中 **`FORMAL_REVIEW_ENABLE_EXTRACT_LLM_ENRICH`**（聚焦段 LLM 补全）等细项。

### 性能调优

| 环境变量 | 含义 | 默认 |
|---------|------|------|
| `FORMAL_REVIEW_LLM_MAX_CONCURRENT_SR_BATCHES` | SR 规则分批并发上限（`1`=串行；`>1` 并行调用审查 LLM） | `2` |
| `FORMAL_REVIEW_VISION_CACHE_DB_PATH` | 视觉 LLM 结果 SQLite 缓存路径；空则不持久化 | `commitment_vision_cache.db` |

--- 

## 环境

- Python 3.11+
- 复制 `.env.example` → `.env`（可选；**系统环境变量优先**于 `.env` 时以实际为准）。
- **LLM**：需配置 **OpenAI 兼容** 的 `base_url`、`api_key`、`model`。未配置有效 Key 时，全部 SR 结论为「疑似有问题」。

### 硅基流动（SiliconFlow）

- **官方 OpenAI 兼容地址**（须带 `/v1`）：`https://api.siliconflow.cn/v1`  
- **API Key**：控制台创建（通常以 `sk-` 开头）。若你已在 **系统环境变量** 中配置 **`SILICONFLOW_API_KEY`**，且**未**再设置 `FORMAL_REVIEW_LLM_API_KEY`，本服务会自动读取该 Key；若此时 `FORMAL_REVIEW_LLM_BASE_URL` / `FORMAL_REVIEW_LLM_MODEL` 仍为默认的 OpenAI 值，会自动切换为硅基流动地址及示例模型 **`Qwen/Qwen2.5-72B-Instruct`**（可在环境或 `.env` 中用 **`FORMAL_REVIEW_LLM_MODEL`** 改为你在[模型广场](https://cloud.siliconflow.cn/models)选用的完整模型名）。  
- **显式配置**（推荐团队统一命名时）：在 `.env` 或环境中设置：
  - `FORMAL_REVIEW_LLM_BASE_URL=https://api.siliconflow.cn/v1`
  - `FORMAL_REVIEW_LLM_API_KEY=<你的硅基密钥>`
  - `FORMAL_REVIEW_LLM_MODEL=<模型广场中的完整名称>`

亦可使用 **`SILICON_CLOUD_API_KEY`** / **`SILICON_FLOW_API_KEY`** 作为无前缀回退 Key（逻辑同 `SILICONFLOW_API_KEY`）。

**与 webmon 监测脚本共用变量**（`webmon/webmon_common.py` 同源）：若在系统环境里已配置了  
`SILICONFLOW_BASE_URL`、`SILICONFLOW_MODEL_L2` / `SILICONFLOW_MODEL_L3`（或文档中的其它 `SILICONFLOW_*`），且当前加载的 Key 与 `SILICONFLOW_API_KEY` 等一致，本服务会自动采用 **`SILICONFLOW_BASE_URL`** 作为 `llm_base_url`（未单独设置 **`FORMAL_REVIEW_LLM_BASE_URL`** 时），并按 **`SILICONFLOW_MODEL_L3` → `SILICONFLOW_MODEL` → `SILICONFLOW_MODEL_L2`** 优先级选用模型（未设置 **`FORMAL_REVIEW_LLM_MODEL`** 时）。形式审查单次调用使用一个 `model`，相当于 webmon 里偏「大单模型」用法，与脚本里 **L2/L3 分叉**不要求一致。

**说明**：若同时设置了 `FORMAL_REVIEW_LLM_API_KEY` 与 `SILICONFLOW_API_KEY`，以 **`FORMAL_REVIEW_LLM_API_KEY`** 为准，此时 **不会** 按「Key 同源」套用 `SILICONFLOW_BASE_URL`/模型优先级；请直接使用 **`FORMAL_REVIEW_LLM_*`** 配硅基端点。

### 可选：企查查 MCP（成立日期）与 PDF 持久化

| 环境变量（`FORMAL_REVIEW_` 前缀） | 含义 |
|------|------|
| `ENABLE_QICHACHA_LOOKUP` | `true` 时对单位 `org_code` 外查成立日期（SQLite 缓存）。 |
| `QICHACHA_MCP_URL` / `QICHACHA_MCP_BEARER` | 企查查 MCP Streamable HTTP；Bearer 必填时才会外呼。 |
| `QICHACHA_CACHE_DB_PATH` | 默认仓库下 `qichacha_cache.db`（勿提交，见根目录 `.gitignore`）。 |
| `QICHACHA_CACHE_TTL_SUCCESS_DAYS` | 成功条目 TTL，默认 **3650** 天。 |
| `QICHACHA_CACHE_TTL_FAIL_DAYS` | 失败条目短 TTL，默认 1 天。 |
| `UPLOAD_STORAGE_DIR` | PDF 按 SHA-256 落盘目录，默认 `uploads`（勿提交）。 |
| `UPLOAD_RETENTION_DAYS` | job 元数据 + 无引用 blob 的保留天数，默认 7；≤0 关闭清理。 |

## CI

GitHub Actions（任选其一或都看绿即可；`server/**` 变更时常见为后者先跑）：

- [`../.github/workflows/ci.yml`](../.github/workflows/ci.yml) — `server/` 下 **`unittest`** + **`ruff check app tests`** + **`mypy app`**（规则见 `pyproject.toml`，含渐进式 `disable_error_code`）；依赖 **`requirements.txt`** + **`requirements-dev.txt`**；支持 **`workflow_dispatch`** 手动触发。
- [`../.github/workflows/formal-review-ci.yml`](../.github/workflows/formal-review-ci.yml) — Python **3.11 / 3.12** 矩阵 unittest + **ruff** + **mypy**；可选手动跑真实 LLM E2E（Secret **`SILICONFLOW_API_KEY`**）。

**pre-commit**（与 CI 的 ruff 规则一致，根目录）：`pip install pre-commit && pre-commit install`；提交前执行 `pre-commit run --all-files`。配置见 [`../.pre-commit-config.yaml`](../.pre-commit-config.yaml)。

## 安装与启动

```bash
cd server
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

健康检查：<http://127.0.0.1:8080/health>

**部署**：须 **单 worker**（进程内 `JobStore`）。勿使用 `uvicorn --workers N`（`N>1`）；若环境变量 `UVICORN_WORKERS` / `WEB_CONCURRENCY` 等大于 1，启动将失败。

## API

- `POST /v1/formal-review/jobs` — multipart：`document`(PDF 可选)、`rules`(JSON 可选)；有 PDF 时在 `completed.meta.uploaded_pdf` 返回 `sha256` / `stored_path` / `size` 等。
- `POST /v1/formal-review/jobs/by-hash` — JSON：`{"sha256":"64位十六进制"[, "rules_json", "ruleset_parameters", "prompt"]}`，从 `UPLOAD_STORAGE_DIR/blobs/...` **复用已落盘 PDF**；blob 缺失或已清理 → **404**。
- `GET /v1/formal-review/uploads/{sha256}` — 查询该 hash 是否存在、大小、mtime；**不返回** PDF 字节。
- `GET /v1/formal-review/jobs/{job_id}` — `queued` / `running` / `completed` / `failed` / `404`（过期）

## 单机 PDF 冒烟（不写 HTTP）

```bash
cd server
python scripts/smoke_outline_one_pdf.py "D:/路径/某申报书.pdf"
```

输出提纲 + 启发式抽取摘要；**不含** LLM `items`（完整逻辑请走 HTTP Job）。

## 硅基流动连通性（OpenAI SDK 探针）

```bash
cd server
python scripts/test_siliconflow_ping.py
```

使用与 `app.config.Settings` 相同的 Key / BASE_URL / 模型变量；成功时打印 `base_url`、`model` 与一句回复预览，**不输出 Key 原文**。

## 测试

阶段 A（实现方案 §14.1）门禁说明：

- **内存 PDF + HTTP E2E（默认 CI）**：`tests/smoke_pdf.py` 生成一页向量 PDF；`tests/test_smoke_e2e.py` 用 `TestClient` 调用 `POST/GET`。默认对 **`run_llm_rule_batches`** 使用 mock（无模型费用，秒级）。
- **真实 LLM 全链路**（耗时/计费）：设置 **`FORMAL_REVIEW_E2E_REAL_LLM=1`** 后运行同上 discover，将执行 **`TestSmokeE2ERealLLM`**。
- **金标断言**：`tests/fixtures/golden/smoke_completed_checklist.json`（**十块** key 顺序、`meta.llm_review_context_mode`、`matching_funds_consistency.status` 枚举等）。
- **独立进程 HTTP 冒烟**：先起 Uvicorn，再 **`python scripts/smoke_formal_review.py`**（可用 **`FORMAL_REVIEW_SMOKE_PDF`** 指定磁盘 PDF）。
- **指定本地 PDF（TestClient）**：`python scripts/smoke_e2e_one_pdf.py "D:/完整路径/xx.pdf"`  
  - **默认 mock LLM**（与 CI 一致、无费用）；**结果 JSON** 默认写入 `server/out/formal_review_smoke/{PDF主名}_{job_id}.json`（可用 `--out-json` / `--out-dir`）。  
  - **真实 LLM**：`--real-llm` 或 `FORMAL_REVIEW_E2E_REAL_LLM=1`，须已配置 **`FORMAL_REVIEW_LLM_API_KEY`**（或可回退的 `SILICONFLOW_API_KEY`）；轮询默认 **1200s**（可用 `FORMAL_REVIEW_E2E_POLL_TIMEOUT` 覆盖）。  
  - 不落盘：`--no-save`。
- **CI**：根目录 `.github/workflows/formal-review-ci.yml`。push/PR 跑全套 unittest；手动 **workflow_dispatch** 可选用 Secret **`SILICONFLOW_API_KEY`** 跑真实 LLM E2E。

```bash
cd server
python -m unittest discover -s tests -p "test_*.py" -v
```
