"""The daily price update finishes by its deadline."""

from __future__ import annotations

from stonks.slo.base import SloContext
from stonks.slo.levels._deadline import DeadlineLevel


class IngestOnTime(DeadlineLevel):
    key = "ingest_on_time"
    name = "Price update on time"
    order = 20
    action = "ingest_prices"

    def objective(self, ctx: SloContext) -> float:
        return ctx.config.ingest_objective

    def promise(self, ctx: SloContext) -> str:
        minutes = self.deadline_minutes(ctx)
        return f"The daily price update finishes within {minutes} minutes of its scheduled time."
