"""Sector view of the ``investments_swing`` playbook engine
(docs/strategies/investments-swing.md, design section 4.3).

:func:`sector_view` ranks the 11 SPDR sector ETFs and maps each ticker to
one of them, read point in time.

- **Leaders** (R-7-1, R-7-2, R-110-2, R-1036-1): the top three ETFs by
  close-to-close return over the last five sessions, as the classic
  ranking. The 28 Nov rule makes them a priority: names outside them are
  labelled "outside the 3 leading sectors", never dropped. That later
  rule beats the 6 Nov audit's sector gate (R-4128-5), which stays an
  option (``sector_mode=gate``) with exempt tickers (R-4717-1).
- **Returns per ETF** (R-2457-1, R-4125-1, R-2254-1): ``d5``, ``d20``,
  ``rel20`` (the 20 session return minus SPY's), and the excess over SPY
  over one month, three months, the calendar year to date and 52 weeks.
  ``persistence`` counts how many of those four are positive (the
  four-window persistence of R-2254-1).
- **Stale carry** (R-2456-1): when the newest ETF bar is older than the
  index's, the ranking of the last ETF session is carried and the view is
  marked ``stale``.
- **Ticker to ETF**: the point-in-time label
  (:func:`~stonks.strategies.examples._swing_context.ticker_sectors`) when
  there is one. With ``sector_source=auto`` a ticker without a label maps
  to the ETF whose last 126 daily returns correlate most with its own, at
  least 0.3 (an assumption while the lake's sector labels are empty).
  Those tickers are in ``proxied`` and reported as a proxy.
  ``sector_source=labels`` (classic) uses labels only.

US only: European sector ETFs are not in the lake (R-234-1 for Europe
needs data).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np

from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_context import SECTOR_ETFS, ticker_sectors
from stonks.strategies.examples._swing_data import (
    Spec,
    bar_cache,
    closes_matrix,
    daily_bars,
    decision_day,
    warn_once,
)
from stonks.strategies.examples._swing_types import SectorView

__all__ = [
    "ETFS",
    "OUTSIDE_LABEL",
    "sector_classic_values",
    "sector_params",
    "sector_view",
]

ETFS: tuple[str, ...] = tuple(sorted(set(SECTOR_ETFS.values())))
OUTSIDE_LABEL = "outside the 3 leading sectors"
TOP = 3
#: Sessions of daily returns in the correlation proxy, and the least
#: correlation that maps a ticker (assumptions).
PROXY_BARS = 126
PROXY_MIN_CORR = 0.3

SPEC = Spec(
    (
        "sector_source",
        "categorical",
        "auto",
        "labels",
        ["auto", "labels"],
        "auto: labels, else the ETF whose returns correlate most (a proxy).",
    ),
    (
        "sector_mode",
        "categorical",
        "rank",
        "rank",
        ["rank", "gate"],
        "rank: top three sectors are a priority; gate: only the top three may enter.",
    ),
    (
        "sector_gate_exempt",
        "categorical",
        "",
        "",
        None,
        "Comma list of tickers the sector gate never blocks.",
    ),
)


def sector_params() -> list[Any]:
    return SPEC.list()


def sector_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _ret(c: np.ndarray, n: int) -> float | None:
    if len(c) <= n:
        return None
    a, b = float(c[-1 - n]), float(c[-1])
    if not (math.isfinite(a) and math.isfinite(b)) or a <= 0:
        return None
    return b / a - 1.0


def _ytd_index(stamps: np.ndarray, day: date) -> int | None:
    """Index of the last bar of the prior calendar year."""
    start = np.datetime64(date(day.year, 1, 1), "D")
    pos = int(np.searchsorted(stamps.astype("datetime64[D]"), start)) - 1
    return pos if pos >= 0 else None


def _etf_returns(cache: Any, as_of: Any, index: str) -> tuple[dict, bool]:
    day = decision_day(as_of)
    spy = daily_bars(cache, index, as_of, 300) if index else None
    out: dict[str, dict[str, float]] = {}
    newest: np.datetime64 | None = None
    for etf in ETFS:
        bars = daily_bars(cache, etf, as_of, 300)
        if bars is None or len(bars) < 6:
            continue
        c = np.asarray(bars.close, dtype=float)
        last = bars.stamps[-1].astype("datetime64[D]")
        newest = last if newest is None or last > newest else newest
        row: dict[str, float] = {}
        d5 = _ret(c, 5)
        if d5 is None:
            continue
        row["d5"] = d5
        for key, n in (("d20", 20), ("m3", 63), ("w52", 252)):
            r = _ret(c, n)
            if r is not None:
                row[key] = r
        yi = _ytd_index(bars.stamps, day)
        if yi is not None and c[yi] > 0:
            row["ytd"] = float(c[-1] / c[yi] - 1.0)
        if spy is not None:
            s = np.asarray(spy.close, dtype=float)
            for key, n in (("rel20", 20), ("x1m", 21), ("x3m", 63), ("x52w", 252)):
                a, b = _ret(c, n), _ret(s, n)
                if a is not None and b is not None:
                    row[key] = a - b
            syi = _ytd_index(spy.stamps, day)
            if "ytd" in row and syi is not None and s[syi] > 0:
                row["xytd"] = row["ytd"] - float(s[-1] / s[syi] - 1.0)
        row["persistence"] = float(
            sum(1 for k in ("x1m", "x3m", "xytd", "x52w") if row.get(k, 0.0) > 0)
        )
        out[etf] = row
    stale = False
    if spy is not None and newest is not None:
        stale = bool(newest < spy.stamps[-1].astype("datetime64[D]"))
    return out, stale


def _proxy(cache: Any, tickers: Sequence[str], as_of: Any) -> dict[str, str]:
    """Ticker to the ETF its daily returns correlate with most (at least
    :data:`PROXY_MIN_CORR` over :data:`PROXY_BARS` sessions), tail aligned
    and vectorised."""
    n = PROXY_BARS + 1
    etfs = closes_matrix(cache, ETFS, as_of, n, min_bars=n)
    stocks = closes_matrix(cache, tickers, as_of, n, min_bars=n)
    if not etfs.names or not stocks.names:
        return {}

    def zret(m: np.ndarray) -> np.ndarray:
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.diff(np.log(m), axis=1)
            r = r - r.mean(axis=1, keepdims=True)
            sd = r.std(axis=1, keepdims=True)
            return np.where(sd > 0, r / np.where(sd > 0, sd, 1.0), np.nan)

    zs, ze = zret(stocks.closes), zret(etfs.closes)
    corr = (zs @ ze.T) / (n - 1)  # stocks x etfs
    out: dict[str, str] = {}
    for r, ticker in enumerate(stocks.names):
        row = corr[r]
        if not np.isfinite(row).any():
            continue
        best = int(np.nanargmax(row))
        if row[best] >= PROXY_MIN_CORR:
            out[ticker] = etfs.names[best]
    return out


def sector_view(
    lake: Any,
    universe: Sequence[str],
    as_of: Any,
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> SectorView:
    """The sector view at a decision on ``as_of`` (module doc). Never
    raises: missing data gives an empty view."""
    try:
        cache = bar_cache(lake, bar_caches)
        index = str(params.get("index_ticker", "SPY.US"))
        returns, stale = _etf_returns(cache, as_of, index)
        leaders: tuple[str, ...] = ()
        if len(returns) > TOP:
            ranked = sorted(returns, key=lambda e: (-returns[e]["d5"], e))
            leaders = tuple(ranked[:TOP])
        else:
            warn_once("sector_etfs_unavailable", funds=len(returns))
        names = [t for t in dict.fromkeys(universe) if t not in ETFS]
        mapping: dict[str, str] = {}
        for t, label in ticker_sectors(lake, names, as_of).items():
            etf = SECTOR_ETFS.get(label)
            if etf:
                mapping[t] = etf
        proxied: set[str] = set()
        if str(SPEC.get(params, "sector_source")) == "auto":
            rest = [t for t in names if t not in mapping]
            if rest:
                for t, etf in _proxy(cache, rest, as_of).items():
                    mapping[t] = etf
                    proxied.add(t)
        return SectorView(
            leaders=leaders,
            ticker_etf=mapping,
            proxied=frozenset(proxied),
            etf_returns=returns,
            stale=stale,
        )
    except Exception as exc:
        warn_once("sector_view_failed", error=str(exc))
        return SectorView(leaders=(), ticker_etf={}, proxied=frozenset(), etf_returns={})


def sector_evidence(view: SectorView, ticker: str) -> dict[str, Any]:
    """The sector facts of one ticker for the ranking and the report."""
    etf = view.ticker_etf.get(ticker)
    if etf is None:
        return {"etf": None, "in_leaders": False, "label": "unavailable"}
    in_leaders = etf in view.leaders
    return {
        "etf": etf,
        "proxy": ticker in view.proxied,
        "in_leaders": in_leaders,
        "label": "top 3 sector" if in_leaders else OUTSIDE_LABEL,
        "persistence": view.etf_returns.get(etf, {}).get("persistence"),
        "stale": view.stale,
    }


def sector_gate(view: SectorView, ticker: str, params: Mapping[str, Any]) -> bool:
    """``sector_mode=gate`` (R-4128-5, an option): True when ``ticker`` may
    enter. Exempt tickers (R-4717-1), an empty ranking and an unmapped
    ticker always may (missing data never fails a gate)."""
    if str(SPEC.get(params, "sector_mode")) != "gate" or not view.leaders:
        return True
    exempt = {
        t.strip() for t in str(SPEC.get(params, "sector_gate_exempt")).split(",") if t.strip()
    }
    if ticker in exempt:
        return True
    etf = view.ticker_etf.get(ticker)
    return etf is None or etf in view.leaders
