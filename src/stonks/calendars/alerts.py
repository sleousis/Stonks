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

One person's failure (a bad zone, a router error) is logged and counted
in ``failed``, and the rest still hear (REQ-UNIV-CAL-22). The fan-out for
1,000 people is measured in the tests to stay well under 5 minutes.

Hook for the price alert engine (roadmap 20.2): :func:`alert_kinds` lists
the kinds and :func:`event_hits` evaluates one for any tickers, so a rule
store can offer "earnings coming up" and "ex-dividend coming up" next to
price rules and route the hits through its own delivery.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import cache

from stonks.accounts.timezones import user_zone_name
from stonks.calendars import alert_kinds as _package
from stonks.calendars.alert_kinds.base import AlertAudience, EventAlertKind, EventHit
from stonks.calendars.store import CalendarStore
from stonks.calendars.tracking import active_people, tracked_tickers
from stonks.core.discovery import discover_instances
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.notify.prefs import EconomicAlertPrefStore, EventAlertPrefStore
from stonks.notify.router import NotificationRouter
from stonks.store.lake import DuckDBLake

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
) -> list[EventHit]:
    """The hits of one kind (``KeyError`` for an unknown kind)."""
    try:
        k = _kinds()[kind]
    except KeyError:
        raise KeyError(
            f"unknown event alert kind {kind!r}; choose one of {sorted(_kinds())}"
        ) from None
    return k.hits(store, tickers, today, k.default_days_ahead if days_ahead is None else days_ahead)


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
    for user_id in active_people(router.state):
        try:
            heard = _check_person(
                store, router, report, overrides, switches, economic, user_id, today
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
        for hit in kind.hits_for(store, audience, today, days):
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
