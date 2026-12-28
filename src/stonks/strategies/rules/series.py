"""Whole-series forms of the Measure and condition blocks (REQ-FLOW-LIVE-13).

A backtest and the trading run work a rule out one bar at a time: they read
the last ``window`` bars before the decision, adjusted as of that bar, and
take the last value of each indicator (:func:`stonks.strategies.rules.
interpreter.snapshot`). Recursive indicators (EMA, RSI, KAMA) remember where
their window starts, so the same indicator over the whole history gives
other numbers (a rough shortcut put RSI up to 2.19 points away).

Block values need every bar at once, in milliseconds. So this module builds
every window side by side, one window per column, and works all the columns
out together with the additions and divisions pandas does for a single
series, in the same order, so the value of every bar is the value the
backtest sees, bit for bit. ``tests/unit/test_rule_series.py``
proves it for every Measure block at every bar, with splits, gaps and
missing values, and a block without a whole-series form fails that test.

Windows shorter than ``window`` (the first bars of a name's history) are
padded at the top with NaN, which every form here skips, so they too give
the value of the short window the backtest reads.

Company figures read the company's reports, not only its bars: their form is
:mod:`stonks.strategies.rules.company`, and :func:`measure_series` takes the
reports as ``company``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from pandas.api.indexers import BaseIndexer

from stonks.core.corporate_actions import CorporateAction
from stonks.features.indicators import efficiency_ratio
from stonks.features.price_adjustment import PRICE_COLUMNS, SeriesAdjustment
from stonks.strategies.rules.company import CompanyFigures
from stonks.strategies.rules.formula import formula_values
from stonks.strategies.rules.indicators import (
    indicator_columns,
    needs_frame,
    required_bars,
    whole_value,
)
from stonks.strategies.rules.interpreter import read_indicators, used_indicators, window_size
from stonks.strategies.rules.longer import period_ids
from stonks.strategies.rules.score import ScoreHow, aligned, score_panel
from stonks.strategies.rules.spec import (
    AllCondition,
    AnyCondition,
    AtrIndicator,
    CloseIndicator,
    CompareCondition,
    ConstantOperand,
    DonchianHighIndicator,
    DonchianLowIndicator,
    EfficiencyRatioIndicator,
    EmaIndicator,
    FundamentalIndicator,
    KamaIndicator,
    NotCondition,
    RocIndicator,
    RsiIndicator,
    RuleSpec,
    ScoreIndicator,
    SmaIndicator,
    VolumeIndicator,
    ZScoreIndicator,
)

#: Cells (window length x windows) worked out in one call, so a long window
#: over many bars never holds more than a few tens of megabytes.
MAX_CELLS = 1_000_000

_COLUMNS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class NameBars:
    """One name's whole bar history, oldest first, raw, with the factors
    that adjust it (built exactly like the backtest's bar cache builds them)."""

    ticker: str
    timestamps: np.ndarray
    raw: Mapping[str, np.ndarray]
    adjustment: SeriesAdjustment

    @classmethod
    def of(
        cls, ticker: str, frame: pd.DataFrame, events: Sequence[CorporateAction] = ()
    ) -> NameBars:
        frame = frame.reset_index(drop=True)
        adjustment = SeriesAdjustment.build(frame, tuple(events))
        raw = {c: frame[c].to_numpy(dtype=float) for c in _COLUMNS if c in frame.columns}
        stamps = pd.to_datetime(frame["timestamp"]).to_numpy(dtype="datetime64[us]")
        return cls(ticker, stamps, raw, adjustment)

    @classmethod
    def of_parts(cls, ticker: str, frame: pd.DataFrame, adjustment: SeriesAdjustment) -> NameBars:
        """From a frame and the factors already built for it (a bar cache's)."""
        raw = {c: frame[c].to_numpy(dtype=float) for c in _COLUMNS if c in frame.columns}
        if frame.empty:
            stamps = np.array([], dtype="datetime64[us]")
        else:
            stamps = pd.to_datetime(frame["timestamp"]).to_numpy(dtype="datetime64[us]")
        return cls(ticker, stamps, raw, adjustment)

    def __len__(self) -> int:
        return len(self.timestamps)

    def upto(self, end: int) -> NameBars:
        """The first ``end`` bars, with the factors of the whole history cut
        the same way, as the bar cache cuts them at a decision."""
        if end >= len(self):
            return self
        adjustment = self.adjustment
        cut = type(adjustment)(
            price=None if adjustment.price is None else adjustment.price[:end],
            volume=None if adjustment.volume is None else adjustment.volume[:end],
        )
        return NameBars(
            self.ticker,
            self.timestamps[:end],
            {k: v[:end] for k, v in self.raw.items()},
            cut,
        )

    def count_upto(self, day: str) -> int:
        """How many bars fall on or before the ISO ``day``, or start by it
        when it names a time: one candle of a day of many."""
        if len(day) > 10:
            stamp = np.datetime64(day, "us")
            return int(np.searchsorted(self.timestamps, stamp, side="right"))
        cutoff = np.datetime64(day[:10], "D") + np.timedelta64(1, "D")
        return int(np.searchsorted(self.timestamps, cutoff.astype("datetime64[us]"), side="left"))

    def windows(self, column: str, window: int, start: int, stop: int) -> np.ndarray:
        """``(stop - start, window)``: row ``k`` is the window that ends at bar
        ``start + k``, adjusted as of that bar, NaN above the first bar."""
        raw = self.raw[column]
        pad = window - 1
        values = np.concatenate([np.full(pad, np.nan), raw])
        out = sliding_window_view(values, window)[start:stop].copy()
        factor = self._factor(column)
        if factor is not None:
            # the products of SeriesAdjustment.apply, bar for bar
            padded = np.concatenate([np.full(pad, np.nan), factor])
            scale = sliding_window_view(padded, window)[start:stop] / factor[start:stop, None]
            out = out * scale
        return out

    def _factor(self, column: str) -> np.ndarray | None:
        if column in PRICE_COLUMNS:
            return self.adjustment.price
        if column == "volume":
            return self.adjustment.volume
        return None


@dataclass(frozen=True)
class Pair:
    """The ``(previous, current)`` value of an indicator at every bar from
    ``start``, as :func:`snapshot` reads them. NaN where there is none."""

    previous: np.ndarray
    current: np.ndarray


Wide = Callable[[Any, Callable[[str], pd.DataFrame]], pd.DataFrame]


class _EndToEnd(BaseIndexer):
    """Rolling bounds over columns laid end to end, each ``height`` rows: a
    window never reaches above the top of its own column, and the running
    sums start over there."""

    height: int

    def get_window_bounds(
        self,
        num_values: int = 0,
        min_periods: int | None = None,
        center: bool | None = None,
        closed: str | None = None,
        step: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        end = np.arange(1, num_values + 1, dtype=np.int64)
        top = (end - 1) // self.height * self.height
        return np.maximum(end - self.window_size, top), end


def _rolling(
    frame: pd.DataFrame, period: int, how: Literal["mean", "std", "max", "min"]
) -> pd.DataFrame:
    """``frame.rolling(period, min_periods=period).<how>()``, the same number
    bit for bit, in one call instead of one per column: about 15 times faster
    over the hundreds of columns here (``test_rule_series.py`` compares them)."""
    rows, cols = frame.shape
    laid = pd.Series(frame.to_numpy().T.ravel())
    windows = laid.rolling(_EndToEnd(window_size=period, height=rows), min_periods=period)
    return pd.DataFrame(getattr(windows, how)().to_numpy().reshape(cols, rows).T)


def _smoothed(values: np.ndarray, period: int, *, com: float) -> np.ndarray:
    """``ewm(com=com, adjust=False, min_periods=period).mean()`` of every
    column, the same number bit for bit, one row at a time over all of them.
    A gap between two numbers goes to pandas, prices have gaps at the start
    only."""
    values = np.ascontiguousarray(values, dtype=float)
    there = ~np.isnan(values)
    if (there[:-1] & ~there[1:]).any():
        windows = pd.DataFrame(values).ewm(com=com, adjust=False, min_periods=period)
        return cast(pd.DataFrame, windows.mean()).to_numpy()
    alpha = 1.0 / (1.0 + com)
    keep = 1.0 - alpha
    out = np.empty_like(values)
    out[0] = values[0]
    fresh = np.empty(values.shape[1])
    for i in range(1, len(values)):
        before, now, at = out[i - 1], values[i], out[i]
        np.multiply(before, keep, out=at)
        np.multiply(now, alpha, out=fresh)
        np.add(at, fresh, out=at)
        np.divide(at, keep + alpha, out=at)
        np.copyto(at, before, where=before == now)  # a flat line stays flat
        np.copyto(at, now, where=~there[i - 1])  # the first number of a column
    out[np.cumsum(there, axis=0) < period] = np.nan
    return out


def _sma(ind: SmaIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    return _rolling(col(ind.source), ind.period, "mean")


def _ema(ind: EmaIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    values = col(ind.source).to_numpy()
    return pd.DataFrame(_smoothed(values, ind.period, com=(ind.period - 1) / 2))


def _rsi(ind: RsiIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    # stonks.features.library.rsi over every window at once: the gains and
    # the losses side by side, so one pass smooths both
    close = np.ascontiguousarray(col("close").to_numpy())
    rows, cols = close.shape
    moves = np.full((rows, 2 * cols), np.nan)
    delta = close[1:] - close[:-1]
    moves[1:, :cols] = np.where(delta < 0, 0.0, delta)
    moves[1:, cols:] = -np.where(delta > 0, 0.0, delta)
    alpha = 1 / ind.period
    both = _smoothed(moves, ind.period, com=(1 - alpha) / alpha)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = both[:, :cols] / both[:, cols:]
    return pd.DataFrame(100.0 - 100.0 / (1.0 + rs))


def _roc(ind: RocIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    return col("close").pct_change(periods=ind.period)


def _zscore(ind: ZScoreIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    series = col(ind.source)
    mean = _rolling(series, ind.period, "mean")
    std = _rolling(series, ind.period, "std")
    # rolling_zscore divides by std with 0 as unknown: NaN here
    return (series - mean) / std.where(std != 0)


def _atr(ind: AtrIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    high, low, close = col("high"), col("low"), col("close")
    prev = close.shift(1)
    parts = [(high - low).to_numpy(), (high - prev).abs().to_numpy(), (low - prev).abs().to_numpy()]
    # DataFrame.max(axis=1) skips NaN: so does fmax, and a max is exact
    with np.errstate(invalid="ignore"):
        true_range = np.fmax(np.fmax(parts[0], parts[1]), parts[2])
    return _rolling(pd.DataFrame(true_range), ind.period, "mean")


def _donchian_high(ind: DonchianHighIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    return _rolling(col("high"), ind.period, "max").shift(1)


def _donchian_low(ind: DonchianLowIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    return _rolling(col("low"), ind.period, "min").shift(1)


def _efficiency_ratio(
    ind: EfficiencyRatioIndicator, col: Callable[[str], pd.DataFrame]
) -> pd.DataFrame:
    return cast(pd.DataFrame, efficiency_ratio(cast(pd.Series, col("close")), ind.period))


def _kama(ind: KamaIndicator, col: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    close = col("close")
    fast_sc, slow_sc = 2.0 / (ind.fast + 1), 2.0 / (ind.slow + 1)
    er = cast(pd.DataFrame, efficiency_ratio(cast(pd.Series, close), ind.period))
    er_values = er.fillna(0.0).to_numpy()
    values = close.to_numpy()
    rows, cols = values.shape
    out = np.full((rows, cols), np.nan)
    # Each column is one window, padded at the top: kama() starts ``period``
    # bars after the window's first real bar.
    first = np.argmax(~np.isnan(values), axis=0)
    first[np.isnan(values).all(axis=0)] = rows
    begin = first + ind.period
    with np.errstate(invalid="ignore"):
        for i in range(int(begin.min(initial=rows)), rows):
            live = begin <= i
            if not live.any():
                continue
            sc = (er_values[i] * (fast_sc - slow_sc) + slow_sc) ** 2
            prev = np.where(begin < i, out[i - 1], values[i - 1])
            step = prev + sc * (values[i] - prev)
            out[i] = np.where(live, step, np.nan)
    return pd.DataFrame(out)


#: The whole-series form of every price indicator a Measure block can be.
WIDE_FORMS: dict[type, Wide] = {
    SmaIndicator: _sma,
    EmaIndicator: _ema,
    RsiIndicator: _rsi,
    RocIndicator: _roc,
    ZScoreIndicator: _zscore,
    AtrIndicator: _atr,
    DonchianHighIndicator: _donchian_high,
    DonchianLowIndicator: _donchian_low,
    EfficiencyRatioIndicator: _efficiency_ratio,
    KamaIndicator: _kama,
}

#: Read straight from the bar, no window maths.
_PLAIN: dict[type, str] = {CloseIndicator: "close", VolumeIndicator: "volume"}


def has_whole_series(ind: object) -> bool:
    if needs_frame(ind):
        return True
    return type(ind) in WIDE_FORMS or type(ind) in _PLAIN or isinstance(ind, FundamentalIndicator)


def _framed(ind: Any, bars: NameBars, window: int, start: int, stop: int) -> np.ndarray:
    """A formula or a measure on longer candles at every bar from ``start``
    up to ``stop``, each on the window the backtest reads."""
    out = np.full(max(0, stop - start), np.nan)
    names = indicator_columns(ind)
    if ind.every is None:
        # nested runs of bars take room: fewer windows at a time
        step = max(1, MAX_CELLS // (8 * max(2, window)))
        for lo in range(start, stop, step):
            hi = min(stop, lo + step)
            cols = {c: np.ascontiguousarray(bars.windows(c, window, lo, hi)) for c in names}
            out[lo - start : hi - start] = formula_values(ind.expression, cols, last=1)[:, 0]
        return out
    ids = period_ids(bars.timestamps, ind.every)
    # Every bar of one week reads the same closed candles, in the same units
    # until a split or a dividend changes them.
    seen: dict[tuple[int, float, float], float] = {}
    price, volume = bars.adjustment.price, bars.adjustment.volume
    for i in range(start, stop):
        key = (
            int(ids[i]),
            1.0 if price is None else float(price[i]),
            1.0 if volume is None else float(volume[i]),
        )
        if key not in seen:
            lo = max(0, i + 1 - window)
            cols = {c: bars.windows(c, i + 1 - lo, i, i + 1)[0] for c in names}
            seen[key] = whole_value(ind, bars.timestamps[lo : i + 1], cols)
        out[i - start] = seen[key]
    return out


def _framed_pair(ind: Any, bars: NameBars, window: int, start: int, stop: int) -> Pair:
    """The bar before reads its own window, in the units of the bar decided
    on, as :func:`stonks.strategies.rules.indicators.last_pair` does."""
    current = _framed(ind, bars, window, start, stop)
    previous = np.full(len(current), np.nan)
    names = indicator_columns(ind)
    if ind.every is None:
        step = max(1, MAX_CELLS // (8 * max(2, window)))
        for lo in range(start, stop, step):
            hi = min(stop, lo + step)
            wide = max(2, window)
            cols = {c: np.ascontiguousarray(bars.windows(c, wide, lo, hi)[:, :-1]) for c in names}
            previous[lo - start : hi - start] = formula_values(ind.expression, cols, last=1)[:, 0]
        return Pair(previous, current)
    seen: dict[tuple[int, float, float], float] = {}
    ids = period_ids(bars.timestamps, ind.every)
    price, volume = bars.adjustment.price, bars.adjustment.volume
    for i in range(max(1, start), stop):
        key = (
            int(ids[i - 1]),
            1.0 if price is None else float(price[i]),
            1.0 if volume is None else float(volume[i]),
        )
        if key not in seen:
            lo = max(0, i + 1 - window)
            cols = {c: bars.windows(c, i + 1 - lo, i, i + 1)[0][:-1] for c in names}
            seen[key] = whole_value(ind, bars.timestamps[lo:i], cols)
        previous[i - start] = seen[key]
    return Pair(previous, current)


def _inputs(ind: object) -> tuple[str, ...]:
    if type(ind) in _PLAIN:
        return (_PLAIN[type(ind)],)
    if isinstance(ind, AtrIndicator):
        return ("high", "low", "close")
    if isinstance(ind, DonchianHighIndicator):
        return ("high",)
    if isinstance(ind, DonchianLowIndicator):
        return ("low",)
    source = getattr(ind, "source", None)
    return (source,) if isinstance(source, str) else ("close",)


def measure_series(
    ind: object,
    bars: NameBars,
    window: int,
    *,
    start: int = 0,
    stop: int | None = None,
    company: CompanyFigures | None = None,
) -> Pair:
    """The indicator at every bar from ``start`` up to ``stop`` (default: the
    last bar): what a rule with this ``window`` (:func:`window_size`) reads on
    that bar. A value never reads a bar after its own, so the bars after
    ``stop`` change nothing. A company figure reads ``company``, and is
    unknown at every bar without it."""
    n = len(bars) if stop is None else min(len(bars), stop)
    count = max(0, n - start)
    current = np.full(count, np.nan)
    previous = np.full(count, np.nan)
    if count == 0:
        return Pair(previous, current)
    if isinstance(ind, FundamentalIndicator):
        return (
            Pair(previous, current) if company is None else company.pair(ind.kind, bars, start, n)
        )
    if needs_frame(ind):
        return _framed_pair(ind, bars, window, start, n)
    plain = _PLAIN.get(type(ind))
    form = WIDE_FORMS.get(type(ind))
    if plain is None and form is None:
        raise TypeError(f"no whole-series form for {type(ind).__name__}")
    width = max(2, min(window, n))
    step = max(1, MAX_CELLS // width)
    for lo in range(start, n, step):
        hi = min(n, lo + step)
        cols = {c: bars.windows(c, width, lo, hi) for c in _inputs(ind)}
        if plain is not None:
            block = cols[plain]
            cur, prev = block[:, -1], block[:, -2]
        else:
            assert form is not None
            frames = {c: pd.DataFrame(v.T) for c, v in cols.items()}
            result = form(ind, frames.__getitem__).to_numpy(dtype=float)
            cur, prev = result[-1], result[-2]
        current[lo - start : hi - start] = cur
        previous[lo - start : hi - start] = prev
    # A window shorter than the indicator needs is not warm (snapshot gives
    # None), and a single bar has no previous one.
    length = np.minimum(np.arange(start, n) + 1, window)
    cold = length < required_bars(ind)
    current[cold] = np.nan
    previous[cold] = np.nan
    previous[length < 2] = np.nan
    return Pair(previous, current)


# ---- conditions ---------------------------------------------------------------

#: Truth at every bar: 1.0 true, 0.0 false, NaN unknown.
Truth = np.ndarray


def truth_series(cond: object, values: Mapping[str, Pair]) -> Truth:
    """Three-valued truth of a condition at every bar, as
    :func:`stonks.strategies.rules.interpreter._truth` gives it."""
    if isinstance(cond, AllCondition | AnyCondition):
        decides = 1.0 if isinstance(cond, AnyCondition) else 0.0
        parts = [truth_series(c, values) for c in cond.conditions]
        stacked = np.vstack(parts)
        has_decider = (stacked == decides).any(axis=0)
        has_unknown = np.isnan(stacked).any(axis=0)
        out = np.where(has_unknown, np.nan, 1.0 - decides)
        return np.where(has_decider, decides, out)
    if isinstance(cond, NotCondition):
        inner = truth_series(cond.condition, values)
        return np.where(np.isnan(inner), np.nan, 1.0 - inner)
    if isinstance(cond, CompareCondition):
        return _compare(cond, values)
    raise TypeError(f"not a condition node: {type(cond).__name__}")


def _operand(operand: object, values: Mapping[str, Pair], n: int) -> Pair:
    if isinstance(operand, ConstantOperand):
        same = np.full(n, float(operand.value))
        return Pair(same, same)
    return values[operand.id]  # type: ignore[attr-defined]


def _compare(cond: CompareCondition, values: Mapping[str, Pair]) -> Truth:
    n = next(iter(values.values())).current.shape[0] if values else 0
    left, right = _operand(cond.left, values, n), _operand(cond.right, values, n)
    l_cur, r_cur, l_prev, r_prev = left.current, right.current, left.previous, right.previous
    unknown = np.isnan(l_cur) | np.isnan(r_cur)
    op = cond.op
    with np.errstate(invalid="ignore"):
        if op == "<":
            hit = l_cur < r_cur
        elif op == "<=":
            hit = l_cur <= r_cur
        elif op == ">":
            hit = l_cur > r_cur
        elif op == ">=":
            hit = l_cur >= r_cur
        else:
            no_previous = np.isnan(l_prev) | np.isnan(r_prev)
            if op == "crosses_above":
                hit = (l_prev <= r_prev) & (l_cur > r_cur)
            elif op == "crosses_below":
                hit = (l_prev >= r_prev) & (l_cur < r_cur)
            else:
                raise ValueError(f"unknown operator {op!r}")
            hit = hit & ~no_previous
    return np.where(unknown, np.nan, hit.astype(float))


# ---- a whole rule ---------------------------------------------------------------


@dataclass(frozen=True)
class RuleSeries:
    """One name's rule at every bar from ``start``."""

    start: int
    values: Mapping[str, Pair]
    #: ``snapshot`` gives values: every used price indicator is warm.
    ready: np.ndarray
    entry: Truth
    exit: Truth | None
    #: ``estimate_return`` gives a score: a buy signal.
    buy: np.ndarray
    #: What the name says to the share of names that must say yes.
    vote: Truth | None = None


def rule_series(
    spec: RuleSpec,
    bars: NameBars,
    *,
    start: int = 0,
    measure: Callable[[Any, NameBars, int, int], Pair] | None = None,
    company: CompanyFigures | None = None,
    scores: Mapping[str, Pair] | None = None,
) -> RuleSeries:
    """Every indicator, the entry and exit truth and the buy signal of one
    name at every bar from ``start``, as the backtest works them out.
    ``measure`` stands in for :func:`measure_series` (block values pass one
    that keeps series between previews), and ``company`` holds the reports a
    company figure reads. ``scores`` holds the scores of the name at the
    same bars, worked out over all names: without them they are unknown."""
    window = window_size(spec)
    values: dict[str, Pair] = {}
    for ind in spec.indicators:
        if isinstance(ind, ScoreIndicator):
            none = np.full(max(0, len(bars) - start), np.nan)
            values[ind.id] = (scores or {}).get(ind.id) or Pair(none, none)
            continue
        values[ind.id] = (
            measure(ind, bars, window, start)
            if measure is not None
            else measure_series(ind, bars, window, start=start, company=company)
        )
    count = max(0, len(bars) - start)
    used = used_indicators(spec)
    ready = np.ones(count, dtype=bool)
    length = np.minimum(np.arange(start, len(bars)) + 1, window)
    for ind in spec.indicators:
        if ind.id not in used:
            continue
        ready &= length >= required_bars(ind)
        # an unknown company figure is unknown in the rule, not a warm-up
        if not isinstance(ind, FundamentalIndicator | ScoreIndicator):
            ready &= ~np.isnan(values[ind.id].current)
    entry = truth_series(spec.entry, values)
    exit_ = truth_series(spec.exit, values) if spec.exit is not None else None
    rank = values[spec.rank.by].current
    sure_entry = entry == 1.0
    sure_exit = exit_ == 1.0 if exit_ is not None else np.zeros(count, dtype=bool)
    buy = ready & sure_entry & ~sure_exit & ~np.isnan(rank)
    vote = None
    if spec.breadth is not None:
        vote = np.where(ready, truth_series(spec.breadth.condition, values), np.nan)
    return RuleSeries(
        start=start,
        values=values,
        ready=ready,
        entry=np.where(ready, entry, np.nan),
        exit=None if exit_ is None else np.where(ready, exit_, np.nan),
        buy=buy,
        vote=vote,
    )


def score_series(
    spec: RuleSpec, stamps: Mapping[str, np.ndarray], bases: Mapping[str, Mapping[str, Pair]]
) -> dict[str, dict[str, Pair]]:
    """``{ticker: {score id: its series}}`` over the names of ``stamps``, at
    the bars of each name. ``bases`` holds what the scores compare: indicator
    id to ticker to its series at the same bars. Each bar is one decision:
    every name counts with its last bar by then."""
    out: dict[str, dict[str, Pair]] = {t: {} for t in stamps}
    read = read_indicators(spec)
    names = list(stamps)
    wanted = [s for s in spec.scores if s.id in read]
    if not wanted or not names:
        return out
    for ind in wanted:
        for t, pair in score_pairs(ind.how, stamps, bases[ind.of]).items():
            out[t][ind.id] = pair
    return out


def score_pairs(
    how: ScoreHow, stamps: Mapping[str, np.ndarray], base: Mapping[str, Pair]
) -> dict[str, Pair]:
    """One score of every name of ``stamps`` at the bars of each name."""
    names = list(stamps)
    if not names:
        return {}
    days = np.unique(np.concatenate([stamps[t] for t in names]))
    at = [stamps[t] for t in names]
    now = score_panel(aligned(at, [base[t].current for t in names], days), how)
    before = score_panel(aligned(at, [base[t].previous for t in names], days), how)
    rows = {t: np.searchsorted(days, stamps[t]) for t in names}
    return {t: Pair(before[rows[t], j], now[rows[t], j]) for j, t in enumerate(names)}


def finite(value: float) -> float | None:
    return value if math.isfinite(value) else None
