"""A memo of a rule spec's price indicators, one entry per bar window.

:func:`~stonks.strategies.rules.interpreter.snapshot` works out every
indicator over the window of bars a decision reads, and keeps only the last
two values. A backtest asks for a new window on every bar, so it used to run
every pandas operation once per ticker per bar. The memo works out a chunk
of windows in one go instead: one frame per bar column, one window per
column, so pandas runs each operation once per chunk (see
:func:`~stonks.strategies.rules.indicators.compute_windows`).

Exactness. Each window is the same bars, adjusted the same way, as the read
the decision would make (:meth:`BarCache.adjusted_windows`), and pandas
works each column of a frame alone, so every value is bit for bit what
``snapshot`` returns. An entry is keyed by the ticker, the interval, the
bar the window ends on and the price and volume adjustment factors it is
adjusted to, so a split or a dividend between two reads never mixes bases.

Look-ahead (P12). The memo lives for one run (:func:`memo_scope`) on the
run's unclamped bar cache, and a chunk may hold windows that end after the
decision that asked for it. Each entry depends only on the bars up to its
own last bar, and a decision only ever reads the entry of the window it
would read itself, so no decision sees a later bar.
"""

from __future__ import annotations

import math
import weakref
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from stonks.core.interval import Interval
from stonks.strategies._common import BarCache, memo_scope
from stonks.strategies.rules.indicators import compute_windows, indicator_columns, needs_frame
from stonks.strategies.rules.interpreter import used_indicators
from stonks.strategies.rules.spec import FundamentalIndicator, RuleSpec, ScoreIndicator

#: Windows worked out per chunk.
CHUNK: Final = 256

PriceValues = dict[str, tuple[float, float]]


class _Missing:
    """No memo entry for this read: the caller works it out itself (a window
    shorter than the full one, or a lake a memo can't key on)."""

    def __repr__(self) -> str:
        return "MISSING"


MISSING: Final = _Missing()


@dataclass(frozen=True)
class _Chunk:
    #: The end (one past the last bar) of the first window.
    start: int
    #: Price and volume factors each window is adjusted to.
    price: np.ndarray
    volume: np.ndarray
    #: ``(indicators, windows)``: the previous and current values.
    previous: np.ndarray
    current: np.ndarray

    def index(self, end: int, price: float, volume: float) -> int | None:
        j = end - self.start
        if 0 <= j < len(self.price) and self.price[j] == price and self.volume[j] == volume:
            return j
        return None


