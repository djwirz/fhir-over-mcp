"""The agent: our own tool loop on the Messages API (ADR 0006, ADR 0012).

It offers Claude the server's tools as the server describes them, passes each result back as the
server wrote it, replays assistant turns unchanged, and asks for the final answer as structured
output. The agent is given the question and nothing else about the case.

No fallback model is configured: a refusal is a refusal, and a response from any model but the
one asked for stops the run.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anthropic
from opentelemetry.trace import SpanKind
from pydantic import ValidationError

from fhir_over_mcp import telemetry
from fhir_over_mcp.evals import pricing
from fhir_over_mcp.evals.agent import AgentResult, Tools
from fhir_over_mcp.evals.answer import Answer
from fhir_over_mcp.evals.budget import Budget
from fhir_over_mcp.evals.trajectory import ModelTurn

PROMPT_FILE = Path(__file__).with_name("prompt.md")
MAX_TOKENS = 16_000
MAX_TURNS = 10
"""Model requests per question. The oracle needs two or three tool calls."""
EFFORT = "medium"

# Errors that would repeat on every attempt: stop the run rather than record hundreds of them.
FATAL_ERRORS = (
    anthropic.AuthenticationError,
    anthropic.PermissionDeniedError,
    anthropic.PaymentRequiredError,
    anthropic.NotFoundError,
    anthropic.BadRequestError,
)


class FatalRunError(Exception):
    """Something wrong with the run itself, not with one attempt."""


class BadAnswer(Exception):
    """The model ended its turn without an answer in the required structure."""


def api_client() -> anthropic.AsyncAnthropic:
    """The client for paid calls. The SDK's own tracing is off: it adds account ids to spans,
    and an environment variable could make it add prompts (ADR 0015). Our spans cover each
    model call."""
    return anthropic.AsyncAnthropic(max_retries=4, open_telemetry=False)


class ClaudeAgent:
    name = "claude"

    def __init__(
        self,
        client: anthropic.AsyncAnthropic,
        model: str,
        budget: Budget,
        *,
        effort: str = EFFORT,
        max_turns: int = MAX_TURNS,
        system: str | None = None,
    ) -> None:
        if model not in pricing.PRICES:
            raise ValueError(f"no price for {model}, so the cost cap couldn't work")
        self.model = model
        self.effort = effort
        self.max_turns = max_turns
        self._client = client
        self._budget = budget
        self._system = PROMPT_FILE.read_text() if system is None else system

    def prompt_version(self, tools: Sequence[dict[str, Any]]) -> str:
        """Changes when anything the model is told changes: prompt, answer schema or tools."""
        told = json.dumps([self._system, Answer.model_json_schema(), list(tools)], sort_keys=True)
        return hashlib.sha256(told.encode()).hexdigest()[:12]

    async def answer(self, case_id: str, question: str, tools: Tools) -> AgentResult:
        definitions = await tools.definitions()
        messages: list[Any] = [{"role": "user", "content": question}]
        version = self.prompt_version(definitions)
        for _ in range(self.max_turns):
            self._budget.check()
            response = await self._request(definitions, messages, tools, version)
            if response.stop_reason == "refusal":
                return AgentResult("refused", reason="refusal")
            # A cut-off turn may hold half a tool call, so none of its tools are run.
            if response.stop_reason in ("max_tokens", "model_context_window_exceeded"):
                return AgentResult("truncated", reason=response.stop_reason)
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue
            calls = [b for b in response.content if b.type == "tool_use"]
            if not calls:
                return AgentResult("answered", _parse(response.content))
            results = []
            for block in calls:
                call = await tools.call(block.name, dict(block.input))
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": call.error if call.is_error else call.content,
                        "is_error": call.is_error,
                    }
                )
            # All results go back in one message, as parallel calls expect.
            messages.append({"role": "user", "content": results})
        return AgentResult("truncated", reason="step_limit")

    async def _request(
        self,
        definitions: Sequence[dict[str, Any]],
        messages: list[Any],
        tools: Tools,
        version: str,
    ) -> anthropic.types.Message:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": self._system,
            "tools": list(definitions),
            "messages": messages,
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": Answer.model_json_schema()},
            },
            "cache_control": {"type": "ephemeral"},
        }
        with telemetry.tracer.start_as_current_span(
            f"chat {self.model}",
            kind=SpanKind.CLIENT,
            attributes={"gen_ai.operation.name": "chat", "gen_ai.request.model": self.model},
            record_exception=False,
        ) as span:
            try:
                raw = await self._client.messages.with_raw_response.create(**request)
            except FATAL_ERRORS as e:
                raise FatalRunError(f"{type(e).__name__}: {e.message}") from e
            response: anthropic.types.Message = await raw.parse()
            usage = pricing.usage_of(response.usage)
            span.set_attributes({f"gen_ai.usage.{k}": v for k, v in usage.items()})
            span.set_attribute("gen_ai.response.finish_reason", str(response.stop_reason))
        # Count the money before anything else can go wrong.
        spent = pricing.cost(self.model, usage)
        self._budget.add(spent)
        tools.record(
            ModelTurn(
                model=response.model,
                stop_reason=response.stop_reason,
                usage=usage,
                cost_usd=spent,
                retries=raw.retries_taken,
                effort=self.effort,
                prompt_version=version,
                content=[_scrubbed(b) for b in response.content],
            )
        )
        if response.model != self.model:
            raise FatalRunError(f"asked for {self.model}, answered by {response.model}")
        return response


def _scrubbed(block: Any) -> dict[str, Any]:
    """A content block as kept in a trajectory: without the opaque thinking signature."""
    kept: dict[str, Any] = block.model_dump(mode="json", exclude_none=True)
    kept.pop("signature", None)
    return kept


def _parse(content: Sequence[Any]) -> Answer:
    text = "".join(b.text for b in content if b.type == "text")
    try:
        return Answer.model_validate_json(text)
    except ValidationError as e:
        raise BadAnswer(f"not the answer structure: {text[:200]!r}") from e
