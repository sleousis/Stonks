"""The replay behind the wrappers that judge a name by past signals.

The trailing stop and the last trade filter both need to know on which past
bars the inner strategy was "in" (its ``estimate_return`` is not ``None``).
:class:`SignalReplayWrapper` holds that once: the window of bars, the
signals over it, their memo and when the memo is thrown away.

Signals are memoised per lake and bar, so stepping bar by bar costs one new
inner call per bar. ``fit`` forgets them: a refitted inner strategy may say
something else on the same bars.
"""

from __future__ import annotations

import weakref
from datetime import datetime
from typing import Any, ClassVar, cast

import pandas as pd

from stonks.core.interval import Interval
from stonks.strategies._common import LakeBarCaches, memo_scope
from stonks.strategies._wrapping import InnerStrategyWrapper


class SignalReplayWrapper(InnerStrategyWrapper):
    """Base for wrappers that replay the inner strategy's own signal over the
    last ``replay_bars`` bars of ``interval`` (both params of the wrapper)."""

    #: The replayed trade log is long-only.
    long_only: ClassVar[bool] = True

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._bar_caches = LakeBarCaches()
        self._forget_signals()

    def _forget_signals(self) -> None:
        # per lake: (ticker, bar timestamp) -> inner strategy "in" on that bar
        self._signals: weakref.WeakKeyDictionary[Any, dict] = weakref.WeakKeyDictionary()

    def fit(self, dataset: Any) -> None:
        super().fit(dataset)
        self._forget_signals()

    def replay(self, ticker: str, as_of: Any, lake: Any) -> tuple[pd.DataFrame, list[bool]]:
        """The replay window's bars, dated on or before ``as_of``, and
        whether the inner strategy was in on each (both empty without
        bars)."""
        bars = self._bar_caches.for_lake(lake).last_n_bars(
            ticker,
            Interval.parse(self.params["interval"]),
            as_of,
            int(self.params["replay_bars"]),
        )
        if bars.empty:
            return bars, []
        memo = self._memo(lake)
        return bars, [self._inner_on(ticker, ts, lake, memo) for ts in bars["timestamp"]]

    def _memo(self, lake: Any) -> dict | None:
        try:
            return self._signals.setdefault(memo_scope(lake), {})
        except TypeError:  # a lake that can't be weakly referenced
            return None

    def _inner_on(self, ticker: str, ts: Any, lake: Any, memo: dict | None) -> bool:
        key = (ticker, ts)
        if memo is not None and key in memo:
            return memo[key]
        bar = cast(datetime, pd.Timestamp(ts).to_pydatetime())  # a stored bar has a time
        on = self._inner.estimate_return(ticker, bar, lake) is not None
        if memo is not None:
            memo[key] = on
        return on
