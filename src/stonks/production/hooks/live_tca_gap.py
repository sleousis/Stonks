"""The cost gap alert of live books as a ``tick``-stage hook
(REQ-EXEC-OPS-5, REQ-EXEC-TCA-5, REQ-BOOKS-TCA-10): after the ``tca_benchmarks`` hook filled the newest
prices, every portfolio on real money is checked with
:func:`stonks.production.live.alerts.check_tca_gap`. Skipped in a dry run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.production.hooks import PostTickHook, TickHookContext, register_hook


@register_hook
class LiveTcaGap(PostTickHook):
    name = "live_tca_gap"
    stage = "tick"
    order = 85  # after tca_benchmarks (80)

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        if ctx.dry_run or not ctx.portfolios:
            return None
        from stonks.production.live.alerts import check_tca_gap
        from stonks.production.live.settings import LiveSettings

        live = getattr(ctx.settings, "live", None) or LiveSettings()
        broker = getattr(ctx.settings, "broker_kind", None) or "simulated"
        found = [
            pid
            for pid in sorted(ctx.portfolios)
            if check_tca_gap(ctx.state, pid, ctx.as_of, live.tca_alert, default_broker=broker)
        ]
        return {"tca_gap_alerts": found} if found else None
