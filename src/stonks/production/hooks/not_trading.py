"""The no longer trading check as a ``tick``-stage hook (REQ-LEAD-BRK-14):
after the day's prices and orders are in, the holdings of every portfolio
with real money are checked with
:func:`stonks.production.live.holdings_watch.watch_holdings`. Skipped in a
dry run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.production.hooks import PostTickHook, TickHookContext, register_hook


@register_hook
class NotTradingHoldings(PostTickHook):
    name = "not_trading_holdings"
    stage = "tick"
    order = 86

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        if ctx.dry_run:
            return None
        from stonks.production.live.holdings_watch import watch_holdings
        from stonks.production.not_trading import fetched_every_evening

        universe = getattr(ctx.settings, "fetched_daily", ())
        daily = fetched_every_evening(ctx.lake, universe, ctx.as_of)
        found = watch_holdings(ctx.state, ctx.lake, ctx.as_of, daily=daily)
        # a count only: the run's summary is read by people of other portfolios
        count = sum(len(tickers) for tickers in found.values())
        return {"holdings_not_trading": count} if count else None
