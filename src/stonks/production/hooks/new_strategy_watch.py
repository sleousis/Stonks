"""Tell the approving admin about the risk rules a newly approved strategy
hits (REQ-STRAT-MON-6, ``stonks.production.new_strategy_watch``). A
``portfolio``-stage hook, so it runs for paper and live books and never in
a dry run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.production.hooks import PortfolioHookContext, PostTickHook, register_hook
from stonks.production.new_strategy_watch import notify_rule_hits


@register_hook
class NewStrategyWatchHook(PostTickHook):
    name = "new_strategy_watch"
    stage = "portfolio"
    order = 90

    def run(self, ctx: PortfolioHookContext) -> Mapping[str, Any] | None:
        if not ctx.scoped or not ctx.adjustments:
            return None
        notify_rule_hits(
            ctx.state,
            ctx.portfolio_id,
            ctx.adjustments,
            ctx.pipeline,
            on=ctx.as_of,
            book_strategies=ctx.subscription_ids,
        )
        return None
