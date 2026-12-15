"""Time the rank test's simulation on synthetic prices (REQ-LEAD-RANK-11).

Builds an in-memory market panel of ``--tickers`` names over ``--years`` of
trading days and ``--factors`` random score tables, then runs
:func:`stonks.lab.rank_test.rank_test` once per factor with the realistic
cost model and ``--buckets`` buckets, deciding every ``--every`` bars. No
lake and no network: this measures the bucket books, not reading bars or
computing the factors.

    uv run python -m tools.rank_test_bench [--tickers 3000 --years 15 --factors 10]

Prints seconds per factor, the total and the peak memory the run allocated
(tracemalloc, Python and numpy buffers), as JSON.
"""

from __future__ import annotations

import argparse
import json
import time
import tracemalloc
from collections.abc import Sequence

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def synthetic_panel(n: int, years: float, seed: int = 5):
    from stonks.lab.vectorized import MarketPanel

    rng = np.random.default_rng(seed)
    bars = int(years * TRADING_DAYS)
    index = pd.bdate_range("2010-01-04", periods=bars)
    names = [f"B{i:05d}.US" for i in range(n)]
    steps = rng.normal(0.0003, 0.02, (bars, n))
    closes = 20.0 * np.exp(np.cumsum(steps, axis=0)) * rng.uniform(0.5, 5.0, (1, n))
    opens = np.vstack([closes[:1], closes[:-1]]) * np.exp(rng.normal(0.0, 0.005, (bars, n)))
    late = rng.integers(0, bars // 2, n // 10)  # a tenth of the names list late
    for column, first in zip(range(n // 10), late, strict=True):
        closes[:first, column] = np.nan
        opens[:first, column] = np.nan
    volumes = rng.uniform(1e5, 5e6, (bars, n))

    def frame(values: np.ndarray) -> pd.DataFrame:
        return pd.DataFrame(values, index=index, columns=names)

    return MarketPanel(
        opens=frame(opens),
        closes=frame(closes),
        volumes=frame(volumes),
        price_factor=frame(np.ones((bars, n))),
    )


def run(tickers: int, years: float, factors: int, buckets: int, every: int) -> dict:
    from stonks.backtest.costs import CostModelSettings
    from stonks.lab.rank_test import RankTestOptions, rank_test
    from stonks.lab.vectorized import decision_rows

    tracemalloc.start()
    panel = synthetic_panel(tickers, years)
    rows = decision_rows(panel.closes.index, every)
    model = CostModelSettings.realistic().build()
    options = RankTestOptions(n_buckets=buckets)
    rng = np.random.default_rng(1)
    seconds: list[float] = []
    for _ in range(factors):
        scores = pd.DataFrame(
            rng.normal(size=(len(rows), tickers)), index=rows, columns=panel.closes.columns
        )
        scores = scores.where(panel.closes.reindex(rows).notna())
        started = time.perf_counter()
        result = rank_test(scores, panel, options=options, cost_model=model)
        seconds.append(time.perf_counter() - started)
        assert result.status == "ok", result.note
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "tickers": tickers,
        "bars": len(panel.closes.index),
        "decisions": len(rows),
        "factors": factors,
        "buckets": buckets,
        "seconds_per_factor": [round(s, 2) for s in seconds],
        "seconds_total": round(sum(seconds), 2),
        "peak_mb": round(peak / 2**20, 1),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", type=int, default=3000)
    parser.add_argument("--years", type=float, default=15.0)
    parser.add_argument("--factors", type=int, default=10)
    parser.add_argument("--buckets", type=int, default=10, choices=(5, 10, 20))
    parser.add_argument("--every", type=int, default=21)
    args = parser.parse_args(argv)
    print(json.dumps(run(args.tickers, args.years, args.factors, args.buckets, args.every)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
