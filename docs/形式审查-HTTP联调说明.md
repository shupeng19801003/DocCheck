# 形式审查服务 · HTTP 联调说明（业务前端）

本文面向调用 **FastAPI 形式审查服务** 的业务前端或其它 HTTP 客户端，说明鉴权、端点、轮询 **`job_id`** 及常见错误码。服务端实现见 `server/app/main.py`，与 PRD、`server/README.md` 一致。

## 1. 联调环境与 OpenAPI

| 项目 | 说明 |
|------|------|
| 默认本地基址 | `http://127.0.0.1:8080`（部署后替换为网关 / 负载均衡给出的 **HTTPS Base URL**） |
| OpenAPI（Swagger UI） | `GET {BASE}/docs` |
| OpenAPI JSON | `GET {BASE}/openapi.json` |

浏览器跨域调用时，需运维在服务端配置 **`FORMAL_REVIEW_CORS_ALLOW_ORIGINS`**（逗号分隔的 Origin），否则预检会失败。

## 2. 鉴权与探测接口

### 2.1 API Key（按需开启）

若环境变量 **`FORMAL_REVIEW_API_KEYS`** 非空（可多值，逗号分隔），除健康检查外的 **所有业务接口** 均需请求头：

```http
X-API-Key: <与运维发放的密钥完全一致>
```

也接受小写 **`x-api-key`**。任一匹配即通过；比较为常量时间实现。

未配置 **`FORMAL_REVIEW_API_KEYS`**（留空）时，**不进行** API Key 校验（仅建议在隔离内网或与网关统一鉴权时使用）。

| HTTP | 含义 |
|------|------|
| 401 | `{"detail":"invalid_or_missing_api_key"}` |

### 2.2 健康检查（免 API Key）

- `GET /health` → `{"status":"ok"}`
- `GET /health/deep` → 进程、JobStore 规模、LLM 短时探测（约 3s 超时）

## 3. 核心业务流程（异步任务）

审查为 **异步**：先 **创建任务**，再 **轮询** `job_id`，直到 `status` 为 `completed` 或 `failed`。  
**同一服务进程内** 任务列表在内存 **`JobStore`** 中（有 TTL）；**不要用多 worker 方式启动 Uvicorn**，否则 **`job_id` 在其它进程不可见**。横向扩展需在网关层粘滞会话或由后续 Broker 接手（见 README）。

典型顺序：

1. （可选）`POST /v1/formal-review/jobs` **上传 PDF** → 记下响应中的 **`meta.uploaded_pdf.sha256`**（仅 `completed` 后才有）或首轮创建任务若在落盘成功后也可从后续 completed 中取；更简单是 **创建任务时用 multipart 带上 PDF**，见下。
2. 或 **`POST …/jobs`** 一次性提交 **PDF + 可选 rules + 参数**。
3. 轮询 **`GET /v1/formal-review/jobs/{job_id}`**，间隔建议 **2～5 s**。
4. 若需 **断点续用同一份 PDF**（blob 已由服务端按 SHA 落盘且未过期），可用 **`POST /v1/formal-review/jobs/by-hash`**。

## 4. 端点一览

### 4.1 创建任务（multipart）

`POST /v1/formal-review/jobs`  
**202 Accepted**

**Content-Type:** `multipart/form-data`

| 字段 | 必选 | 说明 |
|------|------|------|
| `document` | 一般会带 | PDF 二进制；不传则仅存规则侧逻辑（少见，适合仅测规则时用） |
| `rules` | 否 | SR 规则包 **JSON 文件**；不传则服务端读 **`FORMAL_REVIEW_DEFAULT_RULES_PATH`** |
| `prompt` | 否 | 补充审查说明，并入 SR 审查 system（不改变材料定界） |
| `ruleset_parameters` | 否 | **JSON 对象字符串**，如截止日期等占位替换（参见 PRD §9.1 / `rules_parameters`）。非法 JSON → **422** |

成功响应示例：

```json
{"job_id":"<uuid>","status":"queued"}
```

PDF 过小/非 PDF：**400**；超过 **`FORMAL_REVIEW_MAX_UPLOAD_BYTES`**：**413**。  
该区间的创建接口受 **`FORMAL_REVIEW_RATE_LIMIT_JOBS`** 限流（如 `60/minute`），超额 **429**，可能带 **`Retry-After`**。

### 4.2 按 SHA-256 复用已上传 PDF（JSON）

