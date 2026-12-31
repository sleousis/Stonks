"""What a price alert rule is and what one firing says, shared by the price
checks (:mod:`stonks.price_alerts.evaluate`) and the event checks
(:mod:`stonks.price_alerts.events`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Condition = Literal[
    "crosses_above", "crosses_below", "moves_pct", "earnings_within", "ex_dividend_within"
]
TriggerMode = Literal["once", "every"]

#: The conditions about a calendar event, and the event kind each one reads
#: (:mod:`stonks.calendars.alert_kinds`).
EVENT_KINDS: dict[str, str] = {
    "earnings_within": "earnings_upcoming",
    "ex_dividend_within": "ex_dividend_upcoming",
}
#: The longest lead time of an event rule. The daily calendar refresh reads
#: about five weeks ahead.
MAX_DAYS_AHEAD = 30


@dataclass(frozen=True)
class AlertRule:
    id: str
    owner_id: str
    condition: Condition
    tickers: tuple[str, ...]
    level: float | None = None
    pct: float | None = None
    window_days: int | None = None
    name: str | None = None
    trigger: TriggerMode = "once"
    #: ``every`` only: hours a ticker waits after a firing before it fires again.
    cooldown_hours: int | None = None
    #: Percent past the level that re-arms a crossing; ``None`` is the default.
    rearm_pct: float | None = None
    #: Event conditions: calendar days ahead to look.
    days_ahead: int | None = None


@dataclass(frozen=True)
class Firing:
    rule_id: str
    owner_id: str
    ticker: str
    observed_at: str
    #: ``None`` for an event: it has no price.
    price: float | None
    title: str
    detail: str
    #: The day an event alert named (ISO date).
    event_date: str | None = None
