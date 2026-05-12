"""
探测企查查 MCP 子服务暴露的工具清单（list_tools）+ schema。

用法：
    set FORMAL_REVIEW_QICHACHA_MCP_BEARER=<your_token>
    python scripts/probe_qcc_mcp.py            # 默认探 qcc-company
    python scripts/probe_qcc_mcp.py --all      # 探全部 5 个子服务

注意：不打印 Authorization 头；不持久化 token。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


_SERVERS = {
    "company":   "https://agent.qcc.com/mcp/company/stream",
    "risk":      "https://agent.qcc.com/mcp/risk/stream",
    "ipr":       "https://agent.qcc.com/mcp/ipr/stream",
    "operation": "https://agent.qcc.com/mcp/operation/stream",
    "executive": "https://agent.qcc.com/mcp/executive/stream",
}


def _bearer() -> str:
    tok = os.environ.get("FORMAL_REVIEW_QICHACHA_MCP_BEARER", "").strip()
    if not tok:
        sys.stderr.write(
            "[FATAL] 未设置环境变量 FORMAL_REVIEW_QICHACHA_MCP_BEARER\n"
            "        临时探测可在当前 shell 设置：set FORMAL_REVIEW_QICHACHA_MCP_BEARER=<token>\n"
        )
        sys.exit(2)
    return tok


def _summarize_tool(t: Any) -> dict[str, Any]:
    schema = getattr(t, "inputSchema", None) or {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    return {
        "name": getattr(t, "name", None),
        "description": (getattr(t, "description", "") or "").strip()[:240],
        "required": (schema.get("required") if isinstance(schema, dict) else None) or [],
        "params": list(props.keys()) if isinstance(props, dict) else None,
    }


async def _probe_one(label: str, url: str, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    print(f"\n=== {label}  →  {url} ===")
    try:
        async with streamablehttp_client(url, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_resp = await session.list_tools()
                for t in tools_resp.tools:
                    s = _summarize_tool(t)
                    print(f"- {s['name']}  required={s['required']}  params={s['params']}")
                    if s["description"]:
                        print(f"    └ {s['description']}")
                # 顺便列资源 / 提示模板（若有）
                try:
                    res = await session.list_resources()
                    if res.resources:
                        print(f"  resources: {[r.uri for r in res.resources][:8]}")
                except Exception:
                    pass
    except Exception as e:
        print(f"[ERROR] {label}: {type(e).__name__}: {e}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="探全部 5 个子服务")
    parser.add_argument("--only", help="仅探指定（company|risk|ipr|operation|executive）")
    args = parser.parse_args()

    token = _bearer()
    if args.only:
        targets = {args.only: _SERVERS[args.only]}
    elif args.all:
        targets = _SERVERS
    else:
        targets = {"company": _SERVERS["company"]}

    for label, url in targets.items():
        await _probe_one(label, url, token)


if __name__ == "__main__":
    asyncio.run(main())
