# DocCheck — AI 协作说明

本目录 **DocCheck** 为**形式审查服务**代码仓：**Python + FastAPI**，核心在 **`server/`**。不存在 `intdoc/`、亦非独立 Vue 前端工程；若需与前端联调，请另见团队约定或 PRD。

## 目录与职责

| 路径 | 说明 |
|------|------|
| `server/` | **项目根**：`app/`（FastAPI、流水线、LLM 审查）、`tests/`、`scripts/`、`requirements.txt` |
| `docs/` | PRD、实施方案、**`开发升级计划.md`**、规则 JSON 等 |
| `docs/formal-review-rules-SR-2026.json` | 默认 SR 规则（相对仓根，由 `FORMAL_REVIEW_DEFAULT_RULES_PATH` 读取） |

## 常用命令（均在 `server` 目录执行）

```bash
cd server
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

```bash
cd server
python -m unittest discover -s tests -p "test_*.py" -v
```

更全的环境变量、硅基流动配置与 API 说明见 **`server/README.md`**。

## 运行约束（必读）

- **`JobStore` 为进程内内存**，任务结果不跨进程；**不要**以多 worker 方式启动 Uvicorn（多 worker 下 job 状态不可靠）。启动时若设置 **`UVICORN_WORKERS` / `WEB_CONCURRENCY` / `GUNICORN_WORKERS` > 1**，应用会 **`RuntimeError` 拒绝启动**。横向扩展需另行接入队列/Redis（见 PRD / 改造建议）。
- 默认规则路径、LLM Key 等以 **`server/.env`** 或系统环境变量为准（前缀 **`FORMAL_REVIEW_`**）。

## 文档路线

- 总开发顺序：**`docs/开发升级计划.md`**
- 工程质量清单：**`docs/代码审查与改造建议.md`**
- 第一阶段（板块定位 + 抽取）：**`docs/第一阶段-板块定位与基础抽取-实施方案.md`**
