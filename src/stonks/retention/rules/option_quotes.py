"""End-of-day option quotes (REQ-ADV-OPTDATA-16, docs/design/options.md
s2 size control).

A chain is thousands of rows a day per underlying, so the lake can grow
without bound. ``[retention] option_quote_days`` keeps that many days of
quotes and prunes older quote days. It is 0 (keep every day) by default:
the history is the owner's research data, so pruning is a choice the
owner makes. Contracts (``option_contracts``) are small and stay.
"""

from __future__ import annotations

from datetime import timedelta

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


@register_rule
class OptionQuotesRule(RetentionRule):
    id = "option_quotes"
    store = "lake"
    tables = ("option_quotes",)
    removed_by = "the daily retention job, once `option_quote_days` is set"
    order = 32

    def keep(self, settings: RetentionSettings) -> str:
        days = settings.option_quote_days
        return "every day (option_quote_days = 0)" if days == 0 else f"{days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        assert ctx.lake is not None
        days = ctx.settings.option_quote_days
        if days == 0:
            return {"pruned": 0}
        cutoff = ctx.naive_now().date() - timedelta(days=days)
        row = ctx.lake.con.execute("SELECT COUNT(*) FROM option_quotes WHERE as_of < ?", [cutoff])
        due = int((row.fetchone() or (0,))[0])
        if due and not ctx.dry_run:
            ctx.lake.con.execute("DELETE FROM option_quotes WHERE as_of < ?", [cutoff])
        return {"pruned": due}
