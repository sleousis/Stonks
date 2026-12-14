"""The daily trading run finishes by its deadline."""

from __future__ import annotations

from stonks.slo.base import SloContext
from stonks.slo.levels._deadline import DeadlineLevel


class TickOnTime(DeadlineLevel):
    key = "tick_on_time"
    name = "Trading run on time"
    order = 10
    action = "tick"

    def objective(self, ctx: SloContext) -> float:
        return ctx.config.tick_objective

    def promise(self, ctx: SloContext) -> str:
        minutes = self.deadline_minutes(ctx)
        return f"The daily trading run finishes within {minutes} minutes of its scheduled time."
