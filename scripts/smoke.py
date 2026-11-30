"""Check a running HTTP server from outside: `python scripts/smoke.py <url ending /mcp>`.

Needs the token in `MCP_TOKEN`. Prints what it checked and never the token or any record.
"""

from __future__ import annotations

import os
import sys

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

TOOLS = {
    "search_patients",
    "get_patient",
    "list_conditions",
    "list_medications",
    "list_observations",
}


async def check(url: str, token: str) -> list[str]:
    problems = []
    async with httpx2.AsyncClient(timeout=60) as anonymous:
        reply = await anonymous.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        if reply.status_code != 401:
            problems.append(f"without a token: expected 401, got {reply.status_code}")
        else:
            print("without a token: refused (401)")
    http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60)
    async with http_client, Client(streamable_http_client(url, http_client=http_client)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        if names != TOOLS:
            problems.append(f"expected the five tools, got {sorted(names)}")
        else:
            print("with the token: the five tools are listed")
        result = await client.call_tool("search_patients", {"name": "Smith"})
        if result.is_error:
            problems.append("search_patients failed: " + " ".join(
                getattr(c, "text", "") for c in result.content
            )[:300])  # fmt: skip
        else:
            matched = (result.structured_content or {}).get("matched")
            print(f"with the token: search_patients answered ({matched} matched)")
    return problems


def main() -> int:
    token = os.environ.get("MCP_TOKEN", "")
    if len(sys.argv) != 2 or not token:
        print("usage: MCP_TOKEN=... python scripts/smoke.py <url ending /mcp>", file=sys.stderr)
        return 2
    problems = anyio.run(check, sys.argv[1], token)
    for problem in problems:
        print(f"FAILED: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
