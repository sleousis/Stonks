"""The weekly refresh of analyst estimates (REQ-LEAD-HIST-6, P12).

Estimates are only point in time from the day Stonks first stores them
(REQ-LEAD-HIST-5), so a history builds up only when they are asked for
again and again. The ``estimates_refresh`` job runs every day and asks the
vendor for the estimates of the common stocks in every stored index
universe whose last refresh is a week old, never asked first, then the
oldest. A daily run spreads the names over the week.

The vendor counts calls per day. The job takes whole tickers up to
``max_calls_per_day``, and always leaves ``keep_free_share`` of the daily
limit free for other work once the vendor says what is used. Names it could not
take are counted (``left_behind``), so a cap too small for a week shows.

:func:`plan_estimates_refresh` only reads. The ingest kind ``estimates``
(:mod:`stonks.app.ingest_kinds`) runs the plan and records each refresh.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from stonks.ingest.estimates_settings import EstimatesRefreshSettings
from stonks.ingest.sources.base import ApiUsage
from stonks.logging import get_logger

__all__ = [
    "EstimatesPlan",
    "EstimatesRefreshSettings",
    "calls_allowed",
    "due_for_refresh",
    "index_stocks",
    "plan_estimates_refresh",
    "run_estimates_refresh",
]

_log = get_logger("stonks.ingest.estimates_refresh")

#: A daily run fires within minutes of the last one. A name refreshed a
#: little after last week's run is still due, so no name waits 8 days.
_RUN_SLACK = timedelta(hours=12)


@dataclass(frozen=True)
class EstimatesPlan:
    """One day's refresh: the tickers to ask for, oldest first."""

    tickers: list[str]
    #: Names due today (every index stock not refreshed within the week).
    due: int
    #: Names in stored index universes today.
    members: int
    calls: int

    @property
    def left_behind(self) -> int:
        """Due names that today's calls could not take."""
        return self.due - len(self.tickers)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tickers": len(self.tickers),
            "due": self.due,
            "members": self.members,
            "calls": self.calls,
            "left_behind": self.left_behind,
        }


def index_stocks(lake: Any, day: date) -> list[str]:
    """Common stocks that are members, on ``day``, of a stored universe of
    kind ``index``, sorted. A stock with no stored type counts. Funds,
    ETFs and other asset classes do not."""
    df = lake.sql(
        """
        SELECT DISTINCT m.ticker
          FROM universe_membership m
          JOIN universe_definitions d ON d.id = m.universe_id AND d.kind = 'index'
          LEFT JOIN instruments i ON i.id = m.ticker
         WHERE m.start_date <= ? AND (m.end_date IS NULL OR m.end_date > ?)
           AND coalesce(i.asset_class, 'equity') = 'equity'
           AND coalesce(i.security_type, 'common_stock') = 'common_stock'
         ORDER BY m.ticker
        """,
        [day, day],
    )
    return [str(t) for t in df["ticker"]]


def due_for_refresh(
    refreshed: Mapping[str, datetime | None],
    now: datetime,
    *,
    every_days: int,
    tickers: Sequence[str] | None = None,
) -> list[str]:
    """The names due at ``now``: never refreshed first (by name), then the
    oldest refresh first. ``refreshed`` maps a name to its last refresh;
    ``tickers`` adds names never refreshed (default: the keys)."""
    names = list(dict.fromkeys([*(tickers or ()), *refreshed]))
    cutoff = now - timedelta(days=every_days) + _RUN_SLACK
    never = sorted(t for t in names if refreshed.get(t) is None)
    stale = sorted((at, t) for t in names if (at := refreshed.get(t)) is not None and at <= cutoff)
    return never + [t for _, t in stale]


def calls_allowed(settings: EstimatesRefreshSettings, usage: ApiUsage | None) -> int:
    """The calls today's run may use: ``max_calls_per_day``, cut so the
    account's calls today stay below its daily limit less ``keep_free_share``
    of it when the vendor says what is used (``usage``)."""
    allowed = settings.max_calls_per_day
    if usage is not None and usage.daily_limit:
        ceiling = int(usage.daily_limit * (1 - settings.keep_free_share))
        allowed = min(allowed, max(0, ceiling - usage.used_today))
    return allowed


def plan_estimates_refresh(
    lake: Any,
    now: datetime,
    settings: EstimatesRefreshSettings,
    *,
    usage: ApiUsage | None,
) -> EstimatesPlan:
    """Today's refresh (module doc). ``now`` is naive UTC."""
    members = index_stocks(lake, now.date())
    seen = lake.estimate_refreshed_at(members)
    due = due_for_refresh(seen, now, every_days=settings.every_days, tickers=members)
    take = calls_allowed(settings, usage) // settings.calls_per_ticker
    chosen = due[:take]
    return EstimatesPlan(
        tickers=chosen,
        due=len(due),
        members=len(members),
        calls=len(chosen) * settings.calls_per_ticker,
    )


def run_estimates_refresh(
    pipeline: Any,
    source: Any,
    lake: Any,
    settings: EstimatesRefreshSettings,
    *,
    now: datetime,
    tickers: Sequence[str] = (),
) -> tuple[Any, EstimatesPlan | None]:
    """Ask ``source`` for the estimates of ``tickers``, or of today's plan
    when none are named, through ``pipeline`` (one fundamentals call a
    name), and record each name that loaded as refreshed at ``now``. The
    run's ``IngestRunResult`` and the plan (``None`` for named tickers)."""
    plan: EstimatesPlan | None = None
    names = list(tickers)
    if not names:
        try:
            usage = source.fetch_usage()
        except Exception:  # the count is a nicety: the cap still holds
            usage = None
        plan = plan_estimates_refresh(lake, now, settings, usage=usage)
        _log.info("ingest.estimates.plan", **plan.to_dict())
        names = plan.tickers
    result = pipeline.run_company_data(names, ("profile",))
    missed = {*result.failed, *result.left}
    lake.record_estimate_refreshes([t for t in names if t not in missed], now)
    return result, plan
