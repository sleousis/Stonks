"""One scratch lake per worker for the survival tests that backtest on
modified bars (MCPT, vs_random, stress).

Each of those tests runs many samples. A sample keeps every non-bar table
of the universe and changes only the bars. Building a new migrated
in-memory lake for each sample cost about 1 s, roughly 89 percent of a
permutation (performance plan, row 3). A :class:`ScratchLake` is built once
(once per worker process, or once in the parent for in-process runs) and
each sample swaps its bars through
:class:`~stonks.store.scratch_bars.ScratchBarStore`: one delete, one bulk
insert, one aggregate per coarser interval.

Each sample gets a fresh lake object (:meth:`DuckDBLake.cursor_view`) over
the same database, so a strategy memo keyed on the lake never carries one
sample's values into the next. Strategies and backtests only read the
lake. A sample's bars are back-adjusted, so the corporate-action tables
are left out, as before (``lake_copy.CORPORATE_ACTION_TABLES``), unless the
lake is made for ``raw`` bars.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager

import pandas as pd

from stonks.core.interval import Interval
from stonks.lab.lake_copy import CORPORATE_ACTION_TABLES, copy_universe_lake
from stonks.store.bars import BAR_COLUMNS
from stonks.store.lake import DuckDBLake
from stonks.store.scratch_bars import ScratchBarStore

#: Bar columns a sample frame carries (``interval`` comes from the call).
_SAMPLE_COLUMNS = [c for c in BAR_COLUMNS if c != "interval"]


class ScratchLake:
    """A migrated in-memory copy of ``source``'s non-bar tables for
    ``universe``, whose bars each sample replaces. Not shared between
    threads: one sample at a time."""

    def __init__(
        self,
        source: DuckDBLake,
        universe: Sequence[str],
        *,
        leave_out: Iterable[str] = (),
        raw: bool = False,
    ) -> None:
        """``raw``: samples hold unadjusted bars, so the splits and the
        dividends come along."""
        self.universe = list(universe)
        # adjusted bars: carrying the events would apply them twice
        actions = () if raw else CORPORATE_ACTION_TABLES
        lake = copy_universe_lake(
            source,
            self.universe,
            skip_tables=("bars", *actions),
            leave_out=leave_out,
        )
        try:
            self._store = ScratchBarStore(lake)
            lake.use_bar_store(self._store)
        except BaseException:
            lake.close()
            raise
        self._lake: DuckDBLake | None = lake
        self._busy = threading.Lock()

    @contextmanager
    def sample(
        self,
        bars_by_ticker: Mapping[str, pd.DataFrame],
        interval: Interval,
        coarser: Sequence[Interval] = (),
    ) -> Iterator[DuckDBLake]:
        """A lake holding exactly ``bars_by_ticker`` as ``interval`` bars
        (empty frames skipped), plus each ``coarser`` interval built from
        them, and the universe's other tables. Valid inside the block."""
        if self._lake is None:
            raise RuntimeError("ScratchLake is closed")
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("ScratchLake already holds a sample: one at a time")
        try:
            frames = [f.loc[:, _SAMPLE_COLUMNS] for f in bars_by_ticker.values() if not f.empty]
            frame = (
                pd.concat(frames, ignore_index=True)
                if frames
                else pd.DataFrame(columns=_SAMPLE_COLUMNS)
            )
            self._store.replace(frame, interval, coarser)
            view = self._lake.cursor_view()
            try:
                yield view
            finally:
                view.close()
        finally:
            self._busy.release()

    def close(self) -> None:
        if self._lake is not None:
            self._lake.close()
            self._lake = None

    def __enter__(self) -> ScratchLake:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
