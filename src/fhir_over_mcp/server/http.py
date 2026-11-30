"""The same server over Streamable HTTP, behind a bearer token (spec §4, §9, ADR 0014).

The server is given only the token's SHA-256, so the deployed function holds no secret. The check
runs before MCP sees a request. Requests are stateless, with JSON responses: nothing is kept
between them, which is what a function that may be frozen or replaced needs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping, Sequence

import anyio
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Message, Receive, Scope, Send

PATH = "/mcp"
MIN_TOKEN_LENGTH = 32
_DIGEST = re.compile(r"[0-9a-f]{64}")
_LOOPBACK = ["127.0.0.1:*", "localhost:*", "[::1]:*"]


def token_digest(environ: Mapping[str, str]) -> str:
    """The expected token's SHA-256, from `MCP_TOKEN_SHA256`, or from `MCP_TOKEN` for local use.

    Raises `ValueError` rather than serve without access control. The message never quotes
    what was given.
    """
    if digest := environ.get("MCP_TOKEN_SHA256", "").strip().lower():
        if not _DIGEST.fullmatch(digest):
            raise ValueError("MCP_TOKEN_SHA256 isn't a SHA-256 in hex (64 characters)")
        return digest
    token = environ.get("MCP_TOKEN", "")
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(
            f"set MCP_TOKEN_SHA256, or MCP_TOKEN of at least {MIN_TOKEN_LENGTH} characters"
        )
    return hashlib.sha256(token.encode()).hexdigest()


class RequireToken:
    """Refuse any HTTP request without the bearer token. Nothing behind it runs."""

    def __init__(self, app: ASGIApp, digest: str) -> None:
        self._app = app
        self._digest = digest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http" or not self._allowed(scope):
            await _refuse(send)
            return
        await self._app(scope, receive, send)

    def _allowed(self, scope: Scope) -> bool:
        values = [v for k, v in scope["headers"] if k == b"authorization"]
        if len(values) != 1:
            return False
        scheme, _, token = values[0].partition(b" ")
        if scheme.lower() != b"bearer" or not token:
            return False
        return hmac.compare_digest(hashlib.sha256(token.strip()).hexdigest(), self._digest)


async def _refuse(send: Send) -> None:
    body = json.dumps({"error": "unauthorized"}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _security(allowed_hosts: Sequence[str] | None) -> TransportSecuritySettings:
    """Which Host headers are accepted. `None` accepts any: behind a function URL the host
    routes the request, and its name isn't known until after the first deploy."""
    if allowed_hosts is None:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(allowed_hosts),
        allowed_origins=[f"{s}://{h}" for h in allowed_hosts for s in ("http", "https")],
    )


class FlushTelemetry:
    """Send telemetry before the last of a response goes out. On Lambda the process is frozen
    once it has answered, so whatever is still waiting would be late or lost."""

    def __init__(self, app: ASGIApp, flush: Callable[[], None]) -> None:
        self._app = app
        self._flush = flush

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def flushing(message: Message) -> None:
            if message["type"] == "http.response.body" and not message.get("more_body"):
                await anyio.to_thread.run_sync(self._flush)
            await send(message)

        await self._app(scope, receive, flushing)


def build_http_app(
    server: MCPServer,
    digest: str,
    *,
    allowed_hosts: Sequence[str] | None = tuple(_LOOPBACK),
    flush: Callable[[], None] | None = None,
) -> ASGIApp:
    app = server.streamable_http_app(
        streamable_http_path=PATH,
        stateless_http=True,
        json_response=True,
        transport_security=_security(allowed_hosts),
    )
    guarded: ASGIApp = RequireToken(app, digest)
    return guarded if flush is None else FlushTelemetry(guarded, flush)
