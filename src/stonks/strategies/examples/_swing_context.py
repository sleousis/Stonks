"""Market and event context for ``investments_swing``
(docs/strategies/investments-swing.md).

Everything here is read point in time and fails soft: a missing table,
reader or series never raises. It returns the neutral value (``mixed``
regime, an empty set or dict) and logs once per process.

- :func:`market_regime`: the regime and its risk multipliers, from the
  index against its 200 day SMA, the universe's breadth above the 50 day
  EMA and an optional VIX close.
- :func:`sector_leaders`: the sectors whose SPDR ETF rose most over the
  last sessions.
- :func:`ticker_sectors`: each ticker's sector as known on the day.
- :func:`insider_buyers`: distinct insiders with open-market purchases
  (code ``P``) accepted in the window.
- :func:`earnings_soon`: tickers with an earnings report in the next few
  sessions.

Sector names follow the lake: ``instruments.sector`` holds the EODHD and
Yahoo names (``Technology``, ``Healthcare``, ``Financial Services``,
``Consumer Cyclical``, ...), ``gic_sector`` the GICS names
(``Information Technology``, ``Health Care``, ...). :data:`SECTOR_ETFS`
maps both.

Upcoming earnings: a point-in-time view hides a report until its timing
has passed (:mod:`stonks.calendars.known`), but companies announce report
dates weeks ahead. :func:`earnings_soon` therefore reads the schedule from
the lake behind the view and uses only the report date, never the
reported numbers. The stored date is the latest one the vendor gave, so a
date that moved is seen at its final place (an assumption, a small bias).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from stonks.core.interval import Interval, decision_reach
from stonks.core.timeutil import as_datetime
from stonks.logging import get_logger
from stonks.strategies._common import LakeBarCaches, current_decision_interval
from stonks.strategies.examples._cross_section import is_fresh, session_cutoff

__all__ = [
    "SECTOR_ETFS",
    "Regime",
    "context_classic_values",
    "context_params",
    "context_tickers",
    "earnings_soon",
    "insider_buyers",
    "market_regime",
    "playbook_context_tickers",
    "sector_leaders",
    "ticker_sectors",
]

_log = get_logger("stonks.strategies.swing_context")

RegimeName = Literal["uptrend", "mixed", "correction"]

#: Index trend average and breadth average, in sessions.
INDEX_SMA = 200
BREADTH_EMA = 50
#: Bars read for the breadth EMA (warm-up) and the fewest a name needs.
_BREADTH_BARS = 250
_BREADTH_MIN_BARS = BREADTH_EMA

#: ``(breakout and range multiplier, rebound multiplier)`` per regime.
_MULTIPLIERS: Mapping[RegimeName, tuple[float, float]] = {
    "uptrend": (1.0, 1.0),
    "mixed": (0.5, 1.0),
    "correction": (0.0, 0.5),
}

#: The lake's sector names (EODHD and Yahoo, then GICS) to their SPDR fund.
SECTOR_ETFS: dict[str, str] = {
    "Technology": "XLK.US",
    "Information Technology": "XLK.US",
    "Healthcare": "XLV.US",
    "Health Care": "XLV.US",
    "Financial Services": "XLF.US",
    "Financials": "XLF.US",
    "Consumer Cyclical": "XLY.US",
    "Consumer Discretionary": "XLY.US",
    "Consumer Defensive": "XLP.US",
    "Consumer Staples": "XLP.US",
    "Energy": "XLE.US",
    "Industrials": "XLI.US",
    "Basic Materials": "XLB.US",
    "Materials": "XLB.US",
    "Utilities": "XLU.US",
    "Real Estate": "XLRE.US",
    "Communication Services": "XLC.US",
}

_ETFS: tuple[str, ...] = tuple(sorted(set(SECTOR_ETFS.values())))

_logged: set[str] = set()


def _warn_once(event: str, **fields: Any) -> None:
    if event in _logged:
        return
    _logged.add(event)
    _log.warning(f"swing_context.{event}", **fields)


def _base_lake(lake: Any) -> Any:
    """The lake behind a point-in-time view, or ``lake`` itself."""
    session = getattr(lake, "pit_session", None)
    inner = getattr(session, "lake", None) if session is not None else None
    return inner if inner is not None else lake


def _cache(lake: Any, bar_caches: LakeBarCaches | None) -> Any:
    # not ``bar_caches or ...``: an empty LakeBarCaches is falsy (__len__),
    # and a fresh one per call reloads every series from the lake
    return (bar_caches if bar_caches is not None else LakeBarCaches()).for_lake(lake)


def _fresh_closes(cache: Any, ticker: str, cutoff: datetime, n: int) -> np.ndarray | None:
    """The last ``n`` daily closes complete at ``cutoff``, or ``None`` when
    the series is stale or has fewer than ``n``."""
    if not is_fresh(cache, ticker, cutoff):
        return None
    closes = np.asarray(cache.last_n_closes(ticker, Interval.DAY_1, cutoff, n), dtype=float)
    if len(closes) < n or not np.all(np.isfinite(closes)):
        return None
    return closes


# ---- market regime ---------------------------------------------------------------


@dataclass(frozen=True)
class Regime:
    """The market regime and the risk multipliers it sets for new entries."""

    name: RegimeName
    breakout_mult: float
    rebound_mult: float
    breadth: float | None
    index_above_200: bool | None
    vix: float | None


def _index_above(cache: Any, index: str, cutoff: datetime) -> bool | None:
    closes = _fresh_closes(cache, index, cutoff, INDEX_SMA)
    if closes is None:
        _warn_once("index_unavailable", index=index)
        return None
    return bool(closes[-1] > closes.mean())


def _breadth(cache: Any, universe: Sequence[str], cutoff: datetime) -> float | None:
    """Share of ``universe`` closing above its 50 day EMA, over the names
    with enough fresh bars; ``None`` when none has."""
    closes: list[np.ndarray] = []
    for ticker in dict.fromkeys(universe):
        if not is_fresh(cache, ticker, cutoff):
            continue
        values = np.asarray(
            cache.last_n_closes(ticker, Interval.DAY_1, cutoff, _BREADTH_BARS), dtype=float
        )
        if len(values) >= _BREADTH_MIN_BARS:
            closes.append(values)
    above = counted = 0
    for values, avg in zip(closes, _ema_last(closes, BREADTH_EMA).tolist(), strict=True):
        last = float(values[-1])
        if not (np.isfinite(last) and np.isfinite(avg)):
            continue
        counted += 1
        above += int(last > avg)
    if counted == 0:
        _warn_once("breadth_unavailable", names=len(universe))
        return None
    return above / counted


def _ema_last(series: Sequence[np.ndarray], span: int) -> np.ndarray:
    """The last value of ``pd.Series(s).ewm(span=span, adjust=False).mean()``
    for each of ``series``, bit for bit, run on all of them at once: the
    same steps as pandas' EWM (``alpha = 1 / (1 + com)``, a missing value
    ages the weight, a value equal to the average keeps it), one numpy
    operation per bar for every name instead of one pandas call per name.
    Shorter series are padded in front with NaN, which pandas treats as
    the series starting later."""
    if not series:
        return np.array([], dtype=float)
    width = max(len(s) for s in series)
    rows = np.full((len(series), width), np.nan)
    for r, values in enumerate(series):
        if len(values):
            rows[r, width - len(values) :] = values
    alpha = 1.0 / (1.0 + (span - 1) / 2.0)
    old_factor = 1.0 - alpha
    weighted = rows[:, 0].copy()
    old = np.ones(len(series))
    with np.errstate(invalid="ignore"):
        for i in range(1, width):
            cur = rows[:, i]
            seen = cur == cur
            have = weighted == weighted
            old = np.where(have, old * old_factor, old)
            moved = have & seen & (weighted != cur)
            blended = np.where(moved, (old * weighted + alpha * cur) / (old + alpha), weighted)
            old = np.where(have & seen, 1.0, old)
            weighted = np.where(~have & seen, cur, blended)
    return weighted


def _vix(cache: Any, vix_ticker: str, cutoff: datetime) -> float | None:
    closes = _fresh_closes(cache, vix_ticker, cutoff, 1)
    if closes is None:
        _warn_once("vix_unavailable", vix=vix_ticker)
        return None
    return float(closes[-1])


def _classify(
    index_above: bool | None,
    index_used: bool,
    breadth: float | None,
    breadth_low: float,
    breadth_high: float,
) -> RegimeName:
    if breadth is None or (index_used and index_above is None):
        return "mixed"
    up = index_above is not False  # no index input: breadth decides alone
    down = index_above is not True
    if up and breadth >= breadth_high:
        return "uptrend"
    if down and breadth < breadth_low:
        return "correction"
    return "mixed"


def market_regime(
    lake: Any,
    as_of: Any,
    universe: Sequence[str],
    *,
    index_ticker: str = "SPY.US",
    vix_ticker: str = "VIX.INDX",
    breadth_low: float = 0.40,
    breadth_high: float = 0.60,
    vix_stress: float = 30.0,
    bar_caches: LakeBarCaches | None = None,
) -> Regime:
    """The regime at a decision on ``as_of`` (spec table):

    - ``uptrend``: index above its 200 day SMA and breadth at least
      ``breadth_high``, full risk for every setup;
    - ``correction``: index below it and breadth under ``breadth_low``, no
      new breakouts and half risk for rebounds;
    - ``mixed``: anything else, half risk for breakouts, full for rebounds.

    A VIX close above ``vix_stress`` halves both multipliers. A missing or
    stale index, or no breadth, means ``mixed``. An empty ``index_ticker``
    leaves the regime to breadth alone; an empty ``vix_ticker`` skips the
    VIX check."""
    breadth: float | None = None
    index_above: bool | None = None
    vix: float | None = None
    try:
        _, cutoff = session_cutoff(as_of)
        cache = _cache(lake, bar_caches)
        if index_ticker:
            index_above = _index_above(cache, index_ticker, cutoff)
        breadth = _breadth(cache, universe, cutoff)
        if vix_ticker:
            vix = _vix(cache, vix_ticker, cutoff)
    except Exception as exc:  # a lake without bars or readers
        _warn_once("regime_failed", error=str(exc))
    name = _classify(index_above, bool(index_ticker), breadth, breadth_low, breadth_high)
    breakout, rebound = _MULTIPLIERS[name]
    if vix is not None and vix > vix_stress:
        breakout, rebound = breakout * 0.5, rebound * 0.5
    return Regime(
        name=name,
        breakout_mult=breakout,
        rebound_mult=rebound,
        breadth=breadth,
        index_above_200=index_above,
        vix=vix,
    )


# ---- sectors -----------------------------------------------------------------------


def sector_leaders(
    lake: Any,
    as_of: Any,
    *,
    top: int = 3,
    lookback: int = 5,
    bar_caches: LakeBarCaches | None = None,
) -> set[str]:
    """The sector names whose SPDR ETF had the best close-to-close return
    over the last ``lookback`` completed sessions, the ``top`` funds. Empty
    when no more than ``top`` funds have fresh data (a ranking of too few
    funds would favour every sector)."""
    try:
        _, cutoff = session_cutoff(as_of)
        cache = _cache(lake, bar_caches)
        returns: dict[str, float] = {}
        for etf in _ETFS:
            closes = _fresh_closes(cache, etf, cutoff, lookback + 1)
            if closes is not None and closes[0] > 0:
                returns[etf] = float(closes[-1] / closes[0] - 1.0)
    except Exception as exc:
        _warn_once("sector_leaders_failed", error=str(exc))
        return set()
    if len(returns) <= top:
        _warn_once("sector_etfs_unavailable", funds=len(returns))
        return set()
    best = set(sorted(returns, key=lambda e: (-returns[e], e))[:top])
    return {name for name, etf in SECTOR_ETFS.items() if etf in best}


def _label(sector: Any, gic_sector: Any) -> str | None:
    for value in (sector, gic_sector):
        if isinstance(value, str) and value:
            return value
    return None


def _session_read(view: Any, key: tuple[Any, ...], load: Callable[[], Any]) -> Any:
    """``load()`` once per run behind a point-in-time view (its session's
    ``cached``: one backtest or tick sees the lake as first read), on every
    call for a raw lake. The sector tables are profile data with no
    decision stamp, so a backtest that asks on every bar reads them once."""
    session = getattr(view, "pit_session", None)
    cached = getattr(session, "cached", None)
    return cached(key, load) if callable(cached) else load()


#: One name's sector versions: the days first seen, oldest first, and labels.
_History = tuple[np.ndarray, list[str | None]]


def _sector_histories(lake: Any, names: list[str]) -> dict[str, _History] | None:
    """Each name's sector versions, ``None`` when the lake has none to read."""
    reader = getattr(lake, "instrument_sector_versions", None)
    if not callable(reader):
        return None
    try:
        rows = pd.DataFrame(reader(names))
    except Exception as exc:  # a lake from before migration 022
        _warn_once("sector_versions_failed", error=str(exc))
        return None
    out: dict[str, _History] = {}
    if rows.empty:
        return out
    rows = rows.assign(_day=pd.to_datetime(rows["known_at"]).dt.normalize())
    for ticker, group in rows.sort_values("_day", kind="stable").groupby("id", sort=False):
        gic = group["gic_sector"] if "gic_sector" in group else [None] * len(group)
        labels = [_label(s, g) for s, g in zip(group["sector"], gic, strict=True)]
        out[str(ticker)] = (group["_day"].to_numpy(dtype="datetime64[ns]"), labels)
    return out


