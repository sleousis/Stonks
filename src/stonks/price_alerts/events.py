"""Event rules of the price alert editor (REQ-NOTIF-EVENT-3): "earnings
within N days" and "ex-dividend within N days" on a ticker or a watchlist.

The events come from the calendars through the upcoming-event kinds
(:func:`stonks.calendars.alerts.event_hits`), so a rule reads the same dates
in the same words as the event alerts. The rule adds a lead time of the
person's choice and any ticker, held or not.

- Each event fires once per rule and ticker. ``once`` turns the rule off
  after the run it fired in, ``every`` waits for the next event. There is no
  cooldown: an event does not repeat.
- A report whose date moved after the rule told about it sends one update
  that names the new date, also when the rule turned itself off
  (REQ-NOTIF-EVENT-5). A cancelled event is no longer listed, so it sends
  nothing more.

Like the price rules, a run reads the lake first and closes it before it
writes: :func:`read_events` reads, :func:`run_event_rules` decides and sends.
Days are said in the owner's time zone (REQ-NOTIF-EVENT-4), and the rows keep
the exchange's date.

A firing is a ``price_alert_events`` row with no price and the day it named
in ``event_date``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stonks.accounts.timezones import user_zone_name
from stonks.calendars.alert_kinds.base import EventHit
from stonks.calendars.alerts import event_hits
from stonks.calendars.moved import moved_reports
from stonks.calendars.store import CalendarStore
from stonks.price_alerts.model import EVENT_KINDS, AlertRule, Firing
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

#: Stores and sends one firing: ``(recorded, sent)``.
Deliver = Callable[[Firing], tuple[bool, bool]]


@dataclass(frozen=True)
class EventInputs:
    """What the event rules read from the lake."""

    #: The nearest event of each ticker inside its rule's lead time, by rule.
    nearest: Mapping[str, Sequence[EventHit]]
    #: Updates about reports that moved after a rule told about them.
    moved: Sequence[Firing]


def read_events(
    state: SqliteState, lake: DuckDBLake, rules: Sequence[AlertRule], *, as_of: date
) -> EventInputs:
    """The calendar events of ``rules`` on ``as_of``. Writes nothing."""
    store = CalendarStore(lake)
    zones = {owner: user_zone_name(state, owner) for owner in {r.owner_id for r in rules}}
    return EventInputs(
        nearest={r.id: _next_events(store, r, as_of, zones[r.owner_id]) for r in rules},
        moved=_moved(state, store, as_of),
    )


def run_event_rules(
    state: SqliteState,
    rules: Sequence[AlertRule],
    events: EventInputs,
    *,
    as_of: date,
    now: datetime,
    deliver: Deliver,
    switch_off: Callable[[SqliteState, str, datetime], None],
) -> tuple[int, list[Firing], int]:
    """Check the event rules on ``as_of``: ``(checked, firings, sent)``."""
    firings: list[Firing] = []
    sent = 0

    def fire(firing: Firing) -> None:
        nonlocal sent
        recorded, published = deliver(firing)
        if recorded:
            firings.append(firing)
            sent += int(published)

    for firing in events.moved:
        fire(firing)
    checked = 0
    for rule in rules:
        told = _told(state, rule, _lead(rule))
        before = len(firings)
        checked += len(rule.tickers)
        for hit in events.nearest.get(rule.id, ()):
            if (hit.ticker, hit.event_date) in told:
                continue
            fire(
                Firing(
                    rule_id=rule.id,
                    owner_id=rule.owner_id,
                    ticker=hit.ticker,
                    observed_at=as_of.isoformat(),
                    price=None,
                    title=hit.title,
                    detail=_named(rule.name, hit.body),
                    event_date=hit.event_date.isoformat(),
                )
            )
        if rule.trigger == "once" and len(firings) > before:
            switch_off(state, rule.id, now)
    return checked, firings, sent


def _named(name: str | None, body: str) -> str:
    return f"{name}: {body}" if name else body


def _lead(rule: AlertRule) -> int:
    return rule.days_ahead or 1


def _next_events(store: CalendarStore, rule: AlertRule, as_of: date, zone: str) -> list[EventHit]:
    """The nearest event of each ticker inside the rule's lead time."""
    kind = EVENT_KINDS[rule.condition]
    hits = event_hits(kind, store, rule.tickers, as_of, _lead(rule), time_zone=zone)
    nearest: dict[str, EventHit] = {}
    for hit in sorted(hits, key=lambda h: (h.event_date, h.ticker)):
        nearest.setdefault(hit.ticker, hit)
    return list(nearest.values())


def _told(state: SqliteState, rule: AlertRule, days: int) -> set[tuple[str, date]]:
    """The events the rule already told about inside its lead time. A date an
    update named from further away still gets its usual alert when it is near."""
    rows = state.sql(
        "SELECT ticker, observed_at, event_date FROM price_alert_events"
        " WHERE rule_id = ? AND event_date IS NOT NULL",
        [rule.id],
    )
    out = set()
    for r in rows:
        day = date.fromisoformat(r["event_date"])
        if day <= date.fromisoformat(r["observed_at"][:10]) + timedelta(days=days):
            out.add((r["ticker"], day))
    return out


def _moved(state: SqliteState, store: CalendarStore, as_of: date) -> list[Firing]:
    """The update for each earnings rule whose last named report moved. A
    ``once`` rule that turned itself off still hears it. One its owner
    changed or switched off after that (``updated_at``) does not."""
    rows = state.sql(
        "SELECT e.rule_id, e.owner_id, e.ticker, e.event_date, r.name"
        " FROM price_alert_events e JOIN price_alert_rules r ON r.id = e.rule_id"
        " JOIN users u ON u.id = r.owner_id"
        " WHERE r.condition = 'earnings_within' AND e.event_date IS NOT NULL"
        " AND u.status = 'active' AND (r.enabled = 1 OR (r.trigger_mode = 'once'"
        " AND r.updated_at <= (SELECT max(x.created_at) FROM price_alert_events x"
        " WHERE x.rule_id = r.id)))"
        " AND (r.expires_on IS NULL OR r.expires_on >= ?) ORDER BY e.id",
        [as_of.isoformat()],
    )
    told: dict[tuple[str, str], list[date]] = {}
    about = {}
    for r in rows:
        key = (r["rule_id"], r["ticker"])
        told.setdefault(key, []).append(date.fromisoformat(r["event_date"]))
        about[key] = r
    if not about:
        return []
    moved = moved_reports(store, as_of, sorted({ticker for _, ticker in about}))
    zones = {owner: user_zone_name(state, owner) for owner in {r["owner_id"] for r in rows}}
    out = []
    for (rule_id, ticker), r in about.items():
        zone = zones[r["owner_id"]]
        for report in moved.get(ticker, []):
            old = report.last_told(told[(rule_id, ticker)])
            if old is None or old == report.report_date:
                continue
            out.append(
                Firing(
                    rule_id=rule_id,
                    owner_id=r["owner_id"],
                    ticker=ticker,
                    observed_at=as_of.isoformat(),
                    price=None,
                    title=report.title(zone),
                    detail=_named(r["name"], report.body(old, as_of, zone)),
                    event_date=report.report_date.isoformat(),
                )
            )
    return out
