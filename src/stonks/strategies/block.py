"""Block scoring: a strategy scores many tickers and bars in one call
(REQ-LEAD-SPEED-5).

The event engine asks ``estimate_return(ticker, as_of, lake)`` once per
ticker per decision bar. For a price-only strategy that is the slow part
of a long backtest: 500 tickers over 20 years is 2.5 million calls, each
slicing a window and computing a few means. A strategy may also offer

.. code-block:: python

    def score_block(self, tickers, stamps, lake) -> BlockScores | None

which returns, for each ticker, one score per decision stamp (``NaN`` where
``estimate_return`` would return ``None``). ``lake`` is the run's
point-in-time view at the last stamp, so the block reads nothing after the
run. Returning ``None`` means "no block for these parameters" and the
engine scores one by one as before.

The contract is strict: score ``i`` may use only bars visible at a
decision on ``stamps[i]``, and it must equal ``estimate_return`` at that
stamp. A property test runs both paths and compares the scores, orders and
fills (``tests/unit/test_block_scoring.py``). Scores are equal up to
rounding, because the block reads closes adjusted as of the run's end and
the one-by-one path as of each decision; a ratio of closes is the same in
both bases.

A subclass that changes the one-by-one path without changing the block
must not inherit a stale block: :func:`block_is_current` checks that the
class defining the block is the class defining the scalar path, or a
subclass of it.

Who scores in blocks today: the moving-average crossover, the Donchian
breakout, momentum, buy and hold, and the fixed mix. Every other strategy
scores one by one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

import numpy as np

from stonks.core.interval import Interval
from stonks.core.timeutil import as_datetime
from stonks.logging import get_logger
from stonks.strategies._common import BarCache, oldest_fresh_stamp, visible_cutoff

__all__ = [
    "MAX_BLOCK_CELLS",
    "BlockLookup",
    "BlockScores",
    "block_is_current",
    "constant_block",
    "load_block",
    "per_bar_block",
    "stamp_cutoffs",
]

_log = get_logger("stonks.strategies.block")

#: ``ticker -> scores``, one per decision stamp, ``NaN`` for no score.
BlockScores = Mapping[str, np.ndarray]

#: Most scores one block may hold (8 bytes each, so 160 MB). A larger run,
#: such as a year of minute bars over a thousand names, scores one by one
#: rather than hold a block that size in memory (P49).
MAX_BLOCK_CELLS = 20_000_000


def _owner(cls: type, name: str) -> type | None:
    for klass in cls.__mro__:
        if name in vars(klass):
            return klass
    return None


def block_is_current(cls: type, block: str, scalar: str) -> bool:
    """Whether the class that defines ``block`` is the class that defines
    ``scalar`` or a subclass of it. False when either is missing."""
    block_owner, scalar_owner = _owner(cls, block), _owner(cls, scalar)
    if block_owner is None or scalar_owner is None:
        return False
    return issubclass(block_owner, scalar_owner)


def stamp_cutoffs(stamps: Sequence[Any], interval: Interval) -> np.ndarray:
    """The last bar stamp of ``interval`` visible at a decision on each of
    ``stamps`` (RS-03), as ``datetime64[us]``. Call it inside the engine's
    ``decision_interval`` block, as the one-by-one path does."""
    return np.array(
        [np.datetime64(as_datetime(visible_cutoff(s, interval)), "us") for s in stamps],
        dtype="datetime64[us]",
    )


def per_bar_block(
    cache: BarCache,
    tickers: Sequence[str],
    interval: Interval,
    cutoffs: np.ndarray,
    per_bar: Callable[[np.ndarray], np.ndarray],
    *,
    trading_at: Sequence[Any] | None = None,
) -> dict[str, np.ndarray]:
    """Scores of each ticker at each cutoff from a per-bar series:
    ``per_bar(closes)[j]`` is the score from ``closes[: j + 1]`` alone
    (``NaN`` for none), and a cutoff that sees ``e`` bars takes entry
    ``e - 1``. With ``trading_at`` (the decision stamp of each cutoff) a
    name whose last visible bar is too old by then has no score, the block
    form of ``strategies._common.is_fresh``."""
    if len(tickers) * len(cutoffs) > MAX_BLOCK_CELLS:
        raise ValueError(
            f"a block of {len(tickers)} tickers by {len(cutoffs)} bars is over "
            f"{MAX_BLOCK_CELLS:,} scores"
        )
    oldest = None
    if trading_at is not None:
        oldest = np.array([oldest_fresh_stamp(s) for s in trading_at], dtype="datetime64[us]")
    out: dict[str, np.ndarray] = {}
    for ticker in tickers:
        closes = cache.close_history(ticker, interval)
        scores = np.full(len(cutoffs), np.nan)
        if len(closes):
            values = np.asarray(per_bar(closes), dtype=float)
            if values.shape != closes.shape:
                raise ValueError("per_bar must return one value per close")
            ends = cache.visible_ends(ticker, interval, cutoffs)
            seen = ends > 0
            if oldest is not None:
                seen[seen] = cache.stamps_at(ticker, interval, ends[seen] - 1) >= oldest[seen]
            scores[seen] = values[ends[seen] - 1]
        out[ticker] = scores
    return out


def constant_block(
    tickers: Sequence[str], stamps: Sequence[Any], scores: Mapping[str, float]
) -> dict[str, np.ndarray]:
    """The block of a strategy whose scores never change: each of ``tickers``
    in ``scores`` at its score on every stamp, the others without one."""
    return {t: np.full(len(stamps), float(scores[t])) for t in tickers if t in scores}


class BlockLookup:
    """One strategy's block for one run, read by stamp and ticker."""

    def __init__(self, stamps: Sequence[datetime], scores: BlockScores) -> None:
        self._row = {stamp: i for i, stamp in enumerate(stamps)}
        self._scores = dict(scores)

    def has(self, as_of: datetime) -> bool:
        return as_of in self._row

    def score(self, ticker: str, as_of: datetime) -> float | None:
        """The score, or ``None`` where the strategy has none."""
        column = self._scores.get(ticker)
        row = self._row.get(as_of)
        if column is None or row is None:
            return None
        value = float(column[row])
        return None if np.isnan(value) else value


def load_block(
    strategy: Any, tickers: Sequence[str], stamps: Sequence[datetime], lake: Any
) -> BlockLookup | None:
    """The strategy's block, or ``None`` when it scores one by one. A block
    that fails is logged and the run scores one by one, so a block can only
    make a run faster, never stop it."""
    if not stamps or not block_is_current(type(strategy), "score_block", "estimate_return"):
        return None
    sid = str(getattr(strategy, "id", type(strategy).__name__))
    try:
        scores = strategy.score_block(list(tickers), list(stamps), lake)
    except Exception as exc:
        _log.warning("strategy.block_failed", strategy_id=sid, error=str(exc))
        return None
    if scores is None:
        return None
    for ticker, column in scores.items():
        if len(column) != len(stamps):
            _log.warning("strategy.block_misshapen", strategy_id=sid, ticker=ticker)
            return None
    return BlockLookup(stamps, scores)
