"""A fake Messages API behind the real SDK, so tests exercise its request and retry code.

Nothing here reaches the network, and the key is a placeholder.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2

MODEL = "claude-haiku-5-5"
USAGE = {"input_tokens": 1000, "output_tokens": 100}

# Given the request body: a response body, or (status, body) for an error.
Reply = Callable[[dict[str, Any]], dict[str, Any] | tuple[int, dict[str, Any]]]


def message(*content: dict[str, Any], stop_reason: str, model: str = MODEL) -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": list(content),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": USAGE,
    }


def tool_use(name: str, arguments: dict[str, Any], block_id: str = "toolu_1") -> dict[str, Any]:
    return {"type": "tool_use", "id": block_id, "name": name, "input": arguments}


def final(status: str = "not_in_record", text: str = "No.", claims: Any = ()) -> dict[str, Any]:
    answer = {"status": status, "text": text, "claims": list(claims)}
    return message({"type": "text", "text": json.dumps(answer)}, stop_reason="end_turn")


def error(status: int, kind: str) -> tuple[int, dict[str, Any]]:
    return status, {"type": "error", "error": {"type": kind, "message": kind}}


class FakeModel:
    def __init__(self, reply: Reply, *, max_retries: int = 2) -> None:
        self.requests: list[dict[str, Any]] = []
        self._reply = reply

        def handle(request: httpx2.Request) -> httpx2.Response:
            body = json.loads(request.content)
            self.requests.append(body)
            out = self._reply(body)
            status, payload = out if isinstance(out, tuple) else (200, out)
            # Retry at once, so tests don't sit through the backoff.
            return httpx2.Response(status, json=payload, headers={"retry-after-ms": "1"})

        self.client = anthropic.AsyncAnthropic(
            api_key="test-key-not-real",
            max_retries=max_retries,
            http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handle)),
        )


def scripted(*replies: Any) -> Reply:
    """Give these replies in order."""
    remaining = list(replies)
    return lambda _: remaining.pop(0)
