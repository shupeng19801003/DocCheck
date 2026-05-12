"""基于 server/.env 的配置真实调一次企查查 MCP；不打印 Bearer。

用法（cwd 必须是 server/）：
    python scripts/probe_qcc_from_env.py                       # 默认探 91330000720082446H（浙江中控）
    python scripts/probe_qcc_from_env.py 91110000000000000X    # 自定义 searchKey
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让脚本无论从 server/ 或仓根用 python 启动都能 import app.*
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.external.qichacha import lookup_org_meta


def main() -> int:
    s = get_settings()
    print(f"[env] mcp_url        = {s.qichacha_mcp_url}")
    print(f"[env] tool           = {s.qichacha_mcp_tool}")
    print(f"[env] bearer set?    = {bool(s.qichacha_mcp_bearer.strip())}")
    print(f"[env] cache_db       = {s.qichacha_cache_db_path}")
    print(f"[env] enable_lookup  = {s.enable_qichacha_lookup}")
    print(f"[env] timeout_s      = {s.qichacha_http_timeout_s}")

    if not s.enable_qichacha_lookup:
        print("[skip] enable_qichacha_lookup=False")
        return 2
    if not s.qichacha_mcp_bearer.strip():
        print("[fail] bearer 为空：检查 server/.env 中 FORMAL_REVIEW_QICHACHA_MCP_BEARER")
        return 3

    search_key = sys.argv[1] if len(sys.argv) > 1 else "91330000720082446H"
    print(f"\n[call] lookup_org_meta(searchKey={search_key!r}) ...")
    meta = lookup_org_meta(
        search_key,
        mcp_url=s.qichacha_mcp_url,
        bearer=s.qichacha_mcp_bearer,
        db_path=s.qichacha_cache_db_path,
        tool_name=s.qichacha_mcp_tool,
        timeout_s=s.qichacha_http_timeout_s,
        ttl_success_days=s.qichacha_cache_ttl_success_days,
        ttl_fail_days=s.qichacha_cache_ttl_fail_days,
    )

    if meta is None:
        print(
            "[fail] 返回 None：网络/鉴权/解析任一失败"
            f"（详见 {s.qichacha_cache_db_path} 中 success=0 记录）"
        )
        return 1

    print("[ok] result ↓")
    print(f"  registration_date = {meta.get('registration_date')}")
    print(f"  name              = {meta.get('name')}")
    print(f"  from_cache        = {meta.get('from_cache')}")
    raw = meta.get("raw") or {}
    if isinstance(raw, dict):
        print(f"  raw keys          = {list(raw.keys())[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
