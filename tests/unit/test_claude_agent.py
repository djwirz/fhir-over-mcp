"""The agent's loop, against a fake Messages API behind the real SDK. No model is called."""

from __future__ import annotations

from typing import Any

import anthropic
import pytest

from fhir_over_mcp.evals import cases, pricing
from fhir_over_mcp.evals.answer import Answer
from fhir_over_mcp.evals.budget import Budget, OverBudget
from fhir_over_mcp.evals.claude_agent import BadAnswer, ClaudeAgent, FatalRunError
from fhir_over_mcp.evals.trajectory import ModelTurn, ToolCall
from tests.fake_model import MODEL, USAGE, FakeModel, error, final, message, scripted, tool_use

pytestmark = pytest.mark.anyio

DEFINITIONS = [{"name": "look", "description": "d", "input_schema": {"type": "object"}}]


class FakeTools:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.turns: list[ModelTurn] = []
        self.fail = fail

    async def definitions(self) -> list[dict[str, Any]]:
        return DEFINITIONS

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolCall:
        self.calls.append((name, arguments))
        if self.fail:
            return ToolCall(name=name, arguments=arguments, is_error=True, error="no such thing")
        return ToolCall(name=name, arguments=arguments, is_error=False, content='{"items": []}')

    def record(self, turn: ModelTurn) -> None:
        self.turns.append(turn)


def agent(fake: FakeModel, budget: Budget | None = None, **more: Any) -> ClaudeAgent:
    return ClaudeAgent(fake.client, MODEL, budget or Budget(1.0), **more)


async def test_the_loop_runs_tools_and_returns_the_structured_answer() -> None:
    thinking = {"type": "thinking", "thinking": "", "signature": "opaque"}
    fake = FakeModel(
        scripted(
            message(
                thinking,
                tool_use("look", {"a": 1}, "toolu_1"),
                tool_use("look", {"a": 2}, "toolu_2"),
                stop_reason="tool_use",
            ),
            final(),
        )
    )
    tools = FakeTools()
    result = await agent(fake).answer("case", "What?", tools)

    assert (result.outcome, result.answer and result.answer.status) == ("answered", "not_in_record")
    assert tools.calls == [("look", {"a": 1}), ("look", {"a": 2})]
    first, second = fake.requests
    assert first["model"] == MODEL
    assert first["messages"] == [{"role": "user", "content": "What?"}]
    assert first["tools"] == DEFINITIONS
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"]["effort"] == "medium"
    assert first["output_config"]["format"]["schema"] == Answer.model_json_schema()
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "fallbacks" not in first
    # The assistant turn goes back unchanged, thinking block included; results in one message.
    assistant, results = second["messages"][1:]
    assert [b["type"] for b in assistant["content"]] == ["thinking", "tool_use", "tool_use"]
    assert assistant["content"][0]["signature"] == "opaque"
    assert [r["tool_use_id"] for r in results["content"]] == ["toolu_1", "toolu_2"]
    assert second["system"] == first["system"]
    # The trajectory keeps the turns, without the opaque signature.
    assert len(tools.turns) == 2
    assert "signature" not in tools.turns[0].content[0]


async def test_a_tool_error_is_passed_to_the_model_as_one() -> None:
    fake = FakeModel(
        scripted(message(tool_use("look", {}), stop_reason="tool_use"), final("declined"))
    )
    await agent(fake).answer("case", "What?", FakeTools(fail=True))
    [result] = fake.requests[1]["messages"][-1]["content"]
    assert (result["is_error"], result["content"]) == (True, "no such thing")


@pytest.mark.parametrize(
    ("stop_reason", "outcome"),
    [
        ("refusal", "refused"),
        ("max_tokens", "truncated"),
        ("model_context_window_exceeded", "truncated"),
    ],
)
async def test_refusals_and_cut_offs_are_outcomes_and_run_no_tools(
    stop_reason: str, outcome: str
) -> None:
    fake = FakeModel(scripted(message(tool_use("look", {}), stop_reason=stop_reason)))
    tools = FakeTools()
    result = await agent(fake).answer("case", "What?", tools)
    assert (result.outcome, result.reason, result.answer) == (outcome, stop_reason, None)
    assert tools.calls == []
    assert len(fake.requests) == 1


