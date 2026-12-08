"""The indicator bank of the playbook engine (R-935-1, R-1088-1, R-1878-1,
R-4128-6). KDJ (9, 3, 3) for the rebound gate and the high-zone review
flag (R-1082-1, R-1089-1: its readings go to the evidence), the EMA set
8, 21, 50, 200 (R-3224-1), HV6 over HV100 (R-987-1) and the Ichimoku
lens (R-3194-1) as optional evidence.

:func:`build_banks` computes the indicators the active setups and exits
need for many windows at once: one pass per window length, every
indicator on a ``(bars, names)`` frame. Every step runs per column (pandas
rolling and EWM work column by column, the KDJ recursion runs the same
float steps on each column), so column ``k`` equals the one-window result
bit for bit, and a name's values never depend on the names computed with
it. A name asked for later is computed on its own window by the same
function on a one-column frame, so a bank always answers.

The names that the classic engine also computes (``vmean``, ``hh``,
``ll``, ``hhi``, ``atr``, ``bb_mid:20``, ``ema``, ``kdj_*``) use the
classic engine's exact operations, so the playbook engine at classic
values sees the same numbers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any

import numpy as np
import pandas as pd
from pandas.api.indexers import BaseIndexer

from stonks.features import swing_patterns as sp
from stonks.strategies.examples._swing_types import Bars

__all__ = [
    "Bank",
    "build_banks",
    "kdj_columns",
    "long_emas",
    "rolling_columns",
    "warm_up_bars",
]

_KDJ = (9, 3, 3)
_ROLLING = ("mean", "max", "min", "std")


class _ColumnWindows(BaseIndexer):
    """Fixed windows that never cross a column of a flattened frame."""

    def __init__(self, start: np.ndarray, end: np.ndarray) -> None:
        super().__init__()
        self._start, self._end = start, end

    def get_window_bounds(
        self,
        num_values: int = 0,
        min_periods: int | None = None,
        center: bool | None = None,
        closed: str | None = None,
        step: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        return self._start, self._end


@lru_cache(maxsize=64)
def _column_windows(rows: int, cols: int, n: int) -> _ColumnWindows:
    i = np.arange(rows, dtype=np.int64)
    offset = (np.arange(cols, dtype=np.int64) * rows)[:, None]
    start = (np.maximum(i - n + 1, 0)[None, :] + offset).ravel()
    end = ((i + 1)[None, :] + offset).ravel()
    return _ColumnWindows(start, end)


def rolling_columns(values: np.ndarray, n: int, how: str) -> np.ndarray:
    """``pd.DataFrame(values).rolling(n).<how>()`` (``std`` with ``ddof=0``)
    in one pass over every column. pandas rolls a frame column by column,
    and that per-column overhead was most of the bank's time; here the
    columns are laid end to end and each window stops at its column's
    first bar. pandas restarts its running sums whenever a window shares
    no bar with the one before, which is the case at every column start,
    so each column equals its own rolling bit for bit (checked by a test)."""
    if how not in _ROLLING:
        raise ValueError(f"unknown rolling {how!r}")
    rows, cols = values.shape
    if rows == 0 or cols == 0:
        return np.full(values.shape, np.nan)
    flat = pd.Series(np.ascontiguousarray(values.T, dtype=float).ravel())
    roll = flat.rolling(_column_windows(rows, cols, n), min_periods=n)
    out = roll.std(ddof=0) if how == "std" else getattr(roll, how)()
    return out.to_numpy(dtype=float).reshape(cols, rows).T


def _shift1(values: np.ndarray) -> np.ndarray:
    """``DataFrame.shift(1)`` of a float array."""
    out = np.empty(values.shape)
    out[:1] = np.nan
    out[1:] = values[:-1]
    return out


def kdj_columns(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int, m1: int = 3, m2: int = 3
) -> tuple[np.ndarray, np.ndarray]:
    """K and D of ``features.swing.kdj_arrays`` on every column at once,
    the same steps as the classic engine's ``_kdj_columns``. The recursion
    writes each row in place (no temporaries) and skips the hold step on
    rows where every column moves: the same float operations in the same
    order, a third of the calls."""
    hh = rolling_columns(np.asarray(high, dtype=float), n, "max")
    ll = rolling_columns(np.asarray(low, dtype=float), n, "min")
    with np.errstate(invalid="ignore", divide="ignore"):
        valid = ~(np.isnan(hh) | np.isnan(ll) | np.isnan(close))
        span = hh - ll
        moves = valid & (span > 0)
        rsv_part = (close - ll) / span * 100.0 / m1
    k_keep, d_keep = 1 - 1 / m1, 1 - 1 / m2
    k_out = np.empty(close.shape)
    d_out = np.empty(close.shape)
    k_prev = np.full(close.shape[1], 50.0)
    d_prev = np.full(close.shape[1], 50.0)
    k_part = np.empty(close.shape[1])
    hold: np.ndarray = ~moves
    every = [bool(x) for x in np.all(moves, axis=1)]
    with np.errstate(invalid="ignore", over="ignore"):
        for i in range(close.shape[0]):
            k_row, d_row = k_out[i], d_out[i]
            np.multiply(k_prev, k_keep, out=k_row)
            k_row += rsv_part[i]
            if not every[i]:
                np.copyto(k_row, k_prev, where=hold[i])
            np.multiply(d_prev, d_keep, out=d_row)
            np.divide(k_row, m2, out=k_part)
            d_row += k_part
            if not every[i]:
                np.copyto(d_row, d_prev, where=hold[i])
            k_prev, d_prev = k_row, d_row
    k_out[~valid] = np.nan
    d_out[~valid] = np.nan
    return k_out, d_out


class _Frames:
    """The bars of several equal-length windows as ``(bars, names)``
    arrays, with lazily derived frames."""

    def __init__(self, windows: Sequence[Bars]) -> None:
        self.windows = windows
        self.o = np.column_stack([w.open for w in windows]).astype(float)
        self.h = np.column_stack([w.high for w in windows]).astype(float)
        self.lo = np.column_stack([w.low for w in windows]).astype(float)
        self.c = np.column_stack([w.close for w in windows]).astype(float)
        self.v = np.column_stack([w.volume for w in windows]).astype(float)
        self._cache: dict[str, Any] = {}

    def df(self, name: str) -> pd.DataFrame:
        if name not in self._cache:
            self._cache[name] = pd.DataFrame(getattr(self, name))
        return self._cache[name]

    def roll(self, name: str, n: int, how: str, *, shift: bool = False) -> np.ndarray:
        """``rolling_columns`` of frame ``name`` (shifted one bar back
        first with ``shift``), once per frame."""
        key = f"roll:{name}:{n}:{how}:{shift}"
        if key not in self._cache:
            values = self.true_range() if name == "tr" else getattr(self, name)
            self._cache[key] = rolling_columns(_shift1(values) if shift else values, n, how)
        return self._cache[key]

    def true_range(self) -> np.ndarray:
        if "tr" not in self._cache:
            prev_close = self.df("c").shift(1).to_numpy()
            h, lo = self.h, self.lo
            self._cache["tr"] = np.stack(
                [h - lo, np.abs(h - prev_close), np.abs(lo - prev_close)], axis=0
            ).max(axis=0)
        return self._cache["tr"]

    def kdj(self) -> tuple[np.ndarray, np.ndarray]:
        if "kdj" not in self._cache:
            self._cache["kdj"] = kdj_columns(self.h, self.lo, self.c, _KDJ[0], _KDJ[1], _KDJ[2])
        return self._cache["kdj"]

    def per_column(self, fn: Callable[[int], np.ndarray]) -> np.ndarray:
        return np.column_stack([fn(k) for k in range(self.c.shape[1])])


def _arr(x: Any) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _arg(name: str) -> int:
    return int(name.split(":", 1)[1])


def _compute(name: str, f: _Frames) -> np.ndarray:
    """The ``(bars, names)`` array of indicator ``name``."""
    head = name.split(":", 1)[0]
    # the rolling windows: pandas' operations in one pass over the columns
    # (``rolling_columns``); shared arrays, the callers copy each column out
    if head == "vmean":
        return f.roll("v", _arg(name), "mean", shift=True)
    if head == "hh":
        return f.roll("h", _arg(name), "max", shift=True)
    if head == "ll":
        return f.roll("lo", _arg(name), "min", shift=True)
    if head == "hhi":
        return f.roll("h", _arg(name), "max")
    if head == "lli":
        return f.roll("lo", _arg(name), "min")
    if head == "hci":
        return f.roll("c", _arg(name), "max")
    if head == "atr":
        return f.roll("tr", _arg(name), "mean")
    if head == "ema":
        return _arr(f.df("c").ewm(span=_arg(name), adjust=False).mean())
    if head in ("sma", "bb_mid"):
        return f.roll("c", _arg(name), "mean")
    if head in ("bb_low", "bb_up"):
        n = _arg(name)
        mid, std = f.roll("c", n, "mean"), f.roll("c", n, "std")
        return mid - 2.0 * std if head == "bb_low" else mid + 2.0 * std
    if head == "kdj_k":
        return f.kdj()[0]
    if head == "kdj_d":
        return f.kdj()[1]
    if head == "kdj_j":
        k_line, d_line = f.kdj()
        return 3 * k_line - 2 * d_line
    if head == "rsi":
        return f.per_column(lambda k: sp.rsi_wilder(f.c[:, k], _arg(name)))
    if head == "macd_hist":
        return f.per_column(lambda k: sp.macd_hist(f.c[:, k]))
    if head == "impulse":
        return f.per_column(lambda k: sp.elder_impulse(f.c[:, k]))
    if head == "weekly_impulse":

        def weekly(k: int) -> np.ndarray:
            w = f.windows[k]
            bars, done = sp.weekly_bars(w.stamps, w.open, w.high, w.low, w.close, w.volume)
            return sp.weekly_to_daily(sp.elder_impulse(bars["close"]), done)

        return f.per_column(weekly)
    if head == "obv":
        sign = np.sign(f.df("c").diff().to_numpy(dtype=float))
        return np.nancumsum(np.nan_to_num(sign) * f.v, axis=0)
    if head == "clv":
        return sp.close_location(f.h, f.lo, f.c)
    if head == "range":
        return f.h - f.lo
    if head == "nr":
        return f.per_column(lambda k: sp.narrow_range(f.h[:, k], f.lo[:, k], _arg(name))).astype(
            float
        )
    if head in ("swing_high", "swing_low"):
        pos = 0 if head == "swing_high" else 1
        return f.per_column(lambda k: sp.swing_pivots(f.h[:, k], f.lo[:, k], _arg(name))[pos])
    if head in ("stoch_k", "stoch_d"):
        pos = 0 if head == "stoch_k" else 1
        return f.per_column(lambda k: sp.stochastic(f.h[:, k], f.lo[:, k], f.c[:, k])[pos])
    if head == "fi":
        return f.per_column(lambda k: sp.force_index(f.c[:, k], f.v[:, k], _arg(name)))
    if head == "hv_ratio":
        return f.per_column(lambda k: sp.hv_ratio(f.c[:, k]))
    if head == "ichimoku_bull":
        return f.per_column(
            lambda k: sp.ichimoku(f.h[:, k], f.lo[:, k], f.c[:, k])["bull"].astype(float)
        )
    if head == "er":
        return f.per_column(lambda k: sp.efficiency_ratio(f.c[:, k], _arg(name)))
    raise KeyError(f"unknown indicator {name!r}")


class Bank:
    """The indicator series of one window (an :class:`IndicatorBank`)."""

    __slots__ = ("_bars", "_values")

    def __init__(self, bars: Bars, values: Mapping[str, np.ndarray] | None = None) -> None:
        self._bars = bars
        self._values: dict[str, np.ndarray] = dict(values or {})

    def get(self, name: str) -> np.ndarray:
        got = self._values.get(name)
        if got is None:
            got = self._values[name] = _compute(name, _Frames([self._bars]))[:, 0].copy()
        return got

    def names(self) -> Iterable[str]:
        return self._values.keys()

    def put(self, name: str, values: np.ndarray) -> None:
        """Replace ``name`` with ``values`` (the window's length)."""
        if len(values) != len(self._bars):
            raise ValueError(f"{name}: {len(values)} values for {len(self._bars)} bars")
        self._values[name] = values


def long_emas(
    histories: Sequence[np.ndarray], span: int, lengths: Sequence[int]
) -> list[np.ndarray]:
    """The ``span`` EMA (``adjust=False``) of each close history, cut to its
    last ``lengths[k]`` values. A history reaches ``warm_up_bars(span)``
    bars further back than the window, so the seed's weight at the window's
    first bar is under 0.04%: the value no longer depends on where the
    window starts (design C8)."""
    out: list[np.ndarray | None] = [None] * len(histories)
    groups: dict[int, list[int]] = {}
    for k, h in enumerate(histories):
        groups.setdefault(len(h), []).append(k)
    for keys in groups.values():
        frame = pd.DataFrame(np.column_stack([histories[k] for k in keys]).astype(float))
        ema = frame.ewm(span=span, adjust=False).mean().to_numpy(dtype=float)
        for col, k in enumerate(keys):
            out[k] = ema[-lengths[k] :, col].copy()
    return [e for e in out if e is not None]


def warm_up_bars(span: int) -> int:
    """Extra closes a long EMA reads before its window (4 spans)."""
    return 4 * int(span)


def build_banks(
    windows: Sequence[Bars], needs: frozenset[str], params: Mapping[str, Any] | None = None
) -> list[Bank]:
    """One bank per window, ``needs`` computed in one batched pass per
    window length (``params`` is accepted for the contract; the names
    carry their own lengths)."""
    del params
    out: list[Bank | None] = [None] * len(windows)
    groups: dict[int, list[int]] = {}
    for k, w in enumerate(windows):
        groups.setdefault(len(w), []).append(k)
    for keys in groups.values():
        frames = _Frames([windows[k] for k in keys])
        values = {name: _compute(name, frames) for name in sorted(needs)}
        for col, k in enumerate(keys):
            out[k] = Bank(windows[k], {n: v[:, col].copy() for n, v in values.items()})
    return [b for b in out if b is not None]
