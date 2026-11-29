"""The per-run cost cap (spec §5, §7)."""

from __future__ import annotations

from dataclasses import dataclass


class OverBudget(Exception):
    pass


@dataclass
class Budget:
    cap_usd: float
    spent_usd: float = 0.0
    largest_attempt_usd: float = 0.0
    cut_short: str | None = None
    """Where the run stopped, if the cap stopped it."""

    def add(self, cost: float) -> None:
        self.spent_usd += cost

    def check(self) -> None:
        """Called before each model request, so a run overshoots by at most one request."""
        if self.spent_usd >= self.cap_usd:
            raise OverBudget(f"spent ${self.spent_usd:.2f} of a ${self.cap_usd:.2f} cap")

    def room_for_another(self) -> bool:
        """Whether an attempt as dear as the dearest so far would still fit."""
        return self.spent_usd + self.largest_attempt_usd < self.cap_usd
