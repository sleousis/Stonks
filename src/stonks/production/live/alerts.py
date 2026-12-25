"""Alerts about a portfolio on its way to or on real money (REQ-EXEC-OPS-5,
docs/design/live-trading.md section 7).

- :func:`notify_stage_change`: a stage moved. A move down from real money
  is high urgency and reaches the owner and the admins. Any other move is
  normal urgency, and the admins hear only of moves in or out of real money.
- :func:`check_tca_gap`: the newest live orders cost more than the cost
  model expects (REQ-EXEC-TCA-5, REQ-BOOKS-TCA-10), normal urgency, to the
  owner and the admins. One check covers the whole portfolio, each strategy
  and each order type, and one notification names all that stand out.

The admins' copy names no portfolio and no person. Nobody's copy carries a
ticker or an amount. A failed send is logged, never raised.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.logging import get_logger
from stonks.production.live.gates import OrderGap, mean_ci, order_gaps
from stonks.production.live.settings import TcaAlertSettings
from stonks.production.live.stages import (
    StageChange,
    get_stage,
    stage_history,
    trades_real_money,
)
from stonks.production.order_kinds import kind_words
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.alerts")

Publish = Callable[[Any], Any]

#: The stages in a trader's words.
STAGE_WORDS: dict[str, str] = {
    "sim_paper": "simulated paper",
    "gateway_readonly": "read-only gateway",
    "broker_paper": "broker paper",
    "live_small": "small live",
    "live_scale": "full live",
}


def portfolio_name(state: SqliteState, portfolio_id: str) -> str:
    rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
    return str(rows[0]["name"]) if rows else portfolio_id


def send_alerts(state: SqliteState, publish: Publish | None, events: list[Any]) -> bool:
    """Publish every event. ``False`` when one could not be sent."""
    from stonks.notify.router import configured_router

    sent = True
    for event in events:
        try:
            (publish or configured_router(state).publish)(event)
        except Exception as exc:
            sent = False
            _log.error("live.alert_failed", dedupe_key=event.dedupe_key, error=str(exc))
    return sent


def notify_stage_change(
    state: SqliteState, change: StageChange, publish: Publish | None = None
) -> None:
    """Tell the owner (and, for real money, the admins) that a stage moved."""
    from stonks.notify.events import Audience, Event, Urgency

    was, now = trades_real_money(change.from_stage), trades_real_money(change.to_stage)
    down = change.direction == "demote"
    urgency: Urgency = "high" if down and was else "normal"
    title = "Live stage moved down" if down else "Live stage moved up"
    moved = f"moved from {STAGE_WORDS[change.from_stage]} to {STAGE_WORDS[change.to_stage]}"
    shared: dict[str, Any] = {
        "category": "risk",
        "level": "warning" if down else "info",
        "urgency": urgency,
        "title": title,
        # An admin who owns the portfolio gets the owner's copy only.
        "dedupe_key": f"live_stage:{change.id}",
        # The move decides the stamp, not where the portfolio stands after
        # it: leaving real money is still news about real money.
        "live": was or now,
    }
    events = [
        Event(
            **shared,
            body=f"{portfolio_name(state, change.portfolio_id)} {moved}.",
            audience=Audience.owner_of(change.portfolio_id),
            deep_link=f"/profile/live/{change.portfolio_id}",
        )
    ]
    if was or now:
        events.append(Event(**shared, body=f"A portfolio {moved}.", audience=Audience.admins()))
    send_alerts(state, publish, events)


GapScope = Literal["portfolio", "strategy", "order_type"]
#: Strategies or order types one notification names at most.
_NAMED = 3


@dataclass(frozen=True)
class TcaGap:
    """The newest orders of a portfolio, one of its strategies or one order
    type, when they cost more than the band allows."""

    portfolio_id: str
    orders: int
    mean_bps: float
    low_bps: float
    high_bps: float
    #: Every measured order of the scope since the portfolio went live.
    measured: int
    scope: GapScope = "portfolio"
    #: The strategy id or the order type (empty for the portfolio).
    key: str = ""
    #: The order types among these orders, the most common first.
    kinds: tuple[str, ...] = ()


def _real_money_since(state: SqliteState, portfolio_id: str) -> date | None:
    """The day the portfolio last moved from paper to real money."""
    for change in stage_history(state, portfolio_id):  # newest first
        if trades_real_money(change.to_stage) and not trades_real_money(change.from_stage):
            return date.fromisoformat(change.created_at[:10])
    return None


def tca_gaps_outside(
    state: SqliteState,
    portfolio_id: str,
    as_of: date,
    settings: TcaAlertSettings,
    *,
    default_broker: str = "simulated",
) -> list[TcaGap]:
    """Where the newest ``settings.fills`` filled real-money orders cost more
    than the band allows: the portfolio first, then strategies and order
    types, the worst first. Outside means the whole 95% interval of the mean
    gap lies above the band, so one bad fill never counts. A strategy or an
    order type needs that many orders of its own."""
    if not settings.enabled or not trades_real_money(get_stage(state, portfolio_id)):
        return []
    since = _real_money_since(state, portfolio_id)
    if since is None:
        return []
    gaps = order_gaps(state, portfolio_id, since, as_of, default_broker=default_broker)
    scopes: dict[tuple[GapScope, str], list[OrderGap]] = {("portfolio", ""): gaps}
    for g in gaps:
        if g.strategy_id:
            scopes.setdefault(("strategy", g.strategy_id), []).append(g)
        scopes.setdefault(("order_type", g.kind), []).append(g)
    found: list[TcaGap] = []
    for (scope, key), members in scopes.items():
        newest = members[-settings.fills :]
        if len(newest) < settings.fills:
            continue
        values = [g.gap_bps for g in newest]
        low, high = mean_ci(values)
        if low is None or high is None or low <= settings.band_bps:
            continue
        kinds = tuple(k for k, _ in Counter(g.kind for g in newest).most_common())
        mean = sum(values) / len(values)
        found.append(
            TcaGap(portfolio_id, len(newest), mean, low, high, len(members), scope, key, kinds)
        )
    order = ("portfolio", "strategy", "order_type")
    return sorted(found, key=lambda g: (order.index(g.scope), -g.mean_bps, g.key))


def check_tca_gap(
    state: SqliteState,
    portfolio_id: str,
    as_of: date,
    settings: TcaAlertSettings,
    publish: Publish | None = None,
    *,
    default_broker: str = "simulated",
    clock: Clock = SYSTEM_CLOCK,
) -> list[TcaGap]:
    """Tell the owner and the admins about costs outside the band, in one
    notification. The portfolio, a strategy or an order type is named again
    only after ``settings.fills`` new orders of its own (``tca_gap_alerts``).
    Returns all that is outside, told before or not."""
    found = tca_gaps_outside(state, portfolio_id, as_of, settings, default_broker=default_broker)
    if not found:
        return []
    since = _real_money_since(state, portfolio_id)
    assert since is not None  # nothing is outside without it
    told = {
        (r["scope"], r["scope_key"]): int(r["measured"])
        for r in state.sql(
            "SELECT scope, scope_key, MAX(measured) AS measured FROM tca_gap_alerts"
            " WHERE portfolio_id = ? AND live_since = ? GROUP BY scope, scope_key",
            [portfolio_id, since.isoformat()],
        )
    }
    due = [
        g
        for g in found
        if (g.scope, g.key) not in told or g.measured - told[(g.scope, g.key)] >= settings.fills
    ]
    if not due:
        return found
    from stonks.notify.events import Audience, Event

    first = due[0]
    mean = max(g.mean_bps for g in due) if first.scope != "portfolio" else first.mean_bps
    detail = f"cost {mean:.1f} bps more than the cost model expects over the last"
    shared: dict[str, Any] = {
        "category": "risk",
        "level": "warning",
        "urgency": "normal",
        "title": "Trading costs above the estimate",
        "live": True,
        "dedupe_key": ":".join(
            ("tca_gap", portfolio_id, since.isoformat(), first.scope, first.key)
            + (str(first.measured),)
        ),
    }
    _log.warning(
        "live.tca_gap",
        portfolio_id=portfolio_id,
        mean_bps=mean,
        scopes=[f"{g.scope}:{g.key}" for g in due],
    )
    name = portfolio_name(state, portfolio_id)
    who = f"Orders of {name}" if first.scope == "portfolio" else f"Some orders of {name}"
    events = [
        Event(
            **shared,
            body=f"{who} {detail} {first.orders} filled orders. {_named(state, due)}"
            "Check the cost settings.",
            audience=Audience.owner_of(portfolio_id),
            deep_link=f"/profile/live/{portfolio_id}",
        ),
        Event(
            **shared,
            body=f"Orders of a live portfolio {detail} {first.orders} filled orders."
            " Check the cost settings.",
            audience=Audience.admins(),
        ),
    ]
    if send_alerts(state, publish, events):
        now = iso_now(clock)
        with state.transaction():
            for g in due:
                state.execute(
                    "INSERT INTO tca_gap_alerts (portfolio_id, live_since, scope, scope_key,"
                    " measured, mean_bps, low_bps, high_bps, alerted_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        portfolio_id,
                        since.isoformat(),
                        g.scope,
                        g.key,
                        g.measured,
                        g.mean_bps,
                        g.low_bps,
                        g.high_bps,
                        now,
                    ],
                )
    return found


def _named(state: SqliteState, due: Sequence[TcaGap]) -> str:
    """The strategies and order types behind a gap, in words."""
    from stonks.app.strategy_names import strategy_names

    strategies = [g for g in due if g.scope == "strategy"][:_NAMED]
    kinds = [g for g in due if g.scope == "order_type"][:_NAMED]
    names = strategy_names(state, [g.key for g in strategies]) if strategies else {}
    out = ""
    if strategies:
        listed = ", ".join(
            f"{names.get(g.key) or g.key} ({g.mean_bps:.1f} bps)" for g in strategies
        )
        out += f"Strategy: {listed}. "
    if kinds:
        listed = ", ".join(f"{kind_words(g.key)} ({g.mean_bps:.1f} bps)" for g in kinds)
        out += f"Order type: {listed}. "
    elif due[0].scope == "portfolio":
        # no order type has enough fills of its own: name what was traded
        out += f"Order types: {', '.join(kind_words(k) for k in due[0].kinds[:_NAMED])}. "
    elif due[0].kinds:
        out += f"Order type: {', '.join(kind_words(k) for k in due[0].kinds[:_NAMED])}. "
    return out