def _versioned_sectors(view: Any, names: list[str], day: date) -> dict[str, str | None]:
    """The label of each name with sector versions, known on ``day``. The
    first version also counts before it was seen (the oldest label there
    is, as in :func:`stonks.factors.style.sector_labels`). The versions are
    read from the lake behind ``view``, once per run (:func:`_session_read`)."""
    histories = _session_read(
        view,
        ("swing_sector_versions", tuple(names)),
        lambda: _sector_histories(_base_lake(view), names),
    )
    if not histories:
        return {}
    stamp = np.datetime64(day, "ns")
    out: dict[str, str | None] = {}
    for ticker, (days, labels) in histories.items():
        # the last version seen by ``day`` (the latest of a day's), else the first
        at = max(int(np.searchsorted(days, stamp, side="right")) - 1, 0)
        out[ticker] = labels[at]
    return out


def ticker_sectors(lake: Any, tickers: Iterable[str], as_of: Any) -> dict[str, str]:
    """``{ticker: sector}`` known on ``as_of``: from the sector versions
    when the lake keeps them (point in time), else the static
    ``instruments`` label. ``gic_sector`` stands in when ``sector`` is
    empty. Tickers without a label are left out."""
    names = list(dict.fromkeys(str(t) for t in tickers))
    if not names:
        return {}
    day = as_datetime(as_of).date()
    versioned = _versioned_sectors(lake, names, day)
    out = {t: s for t, s in versioned.items() if s}
    rest = [t for t in names if t not in out]  # no versions, or only empty labels
    if rest:
        reader = getattr(lake, "instrument_sectors", None)
        if not callable(reader):
            _warn_once("sectors_unavailable")
            return out
        try:
            rows = _session_read(
                lake, ("swing_static_sectors", tuple(rest)), lambda: pd.DataFrame(reader(rest))
            )
        except Exception as exc:
            _warn_once("sectors_failed", error=str(exc))
            return out
        if not rows.empty:
            gic = rows["gic_sector"] if "gic_sector" in rows else [None] * len(rows)
            for ticker, sector, gic_sector in zip(rows["id"], rows["sector"], gic, strict=True):
                label = _label(sector, gic_sector)
                if label:
                    out[str(ticker)] = label
    return out


