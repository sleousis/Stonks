"""The ``downtime_hold`` trade gate (REQ-EXEC-DOWN-6).

After Stonks was off for at least one full trading session, a real-money
portfolio (stage ``live_small`` or ``live_scale``) sends its closes but
holds every new entry until its owner confirms
(:mod:`stonks.production.live.downtime`). The first run after the restart
opens the hold and sends the owner a high-urgency notice naming what
changed meanwhile. A dry run holds the same way and writes nothing. The
intraday engine and live options ask the same module.
"""

from __future__ import annotations

from stonks.production.hooks import GateContext, GateVerdict, TradeGate, register_gate
from stonks.production.live.downtime import Publish, hold_reason, real_money_hold


@register_gate
class DowntimeHoldGate(TradeGate):
    name = "downtime_hold"
    order = 20

    def __init__(self, publish: Publish | None = None) -> None:
        self._publish = publish

    def check(self, ctx: GateContext) -> GateVerdict | None:
        hold = real_money_hold(
            ctx.state, ctx.portfolio_id, dry_run=ctx.dry_run, publish=self._publish
        )
        if hold is None:
            return None
        return GateVerdict(halt="buys", reason=hold_reason(hold), gate=self.name)
