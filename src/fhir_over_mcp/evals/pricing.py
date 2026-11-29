"""What a model call costs, for the cost cap and the report (spec §5, §7).

USD per million tokens, from https://platform.claude.com/docs/en/about-claude/pricing,
retrieved 2026-11-29. Check the page again before trusting a cost much later than that. Cache
writes are the 5-minute kind, which is what the harness asks for.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing (retrieved 2026-11-29)"


@dataclass(frozen=True)
class Rate:
    input: float
    output: float
    cache_write: float
    cache_read: float


# model -> (largest prompt the rate covers, or None for any; rate), smallest first.
PRICES: dict[str, tuple[tuple[int | None, Rate], ...]] = {
    "claude-sonnet-5-5": ((None, Rate(2.0, 10.0, 2.5, 0.10)),),
    # Haiku 5.5 charges a whole request at the higher rate once its prompt passes 100K tokens.
    "claude-haiku-5-5": (
        (100_000, Rate(0.10, 0.50, 0.125, 0.01)),
        (None, Rate(0.50, 2.50, 0.625, 0.05)),
    ),
}


def cost(model: str, usage: Mapping[str, int]) -> float:
    """USD for one request's usage, as the API reports it."""
    read = usage.get("cache_read_input_tokens", 0)
    written = usage.get("cache_creation_input_tokens", 0)
    fresh = usage.get("input_tokens", 0)
    prompt = fresh + written + read
    rate = next(r for limit, r in PRICES[model] if limit is None or prompt <= limit)
    total = (
        fresh * rate.input
        + usage.get("output_tokens", 0) * rate.output
        + written * rate.cache_write
        + read * rate.cache_read
    )
    return total / 1_000_000