# ---- insiders ----------------------------------------------------------------------


def _reach(lake: Any, as_of: Any) -> datetime:
    """The close of the decision: nothing after it is known."""
    own = decision_reach(as_datetime(as_of), current_decision_interval())
    view = getattr(lake, "reach", None)
    return min(own, view) if isinstance(view, datetime) else own


def insider_buyers(lake: Any, tickers: Iterable[str], as_of: Any, days: int = 90) -> dict[str, int]:
    """``{ticker: distinct insiders}`` with an open-market purchase (code
    ``P``) whose Form 4 was accepted (``known_at``) in the ``days`` before
    the decision's close. A row with no acceptance time counts from the
    day after its filing date, as in the point-in-time lake. Tickers
    without buyers are left out."""
    reader = getattr(lake, "get_insider_transactions", None)
    if not callable(reader):
        _warn_once("insiders_unavailable")
        return {}
    reach = _reach(lake, as_of)
    start = pd.Timestamp(reach - timedelta(days=days))
    decision_day = pd.Timestamp(as_datetime(as_of).date())
    out: dict[str, int] = {}
    for ticker in dict.fromkeys(str(t) for t in tickers):
        try:
            rows = reader(ticker)
        except Exception as exc:
            _warn_once("insiders_failed", error=str(exc))
            return {}
        if not isinstance(rows, pd.DataFrame) or rows.empty:
            continue
        accepted = pd.Series(pd.to_datetime(rows["known_at"]), index=rows.index)
        filed = pd.Series(pd.to_datetime(rows["filing_date"]), index=rows.index)
        by_filing = filed + pd.Timedelta(days=1)
        known = accepted.where(accepted.notna(), by_filing)
        visible = (accepted.notna() & (accepted <= pd.Timestamp(reach))) | (
            accepted.isna() & (by_filing <= decision_day)
        )
        keep = (
            visible
            & (known > start)
            & (pd.Series(rows["transaction_code"], index=rows.index) == "P")
        )
        if not keep.any():
            continue
        picked = rows.loc[keep.to_numpy()]
        owners = {
            str(cik) if isinstance(cik, str) and cik else f"name:{name}"
            for cik, name in zip(picked["owner_cik"], picked["owner_name"], strict=True)
        }
        out[ticker] = len(owners)
    return out


