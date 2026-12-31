"""Time the rank test's simulation on synthetic prices (REQ-LEAD-RANK-11).

Builds an in-memory market panel of ``--tickers`` names over ``--years`` of
trading days and ``--factors`` random score tables, then runs
:func:`stonks.lab.rank_test.rank_test` once per factor with the realistic
cost model and ``--buckets`` buckets, deciding every ``--every`` bars. No
lake and no network: this measures the bucket books, not reading bars or
computing the factors.

    uv run python -m tools.rank_test_bench [--tickers 3000 --years 15 --factors 10]

With ``--end-to-end`` it measures the whole test instead: a scratch lake
with those bars, one ranking system of ten price and volume factors, and
``FactorService.rank_test`` as the ``factor_rank_test`` job runs it, once with
an empty cache and once again in a new process, so only the panel cache on
disk is warm. The peak is the whole process (DuckDB included):

    uv run python -m tools.rank_test_bench --end-to-end [--tickers 3000 --years 15]

Prints seconds per factor, the total and the peak memory the run allocated
(tracemalloc, Python and numpy buffers), as JSON.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Sequence
from pathlib import Path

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


#: Ten factors of the kinds a person ranks on: momentum, reversal, risk,
#: volume and range, with windows up to a year.
TEN_FACTORS = (
    "$close / Ref($close, 21) - 1",
    "$close / Ref($close, 126) - 1",
    "Ref($close, 21) / Ref($close, 252) - 1",
    "Std($close / Ref($close, 1) - 1, 63)",
    "Mean($close, 50) / Mean($close, 200) - 1",
    "$close / Max($high, 252)",
    "$close / Min($low, 252)",
    "Mean($volume, 5) / Mean($volume, 63)",
    "Mean(($high - $low) / $close, 21)",
    "Corr($close, $volume, 63)",
)


def build_lake(folder: Path, tickers: int, years: float) -> None:
    """A scratch lake of ``tickers`` names with daily bars over ``years``."""
    from stonks.store.lake import DuckDBLake

    panel = synthetic_panel(tickers, years)
    rng = np.random.default_rng(3)
    with DuckDBLake(folder / "lake.duckdb") as lake:
        lake.migrate()
        for at in range(0, tickers, 250):
            names = list(panel.closes.columns[at : at + 250])
            closes = panel.closes[names].to_numpy().T.ravel()
            opens = panel.opens[names].to_numpy().T.ravel()
            volumes = panel.volumes[names].to_numpy().T.ravel()
            wide = 1.0 + np.abs(rng.normal(0.0, 0.01, len(closes)))
            bars = len(panel.closes.index)
            frame = pd.DataFrame(
                {
                    "ticker": np.repeat(names, bars),
                    "timestamp": np.tile(panel.closes.index.to_numpy(), len(names)),
                    "interval": "1d",
                    "open": opens,
                    "high": np.fmax(opens, closes) * wide,
                    "low": np.fmin(opens, closes) / wide,
                    "close": closes,
                    "adj_close": closes,
                    "volume": volumes.round(),
                }
            ).dropna(subset=["close"])
            columns = ", ".join(frame.columns)
            with lake._registered(frame, "_bench"):
                lake.con.execute(f"INSERT INTO bars ({columns}) SELECT {columns} FROM _bench")


def run_whole(folder: Path, buckets: int, every: int) -> dict:
    """One rank test of a ten factor system on the lake in ``folder``."""
    import psutil

    from stonks.app.context import AppContext
    from stonks.app.factors import FactorService, RankTestRequest
    from stonks.app.ranking import RankedSystem
    from stonks.config import Settings
    from stonks.factors.ranking import RankingSpec
    from stonks.store.lake import DuckDBLake

    settings = Settings.model_validate(
        {
            "lake": {"path": str(folder / "lake.duckdb")},
            "state": {"path": str(folder / "state.sqlite")},
        }
    )
    with DuckDBLake(settings.lake.path, read_only=True) as lake:
        found = lake.sql("SELECT ticker, MIN(timestamp) a, MAX(timestamp) b FROM bars GROUP BY 1")
    spec = RankingSpec.model_validate(
        {"root": {"children": [{"factor": f, "weight": 1.0} for f in TEN_FACTORS]}}
    )
    request = RankTestRequest(
        factor="rks_bench",
        universe=sorted(found["ticker"]),
        start=found["a"].min().date(),
        end=found["b"].max().date(),
        n_buckets=buckets,
        every_bars=every,
        benchmark="none",
        record=False,
    )
    started = time.perf_counter()
    result = FactorService(AppContext(settings)).rank_test(
        request, system=RankedSystem("rks_bench", "rks_bench", "bench", spec)
    )
    seconds = time.perf_counter() - started
    assert result.status == "ok", result.note
    memory = psutil.Process().memory_info()
    peak = getattr(memory, "peak_wset", None)
    if peak is None:  # pragma: no cover - not Windows
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    return {"seconds": round(seconds, 1), "peak_mb": round(peak / 2**20)}


def end_to_end(tickers: int, years: float, buckets: int, every: int) -> dict:
    out: dict = {"tickers": tickers, "years": years, "factors": len(TEN_FACTORS)}
    with tempfile.TemporaryDirectory(prefix="stonks-rank-bench-") as name:
        folder = Path(name)
        build_lake(folder, tickers, years)
        for label in ("cold", "cached"):
            args = ["--on", str(folder), "--buckets", str(buckets), "--every", str(every)]
            done = subprocess.run(
                [sys.executable, "-m", "tools.rank_test_bench", *args],
                check=True,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out[label] = json.loads(done.stdout.strip().splitlines()[-1])
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", type=int, default=3000)
    parser.add_argument("--years", type=float, default=15.0)
    parser.add_argument("--factors", type=int, default=10)
    parser.add_argument("--buckets", type=int, default=10, choices=(5, 10, 20))
    parser.add_argument("--every", type=int, default=21)
    parser.add_argument("--end-to-end", action="store_true", help="the whole test on a lake")
    parser.add_argument("--on", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.on is not None:
        print(json.dumps(run_whole(args.on, args.buckets, args.every)))
        return 0
    if args.end_to_end:
        print(json.dumps(end_to_end(args.tickers, args.years, args.buckets, args.every)))
        return 0
    print(json.dumps(run(args.tickers, args.years, args.factors, args.buckets, args.every)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
