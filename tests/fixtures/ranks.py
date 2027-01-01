"""A ranking strategy and a lake much larger than the names it is run on,
at module scope so worker processes can import the strategy."""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.quant_momentum import QuantMomentum

#: The names a run is asked for, weakest first.
RUN = [f"T{i:02d}.US" for i in range(10)]
#: Names of the same lake nobody asked for, every one of them stronger.
OTHERS = [f"X{i:02d}.US" for i in range(30)]
#: Read by :class:`Ranks`, never traded.
REFERENCE = "REF.US"
#: The benchmark a lab run compares with when nothing else is set.
BENCHMARK = "SPY.US"
DAY = date(2026, 3, 20)
#: Listed to :class:`Ranks` in a run over ``RUN``.
LISTED = tuple(sorted([*RUN, REFERENCE, BENCHMARK]))
#: The top tenth of those twelve names, rounded up.
PICKS = {"T08.US": 1.0, "T09.US": 1.0}

#: Ranked on the last session of February, so the lake reaches further back.
PARAMS = {"formation_bars": 126, "skip_bars": 21, "top_pct": 0.1, "id_keep_pct": 1.0}


class Ranks(QuantMomentum):
    """``quant_momentum`` that notes what each view lists and what it read."""

    id = "ranks"
    #: The lab's gap before its scored window, short enough for this lake.
    label_horizon_bars = 1
    #: On the class, so every copy a run makes writes to the same place.
    listed: ClassVar[set[tuple[str, ...]]] = set()
    ranked: ClassVar[set[str]] = set()

    def data_tickers(self) -> tuple[str, ...]:
        return (REFERENCE,)

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        self.listed.add(tuple(lake.bar_tickers(Interval.DAY_1)))
        return super().estimate_return(ticker, as_of, lake)

    def _stats(self, ticker: str, as_of: Any, lake: Any) -> tuple[float, float] | None:
        self.ranked.add(ticker)
        return super()._stats(ticker, as_of, lake)

    @classmethod
    def forget(cls) -> None:
        cls.listed.clear()
        cls.ranked.clear()


class RanksInAWorker(Ranks):
    """The same, scored in worker processes."""

    id = "ranks_in_a_worker"
    parallel_scoring = True


def ranking_lake(path: Any) -> DuckDBLake:
    """Daily bars up to :data:`DAY` where each name grows a little faster
    than the one before it, first the reference and the benchmark, then
    ``RUN``, then ``OTHERS``."""
    lake = DuckDBLake(path)
    lake.migrate()
    names = [REFERENCE, BENCHMARK, *RUN, *OTHERS]
    days = pd.bdate_range(end=DAY, periods=170)
    steps = np.arange(len(days))
    frames = []
    for i, name in enumerate(names):
        close = 50.0 * np.exp(0.0002 * (i + 1) * steps)
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "timestamp": days,
                    "open": close,
                    "high": close * 1.01,
                    "low": close * 0.99,
                    "close": close,
                    "adj_close": close,
                    "volume": 1_000_000,
                }
            )
        )
    lake.upsert_bars(pd.concat(frames, ignore_index=True), Interval.DAY_1)
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=t, asset_class="equity") for t in names])
    )
    return lake
