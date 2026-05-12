"""探事业单位换其他 tool 看是否有 成立日期 / 建校日期。"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = "https://agent.qcc.com/mcp/company/stream"
KEY = sys.argv[1] if len(sys.argv) > 1 else "广州大学"


async def main() -> None:
    tok = os.environ["FORMAL_REVIEW_QICHACHA_MCP_BEARER"]
    headers = {"Authorization": f"Bearer {tok}"}
    async with streamablehttp_client(URL, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for tool in (
                "get_company_profile",
                "get_annual_reports",
                "get_change_records",
                "get_branches",
            ):
                print(f"\n========== {tool}({KEY!r}) ==========")
                try:
                    r = await session.call_tool(tool, {"searchKey": KEY})
                    if r.isError:
                        print("[isError]")
                        continue
                    for blk in r.content:
                        text = getattr(blk, "text", "")
                        if not text:
                            continue
                        try:
                            parsed = json.loads(text)
                            print(json.dumps(parsed, ensure_ascii=False, indent=2)[:1500])
                        except Exception:
                            print(text[:1500])
                except Exception as e:
                    print(f"[ERROR] {type(e).__name__}: {e}")


asyncio.run(main())