# ---- earnings ----------------------------------------------------------------------


def earnings_soon(lake: Any, tickers: Iterable[str], as_of: Any, sessions: int = 3) -> set[str]:
    """Tickers with an earnings report between the decision and the end of
    ``as_of``'s next ``sessions`` weekdays (module doc: the report date
    comes from the schedule, never the reported numbers). Empty without a
    calendar.

    The decision follows ``as_of``'s close and fills at the next open, so
    a report on ``as_of``'s own day counts too unless it came before or
    during the session (``before_after_market`` ``before`` or ``during``,
    already in the close). A report of unknown timing on that day counts,
    the cautious reading."""
    names = list(dict.fromkeys(str(t) for t in tickers))
    if not names:
        return set()
    reader = getattr(_base_lake(lake), "get_earnings_calendar", None)
    if not callable(reader):
        _warn_once("earnings_unavailable")
        return set()
    try:
        frame = reader(names)
    except Exception as exc:
        _warn_once("earnings_failed", error=str(exc))
        return set()
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        _warn_once("earnings_empty")
        return set()
    day = np.datetime64(as_datetime(as_of).date(), "D")
    last = np.busday_offset(day, sessions, roll="backward")
    reports = pd.to_datetime(frame["report_date"], errors="coerce")
    timing = (
        frame["before_after_market"].astype(object)
        if "before_after_market" in frame
        else pd.Series([None] * len(frame), index=frame.index, dtype=object)
    )
    priced = timing.isin(["before", "during"])
    today = (reports == pd.Timestamp(day)) & ~priced
    after = today | ((reports > pd.Timestamp(day)) & (reports <= pd.Timestamp(last)))
    wanted = set(names)
    return {str(t) for t in frame.loc[after.to_numpy(), "ticker"] if str(t) in wanted}


