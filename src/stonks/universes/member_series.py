"""Reused tickers: a member key whose stored series is a later company.

A freed symbol can name another company later (FB.US is a fund since
2025, PX.US no longer Praxair). When the index history still names the
old member by that symbol and no symbol change or ``_old`` series maps it
(:mod:`stonks.universes.member_keys`), the key's bars belong to the later
company. A backtest must not trade them as the member.

The signal is the series' first bar: a member span whose key's first
daily bar comes more than :data:`GRACE_DAYS` after both the span start
and the lake's horizon (the earliest first bar among the universe's
series) is a reused ticker. The horizon guard keeps a lake that holds
only recent years (the EODHD free tier keeps one) from flagging every
member. A series whose first bar sits where the lake first asked the
vendor for it (``bar_fetch_ranges``: the lab's data ensurer fetches only
a run's window) is cut by that fetch, not reused, and is never judged.
Each span is judged alone, so old Fox (2015 to 2019, no bars)
is dropped while new Fox (from 2019, bars from 2019) trades.

:func:`find_reused` reads the lake; the lab runs it once per run
(``lab.universe_data``), the preflight reports it (``reused_ticker``) and
the backtest engine drops those spans from its membership.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast

import pandas as pd

from stonks.universes.base import MembershipSpan
from stonks.universes.member_keys import daily_coverage

#: Days a member's first bar may trail its span start (a listing added on
#: its first days, when-issued trading).
GRACE_DAYS = 31


@dataclass(frozen=True)
class ReusedSpan:
    """A member span whose key's series starts on ``first_bar``, too late
    to be that member's history."""

    ticker: str
    start_date: date
    end_date: date | None
    first_bar: date

    def describe(self) -> str:
        return (
            f"{self.ticker} (member {self.start_date} to {self.end_date or 'now'}, "
            f"bars from {self.first_bar})"
        )


def reused_spans(
    spans: Iterable[MembershipSpan],
    first_bars: Mapping[str, date],
    *,
    horizon: date | None = None,
    first_asked: Mapping[str, date] | None = None,
    grace_days: int = GRACE_DAYS,
) -> list[ReusedSpan]:
    """The spans of ``spans`` whose key's first bar (``first_bars``) is a
    later company's (see the module doc). ``horizon`` defaults to the
    earliest of ``first_bars``. A key without bars is never reused, nor
    one whose first bar comes within ``grace_days`` after the earliest day
    the lake asked the vendor for (``first_asked``)."""
    if horizon is None:
        horizon = min(first_bars.values(), default=None)
    if horizon is None:
        return []
    grace = timedelta(days=grace_days)
    out: list[ReusedSpan] = []
    asked = first_asked or {}
    for span in spans:
        first = first_bars.get(span.ticker)
        since = asked.get(span.ticker)
        if first is None or (since is not None and since <= first <= since + grace):
            continue  # no bars, or the series starts where the lake's own fetch began
        if first > max(span.start_date, horizon) + grace:
            out.append(ReusedSpan(span.ticker, span.start_date, span.end_date, first))
    return out


def find_reused(
    lake: Any, universe_id: str, tickers: Sequence[str], as_of: date
) -> list[ReusedSpan]:
    """The reused spans of ``universe_id`` among ``tickers``, judged on the
    daily series stored up to ``as_of``. Reads only."""
    reader = getattr(lake, "get_universe_membership", None)
    if not callable(reader) or not tickers:
        return []
    frame = cast(pd.DataFrame, reader(universe_id, list(tickers)))
    spans: list[MembershipSpan] = []
    row: Any
    for row in frame.itertuples(index=False):
        end = row.end_date
        spans.append(
            MembershipSpan(
                str(row.ticker),
                _day(row.start_date),
                None if end is None or pd.isna(end) else _day(end),
            )
        )
    if not spans:
        return []
    keys = sorted({s.ticker for s in spans})
    coverage = daily_coverage(lake, keys, as_of)
    return reused_spans(
        spans,
        {t: first for t, (first, _) in coverage.items()},
        first_asked=_first_asked(lake, keys),
    )


def _first_asked(lake: Any, keys: list[str]) -> dict[str, date]:
    """``{key: earliest day the lake asked the vendor for}`` from the data
    ensurer's ``bar_fetch_ranges`` (daily bars). Empty without the table."""
    con = getattr(lake, "con", None)
    if con is None or not keys:
        return {}
    try:
        rows = con.execute(
            "SELECT ticker, MIN(range_start) FROM bar_fetch_ranges "
            "WHERE interval = '1d' AND ticker = ANY(?) GROUP BY ticker",
            [keys],
        ).fetchall()
    except Exception:  # a lake without the table: nothing was asked
        return {}
    return {str(t): _day(d) for t, d in rows}


def without_reused(
    spans: Mapping[str, list[tuple[date, date | None]]], reused: Iterable[ReusedSpan]
) -> dict[str, list[tuple[date, date | None]]]:
    """``spans`` (``ticker -> [(start, end)]``) without the reused ones; a
    ticker left with none is dropped."""
    gone = {(r.ticker, r.start_date) for r in reused}
    out: dict[str, list[tuple[date, date | None]]] = {}
    for ticker, rows in spans.items():
        kept = [(s, e) for s, e in rows if (ticker, s) not in gone]
        if kept:
            out[ticker] = kept
    return out


def _day(value: Any) -> date:
    return value if type(value) is date else cast(date, pd.Timestamp(value).date())
