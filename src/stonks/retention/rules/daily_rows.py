"""Rows the state file gains every day and nobody reads after a while
(docs/retention.md): use counted per day, the notes that a missed deadline
was told, and the scores of names a strategy did not pick.
"""

from __future__ import annotations

from datetime import timedelta

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings
from stonks.retention.state_rows import prune_state_rows


@register_rule
class UsageCountersRule(RetentionRule):
    """A limit reads only today's counter."""

    id = "usage_counters"
    store = "state"
    tables = ("usage_counters",)
    personal = True
    removed_by = "the daily retention job"
    order = 25

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.usage_counter_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = _day_before(ctx, ctx.settings.usage_counter_days)
        return {"pruned": prune_state_rows(ctx, "usage_counters", "day < ?", cutoff)}


@register_rule
class DeadlineAlertsRule(RetentionRule):
    """Each row stops a second alert for one run or one silent stretch, so
    it is of no use once the run's own record is gone."""

    id = "deadline_alerts"
    store = "state"
    tables = ("scheduler_deadline_alerts",)
    removed_by = "the daily retention job"
    order = 35

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.scheduled_run_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = ctx.iso_before(timedelta(days=ctx.settings.scheduled_run_days))
        return {
            "pruned": prune_state_rows(ctx, "scheduler_deadline_alerts", "alerted_at < ?", cutoff)
        }


@register_rule
class UnpickedSignalsRule(RetentionRule):
    """The largest of these tables: one score per strategy, ticker and day.
    It is the record of what a strategy thought, so pruning is opt in, and
    a row that led to anything always stays."""

    id = "unpicked_signals"
    store = "state"
    tables = ("signals",)
    removed_by = "the daily retention job, once `signal_days` is set"
    order = 36

    def keep(self, settings: RetentionSettings) -> str:
        days = settings.signal_days
        return "every day (signal_days = 0)" if days == 0 else f"{days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        if ctx.settings.signal_days == 0:
            return {"pruned": 0}
        cutoff = _day_before(ctx, ctx.settings.signal_days)
        due = (
            "as_of < ? AND COALESCE(model_weight, 0) = 0"
            " AND NOT EXISTS (SELECT 1 FROM signal_events e WHERE e.as_of = signals.as_of"
            " AND e.strategy_id = signals.strategy_id AND e.ticker = signals.ticker)"
            # the newest day of a strategy is its current view, however old
            " AND as_of < (SELECT MAX(n.as_of) FROM signals n"
            " WHERE n.strategy_id = signals.strategy_id)"
        )
        return {"pruned": prune_state_rows(ctx, "signals", due, cutoff)}


def _day_before(ctx: RetentionContext, days: int) -> str:
    return ctx.iso_before(timedelta(days=days))[:10]