# ---- data tickers ------------------------------------------------------------------


def context_tickers(index_ticker: str, vix_ticker: str) -> tuple[str, ...]:
    """The index, the VIX and the 11 sector ETFs (empty names left out),
    for the strategy's ``data_tickers``."""
    return tuple(dict.fromkeys(t for t in (index_ticker, vix_ticker, *_ETFS) if t))


# ---- playbook context (design section 6.2) -----------------------------------------------
#
# The playbook engine's context lives in the ``_swing_*`` modules next to this
# one. Each declares its parameters and their classic values; these collect
# them. The imports are local: those modules import this one.


def _context_modules() -> tuple[Any, ...]:
    from stonks.strategies.examples import (
        _swing_events,
        _swing_evidence,
        _swing_fundamentals,
        _swing_market,
        _swing_minervini,
        _swing_ownership,
        _swing_portfolio,
        _swing_rank,
        _swing_sectors,
        _swing_sizing,
        _swing_strength,
        _swing_universe,
    )

    return (
        (_swing_market.market_params, _swing_market.market_classic_values),
        (_swing_sectors.sector_params, _swing_sectors.sector_classic_values),
        (_swing_strength.strength_params, _swing_strength.strength_classic_values),
        (_swing_universe.universe_params, _swing_universe.universe_classic_values),
        (_swing_fundamentals.fundamentals_params, _swing_fundamentals.fundamentals_classic_values),
        (_swing_ownership.ownership_params, _swing_ownership.ownership_classic_values),
        (_swing_events.events_params, _swing_events.events_classic_values),
        (_swing_sizing.sizing_params, _swing_sizing.sizing_classic_values),
        (_swing_portfolio.portfolio_params, _swing_portfolio.portfolio_classic_values),
        (_swing_rank.rank_params, _swing_rank.rank_classic_values),
        (_swing_evidence.evidence_params, _swing_evidence.evidence_classic_values),
        (_swing_minervini.minervini_params, _swing_minervini.minervini_classic_values),
    )


def context_params() -> list[Any]:
    """Every playbook context parameter, module by module (none tunable)."""
    out: list[Any] = []
    for params, _classic in _context_modules():
        out.extend(params())
    return out


def context_classic_values() -> dict[str, Any]:
    """The value of every playbook context parameter that switches its rule
    off (the ``classic`` preset)."""
    out: dict[str, Any] = {}
    for _params, classic in _context_modules():
        out.update(classic())
    return out


def playbook_context_tickers(params: Mapping[str, Any]) -> tuple[str, ...]:
    """The extra series the playbook context reads: RSP and QQQ for the
    exposure layer, TLT, UUP, HYG and GLD for the cross-market evidence."""
    from stonks.strategies.examples._swing_market import CROSS_MARKET, NASDAQ_TICKER, WIDTH_TICKER

    out: list[str] = []
    if bool(params.get("regime_layer", True)):
        out += [WIDTH_TICKER, NASDAQ_TICKER]
        if bool(params.get("cross_market", True)):
            out += list(CROSS_MARKET)
    return tuple(dict.fromkeys(out))
