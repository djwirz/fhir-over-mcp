"""What happened in one attempt at one case: enough to score it again later, with no server."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, Field

from fhir_over_mcp.evals.answer import Answer

Outcome = Literal["answered", "refused", "truncated"]
"""`refused` is the model declining at the API, `truncated` a cut-off answer (spec §7)."""

_RESOURCE_REF = re.compile(r"(?:Patient|Condition|MedicationRequest|Observation)/[A-Za-z0-9\-.]+")


class ToolCall(BaseModel):
    name: str
    arguments: dict[str, Any]
    is_error: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    content: str | None = None
    """The result's text exactly as the server wrote it, which is what a model is given."""


class ModelTurn(BaseModel):
    """One model response. Holds no headers and no credentials."""

    model: str
    stop_reason: str | None
    usage: dict[str, int]
    cost_usd: float
    retries: int
    effort: str
    prompt_version: str
    content: list[dict[str, Any]]


class Trajectory(BaseModel):
    case_id: str
    rep: int
    agent: str
    model: str
    bound: str | None
    question: str
    tool_calls: list[ToolCall] = Field(default_factory=list)
    outcome: Outcome | None = None
    """None when the attempt never produced anything to score (it's in errors.jsonl)."""
    answer: Answer | None = None
    reason: str | None = None
    """Why a refusal or truncation happened."""
    model_turns: list[ModelTurn] = Field(default_factory=list)

    def retrieved_refs(self) -> set[str]:
        """Every ref a tool returned as the source of something, in this attempt."""
        return {
            value
            for call in self.tool_calls
            if call.result is not None
            for key, value in _walk(call.result)
            if key in ("ref", "medication_ref") and isinstance(value, str)
        }

    def mentioned_refs(self) -> set[str]:
        """Every patient-record ref anywhere in a tool's output, error text included."""
        found: set[str] = set()
        for call in self.tool_calls:
            texts = [call.error or ""]
            if call.result is not None:
                texts += [v for _, v in _walk(call.result) if isinstance(v, str)]
            for text in texts:
                found.update(_RESOURCE_REF.findall(text))
        return found


def _walk(node: Any) -> Iterator[tuple[str, Any]]:
    """Every (key, scalar) pair in nested dicts and lists."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, dict | list):
                yield from _walk(value)
            else:
                yield key, value
    elif isinstance(node, list):
        for value in node:
            if isinstance(value, dict | list):
                yield from _walk(value)
