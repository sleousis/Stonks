"""Shared data plumbing of the ``investments_swing`` context modules
(docs/strategies/investments-swing.md, design section 6.2).

Every reader here is point in time (P12) and fails soft:

- :func:`warn_once`: one log line per event and process, so a missing
  table does not log on every bar of a backtest.
- :func:`base_lake`: the lake behind a point-in-time view, for the static
  profile and the announced schedules the view does not serve. Callers
  filter those reads by the decision themselves.
- :func:`reach`: the close of the decision; nothing after it is known.
- :func:`daily_bars`: the completed daily bars of one ticker at the
  decision, from the shared :class:`LakeBarCaches` (the cache never shows a
  bar after the decision).
- :func:`closes_matrix`: the last ``n`` closes of many tickers in one
  array, tail aligned, for breadth and the sector proxy.
- :func:`align`: a series' closes on another series' stamps.
- :class:`Spec`: a module's parameters, their defaults and classic values.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np

from stonks.core.interval import Interval, decision_reach
from stonks.core.params import ParameterSpec
from stonks.core.timeutil import as_datetime
from stonks.logging import get_logger
from stonks.strategies._common import LakeBarCaches, current_decision_interval
from stonks.strategies.examples._cross_section import MAX_STALENESS_DAYS
from stonks.strategies.examples._swing_types import Bars

__all__ = [
    "Spec",
    "align",
    "bar_cache",
    "base_lake",
    "closes_matrix",
    "daily_bars",
    "decision_day",
    "finite",
    "reach",
    "warn_once",
]

_log = get_logger("stonks.strategies.swing_playbook")
_logged: set[str] = set()

_COLUMNS = ("open", "high", "low", "close", "volume")


def warn_once(event: str, **fields: Any) -> None:
    """Log ``event`` once per process."""
    if event in _logged:
        return
    _logged.add(event)
    _log.warning(f"swing_playbook.{event}", **fields)


def base_lake(lake: Any) -> Any:
    """The lake behind a point-in-time view, or ``lake`` itself."""
    session = getattr(lake, "pit_session", None)
    inner = getattr(session, "lake", None) if session is not None else None
    return inner if inner is not None else lake


def decision_day(as_of: Any) -> date:
    return as_datetime(as_of).date()


def reach(lake: Any, as_of: Any) -> datetime:
    """The close of the decision on ``as_of``. A point-in-time view's own
    reach bounds it too."""
    own = decision_reach(as_datetime(as_of), current_decision_interval())
    view = getattr(lake, "reach", None)
    return min(own, view) if isinstance(view, datetime) else own


def bar_cache(lake: Any, bar_caches: LakeBarCaches | None) -> Any:
    # not ``bar_caches or ...``: an empty LakeBarCaches is falsy (__len__)
    return (bar_caches if bar_caches is not None else LakeBarCaches()).for_lake(lake)


def finite(*values: Any) -> bool:
    return all(isinstance(v, int | float) and math.isfinite(float(v)) for v in values)


def _fresh(stamps: np.ndarray, as_of: Any, fresh_days: int) -> bool:
    if len(stamps) == 0:
        return False
    last = np.datetime64(stamps[-1], "D").astype(object)
    return decision_day(as_of) - last <= timedelta(days=fresh_days + 1)


def daily_bars(
    cache: Any, ticker: str, as_of: Any, n: int, *, fresh_days: int = MAX_STALENESS_DAYS
) -> Bars | None:
    """The last ``n`` completed daily bars of ``ticker`` at a decision on
    ``as_of`` (fewer when the history is shorter), or ``None`` when there
    is none or the last bar is older than ``fresh_days``."""
    if not ticker or n <= 0:
        return None
    try:
        stamps, cols = cache.last_n_arrays(ticker, Interval.DAY_1, as_datetime(as_of), n, _COLUMNS)
    except Exception as exc:
        warn_once("bars_failed", ticker=ticker, error=str(exc))
        return None
    if not _fresh(stamps, as_of, fresh_days):
        return None
    return Bars(
        stamps=np.asarray(stamps).astype("datetime64[ns]"),
        open=cols["open"],
        high=cols["high"],
        low=cols["low"],
        close=cols["close"],
        volume=np.nan_to_num(cols["volume"], nan=0.0),
    )


@dataclass(frozen=True)
class Matrix:
    """Closes of many names, tail aligned: row ``r`` is ``names[r]``, the
    last column the latest completed session. Shorter histories are padded
    in front with NaN."""

    names: tuple[str, ...]
    closes: np.ndarray  # names x n
    volumes: np.ndarray | None = None


def closes_matrix(
    cache: Any,
    tickers: Sequence[str],
    as_of: Any,
    n: int,
    *,
    min_bars: int = 1,
    with_volume: bool = False,
    fresh_days: int = MAX_STALENESS_DAYS,
) -> Matrix:
    """The last ``n`` closes of every fresh ticker with at least
    ``min_bars`` of them. Tail alignment assumes the names share a session
    calendar (one market), as the classic breadth does."""
    names: list[str] = []
    rows: list[np.ndarray] = []
    vols: list[np.ndarray] = []
    cols = ("close", "volume") if with_volume else ("close",)
    at = as_datetime(as_of)
    for t in dict.fromkeys(tickers):
        try:
            stamps, got = cache.last_n_arrays(t, Interval.DAY_1, at, n, cols)
        except Exception as exc:
            warn_once("matrix_failed", ticker=t, error=str(exc))
            continue
        if len(stamps) < max(min_bars, 1) or not _fresh(stamps, as_of, fresh_days):
            continue
        names.append(t)
        rows.append(got["close"])
        if with_volume:
            vols.append(got["volume"])
    out = np.full((len(names), n), np.nan)
    vout = np.full((len(names), n), np.nan) if with_volume else None
    for r, values in enumerate(rows):
        out[r, n - len(values) :] = values
        if vout is not None:
            vout[r, n - len(vols[r]) :] = vols[r]
    return Matrix(names=tuple(names), closes=out, volumes=vout)


def align(source: Bars | None, stamps: np.ndarray) -> np.ndarray:
    """``source``'s closes on the days of ``stamps`` (NaN where ``source``
    has no bar that day). Matching is by calendar day."""
    out = np.full(len(stamps), np.nan)
    if source is None or len(source) == 0 or len(stamps) == 0:
        return out
    src_days = np.asarray(source.stamps).astype("datetime64[D]")
    days = np.asarray(stamps).astype("datetime64[D]")
    pos = np.searchsorted(src_days, days)
    ok = pos < len(src_days)
    hit = np.zeros(len(days), dtype=bool)
    hit[ok] = src_days[pos[ok]] == days[ok]
    out[hit] = source.close[pos[hit]]
    return out


class Spec:
    """A module's parameters (none is lab tunable: design section 3.5): the
    list for ``parameter_spec()``, the playbook defaults, the classic
    values that switch each rule off, and :meth:`get`, which reads a value
    from ``params`` or falls back to the playbook default."""

    def __init__(self, *specs: tuple[str, str, Any, Any, Any, str]) -> None:
        self.specs = [
            ParameterSpec(name, kind, default, bounds, False, desc)  # type: ignore[arg-type]
            for name, kind, default, _classic, bounds, desc in specs
        ]
        self.defaults = {s.name: s.default for s in self.specs}
        self.classic = {name: classic for name, _k, _d, classic, _b, _desc in specs}

    def get(self, params: Mapping[str, Any] | None, name: str) -> Any:
        if params is not None and name in params and params[name] is not None:
            return params[name]
        return self.defaults[name]

    def list(self) -> list[ParameterSpec]:
        return list(self.specs)

    def classic_values(self) -> dict[str, Any]:
        return dict(self.classic)
