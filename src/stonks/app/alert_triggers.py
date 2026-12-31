"""What triggered an alert (REQ-UX-XAREA-5, REQ-NOTIF-PRICE-10).

A price alert, a screen alert or a strategy signal links to its ticker's
page with ``?alert=<kind>.<id>``. This service reads that reference: what
the notification said, the rule behind it, the price then and the latest
close, each with its date, so the ticker page and the order ticket state the
same facts as the notification.

- ``price.<id>``: one row of ``price_alert_events``, its owner only.
- ``screen.<id>``: one row of ``screen_alert_events``, its owner only.
- ``signal.<id>``: one row of ``signal_events``. Signals are not personal:
  the price chart shows them to everyone.

Another person's alert, a deleted one and one that never was read the same:
404. A new kind is one function marked ``@trigger_source``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.market import MarketDataService
from stonks.app.price_currency import quoted_currencies
from stonks.app.serialize import UtcDatetime
from stonks.app.strategy_names import strategy_names
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.price_alerts.model import Condition
from stonks.production.signals import signal_action
from stonks.screener.alerts import finding_text, finding_title
from stonks.store.state import SqliteState

TriggerKind = Literal["price", "screen", "signal"]

#: How far back the close behind an alert may lie (a holiday week and more).
_CLOSE_LOOKBACK = timedelta(days=14)
#: SQLite's largest integer: no row has a higher id.
_MAX_ID = 2**63 - 1


class AlertTriggerView(BaseModel):
    """What triggered one alert, for the ticker page and the order ticket."""

    ref: str
    kind: TriggerKind
    ticker: str
    title: str = Field(description="The alert's title, as it was sent to you.")
    detail: str = Field(description="The alert's text, as it was sent to you.")
    rule_name: str | None = Field(
        description="The name you gave the alert, the screen's name or the strategy's name."
    )
    rule_state: Literal["same", "changed", "deleted"] = Field(
        description="Whether a price alert's rule is still the one that fired. The condition"
        " is only given while it is."
    )
    condition: Condition | None = None
    level: float | None = None
    pct: float | None = None
    window_days: int | None = None
    days_ahead: int | None = None
    price: float | None = Field(
        description="The close the alert was decided at, as traded that day; null when unknown."
    )
    price_as_of: date | None = Field(description="The day of that close.")
    fired_at: UtcDatetime
    last_price: float | None = Field(description="The latest stored close; null when none.")
    last_price_as_of: date | None = Field(description="The day of the latest close.")
    currency: str | None = Field(
        default=None,
        description="The currency of ``level`` and both prices, as the lake quotes the ticker"
        " (``GBX`` for pence). Null when unknown.",
    )
    tickers: list[str] = Field(
        default_factory=list,
        description="Every name a screen alert found or lost, this one included.",
    )
    matched: int | None = Field(default=None, description="How many names the screen matched.")
    screen_id: str | None = None
    strategy_id: str | None = None


@dataclass(frozen=True)
class Trigger:
    """What a source found: the facts of one alert, without any price reads."""

    ticker: str
    title: str
    detail: str
    fired_at: datetime
    as_of: date
    rule_name: str | None = None
    rule_state: Literal["same", "changed", "deleted"] = "same"
    #: Known for a price alert. The others read the close of ``as_of``.
    price: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


Source = Callable[[SqliteState, str, int, str | None], Trigger | None]
_SOURCES: dict[str, Source] = {}


def trigger_source(kind: TriggerKind) -> Callable[[Source], Source]:
    """Register the reader of one kind: ``(state, user_id, id, ticker)``."""

    def add(source: Source) -> Source:
        _SOURCES[kind] = source
        return source

    return add


def _utc(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@trigger_source("price")
def _price(state: SqliteState, user_id: str, event_id: int, ticker: str | None) -> Trigger | None:
    rows = state.sql(
        "SELECT e.*, r.name, r.condition, r.level, r.pct, r.window_days,"
        " r.days_ahead, r.updated_at,"
        " r.id AS kept FROM price_alert_events e"
        " LEFT JOIN price_alert_rules r ON r.id = e.rule_id AND r.owner_id = e.owner_id"
        " WHERE e.id = ? AND e.owner_id = ?",
        [event_id, user_id],
    )
    if not rows:
        return None
    r = rows[0]
    fired = _utc(r["created_at"])
    # A ``once`` rule turns itself off in the run it fires in: no change.
    rule_state: Literal["same", "changed", "deleted"] = "same"
    if r["kept"] is None:
        rule_state = "deleted"
    elif _utc(r["updated_at"]) > fired:
        rule_state = "changed"
    title, _, detail = str(r["detail"]).partition(". ")
    names = ("condition", "level", "pct", "window_days", "days_ahead")
    return Trigger(
        ticker=r["ticker"],
        title=title,
        detail=detail,
        fired_at=fired,
        as_of=date.fromisoformat(str(r["observed_at"])[:10]),
        rule_name=r["name"],
        rule_state=rule_state,
        price=float(r["price"]) if r["price"] is not None else None,
        extra={n: r[n] for n in names} if rule_state == "same" else {},
    )


@trigger_source("screen")
def _screen(state: SqliteState, user_id: str, event_id: int, ticker: str | None) -> Trigger | None:
    rows = state.sql(
        "SELECT e.*, s.name FROM screen_alert_events e JOIN screens s ON s.id = e.screen_id"
        " WHERE e.id = ? AND e.owner_id = ?",
        [event_id, user_id],
    )
    if not rows:
        return None
    r = rows[0]
    new = [str(t) for t in json.loads(r["tickers_json"] or "[]")]
    dropped = [str(t) for t in json.loads(r["dropped_json"] or "[]")]
    found = [*new, *dropped]
    if not found or (ticker is not None and ticker not in found):
        return None
    return Trigger(
        ticker=ticker or found[0],
        title=finding_title(r["name"], len(new), len(dropped)),
        detail=finding_text(new, dropped, int(r["matched"])),
        fired_at=_utc(r["created_at"]),
        as_of=date.fromisoformat(r["as_of"]),
        rule_name=r["name"],
        extra={"tickers": found, "matched": int(r["matched"]), "screen_id": r["screen_id"]},
    )


@trigger_source("signal")
def _signal(state: SqliteState, user_id: str, event_id: int, ticker: str | None) -> Trigger | None:
    rows = state.sql("SELECT * FROM signal_events WHERE id = ?", [event_id])
    if not rows:
        return None
    r = rows[0]
    name = strategy_names(state, [r["strategy_id"]])[r["strategy_id"]]
    action = signal_action(r["kind"], r["ticker"])
    return Trigger(
        ticker=r["ticker"],
        title=f"{name}: {action[:1].lower()}{action[1:]}",
        detail=f"{action}. Decided on {r['as_of']}.",
        fired_at=_utc(r["created_at"]),
        as_of=date.fromisoformat(r["as_of"]),
        rule_name=name,
        extra={"strategy_id": r["strategy_id"]},
    )


def _as_sent(state: SqliteState, user_id: str, ref: str) -> tuple[str, str] | None:
    """The caller's own notification about ``ref``: its title and text, word
    for word, while the feed still keeps it."""
    rows = state.sql(
        "SELECT title, message FROM alerts WHERE user_id = ?"
        " AND json_valid(context_json)"
        " AND substr(json_extract(context_json, '$.deep_link'), -?) = ?"
        " ORDER BY id DESC LIMIT 1",
        [user_id, len(f"?alert={ref}"), f"?alert={ref}"],
    )
    return (rows[0]["title"], rows[0]["message"]) if rows else None


class AlertTriggerService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._market = MarketDataService(context)

    def get(self, principal: Principal, ref: str, *, ticker: str | None = None) -> AlertTriggerView:
        """The alert behind ``ref``. ``ticker`` picks one of the names a
        screen alert found (its first one by default); for any alert a ticker
        it is not about reads as missing."""
        require(principal, Permission.READ)
        kind, _, number = ref.partition(".")
        if kind not in get_args(TriggerKind) or not (number.isascii() and number.isdigit()):
            raise ValidationError("an alert reference looks like price.12")
        wanted = ticker.strip().upper() if ticker else None
        event_id = int(number)
        with self._ctx.state() as state:
            found = (
                _SOURCES[kind](state, principal.user_id, event_id, wanted)
                if event_id <= _MAX_ID
                else None
            )
            if found is None or (wanted is not None and found.ticker != wanted):
                raise NotFoundError("this alert is not there any more, or it is not yours")
            sent = _as_sent(state, principal.user_id, ref)
        price, price_day = found.price, found.as_of
        if price is None:
            then = self._close(found.ticker, end=found.as_of)
            price, price_day = then if then is not None else (None, None)
        last = self._close(found.ticker)
        title, detail = sent or (found.title, found.detail)
        return AlertTriggerView(
            ref=ref,
            kind=kind,  # type: ignore[arg-type]
            ticker=found.ticker,
            title=title,
            detail=detail,
            rule_name=found.rule_name,
            rule_state=found.rule_state,
            price=price,
            price_as_of=price_day,
            fired_at=found.fired_at,
            last_price=last[0] if last else None,
            last_price_as_of=last[1] if last else None,
            currency=quoted_currencies(self._ctx, [found.ticker]).get(found.ticker),
            **found.extra,
        )

    def _close(self, ticker: str, end: date | None = None) -> tuple[float, date] | None:
        """The latest close as traded, on or before ``end`` when given."""
        start = end - _CLOSE_LOOKBACK if end is not None else None
        bars = self._market.bars(ticker, interval="1d", start=start, end=end, limit=1).bars
        if not bars or bars[-1].close is None:
            return None
        return float(bars[-1].close), bars[-1].timestamp.date()
