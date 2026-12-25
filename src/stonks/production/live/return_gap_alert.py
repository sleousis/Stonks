"""The alarm on the unexplained part of the gap between a real result and
its replayed test (REQ-LEAD-GAP-11, P22, P38).

:func:`unexplained_alarm` adds up the unexplained part of every run of
``sessions`` sessions (:mod:`stonks.insights.return_gap`) and finds the
newest run of windows whose share of the value passes the limit.
:func:`alert_return_gap` tells the portfolio's owner once per such run,
with the dates that carry most of it. Real money is the trader's own
(S10), so no admin copy is sent. An alarm only: nothing halts and trading
goes on. The message carries a percentage, never an amount or a ticker. A
failed send is logged, never raised.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from stonks.insights.return_gap import SessionSplit
from stonks.production.live.alerts import Publish, portfolio_name, send_alerts
from stonks.production.live.settings import ReturnGapAlertSettings
from stonks.store.state import SqliteState

#: The dates named in an alert.
TOP_DAYS = 3
#: A breach that ended longer ago than this was told when it happened. The
#: message is pruned after 180 days (``stonks.notify.retention``), and
#: without this its owner would hear of the same old breach again.
OLDEST = timedelta(days=90)


@dataclass(frozen=True)
class GapAlarm:
    #: The first window of the run that broke the limit. It keys the alert.
    run_start: date
    #: The newest window that breaks it, the one reported.
    window_start: date
    window_end: date
    #: The unexplained part over that window, in percent of its start value.
    share_pct: float
    #: The sessions that carry most of it, largest first.
    top_days: tuple[date, ...]


def unexplained_alarm(
    splits: Sequence[SessionSplit], settings: ReturnGapAlertSettings
) -> GapAlarm | None:
    """The newest breach of the limit over any ``settings.sessions``
    sessions, or ``None``."""
    days = sorted(splits, key=lambda s: s.day)
    n = settings.sessions
    breaches: list[tuple[int, float]] = []
    for i in range(len(days) - n + 1):
        value = days[i].value
        if value <= 0:
            continue
        share = sum(s.parts["unexplained"] for s in days[i : i + n]) / value * 100.0
        if abs(share) > settings.limit_pct:
            breaches.append((i, share))
    if not breaches:
        return None
    last, share = breaches[-1]
    first = last
    for i, _ in reversed(breaches[:-1]):
        if i != first - 1:
            break
        first = i
    window = days[last : last + n]
    same_sign = [s for s in window if s.parts["unexplained"] * share > 0]
    top = sorted(same_sign, key=lambda s: -abs(s.parts["unexplained"]))[:TOP_DAYS]
    return GapAlarm(
        run_start=days[first].day,
        window_start=window[0].day,
        window_end=window[-1].day,
        share_pct=share,
        top_days=tuple(s.day for s in top),
    )


def alert_return_gap(
    state: SqliteState,
    portfolio_id: str,
    splits: Sequence[SessionSplit],
    settings: ReturnGapAlertSettings,
    publish: Publish | None = None,
) -> GapAlarm | None:
    """Tell the owner of ``portfolio_id`` about a breach, once per run of
    windows. Returns the breach it told of."""
    if not settings.enabled:
        return None
    found = unexplained_alarm(splits, settings)
    if found is None or found.window_end < max(s.day for s in splits) - OLDEST:
        return None
    from stonks.notify.events import Audience, Event

    dates = ", ".join(d.isoformat() for d in found.top_days)
    body = (
        f"The real result of {portfolio_name(state, portfolio_id)} differs from its replayed"
        f" test by {abs(found.share_pct):.1f}% of its value over {settings.sessions} sessions"
        f" to {found.window_end.isoformat()}, for reasons Stonks cannot name. Most of it"
        f" came on {dates}. Trading goes on."
    )
    event = Event(
        category="risk",
        level="warning",
        urgency="normal",
        title="Real result differs from its test",
        body=body,
        audience=Audience.owner_of(portfolio_id),
        live=True,
        dedupe_key=f"return_gap:{portfolio_id}:{found.run_start.isoformat()}",
        deep_link=f"/profile/live/{portfolio_id}",
    )
    send_alerts(state, publish, [event])
    return found
