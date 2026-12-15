"""Alerts about a portfolio on its way to or on real money (REQ-EXEC-OPS-5,
docs/design/live-trading.md section 7).

- :func:`notify_stage_change`: a stage moved. A move down from real money
  is high urgency and reaches the owner and the admins. Any other move is
  normal urgency, and the admins hear only of moves in or out of real money.
- :func:`check_tca_gap`: the newest live orders cost more than the cost
  model expects, normal urgency, to the owner and the admins.

The admins' copy names no portfolio and no person. Nobody's copy carries a
ticker or an amount. A failed send is logged, never raised.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.logging import get_logger
from stonks.production.live.gates import mean_ci, tca_gaps
from stonks.production.live.settings import TcaAlertSettings
from stonks.production.live.stages import (
    StageChange,
    get_stage,
    stage_history,
    trades_real_money,
)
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


def send_alerts(state: SqliteState, publish: Publish | None, events: list[Any]) -> None:
    from stonks.notify.router import configured_router

    for event in events:
        try:
            (publish or configured_router(state).publish)(event)
        except Exception as exc:
            _log.error("live.alert_failed", dedupe_key=event.dedupe_key, error=str(exc))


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


@dataclass(frozen=True)
class TcaGap:
    portfolio_id: str
    orders: int
    mean_bps: float
    low_bps: float
    high_bps: float
    #: Every measured order since the portfolio went live.
    measured: int


def _real_money_since(state: SqliteState, portfolio_id: str) -> date | None:
    """The day the portfolio last moved from paper to real money."""
    for change in stage_history(state, portfolio_id):  # newest first
        if trades_real_money(change.to_stage) and not trades_real_money(change.from_stage):
            return date.fromisoformat(change.created_at[:10])
    return None


def tca_gap_outside(
    state: SqliteState, portfolio_id: str, as_of: date, settings: TcaAlertSettings
) -> TcaGap | None:
    """The gap of the newest ``settings.fills`` real-money orders when its
    whole 95% interval lies above the band, else ``None``."""
    if not settings.enabled or not trades_real_money(get_stage(state, portfolio_id)):
        return None
    since = _real_money_since(state, portfolio_id)
    if since is None:
        return None
    gaps = tca_gaps(state, portfolio_id, since, as_of)
    newest = gaps[-settings.fills :]
    if len(newest) < settings.fills:
        return None
    low, high = mean_ci(newest)
    if low is None or high is None or low <= settings.band_bps:
        return None
    mean = sum(newest) / len(newest)
    return TcaGap(portfolio_id, len(newest), mean, low, high, len(gaps))


def check_tca_gap(
    state: SqliteState,
    portfolio_id: str,
    as_of: date,
    settings: TcaAlertSettings,
    publish: Publish | None = None,
) -> TcaGap | None:
    """Alert on a gap outside the band, at most once per ``settings.fills``
    new orders. Returns what it found."""
    found = tca_gap_outside(state, portfolio_id, as_of, settings)
    if found is None:
        return None
    from stonks.notify.events import Audience, Event

    detail = (
        f"cost {found.mean_bps:.1f} bps more than the cost model expects over the last"
        f" {found.orders} filled orders. Check the cost settings."
    )
    shared: dict[str, Any] = {
        "category": "risk",
        "level": "warning",
        "urgency": "normal",
        "title": "Trading costs above the estimate",
        "live": True,
        "dedupe_key": f"tca_gap:{portfolio_id}:{found.measured // settings.fills}",
    }
    _log.warning("live.tca_gap", portfolio_id=portfolio_id, mean_bps=found.mean_bps)
    events = [
        Event(
            **shared,
            body=f"Orders of {portfolio_name(state, portfolio_id)} {detail}",
            audience=Audience.owner_of(portfolio_id),
            deep_link=f"/profile/live/{portfolio_id}",
        ),
        Event(**shared, body=f"Orders of a live portfolio {detail}", audience=Audience.admins()),
    ]
    send_alerts(state, publish, events)
    return found