async def test_the_step_limit_is_its_own_reason() -> None:
    fake = FakeModel(lambda _: message(tool_use("look", {}), stop_reason="tool_use"))
    result = await agent(fake, max_turns=3).answer("case", "What?", FakeTools())
    assert (result.outcome, result.reason) == ("truncated", "step_limit")
    assert len(fake.requests) == 3


async def test_text_that_is_not_an_answer_is_not_scored() -> None:
    fake = FakeModel(scripted(message({"type": "text", "text": "Sure!"}, stop_reason="end_turn")))
    with pytest.raises(BadAnswer):
        await agent(fake).answer("case", "What?", FakeTools())


async def test_another_model_answering_stops_the_run_after_counting_its_cost() -> None:
    other = {**final(), "model": "claude-sonnet-5-5"}
    fake, budget = FakeModel(scripted(other)), Budget(1.0)
    with pytest.raises(FatalRunError, match="answered by"):
        await agent(fake, budget).answer("case", "What?", FakeTools())
    assert budget.spent_usd > 0


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "authentication_error"), (400, "invalid_request_error"), (404, "not_found_error")],
)
async def test_errors_that_would_repeat_stop_the_run(status: int, kind: str) -> None:
    fake = FakeModel(lambda _: error(status, kind))
    with pytest.raises(FatalRunError):
        await agent(fake).answer("case", "What?", FakeTools())
    assert len(fake.requests) == 1


async def test_retries_are_counted_and_exhausting_them_raises() -> None:
    fake = FakeModel(scripted(error(529, "overloaded_error"), final()))
    tools = FakeTools()
    await agent(fake).answer("case", "What?", tools)
    assert [t.retries for t in tools.turns] == [1]

    down = FakeModel(lambda _: error(529, "overloaded_error"), max_retries=1)
    with pytest.raises(anthropic.APIStatusError):
        await agent(down).answer("case", "What?", FakeTools())
    assert len(down.requests) == 2


async def test_no_request_is_made_once_the_cap_is_spent() -> None:
    fake = FakeModel(lambda _: message(tool_use("look", {}), stop_reason="tool_use"))
    budget = Budget(pricing.cost(MODEL, USAGE) * 1.5)
    with pytest.raises(OverBudget):
        await agent(fake, budget).answer("case", "What?", FakeTools())
    assert len(fake.requests) == 2


async def test_nothing_from_the_answer_key_reaches_a_request() -> None:
    case = next(c for c in cases.load_cases() if c.type == "latest")
    fake = FakeModel(scripted(final()))
    await agent(fake).answer(case.id, case.question, FakeTools())
    sent = str(fake.requests[0])
    for claim in case.expected.claims:
        assert claim.value not in sent
        assert not any(ref in sent for ref in claim.refs)
    assert case.patient not in sent
    assert case.id not in sent


def test_cost_arithmetic() -> None:
    usage = {
        "input_tokens": 1_000,
        "output_tokens": 2_000,
        "cache_creation_input_tokens": 3_000,
        "cache_read_input_tokens": 4_000,
    }
    assert pricing.cost("claude-sonnet-5-5", usage) == pytest.approx(
        (1_000 * 2 + 2_000 * 10 + 3_000 * 2.5 + 4_000 * 0.1) / 1e6
    )
    # Haiku's higher rate applies to the whole request once the prompt passes 100K, cache
    # reads included.
    assert pricing.cost(MODEL, {"input_tokens": 100_000}) == pytest.approx(0.01)
    long = {"input_tokens": 1, "cache_read_input_tokens": 100_000, "output_tokens": 1_000_000}
    assert pricing.cost(MODEL, long) == pytest.approx((0.5 + 100_000 * 0.05) / 1e6 + 2.5)


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(ValueError, match="no price"):
        ClaudeAgent(FakeModel(scripted()).client, "claude-unpriced-1", Budget(1))