`POST /v1/formal-review/jobs/by-hash`  
**202 Accepted**  
**Content-Type:** `application/json`

```json
{
  "sha256": "64位十六进制（大小写均可）",
  "rules_json": "可选：完整规则 JSON 字符串",
  "ruleset_parameters": { "截止日期": "2025-06-01" },
  "prompt": "可选"
}
```

- blob 在服务器的 `uploads/blobs/...` 不存在或已被清理：**404**。
- `sha256` 非法：**422**。
- PDF 超限：**413**。
- 限流同 **4.1**。

### 4.3 查询 PDF blob 是否存在

`GET /v1/formal-review/uploads/{sha256}`  

**不返回 PDF 字节**，仅元信息：`exists`、`size`、`mtime`（及可能有的 `filename`）。需 API Key（若服务端已开启）。

### 4.4 轮询任务

`GET /v1/formal-review/jobs/{job_id}`

| `status` | 响应语义 |
|----------|-----------|
| `queued` | `{"job_id","status":"queued"}` |
| `running` | `{"job_id","status":"running"}` |
| `failed` | `{"job_id","status":"failed","error":{…}}` |
| `completed` | 与正式业务 **`completed`** 载荷一致：**含 `schema_version`、`items`、`summary`、`meta` 等**（结构与 `FormalReviewCompletedResponse` 对齐，允许扩展字段）

任务不存在或已过期：**404**。

### 4.5 取消任务（软取消）

`DELETE /v1/formal-review/jobs/{job_id}`  

仅 `queued` / `running` 可取消：**204 No Content**。  
不存在 **404**；终态冲突 **409**。

## 5. `completed` 结果结构（简述）

顶层至少包含：`schema_version`、`job_id`、`status: "completed"`，以及抽取与审查产出，例如但不限于：

- `section_page_index`、`document_outline`：板块与页码（PDF **从 1 起**）。
- `extracted_application_profile`：启发式 (+ 可选 LLM 补全) 的结构化申报信息。
- `matching_funds_consistency`：配套经费与承诺函对账摘要。
- `items[]`：各 SR 规则审查条目（含证据与结论等级）。
- `summary`：`counts`、`by_category` 等汇总。
- `meta`：`uploaded_pdf`（SHA、路径等）、`llm_usage`、`warnings` / `limitations` 等。

具体字段以实现版本为准；可对照 **`GET /openapi.json`** 或联调时在浏览器保存一份 **`completed`** 样例 JSON。

## 6. Curl 最短路径示例

请将 `BASE`、`KEY`、`/path/to.pdf` 换成实际值；若服务端未开启 API Key，可去掉 `-H X-API-Key`。

```bash
BASE=http://127.0.0.1:8080
KEY=your-api-key-here

# 创建任务
curl -sS -X POST "$BASE/v1/formal-review/jobs" \
  -H "X-API-Key: $KEY" \
  -F "document=@/path/to/申报书.pdf" \
  -F 'ruleset_parameters={"截止日期":"2025-12-31"}'

# 假设上一步打印 job_id=xxxxxxxx
JOB_ID=xxxxxxxx

# 轮询
curl -sS "$BASE/v1/formal-review/jobs/$JOB_ID" -H "X-API-Key: $KEY"
```

## 7. 示例代码仓库路径

可复制到前端工程或运维脚本中使用（需自行配置 Base URL 与 Key）：

| 文件 | 说明 |
|------|------|
| `docs/examples/formal-review-http/client.ts` | 浏览器 / Node 18+：`fetch` + `FormData` + 轮询 |
| `docs/examples/formal-review-http/client.py` | Python 3：`urllib`（无第三方依赖）+ 命令行传入 PDF |

## 8. 联调自检清单（给前端）

- [ ] Base URL、`X-API-Key`（若开启）与线上 CORS Origin 已由后端确认。
- [ ] PDF 字段名为 **`document`**，`rules` 为可选 JSON **文件** 字段。
- [ ] **`ruleset_parameters`** 为 **字符串形式的 JSON**，不是 nested multipart。
- [ ] 轮询使用 **2～5 s** 退避；`429` 时尊重 **`Retry-After`**。
- [ ] **`completed`** 时再解析业务字段；`failed` 时展示 `error`。
- [ ] 大 PDF 时注意上传超时与网关 **body size** 限制是否 ≥ 服务端 **`MAX_UPLOAD`**。
