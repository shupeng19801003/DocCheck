"""
探测当前环境能否访问硅基流动（或任意 OpenAI 兼容）Chat Completions。

用法（在 server 目录下）:
  python scripts/test_siliconflow_ping.py

依赖与 `app.config.Settings` 一致：读 `FORMAL_REVIEW_*`、`.env`，并回退 `SILICONFLOW_*`。
不打印 API Key。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 保证可导入 app.*
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from openai import OpenAI

from app.config import Settings, get_settings


def main() -> int:
    get_settings.cache_clear()
    s = Settings()
    if not s.llm_api_key.strip():
        print(
            "未检测到 API Key。请在系统或用户环境变量中设置 "
            "SILICONFLOW_API_KEY 或 FORMAL_REVIEW_LLM_API_KEY，"
            "或在 server/.env 中配置后重试。"
        )
        return 2

    print("base_url:", s.llm_base_url.rstrip("/"))
    print("model:   ", s.llm_model)
    print("key:     ", "(已设置，长度 %d)" % len(s.llm_api_key.strip()))

    client = OpenAI(
        base_url=s.llm_base_url.rstrip("/"),
        api_key=s.llm_api_key,
        timeout=min(120.0, float(s.llm_http_timeout_s)),
    )
    try:
        resp = client.chat.completions.create(
            model=s.llm_model,
            messages=[{"role": "user", "content": "只回复一个字：好"}],
            max_tokens=32,
            temperature=0,
        )
    except Exception as e:
        print("请求失败:", type(e).__name__, str(e)[:800])
        return 1

    text = (resp.choices[0].message.content or "").strip()
    mid = getattr(resp, "model", None) or s.llm_model
    print("响应 model 字段:", mid)
    print("回复预览:     ", text[:200] or "(空)")
    print("结论: 连通性正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