class IndicatorMemo:
    """``(previous, current)`` of every price indicator ``spec`` uses, for
    windows of ``window`` bars, kept per run."""

    @staticmethod
    def fits(spec: RuleSpec) -> bool:
        """Whether every indicator is a series over a window. A formula and a
        longer candle are read from the window as a whole, and a score needs
        the other names."""
        return not any(needs_frame(i) or isinstance(i, ScoreIndicator) for i in spec.indicators)

    def __init__(self, spec: RuleSpec, window: int) -> None:
        used = used_indicators(spec)
        self._indicators = [
            ind
            for ind in spec.indicators
            if ind.id in used and not isinstance(ind, FundamentalIndicator)
        ]
        self._columns = sorted({c for ind in self._indicators for c in indicator_columns(ind)})
        self._window = window
        self._runs: weakref.WeakKeyDictionary[Any, dict[tuple[str, str], list[_Chunk]]] = (
            weakref.WeakKeyDictionary()
        )

    def values(
        self, cache: BarCache, lake: Any, ticker: str, interval: Interval, as_of: Any
    ) -> PriceValues | _Missing | None:
        """The price indicators at a decision on ``as_of``: ``None`` while one
        is still warming up, :data:`MISSING` when the window is short."""
        end = cache.bar_count(ticker, interval, as_of)
        if end < self._window:
            return MISSING
        found = self.windows(cache, lake, ticker, interval, [end], anchor=end - 1)
        return found[0]

    def windows(
        self,
        cache: BarCache,
        lake: Any,
        ticker: str,
        interval: Interval,
        ends: list[int],
        *,
        anchor: int,
    ) -> list[PriceValues | _Missing | None]:
        """The price indicators of each full window ending at ``ends`` (one
        past its last bar), adjusted as of row ``anchor`` (``ends[0] - 1``
        for a decision's own read). One window per end, in order."""
        chunks = self._chunks(lake, ticker, interval)
        if chunks is None:
            return [MISSING] * len(ends)
        root = cache.unclamped
        out: list[PriceValues | _Missing | None] = []
        todo: list[int] = []
        price, volume = (
            float(f[0]) for f in cache.factors_at(ticker, interval, np.array([anchor]))
        )
        for end in ends:
            if end < self._window:
                out.append(MISSING)
                continue
            hit = self._find(chunks, end, price, volume)
            out.append(hit)
            if hit is MISSING:
                todo.append(len(out) - 1)
        if not todo:
            return out
        if len(ends) == 1 and anchor == ends[0] - 1:
            # a decision's own read: work out the windows after it as well,
            # each adjusted as of its own last bar, for the decisions to come
            first = ends[0]
            last = min(first + CHUNK, root.bar_limit(ticker, interval) + 1)
            chunk = self._compute(root, ticker, interval, np.arange(first, last), None)
        else:
            missing = np.array([ends[i] for i in todo], dtype=np.intp)
            chunk = self._compute(root, ticker, interval, missing, anchor)
        chunks.append(chunk)
        for i in todo:
            j = chunk.index(ends[i], price, volume)
            out[i] = MISSING if j is None else self._entry(chunk, j)
        return out

    # ---- internals ---------------------------------------------------------

    def _chunks(self, lake: Any, ticker: str, interval: Interval) -> list[_Chunk] | None:
        try:
            run = self._runs.setdefault(memo_scope(lake), {})
        except TypeError:  # a lake that can't be weakly referenced
            return None
        return run.setdefault((ticker, interval.code), [])

    def _find(
        self, chunks: list[_Chunk], end: int, price: float, volume: float
    ) -> PriceValues | _Missing | None:
        for chunk in reversed(chunks):
            j = chunk.index(end, price, volume)
            if j is not None:
                return self._entry(chunk, j)
        return MISSING

    def _entry(self, chunk: _Chunk, j: int) -> PriceValues | None:
        values: PriceValues = {}
        for i, ind in enumerate(self._indicators):
            current = float(chunk.current[i, j])
            if math.isnan(current):
                return None
            values[ind.id] = (float(chunk.previous[i, j]), current)
        return values

    def _compute(
        self,
        root: BarCache,
        ticker: str,
        interval: Interval,
        ends: np.ndarray,
        anchor: int | None,
    ) -> _Chunk:
        anchors = ends - 1 if anchor is None else np.full(ends.shape, anchor, dtype=np.intp)
        if anchor is not None:
            # windows a replay asks for one by one, not necessarily in a row
            ends, anchors = _contiguous(ends, anchors)
        columns = root.adjusted_windows(
            ticker, interval, ends, self._window, self._columns, anchors
        )
        price, volume = root.factors_at(ticker, interval, anchors)
        previous = np.empty((len(self._indicators), len(ends)))
        current = np.empty_like(previous)
        for i, ind in enumerate(self._indicators):
            series = compute_windows(ind, columns)
            previous[i] = series[-2]
            current[i] = series[-1]
        return _Chunk(int(ends[0]), price, volume, previous, current)


def _contiguous(ends: np.ndarray, anchors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every end from the first to the last of ``ends``, so a chunk is one
    run of windows (the extra ones are few: a replay asks for a run)."""
    lo, hi = int(ends.min()), int(ends.max())
    filled = np.arange(lo, hi + 1, dtype=np.intp)
    return filled, np.full(filled.shape, int(anchors[0]), dtype=np.intp)
