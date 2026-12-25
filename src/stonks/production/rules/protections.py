"""Per-strategy protections for live books (roadmap 19.6, freqtrade style).

Three registered rules that read the book's recent closed trades
(``ctx.live.closed_trades``, from its own fills):

- ``stop_cooldown``: after a stop-out on a ticker, the same strategy does
  not reopen it for ``cooldown_days``;
- ``stop_guard``: after ``max_stops`` stop-outs within ``window_days``, the
  strategy opens nothing until the count falls under the limit;
- ``losing_lock``: a ticker whose last ``max_consecutive_losses`` trades
  for the strategy all lost is locked for ``lock_days`` after the last one.
  With ``max_loss_pct`` it is also a per-ticker loss breaker (roadmap
  23.15): when the strategy's realised P&L on a ticker over the last
  ``loss_window_days``, as a share of the entry notional those exits
  closed, is a loss of ``max_loss_pct`` or more, the ticker is locked for
  ``lock_days`` after its last exit.

A stop-out is an exit by a stop order (``decision_context.trigger ==
"stop"``, the protective stops of 19.10). ``count_losses`` decides whether
any losing exit counts too: ``None`` (the default) counts losses only while
the book has no protective stops (``protective_stops.enabled`` off, or a
broker that cannot hold one), so once real broker stops exist only their
fills count. ``true`` always counts losses and ``false`` never does. An
order built for the whole portfolio (no strategy, or the ``portfolio``
constructor) is checked against every strategy's trades.

They only drop opening orders. Closing orders are never blocked (P28).
They act only on live books. Every one is off by default.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from itertools import takewhile
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.core.types import Order
from stonks.production.live.trades import ClosedTrade
from stonks.production.rules import Breach, RiskAdjustment, RiskContext, RiskRule, register_rule
from stonks.production.rules._common import adjustment, is_opening_order, settings_of
from stonks.production.rules._shorts import decision_day

#: Orders with no single strategy behind them.
_WHOLE_BOOK = (None, "portfolio")


class StopCooldownSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cooldown_days: int | None = Field(default=None, ge=1)
    count_losses: bool | None = None

    @property
    def active(self) -> bool:
        return self.cooldown_days is not None


class StopGuardSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_stops: int | None = Field(default=None, ge=1)
    window_days: int = Field(default=7, ge=1)
    count_losses: bool | None = None

    @property
    def active(self) -> bool:
        return self.max_stops is not None


class LosingLockSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_consecutive_losses: int | None = Field(default=None, ge=1)
    lock_days: int = Field(default=30, ge=1)
    #: The loss breaker: realised loss over entry notional (0.05 is 5%)
    #: that locks the ticker. ``None`` is off.
    max_loss_pct: float | None = Field(default=None, gt=0, le=1)
    #: How far back the loss breaker adds up closed trades.
    loss_window_days: int = Field(default=90, ge=1)

    @property
    def active(self) -> bool:
        return self.max_consecutive_losses is not None or self.max_loss_pct is not None


def _trades_for(order: Order, ctx: RiskContext) -> list[ClosedTrade]:
    trades = list(ctx.live.closed_trades) if ctx.live is not None else []
    if order.strategy_id in _WHOLE_BOOK:
        return trades
    return [t for t in trades if t.strategy_id == order.strategy_id]


def _counts_losses(count_losses: bool | None, ctx: RiskContext) -> bool:
    """Whether a losing exit counts as a stop-out. Automatic (``None``):
    only while the book places no protective stops of its own, or its broker
    can hold none (REQ-EXEC-DOWN-10)."""
    if count_losses is not None:
        return count_losses
    if ctx.live is not None and ctx.live.refuses_stops:
        return True
    stops = settings_of(ctx.policy, "protective_stops")
    return not (stops is not None and stops.enabled)


def _is_stop(trade: ClosedTrade, count_losses: bool) -> bool:
    return trade.stop or (count_losses and trade.loss)


class _Protection(RiskRule):
    """Drops the opening orders :meth:`blocked` names a reason for."""

    order = 5

    def enabled(self, policy: Any) -> bool:
        settings = settings_of(policy, self.name)
        return settings is not None and settings.active

    def blocked(
        self, order: Order, trades: list[ClosedTrade], settings: Any, ctx: RiskContext
    ) -> Breach | None:
        raise NotImplementedError

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        settings = settings_of(ctx.policy, self.name)
        if settings is None or not settings.active or ctx.live is None:
            return list(orders), []
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            breach = None
            if is_opening_order(order, ctx):
                breach = self.blocked(order, _trades_for(order, ctx), settings, ctx)
            if breach is None:
                kept.append(order)
            else:
                adjustments.append(
                    adjustment(
                        order,
                        self.name,
                        0.0,
                        breach.reason,
                        limit=breach.limit,
                        observed=breach.observed,
                    )
                )
        return kept, adjustments


@register_rule
class StopCooldown(_Protection):
    name = "stop_cooldown"

    def blocked(
        self,
        order: Order,
        trades: list[ClosedTrade],
        settings: StopCooldownSettings,
        ctx: RiskContext,
    ) -> Breach | None:
        assert settings.cooldown_days is not None
        today = decision_day(ctx)
        since = today - timedelta(days=settings.cooldown_days)
        losses = _counts_losses(settings.count_losses, ctx)
        stops = [
            t
            for t in trades
            if t.ticker == order.ticker and t.exit_day > since and _is_stop(t, losses)
        ]
        if not stops:
            return None
        last = max(t.exit_day for t in stops)
        return Breach(
            f"cooling down after a stop-out on {last.isoformat()} ({settings.cooldown_days} days)",
            limit=float(settings.cooldown_days),
            observed=float((today - last).days),
        )


@register_rule
class StopGuard(_Protection):
    name = "stop_guard"

    def blocked(
        self, order: Order, trades: list[ClosedTrade], settings: StopGuardSettings, ctx: RiskContext
    ) -> Breach | None:
        assert settings.max_stops is not None
        since = decision_day(ctx) - timedelta(days=settings.window_days)
        losses = _counts_losses(settings.count_losses, ctx)
        count = sum(1 for t in trades if t.exit_day > since and _is_stop(t, losses))
        if count < settings.max_stops:
            return None
        who = order.strategy_id if order.strategy_id not in _WHOLE_BOOK else "the book"
        return Breach(
            f"{who} paused: {count} stop-outs in {settings.window_days} days "
            f"(limit {settings.max_stops})",
            limit=float(settings.max_stops),
            observed=float(count),
        )


@register_rule
class LosingLock(_Protection):
    name = "losing_lock"

    def blocked(
        self,
        order: Order,
        trades: list[ClosedTrade],
        settings: LosingLockSettings,
        ctx: RiskContext,
    ) -> Breach | None:
        mine = sorted((t for t in trades if t.ticker == order.ticker), key=lambda t: t.exit_day)
        today = decision_day(ctx)
        n = settings.max_consecutive_losses
        if n is not None:
            recent = mine[-n:]
            if len(recent) == n and all(t.loss for t in recent):
                last = recent[-1].exit_day
                if today - last <= timedelta(days=settings.lock_days):
                    return Breach(
                        f"{order.ticker} locked: its last {n} trades lost"
                        f" (until {settings.lock_days} days after {last.isoformat()})",
                        limit=float(n),
                        observed=float(_losing_streak(mine)),
                    )
        if settings.max_loss_pct is not None:
            return _loss_breaker(order, mine, settings, today)
        return None


def _losing_streak(trades: list[ClosedTrade]) -> int:
    """How many of the latest trades (oldest first) lost in a row."""
    return sum(1 for _ in takewhile(lambda t: t.loss, reversed(trades)))


def _loss_breaker(
    order: Order, trades: list[ClosedTrade], settings: LosingLockSettings, today: date
) -> Breach | None:
    """The per-ticker loss breaker: realised P&L over the entry notional of
    the trades closed in the window (``trades`` oldest first)."""
    limit = settings.max_loss_pct
    assert limit is not None
    since = today - timedelta(days=settings.loss_window_days)
    window = [t for t in trades if t.exit_day > since]
    notional = sum(t.notional for t in window)
    if not window or notional <= 0:
        return None
    lost = -sum(t.pnl for t in window) / notional
    if lost < limit:
        return None
    last = window[-1].exit_day
    if today - last > timedelta(days=settings.lock_days):
        return None
    return Breach(
        f"{order.ticker} locked: realised loss {lost:.1%} of notional in"
        f" {settings.loss_window_days} days (limit {limit:.1%}, until"
        f" {settings.lock_days} days after {last.isoformat()})",
        limit=limit,
        observed=lost,
    )
