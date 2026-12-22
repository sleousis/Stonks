"""The ``downtime_hold`` trade gate (REQ-EXEC-DOWN-6).

After Stonks was off for at least one full trading session, a real-money
portfolio (stage ``live_small`` or ``live_scale``) sends its closes but
holds every new entry until its owner confirms
(:mod:`stonks.production.live.downtime`). The first run after the restart
opens the hold and sends the owner a high-urgency notice listing what
changed meanwhile. A dry run holds the same way and writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable

from stonks.logging import get_logger
from stonks.production.hooks import GateContext, GateVerdict, TradeGate, register_gate
from stonks.production.live.downtime import DowntimeHold, describe_changes, open_hold
from stonks.production.live.stages import get_stage, stages_enabled, trades_real_money
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.hooks.downtime_hold")

Publish = Callable[[object], object]


@register_gate
class DowntimeHoldGate(TradeGate):
    name = "downtime_hold"
    order = 20

    def __init__(self, publish: Publish | None = None) -> None:
        self._publish = publish

    def check(self, ctx: GateContext) -> GateVerdict | None:
        state = ctx.state
        if not stages_enabled(state) or not trades_real_money(get_stage(state, ctx.portfolio_id)):
            return None
        hold, created = open_hold(state, ctx.portfolio_id, dry_run=ctx.dry_run)
        if hold is None:
            return None
        if created:
            self._notify(state, hold)
        days = "session" if hold.sessions == 1 else f"{hold.sessions} sessions"
        return GateVerdict(
            halt="buys",
            reason=(
                f"Stonks was off for {days}: closes go out, new entries wait until the owner"
                " confirms what changed meanwhile"
            ),
            gate=self.name,
        )

    def _notify(self, state: SqliteState, hold: DowntimeHold) -> None:
        from stonks.notify.events import Audience, Event

        days = "a full session" if hold.sessions == 1 else f"{hold.sessions} full sessions"
        event = Event(
            category="risk",
            level="warning",
            urgency="high",
            title="Stonks was off: new buys wait for you",
            body=(
                f"Stonks was off for {days}. Sales still go out. New buys wait until you"
                f" confirm on the Portfolios page. {describe_changes(hold.changes)}"
            ),
            audience=Audience.owner_of(hold.portfolio_id),
            dedupe_key=f"downtime:{hold.id}",
            deep_link="/portfolios",
            portfolio_id=hold.portfolio_id,
        )
        try:
            if self._publish is not None:
                self._publish(event)
            else:
                from stonks.notify.router import configured_router

                configured_router(state).publish(event)
        except Exception as exc:  # the hold is in force already
            _log.error("downtime.notify_failed", hold_id=hold.id, error=str(exc))
