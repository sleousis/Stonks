"""API availability readings (docs/slo.md): a little over a year, so the
last four quarters can still be read."""

from __future__ import annotations

from datetime import timedelta

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


@register_rule
class SloSamplesRule(RetentionRule):
    id = "slo_samples"
    store = "state"
    tables = ("slo_api_slots",)
    removed_by = "the daily retention job"
    order = 34

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.slo_sample_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        assert ctx.state is not None
        cutoff = (ctx.now - timedelta(days=ctx.settings.slo_sample_days)).isoformat(
            timespec="minutes"
        )
        due = ctx.state.sql("SELECT COUNT(*) AS n FROM slo_api_slots WHERE slot < ?", [cutoff])
        pruned = int(due[0]["n"])
        if pruned and not ctx.dry_run:
            ctx.state.execute("DELETE FROM slo_api_slots WHERE slot < ?", [cutoff])
        return {"pruned": pruned}
