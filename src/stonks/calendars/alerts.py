"""Upcoming-event alerts (roadmap 20.7).

:func:`check_event_alerts` runs after each calendar refresh: for every
active person it finds the events of each registered
:class:`~stonks.calendars.alert_kinds.base.EventAlertKind` on the tickers
they hold or watch (and, for economic releases, in the countries they
follow at the importance they chose, roadmap 20.9), and sends one notification per event in the
``event_alert`` category. A person who turned a kind's switch off
(:class:`~stonks.notify.prefs.EventAlertPrefStore`, by the kind's
``topic``) gets none of that kind. The dedupe key holds the kind, ticker
and date, so a second refresh the same day sends nothing new.

An earnings date that moved after a person heard about it sends them one
update that names the new date and the old one (REQ-NOTIF-EVENT-5,
:mod:`stonks.calendars.moved`). Inside the look-ahead the update takes the
place of the usual alert. A cancelled event is no longer listed, so nothing
more is sent about it.

The price alert editor offers these kinds as rules on any ticker with a lead
time of the person's choice (REQ-NOTIF-EVENT-3): :mod:`stonks.price_alerts.events`
evaluates them through :func:`event_hits`.

One person's failure (a bad zone, a router error) is logged and counted
in ``failed``, and the rest still hear (REQ-UNIV-CAL-22). The fan-out for
1,000 people is measured in the tests to stay well under 5 minutes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache

from stonks.accounts.timezones import user_zone_name
from stonks.calendars import alert_kinds as _package
from stonks.calendars.alert_kinds.base import AlertAudience, EventAlertKind, EventHit
from stonks.calendars.moved import EARNINGS_KIND, MovedReport, moved_reports
from stonks.calendars.store import CalendarStore
from stonks.calendars.tracking import active_people, tracked_tickers
from stonks.core.discovery import discover_instances
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.notify.prefs import EconomicAlertPrefStore, EventAlertPrefStore
from stonks.notify.router import NotificationRouter
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.calendars.alerts")


@cache
def _kinds() -> dict[str, EventAlertKind]:
    return discover_instances(_package, EventAlertKind, "kind", what="event alert kind")


def alert_kinds() -> list[EventAlertKind]:
    """Every registered kind, by id."""
    return [k for _, k in sorted(_kinds().items())]


def event_hits(
    kind: str,
    store: CalendarStore,
    tickers: Sequence[str],
    today: date,
    days_ahead: int | None = None,
    *,
    time_zone: str | None = None,
) -> list[EventHit]:
    """The hits of one kind (``KeyError`` for an unknown kind), with days and
    times said in ``time_zone`` (``None``: the exchange's days, no times)."""
    try:
        k = _kinds()[kind]
    except KeyError:
        raise KeyError(
            f"unknown event alert kind {kind!r}; choose one of {sorted(_kinds())}"
        ) from None
    days = k.default_days_ahead if days_ahead is None else days_ahead
    if time_zone is None:
        return k.hits(store, tickers, today, days)
    audience = AlertAudience(tickers=tuple(tickers), time_zone=time_zone)
    return k.hits_for(store, audience, today, days)


@dataclass
class EventAlertReport:
    #: People with at least one event, sent or not.
    people: int = 0
    hits: int = 0
    sent: int = 0
    #: Hits a person had already been told about.
    repeats: int = 0
    #: Hits not sent because the person turned that kind off.
    muted: int = 0
    #: Updates about an earnings date that moved.
    moved: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    #: People whose check or sending failed. The others still heard.
    failed: int = 0


def _event(user_id: str, hit: EventHit) -> Event:
    return Event(
        category="event_alert",
        title=hit.title,
        body=hit.body,
        audience=Audience.users(user_id),
        urgency="low",
        dedupe_key=hit.dedupe_key,
        deep_link=hit.deep_link,
    )


def _told(state: SqliteState, user_id: str) -> list[tuple[str, date, str]]:
    """What the person was already told about earnings dates, oldest first:
    ``(ticker, date, dedupe key)``."""
    prefix = f"event:{EARNINGS_KIND}:"
    rows = state.sql(
        "SELECT dedupe_key FROM notification_outbox WHERE user_id = ?"
        " AND category = 'event_alert' AND substr(dedupe_key, 1, ?) = ? ORDER BY id",
        [user_id, len(prefix), prefix],
    )
    out = []
    for r in rows:
        ticker, _, rest = str(r["dedupe_key"])[len(prefix) :].partition(":")
        out.append((ticker, date.fromisoformat(rest[:10]), str(r["dedupe_key"])))
    return out


def moved_hits(
    state: SqliteState,
    user_id: str,
    moved: Mapping[str, Sequence[MovedReport]],
    audience: AlertAudience,
    today: date,
    days_ahead: int,
) -> list[EventHit]:
    """One update per report whose date moved since the person last heard of
    it. Inside the look-ahead it carries the usual alert's dedupe key, so
    that alert does not follow. Later than that, the usual alert still comes
    when the new date is near."""
    reports = [r for t in audience.tickers for r in moved.get(t, ())]
    if not reports:
        return []
    told = _told(state, user_id)
    keys = {key for _, _, key in told}
    out = []
    for report in reports:
        old = report.last_told([day for ticker, day, _ in told if ticker == report.ticker])
        if old is None or old == report.report_date:
            continue
        hit = EventHit(
            kind=EARNINGS_KIND,
            ticker=report.ticker,
            event_date=report.report_date,
            title=report.title(audience.time_zone),
            body=report.body(old, today, audience.time_zone),
        )
        near = report.report_date <= today + timedelta(days=days_ahead)
        if not near or hit.dedupe_key in keys:
            hit = replace(hit, event_id=f"moved-from-{old.isoformat()}")
        out.append(hit)
    return out


def check_event_alerts(
    lake: DuckDBLake,
    router: NotificationRouter,
    today: date,
    *,
    days_ahead: Mapping[str, int] | None = None,
) -> EventAlertReport:
    """Send the upcoming-event notifications for ``today``. ``days_ahead``
    overrides a kind's look-ahead; ``0`` turns a kind off (``-1`` too)."""
    store = CalendarStore(lake)
    report = EventAlertReport()
    overrides = dict(days_ahead or {})
    switches = EventAlertPrefStore(router.state)
    economic = EconomicAlertPrefStore(router.state)
    moved = moved_reports(store, today)
    for user_id in active_people(router.state):
        try:
            heard = _check_person(
                store, router, report, overrides, switches, economic, user_id, today, moved
            )
        except Exception as exc:  # one person's failure never blocks the rest
            report.failed += 1
            _log.warning("calendars.event_alerts_failed", user_id=user_id, error=str(exc))
            continue
        report.people += int(heard)
    _log.info(
        "calendars.event_alerts",
        people=report.people,
        hits=report.hits,
        sent=report.sent,
        repeats=report.repeats,
        muted=report.muted,
        moved=report.moved,
        failed=report.failed,
    )
    return report


def _check_person(
    store: CalendarStore,
    router: NotificationRouter,
    report: EventAlertReport,
    overrides: Mapping[str, int],
    switches: EventAlertPrefStore,
    economic: EconomicAlertPrefStore,
    user_id: str,
    today: date,
    moved: Mapping[str, Sequence[MovedReport]],
) -> bool:
    """Send one person's hits. True when they had any event."""
    choices = economic.get(user_id)
    audience = AlertAudience(
        tickers=tuple(tracked_tickers(router.state, user_id)),
        countries=choices.countries,
        min_importance=choices.min_importance,
        time_zone=user_zone_name(router.state, user_id),
    )
    wanted = switches.switches(user_id)
    heard = False
    for kind in alert_kinds():
        days = overrides.get(kind.kind, kind.default_days_ahead)
        if days <= 0:
            continue
        hits = kind.hits_for(store, audience, today, days)
        if kind.kind == EARNINGS_KIND:
            updates = moved_hits(router.state, user_id, moved, audience, today, days)
            report.moved += len(updates)
            named = {(u.ticker, u.event_date) for u in updates}
            hits = [*updates, *(h for h in hits if (h.ticker, h.event_date) not in named)]
        for hit in hits:
            heard = True
            report.hits += 1
            if not wanted.get(kind.topic, True):
                report.muted += 1
                continue
            result = router.publish(_event(user_id, hit))
            if result.notification_ids:
                report.sent += 1
                report.by_kind[kind.kind] = report.by_kind.get(kind.kind, 0) + 1
            else:
                report.repeats += 1
    return heard
