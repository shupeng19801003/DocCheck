"""真调 get_company_registration_info，看一条真实返回的字段结构。"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


URL = "https://agent.qcc.com/mcp/company/stream"


async def main() -> None:
    tok = os.environ.get("FORMAL_REVIEW_QICHACHA_MCP_BEARER", "").strip()
    if not tok:
        sys.exit("FORMAL_REVIEW_QICHACHA_MCP_BEARER not set")
    key = sys.argv[1] if len(sys.argv) > 1 else "91330000720082446H"  # 浙江中控
    headers = {"Authorization": f"Bearer {tok}"}
    async with streamablehttp_client(URL, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            r = await session.call_tool(
                "get_company_registration_info",
                {"searchKey": key},
            )
            print("=== isError ===", r.isError)
            print("=== content count ===", len(r.content))
            for i, blk in enumerate(r.content):
                print(f"\n--- content[{i}] type={blk.type} ---")
                if hasattr(blk, "text"):
                    text = blk.text
                    # 尝试 pretty JSON
                    try:
                        parsed = json.loads(text)
                        print(json.dumps(parsed, ensure_ascii=False, indent=2)[:2400])
                    except Exception:
                        print(text[:2400])
            sm = getattr(r, "structuredContent", None)
            if sm:
                print("\n=== structuredContent ===")
                print(json.dumps(sm, ensure_ascii=False, indent=2)[:2400])


asyncio.run(main())
