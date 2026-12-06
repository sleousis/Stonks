"""Earnings, catalysts and session events of the ``investments_swing``
playbook engine (docs/strategies/investments-swing.md, design section
4.3).

- :func:`event_arrays`: per bar of one ticker, the sessions to the next
  earnings reaction session and whether the bar is one. The reaction
  session is the report day for a report ``before`` or ``during`` the
  session, else the next session (``after``, and the cautious reading of
  an unknown timing). The exits sell before it (``earnings_hold=exit``,
  R-1768-1, R-3460-1, R-3763-1) and an entry on it waits a session
  (``earnings_wait``, R-4004-9).
- :func:`blackout`: no new entry with a report in the next few sessions
  (the classic rule, R-1636-1, R-1725-1).
- :func:`catalysts`: the catalyst status of each ticker over the last 90
  days (R-2045-1, R-2043-1, R-1617-1, R-1921-1, R-3459-1, R-3504-1):
  ``recently_triggered`` (a report with a positive surprise, and the
  price still above the close before the reaction), ``priced_in`` (a
  report that did not hold: no positive surprise, or the price lost the
  pre-report close), ``upcoming`` (an index addition due within a week,
  R-320-1, R-1100-1), ``none`` or ``unavailable`` (no calendar rows for
  the ticker: missing evidence, never a fail, R-3005-1).
- :func:`early_closes`: the exchange's early-close sessions. A trigger on
  one does not count as volume confirmed (R-4032-1).

**Point in time.** Reported numbers (EPS, surprise) are read through the
point-in-time view, so a report is seen only after it came out
(:mod:`stonks.calendars.known`). Future report dates come from the
announced schedule, as the classic blackout does, and only within
:data:`SCHEDULE_DAYS` calendar days of the decision (companies announce
dates a few weeks ahead; an assumption). Index additions have no
announcement time in the lake; one counts as ``upcoming`` only within
:data:`INDEX_NOTICE_DAYS` before its effective day (an assumption). The
macro calendar (R-229-1) is not in the lake: that flag stays unavailable.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from functools import lru_cache
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.calendars.known import known_moments
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_context import earnings_soon
from stonks.strategies.examples._swing_data import (
    Spec,
    bar_cache,
    base_lake,
    daily_bars,
    decision_day,
    reach,
    warn_once,
)
from stonks.strategies.examples._swing_types import GateResult

__all__ = [
    "INDEX_NOTICE_DAYS",
    "SCHEDULE_DAYS",
    "blackout",
    "catalyst_gate",
    "catalysts",
    "early_closes",
    "event_arrays",
    "events_classic_values",
    "events_params",
    "reaction_days",
]

SCHEDULE_DAYS = 30
INDEX_NOTICE_DAYS = 7
CATALYST_DAYS = 90

SPEC = Spec(
    (
        "catalyst_mode",
        "categorical",
        "rank",
        "off",
        ["rank", "gate", "off"],
        "rank: catalyst status ranks; gate: needs a triggered or upcoming one; off.",
    ),
    (
        "earnings_wait",
        "bool",
        True,
        False,
        None,
        "An entry on an earnings reaction day waits a session.",
    ),
)


def events_params() -> list[Any]:
    return SPEC.list()


def events_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _calendar(lake: Any, tickers: Sequence[str]) -> pd.DataFrame | None:
    reader = getattr(base_lake(lake), "get_earnings_calendar", None)
    if not callable(reader):
        warn_once("earnings_unavailable")
        return None
    try:
        frame = reader(list(tickers))
    except Exception as exc:
        warn_once("earnings_failed", error=str(exc))
        return None
    if not isinstance(frame, pd.DataFrame):
        return None
    return frame


def reaction_days(frame: pd.DataFrame) -> pd.Series:
    """The reaction calendar day of each report row: the report day for
    ``before`` or ``during``, else the next weekday (NaT without a day)."""
    days = pd.to_datetime(frame["report_date"], errors="coerce")
    timing = (
        frame["before_after_market"].astype(object)
        if "before_after_market" in frame
        else pd.Series([None] * len(frame), index=frame.index, dtype=object)
    )
    same = timing.isin(["before", "during"]).to_numpy()
    nxt = pd.Series(
        [
            pd.NaT
            if pd.isna(d)
            else pd.Timestamp(np.busday_offset(np.datetime64(d.date(), "D"), 1, roll="forward"))
            for d in days
        ],
        index=frame.index,
    )
    return pd.Series(np.where(same, days, nxt), index=frame.index)


def event_arrays(
    lake: Any,
    ticker: str,
    stamps: np.ndarray,
    as_of: Any,
    params: Mapping[str, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """``(sessions_to_reaction, reaction_session)`` aligned to ``stamps``
    (module doc). ``sessions_to_reaction[i]`` is 0 on a reaction session,
    the number of sessions to the next one, or ``inf`` when none is known.
    Sessions past the last stamp are counted as weekdays."""
    n = len(stamps)
    to_reaction = np.full(n, np.inf)
    on = np.zeros(n, dtype=bool)
    if n == 0:
        return to_reaction, on
    frame = _calendar(lake, [ticker])
    if frame is None or frame.empty:
        return to_reaction, on
    frame = cast(pd.DataFrame, frame.loc[(frame["ticker"].astype(str) == ticker).to_numpy()])
    if frame.empty:
        return to_reaction, on
    day = decision_day(as_of)
    horizon = pd.Timestamp(day + timedelta(days=SCHEDULE_DAYS))
    react = reaction_days(frame).dropna()
    react = cast(pd.Series, react.loc[(react <= horizon).to_numpy()])
    if react.empty:
        return to_reaction, on
    days = np.asarray(stamps).astype("datetime64[D]")
    last = days[-1]
    positions: list[float] = []
    for r in sorted({np.datetime64(pd.Timestamp(x).isoformat()[:10], "D") for x in react}):
        if r <= last:
            pos = int(np.searchsorted(days, r))  # the next session on a holiday
            if pos < n:
                on[pos] = True
                positions.append(float(pos))
        else:
            ahead = int(np.busday_count(last, r))
            positions.append(float(n - 1 + ahead))
    idx = np.arange(n, dtype=float)
    pos_arr = np.asarray(sorted(positions))
    k = np.searchsorted(pos_arr, idx, side="left")
    has = k < len(pos_arr)
    to_reaction[has] = pos_arr[k[has]] - idx[has]
    return to_reaction, on


def blackout(lake: Any, tickers: Sequence[str], as_of: Any, params: Mapping[str, Any]) -> set[str]:
    """Tickers with a report in the next ``earnings_blackout_days``
    sessions (the classic :func:`earnings_soon`); empty when it is 0."""
    days = int(params.get("earnings_blackout_days", 3))
    if days <= 0:
        return set()
    return earnings_soon(lake, tickers, as_of, sessions=days)


def _known_reports(lake: Any, tickers: Sequence[str], as_of: Any) -> pd.DataFrame | None:
    """Reports out by the decision (point in time)."""
    reader = getattr(lake, "get_earnings_calendar", None)
    if not callable(reader):
        return None
    try:
        frame = reader(list(tickers))
    except Exception as exc:
        warn_once("earnings_known_failed", error=str(exc))
        return None
    if not isinstance(frame, pd.DataFrame):
        return None
    if frame.empty:
        return frame
    known = known_moments(frame)
    keep = known.notna() & (known <= pd.Timestamp(reach(lake, as_of)))
    return frame.loc[keep.to_numpy()]


def _index_adds(lake: Any, tickers: Sequence[str], as_of: Any) -> set[str]:
    reader = getattr(base_lake(lake), "sql", None)
    if not callable(reader):
        return set()
    day = decision_day(as_of)
    try:
        frame = reader(
            "SELECT ticker, change_date FROM index_constituent_changes"
            " WHERE action = 'add' AND ticker = ANY(?) AND change_date > ? AND change_date <= ?",
            [list(tickers), day, day + timedelta(days=INDEX_NOTICE_DAYS)],
        )
    except Exception as exc:
        warn_once("index_changes_failed", error=str(exc))
        return set()
    if not isinstance(frame, pd.DataFrame):
        return set()
    return {str(t) for t in frame["ticker"]}


def catalysts(
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    params: Mapping[str, Any] | None = None,
    bar_caches: LakeBarCaches | None = None,
) -> dict[str, str]:
    """``{ticker: status}`` (module doc). Never raises."""
    names = list(dict.fromkeys(tickers))
    out = dict.fromkeys(names, "unavailable")
    if not names:
        return out
    try:
        frame = _known_reports(lake, names, as_of)
        adds = _index_adds(lake, names, as_of)
        cache = bar_cache(lake, bar_caches)
        day = decision_day(as_of)
        start = pd.Timestamp(day - timedelta(days=CATALYST_DAYS))
        for t in names:
            if t in adds:
                out[t] = "upcoming"
                continue
            if frame is None:
                continue
            rows = cast(pd.DataFrame, frame.loc[(frame["ticker"].astype(str) == t).to_numpy()])
            if rows.empty:
                continue
            react = reaction_days(rows)
            recent = cast(pd.DataFrame, rows.loc[(react >= start).to_numpy()])
            if recent.empty:
                out[t] = "none"
                continue
            row = recent.iloc[-1]
            r_day = cast(pd.Series, reaction_days(recent)).iloc[-1]
            out[t] = _status(row, r_day, cache, t, as_of)
    except Exception as exc:
        warn_once("catalysts_failed", error=str(exc))
    return out


def _surprise(row: Mapping[str, Any]) -> float | None:
    pct = row.get("surprise_percent")
    if pct is not None and isinstance(pct, int | float) and math.isfinite(float(pct)):
        return float(pct)
    actual, est = row.get("eps_actual"), row.get("eps_estimate")
    if all(isinstance(v, int | float) and math.isfinite(float(v)) for v in (actual, est)):
        return float(actual) - float(est)  # type: ignore[arg-type]
    return None


def _status(row: Mapping[str, Any], r_day: Any, cache: Any, ticker: str, as_of: Any) -> str:
    surprise = _surprise(row)
    if surprise is None:
        return "unavailable"
    bars = daily_bars(cache, ticker, as_of, 130)
    if bars is None:
        return "unavailable"
    days = bars.stamps.astype("datetime64[D]")
    pos = int(np.searchsorted(days, np.datetime64(pd.Timestamp(r_day).isoformat()[:10], "D")))
    if pos <= 0 or pos > len(days) - 1:
        return "unavailable"
    pre = float(bars.close[pos - 1])
    held = float(bars.close[-1]) > pre
    return "recently_triggered" if surprise > 0 and held else "priced_in"


@lru_cache(maxsize=64)
def _early_set(exchange: str, year: int) -> frozenset[date]:
    from stonks.scheduling.calendar import calendar_for_exchange

    cal = calendar_for_exchange(exchange)
    sessions = cal.sessions(date(year, 1, 1), date(year, 12, 31))
    if not sessions:
        return frozenset()
    lengths = [(s.close - s.open).total_seconds() for s in sessions]
    full = max(lengths)
    return frozenset(s.date for s, n in zip(sessions, lengths, strict=True) if n < full - 3600)


def early_closes(stamps: np.ndarray, exchange: str | None) -> np.ndarray:
    """Bool per stamp: an early-close session of ``exchange`` (an exchange
    code or ticker suffix, ``US`` for New York). All False when the
    exchange has no calendar."""
    out = np.zeros(len(stamps), dtype=bool)
    if not exchange or len(stamps) == 0:
        return out
    days = pd.DatetimeIndex(np.asarray(stamps).astype("datetime64[ns]")).date
    try:
        sets = {y: _early_set(exchange.upper(), y) for y in {d.year for d in days}}
    except Exception as exc:
        warn_once("early_closes_failed", exchange=exchange, error=str(exc))
        return out
    for i, d in enumerate(days):
        out[i] = d in sets[d.year]
    return out


def catalyst_gate(status: str, params: Mapping[str, Any]) -> GateResult:
    """The catalyst check of one candidate. Only ``catalyst_mode=gate``
    can fail it, and only on ``none`` or ``priced_in``: an unavailable
    status passes (missing evidence is not a fail)."""
    mode = str(SPEC.get(params, "catalyst_mode"))
    if mode != "gate":
        return GateResult("n/a", status)
    if status in ("recently_triggered", "upcoming"):
        return GateResult("pass", status)
    if status == "unavailable":
        return GateResult("unavailable", status)
    return GateResult("fail", status, "no live catalyst")
