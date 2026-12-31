"""Reproduce the capacity measurements in docs/capacity.md (roadmap 14.10).

Everything runs on seeded, synthetic data in a temp folder. No network.

    uv run python -m tools.benchmark all --out benchmark.json
    uv run python -m tools.benchmark storage [--tickers 50 --years 5]
    uv run python -m tools.benchmark tick [--strategies 1,5,20 --portfolios 1,5,20]
    uv run python -m tools.benchmark lab [--presets quick,standard,promotion --workers 1]
    uv run python -m tools.benchmark api [--seconds 15]
    uv run python -m tools.benchmark memory
    uv run python -m tools.benchmark ingest [--count 5000 --backend duckdb|parquet]
    uv run python -m tools.benchmark ingest-history [--count 20 --years 27 --backend parquet]
    uv run python -m tools.benchmark bars [--count 50]
    uv run python -m tools.benchmark risk [--positions 100]
    uv run python -m tools.benchmark construction [--count 500 --strategy-count 10]
    uv run python -m tools.benchmark tickets [--batch 50]
    uv run python -m tools.benchmark registry [--count 10000 --versions 100]
    uv run python -m tools.benchmark imports [--count 20000]
    uv run python -m tools.benchmark books [--count 5000]
    uv run python -m tools.benchmark books-large [--count 50000]
    uv run python -m tools.benchmark password
    uv run python -m tools.benchmark preview [--positions 100]
    uv run python -m tools.benchmark rules [--count 10]
    uv run python -m tools.benchmark permutations [--count 10 --samples 20]
    uv run python -m tools.benchmark swing [--count 500 --classic-baseline SECONDS]
    uv run python -m tools.benchmark tick-full
    uv run python -m tools.benchmark tick-reads [--strategies 20 --count 100]
    uv run python -m tools.benchmark reads [--clients 20 --seconds 30]
    uv run python -m tools.benchmark actions [--samples 40 --broker-seconds 0.25]
    uv run python -m tools.benchmark options [--count 200]
    uv run python -m tools.benchmark engine [--count 500 --books 3 --closes 60]
    uv run python -m tools.benchmark books-tick [--count 50000 --ticks 4]
    uv run python -m tools.benchmark startup
    uv run python -m tools.benchmark sweep [--workers 16 --count 256]

Sections:

- ``storage``: lake bytes per ticker-year of daily bars, for the DuckDB bar
  table and the Parquet bar store.
- ``tick``: seconds per production tick as strategies and portfolios grow,
  and state DB bytes each tick adds.
- ``lab``: seconds per lab run for each survival preset.
- ``api``: starts the seeded e2e server, measures its memory, and API
  latency under light load (``tools.api_load``): idle, with a lab run inside
  the API, and with the same run on a lab worker (roadmap 14.9).
- ``memory``: the API's resident memory idle and with one lab run inside it
  (REQ-QUAL-PERF-9).
- ``ingest``: seconds for the daily prices ingest of N tickers, one new bar
  each, into a lake with a year of history (REQ-DATA-STORE-16), on the
  DuckDB bar table or (``--backend parquet``) the Parquet store.
- ``ingest-history``: seconds to ingest the whole daily history of N new
  tickers (27 years by default), on the Parquet store unless
  ``--backend duckdb``.
- ``bars``: p95 of ``GET /api/market/bars`` for 20 years of daily bars on
  the Parquet store, alone and during an ingest (REQ-DATA-STORE-15,
  REQ-DATA-PERF-3).
- ``risk``: seconds for the whole risk step of one book with every optional
  rule on, and its slowest rule (REQ-PORT-RULE-23).
- ``construction``: seconds of ``build_orders`` for one book over 500
  tickers with 10 strategies, per constructor, against a 2 s budget
  (REQ-PORT-CON-20). Over budget prints a warning and still exits 0.
- ``tickets``: p50 and p95 seconds to approve a batch of tickets, broker
  time excluded (REQ-EXEC-TKT-17).
- ``registry``: read times and row checks of the registry with N strategies
  and M model versions each, every version with its own artifact folder,
  checked against its stored hash when loaded (REQ-STRAT-LIM-10).
- ``imports``: seconds to preview and to commit one CSV statement of N rows,
  and to undo it, against a 10 s and a 30 s budget (REQ-BOOKS-IMP-17). Over
  budget prints a warning and still exits 0.
- ``books``: seconds of every read behind the journal, insights, tax and
  trade cost pages for one portfolio with N fills, against a 2 s budget
  (REQ-BOOKS-X-4). Over budget prints a warning and still exits 0.
- ``books-large``: the journal, tax and behaviour reads of one portfolio
  with 50,000 fills against a 5 s budget, and a second journal read that
  the ledger cache answers (REQ-BOOKS-PERF-3). Over budget warns, exit 0.
- ``password``: seconds of one password hash at the ``[auth]`` costs,
  against the 0.2 s floor and 0.5 s cap (REQ-ACCT-OPS-3). Outside warns.
- ``preview``: p50 and p95 seconds of a manual order preview, on a paper
  book and at a fake broker with a simulated what-if (REQ-EXEC-MAN-19).
- ``rules``: seconds of one backtest of each rule template over N tickers and
  252 daily bars, the best of three (REQ-FLOW-SPEED-1).
- ``permutations``: seconds per permutation sample of the lab's MCPT
  (the same scratch lake the vs_random and stress tests use), N tickers by
  500 daily bars, one process (performance plan row 3).
- ``swing``: seconds of one ``investments_swing`` backtest over a year of
  N names (500, an S&P 500 sized universe), classic rules and playbook
  defaults; the playbook may take 1.5 times the classic time, and with
  ``--classic-baseline`` (the release before the extension, same machine)
  the classic time may drift 5% (REQ-STRAT-CAT-20). Over budget prints a
  warning and still exits 0.
- ``tick-full``: one tick of 20 strategies, 50 portfolios and 500 tickers
  (REQ-QUAL-PERF-5).
- ``reads``: read latency with 20 signed-in people at once
  (REQ-QUAL-PERF-1, ``tools/bench_api.py``).
- ``tick-reads``: the signal phase of 20 Momentum strategies over 100
  tickers, with seconds and lake reads per ticker per tick (at most one bar
  and one corporate-action read each, performance plan rows 1 and 10).
- ``actions``: kill switch, ticket approval and order preview over HTTP
  (REQ-QUAL-PERF-2, ``tools/bench_api.py``).
- ``options``: p50 and p95 seconds to solve the implied vol and Greeks of
  one expiry of N American contracts from their marks, against a 2 s
  budget (REQ-ADV-OPTPRICE-10). Over budget prints a warning and still
  exits 0 (owner decision ADV12).
- ``engine``: p50 and p95 seconds for every engine book's decision step at
  one minute bar close, for N tickers (500) on two sessions of minute bars,
  against the 5 s budget of ``[engine] decision_budget_seconds``
  (REQ-ADV-ENGINE-13). Over budget prints a warning and still exits 0.
- ``books-tick``: the production tick alone and beside a journal read of a book
  with N fills (REQ-BOOKS-PERF-4, ``tools/bench_books.py``). Over the 10%
  bar prints a warning and still exits 0.
- ``startup``: seconds and resident memory of a fresh interpreter that
  imports ``stonks.config``, ``stonks.cli`` and ``stonks.api.app``, the best
  of three, and the heavy libraries each one loads (performance plan rows 4
  and 15). Over budget prints a warning and still exits 0.
- ``sweep``: the same tasks of at least one second in one process and on 16
  workers, with the speedup, the lowest free memory and whether every score
  is identical (REQ-LEAD-SPEED-7, ``tools/bench_sweep.py``).

``tools/benchmark_gate.py`` runs most of these in CI, some of them smaller,
and compares them with a stored baseline (REQ-OPS-PERF-7, REQ-OPS-PERF-2).
``tools/load_target.py`` holds the written load target and its test
(REQ-OPS-PERF-11).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import pickle
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

MB = 1024 * 1024
TRADING_DAYS = 252
#: The bar stores a lake can keep its bars in (``stonks.store.lake``).
BarBackendName = Literal["duckdb", "parquet"]


# ---- seeding --------------------------------------------------------------------------


def tickers(n: int) -> list[str]:
    return [f"T{i:04d}.US" for i in range(n)]


def seed_lake(path: Path, names: Sequence[str], periods: int, *, end: date | None = None) -> None:
    """A migrated lake with daily random-walk bars and an equity row per ticker."""
    from stonks.store.lake import DuckDBLake

    rng = np.random.default_rng(7)
    days = pd.bdate_range(end=end or date(2026, 9, 25), periods=periods)
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        frames = []
        for ticker in names:
            close = 50.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(days))))
            frames.append(
                pd.DataFrame(
                    {
                        "ticker": ticker,
                        "date": [d.date() for d in days],
                        "open": close,
                        "high": close * 1.01,
                        "low": close * 0.99,
                        "close": close,
                        "adj_close": close,
                        "volume": 1_000_000,
                    }
                )
            )
        if frames:
            lake.upsert_prices(pd.concat(frames, ignore_index=True))
            lake.con.executemany(
                "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')",
                [[t] for t in names],
            )
        lake.con.execute("CHECKPOINT")
    finally:
        lake.close()


def dir_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def lake_bytes(lake_path: Path) -> int:
    """The lake file plus its WAL (the Parquet bars are counted apart)."""
    wal = lake_path.with_name(lake_path.name + ".wal")
    return dir_bytes(lake_path) + dir_bytes(wal)


@contextlib.contextmanager
def workdir(keep: Path | None = None) -> Iterator[Path]:
    if keep is not None:
        keep.mkdir(parents=True, exist_ok=True)
        yield keep
        return
    path = Path(tempfile.mkdtemp(prefix="stonks-bench-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def settings_for(root: Path, universe: Sequence[str], *, lab_workers: int = 1) -> Any:
    from stonks.config import (
        ApiConfig,
        LakeConfig,
        ProductionConfig,
        RegistryConfig,
        Settings,
        StateConfig,
    )
    from stonks.lab.parallel import ParallelSettings

    settings = Settings(
        lake=LakeConfig(path=root / "lake.duckdb"),
        state=StateConfig(path=root / "state.sqlite"),
        registry=RegistryConfig(artifacts_dir=root / "artifacts"),
        api=ApiConfig(ui_dist=root / "no-dist"),
        production=ProductionConfig(universe=list(universe), initial_cash=100_000.0),
    )
    settings.lab = settings.lab.model_copy(
        update={"parallel": ParallelSettings(max_workers=lab_workers)}
    )
    return settings


# ---- storage --------------------------------------------------------------------------


def bench_storage(n_tickers: int = 50, years: int = 5, keep: Path | None = None) -> dict[str, Any]:
    """Lake bytes per ticker-year of daily bars, both bar stores."""
    from stonks.store.lake import DuckDBLake

    with workdir(keep) as root:
        empty = root / "empty" / "lake.duckdb"
        empty.parent.mkdir()
        seed_lake(empty, [], 1)
        base = lake_bytes(empty)
        path = root / "full" / "lake.duckdb"
        path.parent.mkdir()
        started = time.perf_counter()
        seed_lake(path, tickers(n_tickers), years * TRADING_DAYS)
        seed_seconds = time.perf_counter() - started
        duck = lake_bytes(path) - base
        with DuckDBLake(path) as lake:
            lake.migrate_bars_to_parquet()
            lake.con.execute("CHECKPOINT")
            parquet_files = dir_bytes(lake.bars_root)
        ticker_years = n_tickers * years
        return {
            "tickers": n_tickers,
            "years": years,
            "rows": n_tickers * years * TRADING_DAYS,
            "seed_seconds": round(seed_seconds, 2),
            "duckdb_bytes_per_ticker_year": round(duck / ticker_years),
            # One file per ticker and year: the bar files alone (the lake
            # file keeps its freed blocks after the move, so it is left out).
            "parquet_bytes_per_ticker_year": round(parquet_files / ticker_years),
            "empty_lake_bytes": base,
        }


# ---- tick -----------------------------------------------------------------------------


def _seed_book(settings: Any, universe: Sequence[str], n_strategies: int, n_portfolios: int):
    from stonks.accounts import DEFAULT_OWNER_ID, Mode, Role, Scope
    from stonks.accounts.default_book import ensure_default_subscription
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.subscriptions import SubscriptionRepository
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState
    from stonks.strategies.examples.momentum import Momentum

    with SqliteState(settings.state.path) as state:
        state.migrate()
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        ids = []
        for i in range(n_strategies):
            sid = registry.register(
                Momentum({"lookback_days": 40 + 5 * i, "skip_days": 5, "allocation": 0.5}),
                reports=[],
                strategy_id=f"mom_{i:02d}",
            )
            registry.set_status(
                sid,
                "active",
                actor="bench",
                reason="seeded for the capacity benchmark",
                override=True,
            )
            ensure_default_subscription(state, sid)
            ids.append(sid)
        owner = Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)
        subs = SubscriptionRepository(state)
        for p in range(n_portfolios - 1):
            pf = PortfolioRepository(state).create(owner, name=f"bench {p}", initial_cash=50_000.0)
            for sid in ids:
                subs.subscribe(owner, strategy_id=sid, mode=Mode.PAPER, portfolio_id=pf.id)


def bench_tick_once(
    n_strategies: int, n_portfolios: int, *, n_tickers: int = 30, ticks: int = 4
) -> dict[str, Any]:
    """Median seconds per real (paper) tick, and state bytes per tick."""
    from stonks.app.context import AppContext
    from stonks.app.services import Services
    from stonks.app.ticks import TickRequest

    with workdir() as root:
        universe = tickers(n_tickers)
        seed_lake(root / "lake.duckdb", universe, 320)
        settings = settings_for(root, universe)
        _seed_book(settings, universe, n_strategies, n_portfolios)
        services = Services.create(AppContext(settings))
        services.start()
        days = [d.date() for d in pd.bdate_range(end=date(2026, 9, 25), periods=ticks + 1)]
        durations = []
        try:
            services.ticks.run(TickRequest(as_of=days[0]))  # warm-up: imports, caches
            state_before = dir_bytes(settings.state.path) + dir_bytes(
                Path(str(settings.state.path) + "-wal")
            )
            for day in days[1:]:
                started = time.perf_counter()
                services.ticks.run(TickRequest(as_of=day))
                durations.append(time.perf_counter() - started)
        finally:
            services.shutdown()
        from stonks.store.state import SqliteState

        with SqliteState(settings.state.path) as state:
            state.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        state_after = dir_bytes(settings.state.path)
        median = statistics.median(durations)
        return {
            "strategies": n_strategies,
            "portfolios": n_portfolios,
            "tickers": n_tickers,
            "tick_seconds": round(median, 3),
            "tick_seconds_min": round(min(durations), 3),
            "seconds_per_portfolio": round(median / n_portfolios, 3),
            "seconds_per_strategy": round(median / n_strategies, 3),
            "state_bytes_per_tick": max(0, round((state_after - state_before) / len(durations))),
        }


def bench_tick(
    strategies: Sequence[int] = (1, 5, 20),
    portfolios: Sequence[int] = (1, 5, 20),
    *,
    n_tickers: int = 30,
    ticks: int = 4,
) -> list[dict[str, Any]]:
    """Strategies grow with one portfolio, then portfolios grow with 5 strategies."""
    runs = [bench_tick_once(s, 1, n_tickers=n_tickers, ticks=ticks) for s in strategies]
    mid = 5 if 5 in strategies else strategies[0]
    runs += [
        bench_tick_once(mid, p, n_tickers=n_tickers, ticks=ticks) for p in portfolios if p != 1
    ]
    return runs


def bench_tick_full(ticks: int = 2) -> dict[str, Any]:
    """The largest install the tick must serve (REQ-QUAL-PERF-5)."""
    return bench_tick_once(20, 50, n_tickers=500, ticks=ticks)


def bench_tick_reads(
    n_strategies: int = 20, n_tickers: int = 100, *, ticks: int = 3
) -> dict[str, Any]:
    """The signal phase of ``n_strategies`` Momentum strategies over
    ``n_tickers``, with a read counter on the lake (performance plan rows
    1, 10 and 30). Budget: at most one bar read and one corporate-action
    read per ticker per tick, as a hard count."""
    from stonks.production.ranker import Ranker
    from stonks.store.lake import DuckDBLake
    from stonks.strategies.examples.momentum import Momentum

    class _Registry:
        def __init__(self, ids: Sequence[str]) -> None:
            self.ids = list(ids)

        def list_all(self, status: str | None = None) -> list[Any]:
            return [type("H", (), {"id": sid, "class_path": "bench"})() for sid in self.ids]

        def load(self, sid: str) -> Any:
            i = self.ids.index(sid)
            return Momentum({"lookback_days": 40 + 5 * i, "skip_days": 5, "allocation": 0.5})

    with workdir() as root:
        universe = tickers(n_tickers)
        seed_lake(root / "lake.duckdb", universe, 320)
        lake = DuckDBLake(root / "lake.duckdb", read_only=True)
        counts = {"bars": 0, "actions": 0}
        get_bars, get_actions = lake.get_bars, lake.get_corporate_actions

        def counting_bars(*a: Any, **k: Any) -> Any:
            counts["bars"] += 1
            return get_bars(*a, **k)

        def counting_actions(*a: Any, **k: Any) -> Any:
            counts["actions"] += 1
            return get_actions(*a, **k)

        lake.get_bars = counting_bars  # type: ignore[method-assign]
        lake.get_corporate_actions = counting_actions  # type: ignore[method-assign]
        registry = _Registry([f"mom_{i:02d}" for i in range(n_strategies)])
        days = [d.date() for d in pd.bdate_range(end=date(2026, 9, 25), periods=ticks + 1)]
        durations, reads = [], []
        try:
            for i, day in enumerate(days):
                counts.update(bars=0, actions=0)
                started = time.perf_counter()
                Ranker(registry=registry, lake=lake, universe=universe).score(day)  # type: ignore[arg-type]
                if i:  # the first is a warm-up: imports, DuckDB caches
                    durations.append(time.perf_counter() - started)
                    reads.append(dict(counts))
        finally:
            lake.close()
    worst = max(reads, key=lambda r: r["bars"] + r["actions"])
    return {
        "strategies": n_strategies,
        "tickers": n_tickers,
        "signal_seconds": round(statistics.median(durations), 3),
        "bar_reads_per_ticker": round(worst["bars"] / n_tickers, 2),
        "action_reads_per_ticker": round(worst["actions"] / n_tickers, 2),
        "within_budget": worst["bars"] <= n_tickers and worst["actions"] <= n_tickers,
    }


# ---- lab ------------------------------------------------------------------------------


def bench_lab(
    presets: Sequence[str] = ("quick", "standard", "promotion"),
    *,
    n_tickers: int = 10,
    days: int = 500,
    budget: int = 10,
    workers: int = 1,
) -> list[dict[str, Any]]:
    """Seconds per momentum lab run for each survival preset."""
    from stonks.app.context import AppContext
    from stonks.app.lab import LabRunRequest
    from stonks.app.services import Services
    from stonks.app.strategies import StrategyRef

    with workdir() as root:
        universe = tickers(n_tickers)
        seed_lake(root / "lake.duckdb", universe, days)
        settings = settings_for(root, universe, lab_workers=workers)
        services = Services.create(AppContext(settings))
        services.start()
        span = pd.bdate_range(end=date(2026, 9, 25), periods=days)
        out = []
        try:
            for preset in presets:
                request = LabRunRequest(
                    strategy=StrategyRef(class_path="stonks.strategies.examples.momentum:Momentum"),
                    universe=universe,
                    start=span[0].date(),
                    end=span[-1].date(),
                    tuner="random",
                    budget=budget,
                    preset=preset,  # type: ignore[arg-type]
                    benchmark="EW",
                    preflight=False,
                )
                started = time.perf_counter()
                view = services.lab.run_lab(request)
                out.append(
                    {
                        "preset": preset,
                        "tickers": n_tickers,
                        "bars": days,
                        "budget": budget,
                        "workers": workers,
                        "tests": len(view.survival_reports),
                        "seconds": round(time.perf_counter() - started, 1),
                    }
                )
        finally:
            services.shutdown()
        return out


# ---- ingest ---------------------------------------------------------------------------


def last_closes(path: Path) -> dict[str, float]:
    """Each ticker's latest stored close."""
    from stonks.store.lake import DuckDBLake

    with DuckDBLake(path) as lake:
        frame = lake.sql("SELECT ticker, arg_max(close, date) AS close FROM prices GROUP BY ticker")
    return {str(t): float(c) for t, c in zip(frame["ticker"], frame["close"], strict=True)}


def bench_source(closes: Mapping[str, float]) -> Any:
    """A vendor that answers one daily bar per ticker, near its last close."""
    from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
    from stonks.ingest.sources.base import DataSource, DataSourceError

    class BenchSource(DataSource):
        source_id = "bench"

        def list_tickers(self, exchange: str) -> list[str]:
            return sorted(closes)

        def fetch_prices(
            self, ticker: str, since: date | None = None, until: date | None = None
        ) -> list[RawPriceBar]:
            day = until or since
            if day is None or ticker not in closes:
                return []
            close = closes[ticker] * (1.0 + 0.001 * (day.toordinal() % 5 - 2))
            return [
                RawPriceBar(
                    ticker=ticker,
                    date=day,
                    open=close,
                    high=close * 1.01,
                    low=close * 0.99,
                    close=close,
                    adj_close=close,
                    volume=1_000_000,
                )
            ]

        def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
            raise DataSourceError("the benchmark source has prices only")

    return BenchSource()


def bench_ingest(
    n_tickers: int = 5000,
    *,
    history_days: int = 260,
    runs: int = 3,
    backend: BarBackendName = "duckdb",
    keep: Path | None = None,
) -> dict[str, Any]:
    """Seconds for the daily prices ingest of ``n_tickers`` (one new bar each)
    into a lake that already holds ``history_days`` of bars: the pipeline's
    quality check, the adjustment check and the indexed upsert
    (REQ-DATA-STORE-16). One run per business day after the seeded history.
    ``backend`` is the bar store: the DuckDB table or the Parquet files the
    owner's lake uses (performance plan row 9)."""
    from stonks.ingest.pipeline import IngestPipeline
    from stonks.store.lake import DuckDBLake

    end = date(2026, 9, 25)
    with workdir(keep) as root:
        path = root / "lake.duckdb"
        names = tickers(n_tickers)
        seed_lake(path, names, history_days, end=end)
        if backend == "parquet":
            with DuckDBLake(path) as lake:
                lake.migrate_bars_to_parquet()
        source = bench_source(last_closes(path))
        days = [d.date() for d in pd.bdate_range(start=end, periods=runs + 1)][1:]
        seconds: list[float] = []
        failed = 0
        with DuckDBLake(path) as lake:
            pipeline = IngestPipeline(source, lake, clock=lambda: datetime(2027, 1, 4, tzinfo=UTC))
            for day in days:
                started = time.perf_counter()
                result = pipeline.run_prices(names, since=day, until=day)
                seconds.append(time.perf_counter() - started)
                failed += result.tickers_failed
            stored = int(
                lake.sql("SELECT count(*) AS n FROM prices WHERE date > ?", [end])["n"].iloc[0]
            )
        return {
            "tickers": n_tickers,
            "history_days": history_days,
            "backend": backend,
            "runs": runs,
            "bars_stored": stored,
            "tickers_failed": failed,
            "seconds": round(min(seconds), 3),
            "seconds_max": round(max(seconds), 3),
            "seconds_per_1000_tickers": round(min(seconds) / n_tickers * 1000, 3),
        }


def history_source(years: int, *, end: date) -> Any:
    """A vendor that answers ``years`` of daily bars for any ticker: what a
    backfill fetches for a ticker new to the lake."""
    from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
    from stonks.ingest.sources.base import DataSource, DataSourceError

    days = [d.date() for d in pd.bdate_range(end=end, periods=years * TRADING_DAYS)]

    class HistorySource(DataSource):
        source_id = "bench"

        def list_tickers(self, exchange: str) -> list[str]:
            return []

        def fetch_prices(
            self, ticker: str, since: date | None = None, until: date | None = None
        ) -> list[RawPriceBar]:
            rng = np.random.default_rng(sum(map(ord, ticker)))
            close = 50.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(days))))
            return [
                RawPriceBar(
                    ticker=ticker,
                    date=day,
                    open=float(c),
                    high=float(c) * 1.01,
                    low=float(c) * 0.99,
                    close=float(c),
                    adj_close=float(c),
                    volume=1_000_000,
                )
                for day, c in zip(days, close, strict=True)
                if (since is None or day >= since) and (until is None or day <= until)
            ]

        def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
            raise DataSourceError("the benchmark source has prices only")

    return HistorySource()


def bench_ingest_history(
    n_tickers: int = 20,
    *,
    years: int = 27,
    runs: int = 2,
    backend: BarBackendName = "parquet",
    keep: Path | None = None,
) -> dict[str, Any]:
    """Seconds to ingest the whole daily history (``years`` of bars) of
    ``n_tickers`` tickers new to the lake, the way a backfill fills it. On
    the Parquet store each ticker writes one file per year (performance
    plan rows 9 and 28). Every run takes new tickers into the same lake."""
    from stonks.ingest.pipeline import IngestPipeline
    from stonks.store.lake import DuckDBLake

    end = date(2026, 9, 25)
    source = history_source(years, end=end)
    with workdir(keep) as root:
        path = root / "lake.duckdb"
        seed_lake(path, [], 0, end=end)
        if backend == "parquet":
            with DuckDBLake(path) as lake:
                lake.migrate_bars_to_parquet()
        seconds: list[float] = []
        failed = 0
        with DuckDBLake(path) as lake:
            pipeline = IngestPipeline(source, lake, clock=lambda: datetime(2027, 1, 4, tzinfo=UTC))
            for run in range(runs):
                names = [f"H{run}{i:04d}.US" for i in range(n_tickers)]
                started = time.perf_counter()
                result = pipeline.run_prices(names)
                seconds.append(time.perf_counter() - started)
                failed += result.tickers_failed
            stored = int(lake.sql("SELECT count(*) AS n FROM prices")["n"].iloc[0])
        return {
            "tickers": n_tickers,
            "years": years,
            "backend": backend,
            "runs": runs,
            "bars_stored": stored,
            "tickers_failed": failed,
            "seconds": round(min(seconds), 3),
            "seconds_max": round(max(seconds), 3),
            "seconds_per_ticker": round(min(seconds) / n_tickers, 3),
        }


# ---- bar reads ------------------------------------------------------------------------


def bench_bars(
    n_tickers: int = 50,
    *,
    years: int = 20,
    samples: int = 200,
    rounds: int = 3,
    keep: Path | None = None,
) -> dict[str, Any]:
    """p95 seconds of ``GET /api/market/bars`` for one ticker's ``years`` of
    daily bars on the Parquet store (REQ-DATA-STORE-15), alone and while a
    daily prices ingest of all ``n_tickers`` writes in the same process, the
    way ``stonks serve`` runs one (REQ-DATA-PERF-3). Reads of both kinds take
    turns over ``rounds``, so a slow moment of the machine hits both."""
    from fastapi.testclient import TestClient

    from stonks.api import create_app
    from stonks.app.context import AppContext
    from stonks.config import ApiConfig
    from stonks.ingest.pipeline import IngestPipeline
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    end = date(2026, 9, 25)
    names = tickers(n_tickers)
    bars = years * TRADING_DAYS
    params = {"ticker": names[0], "limit": bars}
    with workdir(keep) as root:
        settings = settings_for(root, names)
        settings.api = ApiConfig(ui_dist=root / "no-dist", open_reads_on_loopback=True)
        seed_lake(settings.lake.path, names, bars, end=end)
        with DuckDBLake(settings.lake.path) as lake:
            lake.migrate_bars_to_parquet()
            source = bench_source(last_closes(settings.lake.path))
        with SqliteState(settings.state.path) as state:
            state.migrate()
        days = iter(d.date() for d in pd.bdate_range(start=end, periods=10_000)[1:])
        stop = threading.Event()
        written = {"runs": 0, "failed": 0}

        def write() -> None:
            with context.lake() as lake:
                pipeline = IngestPipeline(
                    source, lake, clock=lambda: datetime(2070, 1, 6, tzinfo=UTC)
                )
                while not stop.is_set():
                    day = next(days)
                    result = pipeline.run_prices(names, since=day, until=day)
                    written["runs"] += 1
                    written["failed"] += result.tickers_failed

        def read(client: TestClient, into: list[float]) -> None:
            for _ in range(max(1, samples // rounds)):
                started = time.perf_counter()
                answer = client.get("/api/market/bars", params=params)
                into.append(time.perf_counter() - started)
                answer.raise_for_status()
                if len(answer.json()["bars"]) != bars:
                    raise RuntimeError(f"expected {bars} bars, got {len(answer.json()['bars'])}")

        alone: list[float] = []
        busy: list[float] = []
        context = AppContext(settings)
        with TestClient(
            create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
        ) as client:
            read(client, [])  # warm up
            for _ in range(rounds):
                read(client, alone)
                stop.clear()
                writer = threading.Thread(target=write)
                writer.start()
                read(client, busy)
                stop.set()
                writer.join()
    return {
        "tickers": n_tickers,
        "bars": bars,
        "samples": len(alone),
        "p50_seconds": round(_quantile(alone, 0.5), 4),
        "p95_seconds": round(_quantile(alone, 0.95), 4),
        "busy_p50_seconds": round(_quantile(busy, 0.5), 4),
        "busy_p95_seconds": round(_quantile(busy, 0.95), 4),
        "busy_max_seconds": round(max(busy), 4),
        "ingest_runs": written["runs"],
        "tickers_failed": written["failed"],
    }


# ---- risk step ------------------------------------------------------------------------

#: Every optional risk rule switched on, with limits loose enough that the
#: rules do their full work and still let most orders through
#: (REQ-PORT-RULE-23). ``tests/unit/test_tools_benchmark.py`` checks that no
#: registered rule is left off, so a new rule must be added here.
ALL_RULES_POLICY: dict[str, Any] = {
    "max_open_positions": 400,
    "max_weight_per_ticker": 0.05,
    "max_weight_per_asset_class": {"equity": 1.0},
    "cash_buffer_fraction": 0.01,
    "min_order_notional": 50.0,
    "rules": {
        "max_holding": {"max_holding_bars": 400},
        "drawdown_scaling": {"schedule": [[0.2, 0.75], [0.3, 0.5]]},
        "portfolio_vol": {"vol_cap": 0.6, "shock_cap": 0.6},
        "risk_per_position": {"max_risk": 0.05, "max_var": 0.2},
        "sector_cap": {"max_weight_per_sector": 0.5},
        "liquidity": {"max_pct_adv": 0.1, "min_median_dollar_volume": 1000.0, "max_amihud": 10.0},
        "circuit_breaker": {
            "max_day_loss": 0.5,
            "max_week_loss": 0.6,
            "max_month_loss": 0.7,
            "max_drawdown_halt": 0.8,
        },
        "operational_halt": {"max_bar_age_days": 30},
        "margin_call": {"enabled": True},
        "squeeze_guard": {"max_adverse_pct": 0.9, "atr_multiple": 20.0, "spike_pct": 0.9},
        "gross_exposure": {"max_gross": 2.0},
        "net_exposure": {"min_net": -1.0, "max_net": 1.5},
        "short_caps": {"max_short_weight": 0.05, "max_short_total": 0.5},
        "borrow_check": {"enabled": True, "max_borrow_fee": 0.5},
        "option_greek_limits": {"max_dollar_delta": 1e9},
        "option_max_loss": {"max_loss_total": 1e9},
        "option_margin": {"enabled": True},
        "short_option_guard": {"enabled": True},
        "capital_ramp": {"enabled": True},
        "live_notional_caps": {"max_order_notional": 1e9, "max_day_notional": 1e9},
        "price_band": {"band_pct": 0.5},
        "max_orders_per_run": {"max_opening_orders": 1000, "max_closing_orders": 1000},
        "account_rules": {"enabled": True},
        "stop_cooldown": {"cooldown_days": 3},
        "stop_guard": {"max_stops": 50},
        "losing_lock": {"max_consecutive_losses": 50, "max_loss_pct": 0.9},
        "style_exposure": {"max_abs_exposure": 10.0},
        "protective_stops": {"enabled": True},
        "intraday_loss_limit": {"max_loss": 0.5},
        "intraday_drawdown": {"schedule": [[0.2, 0.5]]},
        "intraday_order_rate": {"max_orders_per_minute": 1000},
        "intraday_stale_data": {"max_bar_age_seconds": 3600},
        "manual_discipline": {"enabled": True},
        "tradable_scope": {"asset_classes": ["equity", "crypto", "commodity", "bond"]},
    },
}


def all_rules_policy() -> Any:
    from stonks.config import RiskPolicy

    return RiskPolicy.model_validate(ALL_RULES_POLICY)


def rules_left_off(policy: Any) -> list[str]:
    """Registered rules ``policy`` does not switch on."""
    from stonks.production.rules import registered_rules

    return [r.name for r in registered_rules() if not r.enabled(policy)]


def risk_book(n_positions: int = 100, *, bars: int = 260, seed: int = 11) -> dict[str, Any]:
    """A book holding ``n_positions`` tickers with a year of bars, and a
    rebalance: a fifth of the holdings sold, two fifths topped up, and as
    many new tickers bought as were sold, plus a few."""
    from stonks.core.types import Order, Portfolio
    from stonks.production.rules import RiskContext

    rng = np.random.default_rng(seed)
    held = tickers(n_positions)
    new = [f"N{i:04d}.US" for i in range(max(1, n_positions * 2 // 5))]
    universe = [*held, *new]
    days = pd.bdate_range(end=date(2026, 9, 25), periods=bars)
    history: dict[str, pd.DataFrame] = {}
    prices: dict[str, float] = {}
    for ticker in universe:
        close = 50.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, bars)))
        history[ticker] = pd.DataFrame(
            {
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": 1_000_000.0,
            },
            index=pd.DatetimeIndex(days, name="date"),
        )
        prices[ticker] = float(close[-1])
    positions = {t: round(1_500.0 / prices[t], 2) for t in held}
    portfolio = Portfolio(cash=200_000.0, positions=positions)
    equity = portfolio.total_value(prices)
    curve = [(d.date(), equity * (1.0 + 0.0002 * i)) for i, d in enumerate(days)]
    orders: list[Order] = []
    for i, ticker in enumerate(held):
        if i % 5 == 0:
            orders.append(_order(ticker, "sell", positions[ticker] / 2))
        elif i % 5 in (1, 2):
            orders.append(_order(ticker, "buy", round(300.0 / prices[ticker], 2)))
    orders += [_order(t, "buy", round(800.0 / prices[t], 2)) for t in new]
    policy = all_rules_policy()
    classes = dict.fromkeys(universe, "equity")
    context = RiskContext(
        portfolio=portfolio,
        prices=prices,
        asset_classes=classes,
        policy=policy,
        history=history,
        sectors={t: f"sector{i % 11}" for i, t in enumerate(universe)},
        equity_curve=curve,
        entry_dates={t: days[i % 200].date() for i, t in enumerate(held)},
        volumes=dict.fromkeys(universe, 1_000_000.0),
        as_of=days[-1].date(),
    )
    return {
        "orders": orders,
        "portfolio": portfolio,
        "prices": prices,
        "classes": classes,
        "policy": policy,
        "context": context,
    }


def _order(ticker: str, side: str, quantity: float) -> Any:
    from stonks.core.types import Order

    return Order(client_id=f"bench:{side}:{ticker}", ticker=ticker, side=side, quantity=quantity)  # type: ignore[arg-type]


def bench_risk(n_positions: int = 100, *, repeats: int = 5) -> dict[str, Any]:
    """Seconds for the whole risk step of one book with every optional rule
    on (REQ-PORT-RULE-23): best of ``repeats``, and the slowest rule."""
    from stonks.production.risk import apply_risk

    book = risk_book(n_positions)
    seconds: list[float] = []
    result = None
    for _ in range(repeats):
        started = time.perf_counter()
        result = apply_risk(
            book["orders"],
            book["portfolio"],
            book["prices"],
            book["classes"],
            book["policy"],
            context=book["context"],
        )
        seconds.append(time.perf_counter() - started)
    assert result is not None
    timings = result.rule_seconds
    slowest = max(timings, key=timings.__getitem__) if timings else None
    return {
        "positions": n_positions,
        "orders_in": len(book["orders"]),
        "orders_out": len(result.orders),
        "rules_run": len(timings),
        "rules_failed": sorted(result.failed_rules),
        "seconds": round(min(seconds), 4),
        "seconds_max": round(max(seconds), 4),
        "slowest_rule": slowest,
        "slowest_rule_seconds": round(timings[slowest], 4) if slowest else 0.0,
    }


# ---- option pricing -------------------------------------------------------------------

#: The p95 one expiry's IV and Greeks should stay under (REQ-ADV-OPTPRICE-10).
OPTION_PRICING_BUDGET = 2.0


def option_expiry_quotes(n_contracts: int = 200) -> list[Any]:
    """One expiry of ``n_contracts`` American equity options (calls and puts
    on a 1 percent strike grid with a put skew), quoted without a vendor
    vol, so every vol is solved from the mark."""
    from stonks.core.options import OptionContract
    from stonks.options.chain import OptionQuote
    from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource

    as_of, expiry, spot = date(2026, 1, 5), date(2026, 2, 20), 100.0
    each_side = max(n_contracts // 4, 1)
    spec = SyntheticChainSpec(strikes_each_side=each_side, strike_step_pct=0.01, skew=0.3)
    source = SyntheticOptionSource({"BENCH.US": {as_of: spot}}, spec)
    quotes: list[Any] = []
    for strike in source.strikes("BENCH.US", spot):
        for right in ("call", "put"):
            row = source.quote("BENCH.US", as_of, spot, expiry, strike, right)
            contract = OptionContract("BENCH.US", expiry, strike, right, style="american")
            quotes.append(
                OptionQuote(
                    contract, as_of, bid=row.bid, ask=row.ask, last=row.last, underlying_price=spot
                )
            )
    return quotes[:n_contracts]


def bench_option_pricing(n_contracts: int = 200, *, samples: int = 20) -> dict[str, Any]:
    """Seconds to solve the implied vol and Greeks of one expiry of
    ``n_contracts`` contracts (REQ-ADV-OPTPRICE-10), the way the chain page
    does: p50 and p95 over ``samples`` runs after one warm-up."""
    from stonks.options.analytics import analyze

    quotes = option_expiry_quotes(n_contracts)
    results = [analyze(q, 100.0) for q in quotes]  # warm-up: imports, caches
    seconds: list[float] = []
    for _ in range(samples):
        started = time.perf_counter()
        results = [analyze(q, 100.0) for q in quotes]
        seconds.append(time.perf_counter() - started)
    p95 = float(np.percentile(seconds, 95))
    return {
        "contracts": len(quotes),
        "solved": sum(1 for r in results if r.iv is not None),
        "samples": samples,
        "p50_seconds": round(float(np.percentile(seconds, 50)), 4),
        "p95_seconds": round(p95, 4),
        "budget_seconds": OPTION_PRICING_BUDGET,
        "over_budget": p95 > OPTION_PRICING_BUDGET,
    }


# ---- construction ---------------------------------------------------------------------

#: The budget of REQ-PORT-CON-20, in seconds, on the reference PC.
CONSTRUCTION_BUDGET = 2.0
_SHIPPED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.toml"
#: The constructors timed: the shipped default, a plain one and the two
#: that work out a covariance matrix of every name.
CONSTRUCTION_METHODS = ("single_winner", "equal_weight_top_n", "erc", "hrp")


class _BenchDecider:
    """Buys its best picks in equal parts (the ``single_winner`` route)."""

    def decide(
        self, my_picks: Sequence[tuple[float, str]], portfolio: Any, prices: Any, as_of: Any
    ) -> list[Any]:
        top = my_picks[:20]
        return [_order(t, "buy", portfolio.cash / len(top) / prices[t]) for _, t in top]


def bench_construction(
    n_tickers: int = 500,
    n_strategies: int = 10,
    *,
    methods: Sequence[str] = CONSTRUCTION_METHODS,
    repeats: int = 3,
) -> dict[str, Any]:
    """Seconds of ``build_orders`` for one book with every ticker scored by
    every strategy and the shipped risk rules on (REQ-PORT-CON-20): best of
    ``repeats`` per constructor, and the slowest of them."""
    from stonks.config import load_settings
    from stonks.portfolio.pipeline import BookInput, MarketView, build_orders, vols_from_history
    from stonks.portfolio.settings import ConstructionSettings

    held = max(1, n_tickers // 50)
    # names and bars for every ticker
    book = risk_book(n_tickers)
    names = tickers(n_tickers)
    history = {t: book["context"].history[t] for t in names}
    prices = {t: book["prices"][t] for t in names}
    positions = {t: book["portfolio"].positions[t] for t in names[:held]}
    portfolio = type(book["portfolio"])(cash=200_000.0, positions=positions)
    rng = np.random.default_rng(5)
    signals = {
        f"s{i:02d}": dict(zip(names, rng.normal(0.01, 0.02, n_tickers).tolist(), strict=True))
        for i in range(n_strategies)
    }
    closes = pd.DataFrame({t: frame["close"] for t, frame in history.items()})
    market = MarketView(
        as_of=book["context"].as_of,
        prices=prices,
        volumes=dict.fromkeys(names, 1_000_000.0),
        asset_classes=dict.fromkeys(names, "equity"),
        vols_annual=vols_from_history(history),
        returns_history=closes.pct_change().iloc[1:],
    )
    policy = load_settings(_SHIPPED_CONFIG).production.risk
    equity = portfolio.total_value(prices)
    context = replace(
        book["context"],
        # flat at this book's value, so the drawdown rules let it open
        equity_curve=[(day, equity) for day, _ in book["context"].equity_curve],
        portfolio=portfolio,
        prices=prices,
        policy=policy,
        history=history,
    )
    seconds: dict[str, float] = {}
    orders: dict[str, int] = {}
    for method in methods:
        inputs = BookInput(
            portfolio=portfolio,
            construction=ConstructionSettings(method=method),
            risk=policy,
            risk_context=context,
        )
        best = math.inf
        for _ in range(max(1, repeats)):
            started = time.perf_counter()
            result = build_orders(signals, inputs, market, strategies=lambda _sid: _BenchDecider())
            best = min(best, time.perf_counter() - started)
            orders[method] = len(result.orders)
        seconds[method] = round(best, 4)
    slowest = max(seconds, key=seconds.__getitem__)
    over = [
        f"build_orders with {m} took {s:.2f} s, over the {CONSTRUCTION_BUDGET:g} s budget"
        for m, s in seconds.items()
        if s > CONSTRUCTION_BUDGET
    ]
    return {
        "tickers": n_tickers,
        "strategies": n_strategies,
        "seconds_by_constructor": seconds,
        "orders_by_constructor": orders,
        "slowest": slowest,
        "seconds": seconds[slowest],
        "over_budget": over,
    }


# ---- ticket approval ------------------------------------------------------------------


def bench_tickets(
    batch: int = 50, *, batches: int = 20, backlog: int = 5000, keep: Path | None = None
) -> dict[str, Any]:
    """Seconds to approve a batch of ``batch`` tickets (REQ-EXEC-TKT-17), no
    broker involved: the all-or-none decision, its audit rows and the
    re-read, over ``batches`` batches on a ticket table that already holds
    ``backlog`` decided tickets. Reports p50, p95 and the worst batch."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
    from stonks.production.tickets import SubmitWindow, decide_tickets, write_tickets
    from stonks.store.state import SqliteState

    now = datetime(2026, 9, 25, 12, tzinfo=UTC)
    window = SubmitWindow(submit_after=now, expires_at=now + timedelta(days=3))
    seconds: list[float] = []
    with workdir(keep) as root, SqliteState(root / "state.sqlite") as state:
        state.migrate()

        def write(prefix: str, n: int, hold: Any) -> list[str]:
            orders = [_order(f"T{i % 500:04d}.US", "buy", 10.0) for i in range(n)]
            orders = [replace(o, client_id=f"{prefix}:{i}") for i, o in enumerate(orders)]
            written = write_tickets(
                state,
                orders,
                portfolio_id=DEFAULT_PORTFOLIO_ID,
                tick_id=prefix,
                as_of=now.date(),
                window=window,
                hold=lambda _o: hold,
                now=now,
            )
            return [t.id for t in written]

        if backlog:
            write("backlog", backlog, None)
        for b in range(batches):
            ids = write(f"batch{b}", batch, "approve_mode")
            started = time.perf_counter()
            decided = decide_tickets(state, ids, approve=True, actor="bench", now=now)
            seconds.append(time.perf_counter() - started)
            assert len(decided) == batch and all(t.status == "approved" for t in decided)
    return {
        "batch": batch,
        "batches": batches,
        "backlog": backlog,
        "seconds": round(_quantile(seconds, 0.5), 4),
        "p95_seconds": round(_quantile(seconds, 0.95), 4),
        "max_seconds": round(max(seconds), 4),
    }


# ---- manual order preview -------------------------------------------------------------


class _PreviewBroker:
    """A fake broker that takes ``delay`` seconds for every answer."""

    def __init__(self, positions: Mapping[str, float], delay: float) -> None:
        self.positions, self.delay = dict(positions), delay

    def _wait(self) -> None:
        time.sleep(self.delay)

    def fetch_portfolio(self) -> Any:
        from stonks.core.types import Portfolio

        self._wait()
        return Portfolio(cash=100_000.0, positions=dict(self.positions))

    def fetch_account(self) -> Any:
        from stonks.execution.brokers.base import LiveAccountState

        self._wait()
        return LiveAccountState(
            equity=200_000.0,
            cash=100_000.0,
            settled_cash=100_000.0,
            available_funds=100_000.0,
            buying_power=100_000.0,
            currency="USD",
            account_type="cash",
        )

    def quotes(self, names: Sequence[str]) -> Any:
        from stonks.execution.brokers.base import Quote

        self._wait()
        now = datetime.now(UTC)
        return {
            t: Quote(ticker=t, last=50.0, bid=49.9, ask=50.1, as_of=now, delayed=True)
            for t in names
        }

    def what_if(self, order: Any) -> Any:
        from stonks.execution.brokers.base import MarginPreview

        self._wait()
        return MarginPreview(
            client_id=order.client_id,
            initial_margin_change=500.0,
            maintenance_margin_change=500.0,
            equity_with_loan_after=200_000.0,
            commission=1.0,
            commission_currency="USD",
        )

    def get_order_state(self, client_id: str) -> None:
        return None

    def place_order(self, order: Any) -> None:
        raise AssertionError("a preview never sends an order")

    def reconcile(self) -> list[Any]:
        return []


def bench_preview(
    positions: int = 100, *, samples: int = 20, broker_delay: float = 0.2, keep: Path | None = None
) -> dict[str, Any]:
    """Seconds one manual order preview takes through the service
    (REQ-EXEC-MAN-19): on a paper book, and on a book at a fake broker that
    takes ``broker_delay`` seconds for each of its four answers and holds
    ``positions`` names. Reports p50 and p95 of each. Closes are current, so
    the stale price guard never answers early."""
    from stonks.accounts import DEFAULT_OWNER_ID, Role, Scope
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.app.context import AppContext
    from stonks.app.manual_orders import ManualOrderRequest, ManualOrdersService
    from stonks.store.state import SqliteState

    names = tickers(max(positions, 1) + 1)
    day = datetime.now(UTC).date()
    with workdir(keep) as root:
        seed_lake(root / "lake.duckdb", names, TRADING_DAYS, end=day)
        settings = settings_for(root, names)
        scope = Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)
        with SqliteState(settings.state.path) as state:
            state.migrate()
            books = PortfolioRepository(state)
            paper = books.create(scope, name="Paper", initial_cash=100_000.0)
            live = books.create(scope, name="Live", kind="broker", initial_cash=100_000.0)
        broker = _PreviewBroker(dict.fromkeys(names[:-1], 10.0), broker_delay)
        service = ManualOrdersService(AppContext(settings), brokers=lambda _account: broker)  # type: ignore[arg-type,return-value]

        def timed(portfolio_id: str) -> list[float]:
            out = []
            for _ in range(samples):
                # a close of a held name: no opening rule answers before the what-if
                body = ManualOrderRequest(
                    portfolio_id=portfolio_id,
                    ticker=names[0],
                    side="sell" if portfolio_id == live.id else "buy",
                    quantity=5,
                    reason="benchmark",
                )
                started = time.perf_counter()
                answer = service.preview(scope, body)
                out.append(time.perf_counter() - started)
                assert answer.status == "preview"
                assert (answer.broker is not None) == (portfolio_id == live.id)
            return out

        runs = {"paper": timed(paper.id), "live": timed(live.id)}
    return {
        "positions": positions,
        "samples": samples,
        "broker_delay_seconds": broker_delay,
        **{
            f"{name}_{label}seconds": round(_quantile(values, q), 4)
            for name, values in runs.items()
            for label, q in (("", 0.5), ("p95_", 0.95))
        },
    }


# ---- rule backtests --------------------------------------------------------------------


def bench_rules(
    n_tickers: int = 10,
    *,
    bars: int = TRADING_DAYS,
    templates: Sequence[str] = ("sma_trend_following", "rsi_mean_reversion"),
    repeats: int = 3,
    keep: Path | None = None,
) -> dict[str, Any]:
    """Seconds of one backtest of a Studio template over 252 daily bars, the
    best of ``repeats`` (REQ-FLOW-SPEED-1)."""
    from stonks.app.lab import BacktestRequest, backtest_report
    from stonks.app.strategies import StrategyRef
    from stonks.store.lake import DuckDBLake
    from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
    from stonks.strategies.rules import TEMPLATES

    names = tickers(n_tickers)
    out: dict[str, Any] = {"tickers": n_tickers, "bars": bars}
    with workdir(keep) as root:
        seed_lake(root / "lake.duckdb", names, bars * 2)
        days = pd.bdate_range(end=date(2026, 9, 25), periods=bars)
        settings = settings_for(root, names)
        lake = DuckDBLake(root / "lake.duckdb")
        try:
            for name in templates:
                spec = TEMPLATES[name].spec
                request = BacktestRequest(
                    strategy=StrategyRef(
                        class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": spec}
                    ),
                    universe=names,
                    start=days[0].date(),
                    end=days[-1].date(),
                )
                took = []
                for _ in range(repeats):
                    strategy = RuleStrategy({"spec": spec})
                    started = time.perf_counter()
                    backtest_report(settings, strategy, request, lake)
                    took.append(time.perf_counter() - started)
                out[name] = round(min(took), 3)
        finally:
            lake.close()
    return out


# ---- Strategy Studio flows ------------------------------------------------------------


def _flow_document(template: str) -> dict[str, Any]:
    from stonks.strategies.flow.rules_v1 import open_rules
    from stonks.strategies.rules import TEMPLATES

    opened = open_rules(TEMPLATES[template].spec, made_on="2026-12-18")
    return opened.document.model_dump(mode="json", by_alias=True, exclude_none=True)


def _measure_ids(document: Mapping[str, Any]) -> list[str]:
    return [b["id"] for b in document["blocks"] if str(b["kind"]).startswith("measure.")]


def bench_flow_values(
    n_names: int = 20,
    *,
    shown: int = 500,
    template: str = "rsi_mean_reversion",
    repeats: int = 20,
) -> dict[str, Any]:
    """Seconds to work out every block's value for ``n_names`` names and
    ``shown`` bars (REQ-FLOW-SPEED-2): the first open with a cold cache,
    then p95 of a change to one measure's setting with a warm cache. Runs in
    this process, as the preview worker does, on synthetic bars."""
    from stonks.strategies.flow.values import SeriesCache, ValuesRequest, block_values
    from stonks.strategies.rules.sample import synthetic_bars
    from stonks.strategies.rules.series import NameBars

    document = _flow_document(template)
    names = [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(shown + 300, seed=i + 1, start="2023-01-02"))
        for i in range(n_names)
    ]
    cache = SeriesCache()
    request = ValuesRequest(
        document=document, names=names, ticker=names[0].ticker, shown_bars=shown
    )
    started = time.perf_counter()
    first = block_values(request, cache=cache)
    cold = time.perf_counter() - started
    measure = _measure_ids(document)[0]
    took: list[float] = []
    for i in range(repeats):
        changed = json.loads(json.dumps(document))
        for b in changed["blocks"]:
            if b["id"] == measure and isinstance(b.get("set", {}).get("period"), int):
                b["set"]["period"] = 30 + i  # a new setting each time: never cached
        started = time.perf_counter()
        block_values(replace(request, document=changed), cache=cache)
        took.append(time.perf_counter() - started)
    return {
        "names": n_names,
        "shown_bars": shown,
        "template": template,
        "blocks": len(document["blocks"]),
        "first_open_s": round(cold, 3),
        "one_setting_p50_s": round(_quantile(took, 0.5), 3),
        "one_setting_p95_s": round(_quantile(took, 0.95), 3),
        "worked_out": first.get("worked_out"),
    }


def bench_flow_open(blocks: int = 40, *, repeats: int = 20) -> dict[str, Any]:
    """Seconds the server takes to check a flow of ``blocks`` blocks and
    compile it, the work behind opening it in the Studio (REQ-FLOW-SPEED-6)."""
    from stonks.strategies.flow import check

    document = _flow_document("rsi_mean_reversion")
    extra = blocks - len(document["blocks"])
    for i in range(max(0, extra)):
        document["blocks"].append(
            {
                "id": f"m{i}",
                "kind": "measure.sma",
                "v": 1,
                "set": {"period": 5 + i},
                "in": {"prices": "names"},
            }
        )
    took = []
    for _ in range(repeats):
        started = time.perf_counter()
        found = check(document)
        took.append(time.perf_counter() - started)
    assert found.rules is not None, "the benchmark flow must compile"
    return {
        "blocks": len(document["blocks"]),
        "check_p50_s": round(_quantile(took, 0.5), 4),
        "check_p95_s": round(_quantile(took, 0.95), 4),
    }


def bench_quick_test(
    n_names: int = 20, *, years: int = 5, repeats: int = 3, keep: Path | None = None
) -> dict[str, Any]:
    """A quick test at its full size, 20 names over 5 years
    (REQ-FLOW-SPEED-3), with the whole-series form and with the indicator
    memo alone."""
    from stonks.strategies.rule_based import RuleStrategy

    bars = years * TRADING_DAYS
    fast = bench_rules(n_names, bars=bars, templates=("rsi_mean_reversion",), repeats=repeats)
    RuleStrategy.use_whole_series = False
    try:
        slow = bench_rules(n_names, bars=bars, templates=("rsi_mean_reversion",), repeats=1)
    finally:
        RuleStrategy.use_whole_series = True
    return {
        "names": n_names,
        "bars": bars,
        "whole_series_s": fast["rsi_mean_reversion"],
        "memo_s": slow["rsi_mean_reversion"],
    }


def bench_flow_day_step(
    n_names: int = 20,
    *,
    shown: int = 500,
    template: str = "sma_trend_following",
    steps: int = 30,
) -> dict[str, Any]:
    """Seconds to step the day view one trading day back, with a warm cache
    (REQ-FLOW-TRACE-4): the bars reach past the day, as the app hands them
    over, and the worker cuts them at each day. Includes the holdings
    replay, the next signal and "Why did it buy this?"."""
    from stonks.strategies.flow.values import SeriesCache, ValuesRequest, block_values
    from stonks.strategies.rules.sample import synthetic_bars
    from stonks.strategies.rules.series import NameBars

    document = _flow_document(template)
    names = [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(shown + 400, seed=i + 1, start="2022-01-03"))
        for i in range(n_names)
    ]
    stamps = names[0].timestamps
    cache = SeriesCache()

    def on(i: int) -> ValuesRequest:
        day = str(stamps[i])[:10]
        return ValuesRequest(document, names, names[0].ticker, shown_bars=shown, day=day)

    last = len(stamps) - 1
    started = time.perf_counter()
    first = block_values(on(last), cache=cache)
    cold = time.perf_counter() - started
    took: list[float] = []
    for k in range(1, steps + 1):
        started = time.perf_counter()
        block_values(on(last - k), cache=cache)
        took.append(time.perf_counter() - started)
    return {
        "names": n_names,
        "shown_bars": shown,
        "template": template,
        "first_open_s": round(cold, 3),
        "day_step_p50_s": round(_quantile(took, 0.5), 3),
        "day_step_p95_s": round(_quantile(took, 0.95), 3),
        "traced": first.get("trace") is not None,
    }


def _filed_facts(ticker: str, ends: Sequence[Any]) -> pd.DataFrame:
    """Every line item Stonks stores, as filed with the SEC for each quarter
    of ``ends``: the quarter, the year to date, the year, and the same
    quarter a year earlier restated in one filing of four."""
    from stonks.ingest.sources.sec_facts import LINE_ITEMS
    from stonks.store.lake import STATEMENT_COLUMNS

    held = set(STATEMENT_COLUMNS["balance_sheet"])
    rows: list[dict[str, Any]] = []
    for k, end in enumerate(ends):
        filed = end.date() + timedelta(days=36)
        form = "10-K" if k % 4 == 3 else "10-Q"
        reported = [(end.date(), 91), (end.date(), 91 * (k % 4 + 1))]
        if k % 4 == 1 and k >= 4:
            reported.append((ends[k - 4].date(), 91))
        for item, concepts in LINE_ITEMS.items():
            for period, days in dict.fromkeys(reported):
                rows.append(
                    {
                        "ticker": ticker,
                        "issuer_cik": ticker,
                        "line_item": item,
                        "concept": concepts[0],
                        "unit": "shares" if item == "common_stock_shares_outstanding" else "USD",
                        "period_start": None if item in held else period - timedelta(days=days - 1),
                        "period_end": period,
                        "form": form,
                        "accession_number": f"{ticker}-{k:06d}",
                        "filing_date": filed,
                        "known_at": datetime(filed.year, filed.month, filed.day, 16, 30),
                        "known_at_basis": "acceptance",
                        "value": 30.0 + k,
                        "source": "edgar",
                    }
                )
    return pd.DataFrame(rows)


def bench_flow_figures(
    n_names: int = 20,
    *,
    quarters: int = 84,
    shown: int = 500,
    steps: int = 30,
    as_filed: bool = False,
) -> dict[str, Any]:
    """Seconds for the values of a flow with two company figures and a mean
    (REQ-FLOW-LIVE-13, REQ-FLOW-SPEED-2): the read of ``quarters`` quarterly
    reports a name from the lake, the first open with a cold cache, then a
    step to the day before. The request is pickled each time, as the app
    sends it to the worker. ``as_filed`` adds the figures as filed with the
    SEC, which are read before the vendor's (REQ-LEAD-HIST-12)."""
    from stonks.store.lake import DuckDBLake
    from stonks.strategies.flow.rules_v1 import open_rules
    from stonks.strategies.flow.values import SeriesCache, ValuesRequest, block_values
    from stonks.strategies.rules.company import CompanyReports
    from stonks.strategies.rules.sample import synthetic_bars
    from stonks.strategies.rules.series import NameBars

    def over(figure: str, limit: float) -> dict[str, Any]:
        left, right = {"type": "indicator", "id": figure}, {"type": "constant", "value": limit}
        return {"type": "compare", "left": left, "op": ">", "right": right}

    spec = {
        "version": 1,
        "indicators": [
            {"id": "ey", "kind": "earnings_yield"},
            {"id": "roe", "kind": "roe"},
            {"id": "avg", "kind": "sma", "period": 50},
        ],
        "entry": {"type": "all", "conditions": [over("ey", 0.05), over("roe", 0.1)]},
        "rank": {"by": "ey"},
    }
    flow = open_rules(spec, made_on="2026-12-18").document.as_json()
    names = [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(shown + 400, seed=i + 1, start="2022-01-03"))
        for i in range(n_names)
    ]
    stamps = names[0].timestamps
    ends = pd.date_range(end=pd.Timestamp(stamps[-1]), periods=quarters, freq="QE")
    rows = pd.DataFrame(
        {
            "ticker": bars.ticker,
            "period_end": end.date(),
            "frequency": "Q",
            "filing_date": end.date() + timedelta(days=40),
            "revenue": 100.0,
            "net_income": 10.0 + k,
            "total_stockholder_equity": 200.0,
            "total_assets": 400.0,
            "total_liabilities": 200.0,
            "common_stock_shares_outstanding": 30.0,
        }
        for bars in names
        for k, end in enumerate(ends)
    )
    with workdir() as root, DuckDBLake(root / "lake.duckdb") as lake:
        lake.migrate()
        lake.upsert_income_statement(rows)
        lake.upsert_balance_sheet(rows)
        if as_filed:
            lake.upsert_filed_facts(pd.concat([_filed_facts(b.ticker, list(ends)) for b in names]))
        started = time.perf_counter()
        reports = {bars.ticker: CompanyReports.read(lake, bars.ticker) for bars in names}
        read = time.perf_counter() - started

    cache = SeriesCache()

    def ask(back: int) -> tuple[float, dict[str, Any]]:
        day = str(stamps[len(stamps) - 1 - back])[:10]
        asked = ValuesRequest(
            flow, names, names[0].ticker, shown_bars=shown, day=day, reports=reports
        )
        started = time.perf_counter()
        answer = block_values(pickle.loads(pickle.dumps(asked)), cache=cache)
        return time.perf_counter() - started, answer

    cold, first = ask(0)
    took = [ask(k)[0] for k in range(1, steps + 1)]
    return {
        "names": n_names,
        "quarters": quarters,
        "shown_bars": shown,
        "read_reports_s": round(read, 3),
        "first_open_s": round(cold, 3),
        "day_step_p50_s": round(_quantile(took, 0.5), 3),
        "day_step_p95_s": round(_quantile(took, 0.95), 3),
        "known": any(b["id"] == "ey" and b["value"] is not None for b in first["blocks"]),
    }


def bench_flow_day_step_app(
    *,
    n_tickers: int = 500,
    years: int = 5,
    steps: int = 30,
    template: str = "sma_trend_following",
) -> dict[str, Any]:
    """Seconds for one step of the day view in the app (REQ-FLOW-TRACE-4):
    the whole answer behind "One trading day back", as the API route gives
    it. That is the lake read of the names shown, the preview worker, the
    holdings replay and "Why did it buy this?", and the answer written as
    JSON. The lake holds ``n_tickers`` names over ``years`` years and no
    stored universe, so the server picks the names it shows."""
    from stonks.app.context import AppContext
    from stonks.app.services import Services
    from stonks.app.studio import DraftCreate
    from stonks.app.studio_values import FlowValuesRequest
    from stonks.store.state import SqliteState

    with workdir() as root:
        universe = tickers(n_tickers)
        seed_lake(root / "lake.duckdb", universe, years * TRADING_DAYS)
        settings = settings_for(root, universe)
        with SqliteState(settings.state.path) as state:
            state.migrate()
        # Time the step itself: values pause while memory is short, which
        # is its own rule (REQ-FLOW-LIVE-7) and would only time the pause.
        settings.studio.values.min_free_memory_gb = 0.0
        services = Services.create(AppContext(settings))
        values = services.studio.values
        answers: dict[str, int] = {}
        try:
            draft = services.studio.create_draft(
                DraftCreate(name="Day steps", flow=_flow_document(template))
            )

            def ask(day: date | None) -> tuple[float, Any]:
                request = FlowValuesRequest(ticker=universe[0], day=day)
                started = time.perf_counter()
                answer = values.values(draft.id, request)
                answer.model_dump_json()
                took = time.perf_counter() - started
                answers[answer.status] = answers.get(answer.status, 0) + 1
                if answer.status != "ready":
                    raise RuntimeError(f"the values answered {answer.status}: {answer.message}")
                return took, answer

            cold, answer = ask(None)
            traced = answer.trace is not None
            took: list[float] = []
            for _ in range(steps):
                before = [d for d in answer.days if answer.day is None or d < answer.day]
                if not before:
                    break
                seconds, answer = ask(before[-1])
                took.append(seconds)
        finally:
            values.close()
    return {
        "tickers": n_tickers,
        "years": years,
        "template": template,
        "steps": len(took),
        "first_open_s": round(cold, 3),
        "day_step_p50_s": round(_quantile(took, 0.5), 3),
        "day_step_p95_s": round(_quantile(took, 0.95), 3),
        "answers": answers,
        "traced": traced,
    }


def bench_flow_load(
    *,
    n_tickers: int = 30,
    ticks: int = 4,
    health_calls: int = 200,
    people: int = 2,
    settle_s: float = 0.25,
    template: str = "rsi_mean_reversion",
) -> dict[str, Any]:
    """Trading run seconds and ``/api/health`` p95, alone and while
    ``people`` keep previews busy non-stop (REQ-FLOW-LIVE-7). The two take
    turns, one tick and a share of the health calls each, so a PC that gets
    busier halfway slows both alike. Each person changes the day ``settle_s`` after each ready answer, the fastest
    the console asks (it waits 250 ms after an edit), and asks again after
    1.5 s when the answer is waiting, as the console does. The ticks run as
    jobs, so previews pause for them as they do on the server."""
    from fastapi.testclient import TestClient

    from stonks.api import create_app
    from stonks.app.context import AppContext
    from stonks.app.services import Services
    from stonks.app.studio import DraftCreate
    from stonks.app.studio_values import FlowValuesRequest
    from stonks.app.ticks import TickRequest

    with workdir() as root:
        universe = tickers(n_tickers)
        seed_lake(root / "lake.duckdb", universe, 700)
        settings = settings_for(root, universe)
        settings.api.allowed_hosts = ["testserver"]
        _seed_book(settings, universe, 1, 1)
        services = Services.create(AppContext(settings))
        app = create_app(settings, services=services)
        days = [d.date() for d in pd.bdate_range(end=date(2026, 9, 25), periods=ticks * 2 + 1)]
        shown = [d.date() for d in pd.bdate_range(end=date(2026, 9, 25), periods=250)]
        with TestClient(app) as client:
            ready_by = time.monotonic() + 120
            while client.get("/api/health/ready").status_code != 200:
                if time.monotonic() > ready_by:
                    raise RuntimeError("the app did not start within 2 minutes")
                time.sleep(0.1)
            draft = services.studio.create_draft(
                DraftCreate(name="Load", flow=_flow_document(template))
            )

            def tick_seconds(on: Sequence[date]) -> list[float]:
                took = []
                for day in on:
                    job = services.ticks.submit(TickRequest(as_of=day))
                    while not (done := services.runner.store.get(job.id)).is_terminal:
                        time.sleep(0.02)
                    if done.status != "succeeded":
                        raise RuntimeError(f"the tick of {day} ended {done.status}")
                    assert done.started_at is not None and done.finished_at is not None
                    took.append((done.finished_at - done.started_at).total_seconds())
                return took

            def health_seconds(calls: int) -> list[float]:
                took = []
                for _ in range(calls):
                    started = time.perf_counter()
                    assert client.get("/api/health").status_code == 200
                    took.append(time.perf_counter() - started)
                return took

            stop = threading.Event()
            answers = {"ready": 0, "waiting": 0, "failed": 0}
            asked = dict.fromkeys(range(people), 0)
            counted = threading.Lock()

            def person(n: int) -> None:
                while not stop.is_set():
                    day = shown[(n * 37 + asked[n]) % len(shown)]
                    request = FlowValuesRequest(ticker=universe[n % len(universe)], day=day)
                    answer = services.studio.values.values(draft.id, request)
                    with counted:
                        answers[answer.status] += 1
                    if answer.status == "waiting":
                        stop.wait(1.5)
                    else:
                        asked[n] += 1
                        stop.wait(settle_s)

            alone_ticks: list[float] = []
            busy_ticks: list[float] = []
            alone_health: list[float] = []
            busy_health: list[float] = []
            calls = -(-health_calls // ticks)  # rounded up
            tick_seconds(days[:1])  # warm-up: imports, caches
            try:
                for turn in range(ticks):
                    alone_health += health_seconds(calls)
                    alone_ticks += tick_seconds(days[1 + 2 * turn : 2 + 2 * turn])
                    stop.clear()
                    crowd = [
                        threading.Thread(target=person, args=(n,), daemon=True)
                        for n in range(people)
                    ]
                    ready, warm_by = answers["ready"], time.monotonic() + 60
                    for t in crowd:
                        t.start()
                    while answers["ready"] < ready + people and time.monotonic() < warm_by:
                        time.sleep(0.05)
                    busy_health += health_seconds(calls)
                    busy_ticks += tick_seconds(days[2 + 2 * turn : 3 + 2 * turn])
                    stop.set()
                    for t in crowd:
                        t.join(timeout=15)
            finally:
                stop.set()
                services.studio.values.close()

    def change(alone: list[float], busy: list[float], q: float) -> float:
        base = _quantile(alone, q)
        return round((_quantile(busy, q) - base) / base, 3) if base else 0.0

    return {
        "tickers": n_tickers,
        "people": people,
        "settle_s": settle_s,
        "ticks": ticks,
        "tick_s_alone": round(statistics.median(alone_ticks), 3),
        "tick_s_with_previews": round(statistics.median(busy_ticks), 3),
        "tick_change": change(alone_ticks, busy_ticks, 0.5),
        "health_p95_ms_alone": round(_quantile(alone_health, 0.95) * 1000, 2),
        "health_p95_ms_with_previews": round(_quantile(busy_health, 0.95) * 1000, 2),
        "health_p95_change": change(alone_health, busy_health, 0.95),
        "previews": answers,
    }


def bench_flow(n_names: int = 20) -> dict[str, Any]:
    return {
        "values": bench_flow_values(n_names),
        "day_step": bench_flow_day_step(n_names),
        "day_step_in_app": bench_flow_day_step_app(),
        "values_holdings": bench_flow_values(n_names, template="sma_trend_following"),
        "company_figures": bench_flow_figures(n_names),
        "company_figures_as_filed": bench_flow_figures(n_names, as_filed=True),
        "open_40_blocks": bench_flow_open(40),
        "quick_test": bench_quick_test(n_names),
        "previews_under_load": bench_flow_load(),
    }


def bench_permutations(
    n_tickers: int = 10,
    *,
    days: int = 500,
    samples: int = 20,
    keep: Path | None = None,
) -> dict[str, Any]:
    """Seconds per MCPT permutation sample in one process: shuffle the bars,
    swap them into the scratch lake, backtest momentum on the last year.
    The first sample is timed apart, as it builds the worker's scratch lake."""
    from stonks.lab.dataset import LabDataset
    from stonks.lab.survival.permutation import BacktestScore, PermutationScorer
    from stonks.store.lake import DuckDBLake
    from stonks.strategies.examples.momentum import Momentum

    names = tickers(n_tickers)
    span = pd.bdate_range(end=date(2026, 9, 25), periods=days)
    window = (span[-TRADING_DAYS].date(), span[-1].date())
    with workdir(keep) as root:
        seed_lake(root / "lake.duckdb", names, days)
        lake = DuckDBLake(root / "lake.duckdb")
        try:
            dataset = LabDataset(
                lake=lake, universe=names, start=span[0].date(), end=span[-1].date()
            )
            scorer = PermutationScorer.build(
                Momentum({}), dataset, window, BacktestScore("sharpe", window)
            )
            assert scorer is not None
            try:
                started = time.perf_counter()
                scorer.score_permutation(0)
                first = time.perf_counter() - started
                took = []
                for seed in range(1, samples + 1):
                    started = time.perf_counter()
                    scorer.score_permutation(seed)
                    took.append(time.perf_counter() - started)
            finally:
                close = getattr(scorer.source, "close", None)
                if close is not None:
                    close()
        finally:
            lake.close()
    return {
        "tickers": n_tickers,
        "bars": days,
        "samples": samples,
        "first_s": round(first, 3),
        "p50_s": round(statistics.median(took), 3),
        "total_s": round(first + sum(took), 2),
    }


#: The playbook defaults may take this many times the classic time (REQ-STRAT-CAT-20).
SWING_RATIO_BUDGET = 1.5
#: The classic time may drift this far above the release before the extension.
SWING_DRIFT_BUDGET = 0.05
_SWING_SECTORS = ("Technology", "Healthcare", "Energy", "Industrials", "Utilities", "Financials")


def _swing_path(rng: np.random.Generator, n: int, start: float) -> tuple[np.ndarray, np.ndarray]:
    """Closes and volumes in regimes (trends, bases that break out on volume,
    sell-offs, noise), so the setups trigger as they would on real names."""
    logp, vols = np.empty(n), np.empty(n)
    i, prev, level = 0, "", float(np.log(start))
    while i < n:
        kind = str(rng.choice(["up", "base", "down", "noise"], p=[0.35, 0.3, 0.15, 0.2]))
        k = min(int(rng.integers(40, 70) if kind == "base" else rng.integers(15, 60)), n - i)
        vols[i : i + k] = 1e6 * np.exp(rng.normal(0.0, 0.3, k))
        if kind == "base":
            swing = np.abs(np.sin(np.arange(k) / 3.0)) * np.linspace(0.15, 0.01, k)
            logp[i : i + k] = level - swing + rng.normal(0.0, 0.002, k)
        else:
            mu, sigma = {"up": (0.003, 0.012), "down": (-0.006, 0.02), "noise": (0.0, 0.018)}[kind]
            steps = rng.normal(mu, sigma, k)
            if prev == "base" and kind == "up":
                steps[0] = 0.015
                vols[i] *= 4.0
            logp[i : i + k] = level + np.cumsum(steps)
        level = float(logp[i + k - 1])
        i, prev = i + k, kind
    return np.exp(logp), vols


def seed_swing_lake(path: Path, names: Sequence[str], days: pd.DatetimeIndex) -> None:
    """A migrated lake with regime bars for ``names``, the index and the VIX,
    and a sector and security type per name (the playbook's universe gate)."""
    from stonks.core.interval import Interval
    from stonks.store.lake import DuckDBLake

    rng = np.random.default_rng(20261206)
    frames = []
    for i, ticker in enumerate([*names, "SPY.US", "VIX.INDX"]):
        closes, vols = _swing_path(rng, len(days), 20.0 + (i % 50) * 3)
        if ticker == "VIX.INDX":
            closes = 15.0 + 20.0 * np.abs(np.sin(np.arange(len(days)) / 40.0))
        spread = np.abs(rng.normal(0.0, 0.008, len(days))) + 0.002
        opens = np.concatenate([[closes[0]], closes[:-1]])
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "timestamp": days,
                    "open": opens,
                    "high": np.maximum(closes, opens) * (1 + spread),
                    "low": np.minimum(closes, opens) * (1 - spread),
                    "close": closes,
                    "adj_close": closes,
                    "volume": np.round(vols),
                }
            )
        )
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        lake.upsert_bars(pd.concat(frames, ignore_index=True), Interval.DAY_1)
        lake.insert_missing_instruments(
            pd.DataFrame(
                {
                    "id": list(names),
                    "asset_class": "equity",
                    "sector": [_SWING_SECTORS[i % len(_SWING_SECTORS)] for i in range(len(names))],
                    "security_type": "common_stock",
                }
            )
        )
        lake.con.execute("CHECKPOINT")
    finally:
        lake.close()


def bench_swing(
    n_tickers: int = 500,
    *,
    repeats: int = 2,
    classic_baseline: float | None = None,
    keep: Path | None = None,
) -> dict[str, Any]:
    """Seconds of one ``investments_swing`` backtest over a year, with the
    classic rules and with the playbook defaults, the best of ``repeats``
    each (REQ-STRAT-CAT-20). The playbook may take 1.5 times the classic
    time. With ``classic_baseline`` (the classic seconds of the release
    before the extension, measured on the same machine) the classic time may
    drift 5% above it. Over budget prints a warning and still exits 0."""
    from stonks.lab.backtesting import run_backtest_with_fills
    from stonks.lab.dataset import LabDataset
    from stonks.store.lake import DuckDBLake
    from stonks.strategies.examples.investments_swing import InvestmentsSwing

    names = tickers(n_tickers)
    days = pd.bdate_range(end=date(2026, 9, 25), periods=TRADING_DAYS * 3)
    window = (days[-TRADING_DAYS].date(), days[-1].date())
    out: dict[str, Any] = {"tickers": n_tickers, "bars": TRADING_DAYS}
    with workdir(keep) as root:
        seed_swing_lake(root / "lake.duckdb", names, days)
        lake = DuckDBLake(root / "lake.duckdb")
        try:

            def best(params: dict[str, Any]) -> tuple[float, int]:
                took, fills = [], 0
                for _ in range(repeats):
                    started = time.perf_counter()
                    dataset = LabDataset(lake=lake, universe=names, start=window[0], end=window[1])
                    strategy = InvestmentsSwing(dict(params))
                    dataset = dataset.for_strategy(strategy)
                    strategy.fit(dataset)
                    _, filled = run_backtest_with_fills(strategy, dataset, window)
                    took.append(time.perf_counter() - started)
                    fills = len(filled)
                return min(took), fills

            classic, classic_fills = best({"rule_preset": "classic"})
            playbook, playbook_fills = best({})
        finally:
            lake.close()
    ratio = playbook / classic if classic > 0 else float("inf")
    drift = None if not classic_baseline else classic / classic_baseline - 1.0
    over: list[str] = []
    if ratio > SWING_RATIO_BUDGET:
        over.append(
            f"swing: the playbook took {ratio:.2f} times the classic time, "
            f"over {SWING_RATIO_BUDGET} times"
        )
    if drift is not None and drift > SWING_DRIFT_BUDGET:
        over.append(
            f"swing: the classic time is {drift:.0%} over its baseline of "
            f"{classic_baseline:.2f}s, past {SWING_DRIFT_BUDGET:.0%}"
        )
    out.update(
        classic_seconds=round(classic, 3),
        playbook_seconds=round(playbook, 3),
        # a run with no fills times nothing worth timing
        classic_fills=classic_fills,
        playbook_fills=playbook_fills,
        ratio=round(ratio, 3),
        ratio_budget=SWING_RATIO_BUDGET,
        classic_baseline=classic_baseline,
        classic_drift=None if drift is None else round(drift, 4),
        drift_budget=SWING_DRIFT_BUDGET,
        over_budget=over,
    )
    return out


def _quantile(values: Sequence[float], q: float) -> float:
    return float(np.quantile(np.asarray(values, dtype=float), q)) if values else 0.0


# ---- the intraday engine's decision step (REQ-ADV-ENGINE-13) ---------------------------

#: ``[engine] decision_budget_seconds``: every book's step for one bar close
#: at the 95th percentile, on the reference PC.
ENGINE_DECISION_BUDGET = 5.0
#: Two regular NYSE sessions: the strategy reads the previous close.
ENGINE_DAYS = (date(2026, 9, 24), date(2026, 9, 25))


def _session_minutes(day: date) -> list[datetime]:
    from stonks.scheduling.calendar import get_calendar

    session = get_calendar("XNYS").session(day)
    assert session is not None
    n = int((session.close - session.open).total_seconds() // 60)
    start = session.open.astimezone(UTC).replace(tzinfo=None)
    return [start + timedelta(minutes=i) for i in range(n)]


def seed_minute_lake(path: Path, names: Sequence[str]) -> list[datetime]:
    """A migrated lake with random-walk minute bars of ``names`` on
    :data:`ENGINE_DAYS`; returns the bar stamps in order."""
    from stonks.core.interval import Interval
    from stonks.store.lake import DuckDBLake

    stamps = [s for day in ENGINE_DAYS for s in _session_minutes(day)]
    rng = np.random.default_rng(11)
    frames = []
    for ticker in names:
        close = 50.0 * np.exp(np.cumsum(rng.normal(0.0, 0.0015, len(stamps))))
        opens = np.concatenate([[close[0]], close[:-1]])
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "timestamp": stamps,
                    "open": opens,
                    "high": np.maximum(opens, close) * 1.0005,
                    "low": np.minimum(opens, close) * 0.9995,
                    "close": close,
                    "adj_close": close,
                    "volume": 5_000.0,
                }
            )
        )
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        lake.upsert_bars(pd.concat(frames, ignore_index=True), interval=Interval.MIN_1)
        lake.con.executemany(
            "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')",
            [[t] for t in names],
        )
        lake.con.execute("CHECKPOINT")
    finally:
        lake.close()
    return stamps


def _minute_momentum() -> Any:
    """A cross-sectional minute momentum strategy: every ticker's return over
    the last 30 closed minute bars, read through the decision's point-in-time
    view (the shape of an engine strategy's work per ticker)."""
    from stonks.core.interval import Interval
    from stonks.strategies.base import BaseStrategy

    class MinuteMomentum(BaseStrategy):
        id = "bench_minute_momentum"
        applicable_asset_classes = ("equity",)

        @classmethod
        def parameter_spec(cls) -> list[Any]:
            return []

        def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
            bars = lake.get_bars(ticker, Interval.MIN_1, as_of - timedelta(hours=2), None)
            if bars is None or len(bars) <= 30:
                return None
            closes = bars["close"].astype(float).to_numpy()
            return float(closes[-1] / closes[-31] - 1.0)

        def decide(self, my_picks: Any, portfolio: Any, prices: Any, as_of: Any) -> list[Any]:
            return []

    return MinuteMomentum({})


def bench_engine(
    n_tickers: int = 500, *, books: int = 3, closes: int = 60, keep: Path | None = None
) -> dict[str, Any]:
    """Seconds of every book's decision step for one minute bar close, over
    the last ``closes`` closes of the second session. Every ticker is scored
    by a minute momentum strategy and each book builds its orders through
    the construction pipeline. The step reads the lake afresh per close, as
    a live run does (REQ-ADV-ENGINE-13)."""
    from stonks.core.interval import Interval
    from stonks.core.stream import StreamBar
    from stonks.core.types import Portfolio
    from stonks.engine.driver import BarClose
    from stonks.engine.step import DecisionStep, StepBook
    from stonks.portfolio.settings import ConstructionSettings
    from stonks.store.lake import DuckDBLake

    names = tickers(n_tickers)
    one = timedelta(minutes=1)
    out: dict[str, Any] = {"tickers": n_tickers, "books": books, "closes": closes}
    with workdir(keep) as root:
        path = root / "engine-lake.duckdb"
        stamps = seed_minute_lake(path, names)
        lake = DuckDBLake(path, read_only=True)
        try:
            frame = lake.con.execute(
                "SELECT ticker, timestamp, open, high, low, close, volume FROM bars "
                "WHERE interval = '1m' AND timestamp >= ? ORDER BY timestamp, ticker",
                [stamps[-closes]],
            ).df()
            step = DecisionStep(
                {"minute_momentum": _minute_momentum()},
                [
                    StepBook(
                        id=f"book{i}",
                        construction=ConstructionSettings(method="equal_weight_top_n"),
                    )
                    for i in range(books)
                ],
                lake,
                universe=names,
                portfolio=lambda _book: Portfolio(cash=100_000.0),
                interval=Interval.MIN_1,
                fresh_reads=True,
            )
            took: list[float] = []
            decisions = orders = 0
            for n, (stamp, rows) in enumerate(frame.groupby("timestamp", sort=True), start=1):
                start = pd.Timestamp(stamp).to_pydatetime().replace(tzinfo=UTC)
                event = BarClose(
                    at=start + one,
                    interval=Interval.MIN_1,
                    bars=tuple(
                        StreamBar(
                            ticker=r.ticker,
                            timestamp=start,
                            interval=Interval.MIN_1,
                            open=float(r.open),
                            high=float(r.high),
                            low=float(r.low),
                            close=float(r.close),
                            volume=int(r.volume),
                        )
                        for r in rows.itertuples(index=False)
                    ),
                    sequence=n,
                )
                began = time.perf_counter()
                made = step.on_bar_close(event)
                took.append(time.perf_counter() - began)
                decisions += len(made)
                orders += sum(len(d.orders) for d in made)
        finally:
            lake.close()
    p95 = _quantile(took, 0.95)
    out.update(
        decisions=decisions,
        orders=orders,
        p50_seconds=round(_quantile(took, 0.5), 4),
        p95_seconds=round(p95, 4),
        max_seconds=round(max(took, default=0.0), 4),
        budget_seconds=ENGINE_DECISION_BUDGET,
        over_budget=(
            [
                f"the decision step p95 took {p95:.2f} s for {n_tickers} tickers and "
                f"{books} books, over the {ENGINE_DECISION_BUDGET:.0f} s budget"
            ]
            if p95 > ENGINE_DECISION_BUDGET
            else []
        ),
    )
    return out


# ---- statement imports -----------------------------------------------------------------

#: The budgets of REQ-BOOKS-IMP-17, in seconds, on the reference PC.
IMPORT_PREVIEW_BUDGET = 10.0
IMPORT_COMMIT_BUDGET = 30.0


def statement_csv(rows: int) -> str:
    """A CSV statement of ``rows`` distinct rows: deposits, buys and sells."""
    start = date(2016, 1, 4)
    lines = ["Date,Action,Symbol,Quantity,Price,Amount,Commission,Currency"]
    for i in range(rows):
        day = (start + timedelta(days=i // 8)).isoformat()
        price = 50 + (i % 997) / 10
        if i % 50 == 0:
            lines.append(f"{day},DEPOSIT,,,,{1000 + i},,USD")
        elif i % 3 == 0:
            lines.append(f"{day},SELL,T{i % 200:04d},1,{price:.2f},{price - 1:.2f},1.00,USD")
        else:
            lines.append(f"{day},BUY,T{i % 200:04d},2,{price:.2f},{-2 * price - 1:.2f},1.00,USD")
    return "\n".join(lines) + "\n"


def bench_imports(rows: int = 20_000, *, keep: Path | None = None) -> dict[str, Any]:
    """Seconds to preview, commit and undo one statement of ``rows`` rows
    through the service the API and CLI call (REQ-BOOKS-IMP-17). The second
    preview reads the same file as all duplicates, the slowest match."""
    from stonks.accounts.models import DEFAULT_OWNER_ID
    from stonks.app.context import AppContext
    from stonks.app.statement_imports import StatementImportRequest, StatementImportService
    from stonks.auth.principal import ROLE_SCOPES, Principal
    from stonks.connections.statement_csv import ColumnMapping

    mapping = ColumnMapping.model_validate(
        {
            "date": "Date",
            "type": "Action",
            "symbol": "Symbol",
            "quantity": "Quantity",
            "price": "Price",
            "amount": "Amount",
            "fee": "Commission",
            "currency": "Currency",
            "types": {"BUY": "trade", "SELL": "trade", "DEPOSIT": "deposit"},
            "sell_values": ["SELL"],
        }
    )
    owner = Principal.create(
        user_id=DEFAULT_OWNER_ID,
        kind="human",
        role="admin",
        scopes=ROLE_SCOPES["admin"],
        mfa_fresh=False,
        via="cli",
    )
    body = StatementImportRequest(
        content=statement_csv(rows), filename="bench.csv", mapping=mapping, new_portfolio="Bench"
    )
    with workdir(keep) as root:
        context = AppContext(settings_for(root, ["AAPL.US"]))
        with context.state() as state:
            state.migrate()
        service = StatementImportService(context)

        def timed(call: Any) -> tuple[Any, float]:
            started = time.perf_counter()
            out = call()
            return out, round(time.perf_counter() - started, 3)

        first, preview = timed(lambda: service.preview(owner, body))
        made, commit = timed(lambda: service.commit(owner, body))
        again, preview_again = timed(lambda: service.preview(owner, body))
        _, undo = timed(lambda: service.undo(owner, made.id))
    slowest_preview = max(preview, preview_again)
    over = []
    if slowest_preview > IMPORT_PREVIEW_BUDGET:
        over.append(f"preview took {slowest_preview:g} s, over {IMPORT_PREVIEW_BUDGET:g} s")
    if commit > IMPORT_COMMIT_BUDGET:
        over.append(f"commit took {commit:g} s, over {IMPORT_COMMIT_BUDGET:g} s")
    return {
        "rows": rows,
        "new": first.new,
        "rows_added": made.rows_added,
        "duplicates_again": again.duplicate,
        "preview_seconds": preview,
        "preview_again_seconds": preview_again,
        "commit_seconds": commit,
        "undo_seconds": undo,
        "over_budget": over,
    }


# ---- books reads ------------------------------------------------------------------------

#: The budget of REQ-BOOKS-X-4 for one read of the books, in seconds.
BOOKS_READ_BUDGET = 2.0
#: Tickers the fills of the books section are spread over.
BOOKS_TICKERS = 100
BOOKS_YEARS = 3


def seed_books(settings: Any, fills: int, *, end: date) -> None:
    """The default portfolio with ``fills`` filled manual orders up to
    ``end`` (each ticker bought, then mostly sold, again and again), a daily
    snapshot and a deposit a month."""
    from stonks.accounts import DEFAULT_PORTFOLIO_ID
    from stonks.store.state import SqliteState

    names = tickers(BOOKS_TICKERS)
    days = [d.date() for d in pd.bdate_range(end=end, periods=BOOKS_YEARS * TRADING_DAYS)]
    orders, filled = [], []
    held: dict[str, float] = {}
    for i in range(fills):
        ticker, buy = names[i % BOOKS_TICKERS], (i // BOOKS_TICKERS) % 2 == 0
        at = f"{days[i * (len(days) - 1) // fills]}T15:{i % 60:02d}:00+00:00"
        price, qty = 50.0 + (i * 7 % 40), 10.0 if buy else 8.0
        side = "buy" if buy else "sell"
        held[ticker] = held.get(ticker, 0.0) + (qty if buy else -qty)
        cid = f"manual:bench:{i}"
        orders.append((cid, ticker, side, qty, at, at, DEFAULT_PORTFOLIO_ID, price))
        filled.append((cid, ticker, qty, price, 1.0, at, DEFAULT_PORTFOLIO_ID))
    positions = json.dumps(held)
    with SqliteState(settings.state.path) as state:
        state.migrate()
        state.con.executemany(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id, origin, decision_price)"
            " VALUES (?, ?, ?, ?, 'market', 'filled', ?, ?, ?, 'manual', ?)",
            orders,
        )
        state.con.executemany(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            filled,
        )
        state.con.executemany(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES (?, ?, 10000, ?, ?, ?, 'tick')",
            [
                (f"{d}T21:00:00+00:00", f"{d}", positions, 100_000.0 + i, DEFAULT_PORTFOLIO_ID)
                for i, d in enumerate(days)
            ],
        )
        state.con.commit()


#: REQ-BOOKS-PERF-3: a journal, tax or behaviour read of a 50,000-fill book.
BOOKS_LARGE_FILLS = 50_000
BOOKS_LARGE_BUDGET = 5.0
BOOKS_LARGE_READS = (
    "journal_trades",
    "journal_trades_cached",
    "journal_calendar",
    "journal_results",
    "journal_mistakes",
    "behaviour",
    "tax_year",
    "dividend_year",
)


def bench_books(
    fills: int = 5000,
    *,
    keep: Path | None = None,
    budget: float | None = None,
    only: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Seconds of each read the books pages make, through the services the
    API calls (REQ-BOOKS-X-4), or only the reads named in ``only``. The
    journal's first read pairs every fill and is timed cold; the second
    (``journal_trades_cached``) is answered by the ledger cache, and the
    ones after it read the same pairs from memory."""
    from stonks.accounts import DEFAULT_PORTFOLIO_ID as PF
    from stonks.app.books_history import BooksHistoryService
    from stonks.app.context import AppContext
    from stonks.app.insights import InsightsService
    from stonks.app.journal import JournalService
    from stonks.app.operations import OperationsService
    from stonks.app.period_report import PeriodReportService
    from stonks.app.portfolio import PortfolioService
    from stonks.app.tax import TaxService
    from stonks.app.tca import TcaService
    from stonks.journal.ledger_cache import LEDGERS

    budget = BOOKS_READ_BUDGET if budget is None else budget
    end = datetime.now(UTC).date()
    names = tickers(BOOKS_TICKERS)
    with workdir(keep) as root:
        settings = settings_for(root, names)
        seed_lake(root / "lake.duckdb", names, (BOOKS_YEARS + 1) * TRADING_DAYS, end=end)
        seed_books(settings, fills, end=end)
        ctx = AppContext(settings)
        insights = InsightsService(ctx, PortfolioService(ctx))
        journal, tax, tca = JournalService(ctx), TaxService(ctx), TcaService(ctx)
        LEDGERS.clear()
        reads: dict[str, Any] = {
            "journal_trades": lambda: journal.trades(PF),
            "journal_trades_cached": lambda: journal.trades(PF),
            "journal_calendar": lambda: journal.calendar(PF),
            "journal_results": lambda: journal.breakdown(PF, by="plan"),
            "journal_mistakes": lambda: journal.mistake_flags(PF),
            "journal_orphans": lambda: journal.orphaned_reviews(PF),
            "insights": lambda: insights.insights(PF),
            "agreement": lambda: insights.agreement(PF),
            "look_through": lambda: insights.look_through(PF),
            "behaviour": lambda: insights.behaviour(PF),
            "pnl": lambda: OperationsService(ctx).pnl(portfolio_id=PF),
            "period_report": lambda: PeriodReportService(ctx).report(PF, str(end.year)),
            "tax_year": lambda: tax.year(PF),
            "dividend_year": lambda: tax.dividend_year(PF),
            "trade_costs": lambda: tca.summary(PF),
            "trade_journal": lambda: tca.journal(PF),
            "books_history": lambda: BooksHistoryService(ctx).list(PF, limit=50, offset=0),
        }
        if only is not None:
            reads = {name: reads[name] for name in only}
        seconds: dict[str, float] = {}
        results: dict[str, Any] = {}
        builds = LEDGERS.builds
        for name, read in reads.items():
            started = time.perf_counter()
            results[name] = read()
            seconds[name] = round(time.perf_counter() - started, 3)
        ledgers_built = LEDGERS.builds - builds
    over = [
        f"{name} took {took:g} s, over {budget:g} s"
        for name, took in seconds.items()
        if took > budget
    ]
    out: dict[str, Any] = {
        "fills": fills,
        "budget_seconds": budget,
        "seconds": seconds,
        "ledgers_built": ledgers_built,
        "over_budget": over,
    }
    if "trade_costs" in results:
        out["orders_costed"] = results["trade_costs"].groups[0].orders
    if "behaviour" in results:
        out["trades_closed"] = results["behaviour"].trades
    return out


def bench_books_large(fills: int = BOOKS_LARGE_FILLS) -> dict[str, Any]:
    """REQ-BOOKS-PERF-3: the journal, tax and behaviour reads of one book of
    ``fills`` fills against a 5 s budget."""
    return bench_books(fills, budget=BOOKS_LARGE_BUDGET, only=BOOKS_LARGE_READS)


# ---- password hash --------------------------------------------------------------------

#: REQ-ACCT-OPS-3: one argon2 hash, costly enough and never a stall.
PASSWORD_FLOOR = 0.2
PASSWORD_CAP = 0.5


def bench_password(samples: int = 5) -> dict[str, Any]:
    """Median seconds of one password hash at the shipped ``[auth]`` costs,
    with a warning outside 0.2 to 0.5 s."""
    from stonks.auth.passwords import PasswordHasher
    from stonks.config import load_settings

    auth = load_settings().auth
    hasher = PasswordHasher.from_settings(auth)
    times = []
    for i in range(samples):
        started = time.perf_counter()
        hasher.hash(f"correct horse battery {i}")
        times.append(time.perf_counter() - started)
    median = statistics.median(times)
    outside = []
    if median < PASSWORD_FLOOR:
        outside.append(f"one hash took {median:.3f} s, under the {PASSWORD_FLOOR:g} s floor")
    if median > PASSWORD_CAP:
        outside.append(f"one hash took {median:.3f} s, over the {PASSWORD_CAP:g} s cap")
    return {
        "time_cost": auth.password_time_cost,
        "memory_kib": auth.password_memory_kib,
        "parallelism": auth.password_parallelism,
        "seconds": round(median, 3),
        "floor_seconds": PASSWORD_FLOOR,
        "cap_seconds": PASSWORD_CAP,
        "over_budget": outside,
    }


# ---- registry scale -------------------------------------------------------------------


#: The fitted state each seeded model version keeps in its artifact folder:
#: the momentum parameters :meth:`BaseStrategy.load` reads back.
BENCH_MODEL = b'{"lookback_days": 60}\n'


def seed_artifacts(artifacts: Path, sids: Sequence[str], versions: int) -> str | None:
    """A bundle folder per strategy and one per model version under it
    (``<id>/versions/v<n>``), each with the same small fitted state, so the
    folder tree has the shape and the file count of a real store. Returns
    the bundle hash every version stores."""
    for sid in sids:
        for v in range(1, versions + 1):
            folder = artifacts / sid / "versions" / f"v{v}"
            folder.mkdir(parents=True)
            (folder / "params.json").write_bytes(BENCH_MODEL)
    if not sids or not versions:
        return None
    from stonks.registry.integrity import bundle_sha256

    return bundle_sha256(artifacts / sids[0] / "versions" / "v1")


def seed_registry(
    state: Any, n_strategies: int, versions: int, *, artifacts: Path | None = None
) -> None:
    """``n_strategies`` registered strategies with ``versions`` model versions
    each (the last one live), one event per version and two status changes
    per strategy, written in bulk. With ``artifacts``, every version gets
    its artifact folder and its stored hash."""
    stamp = "2026-09-25T12:00:00+00:00"
    sids = [f"bench_{i:05d}" for i in range(n_strategies)]
    sha = seed_artifacts(artifacts, sids, versions) if artifacts is not None else None
    statuses = ("active", "shadow", "retired")
    with state.transaction():
        state.con.executemany(
            "INSERT INTO strategies (id, class_path, params_json, artifact_path, status,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    sid,
                    "stonks.strategies.examples.momentum:Momentum",
                    json.dumps({"lookback_days": 40 + i % 50}),
                    sid,
                    statuses[i % 3],
                    f"2026-01-01T00:00:{i % 60:02d}.{i:06d}+00:00",
                    stamp,
                )
                for i, sid in enumerate(sids)
            ],
        )
        state.con.executemany(
            "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor,"
            " reason, override, created_at) VALUES (?, 'status', ?, ?, 'bench', 'seeded', 1, ?)",
            [
                row
                for sid in sids
                for row in ((sid, None, "shadow", stamp), (sid, "shadow", "active", stamp))
            ],
        )
        # The live version goes in first: a later live insert is refused
        # (versions become live through an audited swap).
        order = [versions, *range(1, versions)]
        for sid in sids:
            state.con.executemany(
                "INSERT INTO model_versions (strategy_id, version, artifact_path, status,"
                " created_by, created_at, updated_at, artifact_sha256)"
                " VALUES (?, ?, ?, ?, 'bench', ?, ?, ?)",
                [
                    (
                        sid,
                        v,
                        f"{sid}/versions/v{v}",
                        "live" if v == versions else "archived",
                        stamp,
                        stamp,
                        sha,
                    )
                    for v in order
                ],
            )
            state.con.executemany(
                "INSERT INTO model_version_events (strategy_id, version, kind, to_status, actor,"
                " reason, created_at) VALUES (?, ?, ?, ?, 'bench', 'seeded', ?)",
                [
                    (sid, v, "baseline" if v == 1 else "candidate", "archived", stamp)
                    for v in range(1, versions + 1)
                ],
            )


def bench_registry(
    n_strategies: int = 10_000, versions: int = 100, *, samples: int = 20, keep: Path | None = None
) -> dict[str, Any]:
    """Read times of the registry at scale (REQ-STRAT-LIM-10): the full list,
    a status filter, and for ``samples`` strategies their status history,
    versions, one version and version events. Every read is checked for
    the right rows. ``seconds`` is the slowest read."""
    from stonks.registry.store import StrategyRegistry
    from stonks.registry.versions import ModelVersionRegistry
    from stonks.store.state import SqliteState

    reads: dict[str, float] = {}

    def timed(name: str, call: Any) -> Any:
        started = time.perf_counter()
        out = call()
        reads[name] = max(reads.get(name, 0.0), time.perf_counter() - started)
        return out

    with workdir(keep) as root, SqliteState(root / "state.sqlite") as state:
        state.migrate()
        artifacts = root / "artifacts"
        started = time.perf_counter()
        seed_registry(state, n_strategies, versions, artifacts=artifacts)
        seed_seconds = time.perf_counter() - started
        registry = StrategyRegistry(state, artifacts)
        model = ModelVersionRegistry.on(registry)
        everything = timed("list_all", registry.list_all)
        assert len(everything) == n_strategies
        assert [h.created_at for h in everything] == sorted(h.created_at for h in everything)
        active = timed("list_active", registry.list_active)
        assert len(active) == len(range(0, n_strategies, 3))
        step = max(1, n_strategies // samples)
        for sid in (f"bench_{i:05d}" for i in range(0, n_strategies, step)):
            history = timed("status_history", lambda s=sid: registry.status_history(s))
            assert [c.to_status for c in history] == ["shadow", "active"]
            listed = timed("versions", lambda s=sid: model.list(s))
            assert [v.version for v in listed] == list(range(1, versions + 1))
            assert [v.version for v in listed if v.status == "live"] == [versions]
            one = timed("version", lambda s=sid: model.get(s, max(1, versions // 2)))
            assert one.version == max(1, versions // 2)
            events = timed("version_history", lambda s=sid: model.history(s))
            assert len(events) == versions
            # The live version's folder, checked against its stored hash.
            loaded = timed("artifact", lambda s=sid: model.load(s, versions))
            assert loaded.params["lookback_days"] == 60
        timed("candidates", model.candidates)
        folders = sum(1 for _ in os.scandir(artifacts))
        assert folders == n_strategies
    return {
        "strategies": n_strategies,
        "versions": versions,
        "artifact_folders": folders * (versions + 1),
        "seed_seconds": round(seed_seconds, 1),
        "reads": {k: round(v, 4) for k, v in reads.items()},
        "seconds": round(max(reads.values()), 4),
        "slowest_read": max(reads, key=reads.__getitem__),
    }


# ---- api ------------------------------------------------------------------------------


def rss_bytes(pid: int) -> int | None:
    """Resident memory of ``pid`` and its children (psutil when installed,
    else the OS, ``pid`` alone). Children count because a Windows venv
    ``python.exe`` is a small launcher that starts the real interpreter."""
    try:
        import psutil  # type: ignore[import-not-found]

        proc = psutil.Process(pid)
        tree = [proc, *proc.children(recursive=True)]
        return int(sum(p.memory_info().rss for p in tree))
    except ImportError:
        pass
    except Exception:
        return None
    status = Path(f"/proc/{pid}/status")
    if status.exists():
        for line in status.read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    if platform.system() == "Windows":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        fields = [f.strip('"') for f in out.strip().split('","')]
        if len(fields) >= 5:
            return int("".join(ch for ch in fields[4] if ch.isdigit())) * 1024
    return None


def _post(base: str, path: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _get(base: str, path: str, token: str) -> dict[str, Any]:
    req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _lab_body(stack: Any) -> dict[str, Any]:
    from tests.e2e.fake_market import EQUITIES

    span = pd.bdate_range(end=stack.market_end, periods=400)
    return {
        "strategy": {"class_path": "stonks.strategies.examples.momentum:Momentum"},
        "universe": list(EQUITIES),
        "start": span[0].date().isoformat(),
        "end": span[-1].date().isoformat(),
        "tuner": "random",
        "budget": 1000,
        "preset": "quick",
        "benchmark": "EW",
    }


def _wait_running(base: str, token: str, job_id: str, timeout: float = 60.0) -> str:
    deadline = time.monotonic() + timeout
    status = "queued"
    while time.monotonic() < deadline:
        status = _get(base, f"/api/jobs/{job_id}", token)["status"]
        if status != "queued":
            break
        time.sleep(0.2)
    return status


def bench_api(seconds: float = 15.0, clients: int = 4) -> dict[str, Any]:
    """Server memory, and latency idle / with a lab run in the API / on a worker."""
    from tests.e2e.stack import _server_env, build_stack, start_server, stop_server
    from tools.api_load import run_load

    token = "bench-" + os.urandom(8).hex()
    out: dict[str, Any] = {"clients": clients, "seconds": seconds}
    with workdir() as root:
        stack = build_stack(root / "stack")
        stack.env["STONKS_API_TOKEN"] = token
        start_server(stack)
        try:
            assert stack.process is not None
            pid = stack.process.pid
            out["api_rss_mb_start"] = _mb(rss_bytes(pid))
            idle = run_load(stack.base_url, token=token, clients=clients, seconds=seconds)
            out["idle"] = asdict(idle)
            out["api_rss_mb_after_load"] = _mb(rss_bytes(pid))
            job = _post(stack.base_url, "/api/lab/runs", token, _lab_body(stack))
            _wait_running(stack.base_url, token, job["id"])
            busy = run_load(stack.base_url, token=token, clients=clients, seconds=seconds)
            out["lab_in_api"] = asdict(busy)
            out["api_rss_mb_with_lab"] = _mb(rss_bytes(pid))
            with contextlib.suppress(Exception):
                _post(stack.base_url, f"/api/jobs/{job['id']}/cancel", token, {})
        finally:
            stop_server(stack)

        stack.env["STONKS_LAB_EXECUTOR"] = "worker"
        start_server(stack)
        worker = subprocess.Popen(
            [sys.executable, "-m", "stonks.lab.offload", "worker"],
            cwd=stack.root,
            env=_server_env(stack),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            job = _post(stack.base_url, "/api/lab/runs", token, _lab_body(stack))
            status = _wait_running(stack.base_url, token, job["id"])
            out["worker_job_status"] = status
            offloaded = run_load(stack.base_url, token=token, clients=clients, seconds=seconds)
            out["lab_on_worker"] = asdict(offloaded)
            out["worker_rss_mb"] = _mb(rss_bytes(worker.pid))
            with contextlib.suppress(Exception):
                _post(stack.base_url, f"/api/jobs/{job['id']}/cancel", token, {})
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=30)
            except subprocess.TimeoutExpired:
                worker.kill()
            stop_server(stack)
    return out


def bench_memory(*, idle_seconds: float = 3.0, job_seconds: float = 10.0) -> dict[str, Any]:
    """Resident memory of the API after its pages were read once, then the
    most it held while one lab run ran inside it (REQ-QUAL-PERF-9)."""
    from tests.e2e.stack import build_stack, start_server, stop_server
    from tools.api_load import DEFAULT_PATHS

    token = "bench-" + os.urandom(8).hex()
    with workdir() as root:
        stack = build_stack(root / "stack")
        stack.env["STONKS_API_TOKEN"] = token
        start_server(stack)
        try:
            assert stack.process is not None
            pid = stack.process.pid
            for path in DEFAULT_PATHS:
                _get(stack.base_url, path, token)
            time.sleep(idle_seconds)
            idle = rss_bytes(pid)
            job = _post(stack.base_url, "/api/lab/runs", token, _lab_body(stack))
            status = _wait_running(stack.base_url, token, job["id"])
            peak = 0
            deadline = time.monotonic() + job_seconds
            while status == "running" and time.monotonic() < deadline:
                peak = max(peak, rss_bytes(pid) or 0)
                time.sleep(0.25)
                status = _get(stack.base_url, f"/api/jobs/{job['id']}", token)["status"]
            with contextlib.suppress(Exception):
                _post(stack.base_url, f"/api/jobs/{job['id']}/cancel", token, {})
        finally:
            stop_server(stack)
    return {"idle_mb": _mb(idle), "with_lab_mb": _mb(peak or None), "job_status": status}


def _mb(value: int | None) -> float | None:
    return None if value is None else round(value / MB, 1)


# ---- startup ---------------------------------------------------------------------------

#: Performance plan rows 4 and 15: start-up budgets, warm bytecode.
STARTUP_MODULES = ("stonks.config", "stonks.cli", "stonks.api.app")
STARTUP_SECONDS_BUDGET = {"stonks.config": 0.5}
STARTUP_MB_BUDGET = {"stonks.api.app": 250.0}
HEAVY_LIBRARIES = ("scipy", "alpaca", "mcp", "optuna")

_STARTUP_PROBE = """
import json, sys, time
t = time.perf_counter()
import {module}
dt = time.perf_counter() - t
heavy = sorted({{m.split('.')[0] for m in sys.modules}} & set({heavy!r}))
print(json.dumps({{"seconds": dt, "heavy": heavy}}), flush=True)
sys.stdin.read()
"""


def _startup_once(module: str) -> tuple[float, float | None, list[str]]:
    code = _STARTUP_PROBE.format(module=module, heavy=HEAVY_LIBRARIES)
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        line = proc.stdout.readline()
        rss = rss_bytes(proc.pid)
        proc.stdin.close()
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    if not line:
        raise RuntimeError(f"importing {module} failed")
    data = json.loads(line)
    return float(data["seconds"]), _mb(rss), list(data["heavy"])


def bench_startup(modules: Sequence[str] = STARTUP_MODULES, *, repeats: int = 3) -> dict[str, Any]:
    """Fresh-interpreter import of each module: the best time of ``repeats``
    runs (the first run also warms the bytecode cache), its resident memory
    and the heavy libraries it pulled in."""
    out: dict[str, Any] = {}
    over: list[str] = []
    for module in modules:
        runs = [_startup_once(module) for _ in range(max(1, repeats))]
        seconds, mb, heavy = min(runs, key=lambda r: r[0])
        out[module] = {"seconds": round(seconds, 3), "mb": mb, "heavy": heavy}
        budget = STARTUP_SECONDS_BUDGET.get(module)
        if budget is not None and seconds > budget:
            over.append(f"{module} imports in {seconds:.2f} s, budget {budget} s")
        mb_budget = STARTUP_MB_BUDGET.get(module)
        if mb_budget is not None and mb is not None and mb > mb_budget:
            over.append(f"{module} holds {mb} MB after import, budget {mb_budget} MB")
    out["over_budget"] = over
    return out


# ---- entry point ----------------------------------------------------------------------


def machine() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
        "processor": platform.processor(),
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _ints(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


SECTIONS = (
    "storage",
    "tick",
    "lab",
    "api",
    "memory",
    "ingest",
    "ingest-history",
    "bars",
    "risk",
    "construction",
    "tickets",
    "registry",
    "imports",
    "books",
    "books-large",
    "password",
    "preview",
    "rules",
    "flow",
    "permutations",
    "swing",
    "tick-full",
    "tick-reads",
    "reads",
    "prices",
    "actions",
    "options",
    "engine",
    "books-tick",
    "startup",
    "aged",
    "sweep",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.benchmark", description=__doc__)
    parser.add_argument(
        "section",
        choices=[*SECTIONS, "all"],
        help="what to measure (all: storage, tick, lab and api)",
    )
    parser.add_argument("--out", type=Path, default=None, help="also write JSON here")
    parser.add_argument("--tickers", type=int, default=50, help="storage: tickers")
    parser.add_argument(
        "--years",
        type=int,
        default=None,
        help="storage: years of daily bars (5); ingest-history: years per ticker (27)",
    )
    parser.add_argument(
        "--backend",
        choices=["duckdb", "parquet"],
        default=None,
        help="ingest (duckdb) and ingest-history (parquet): the bar store",
    )
    parser.add_argument("--strategies", default="1,5,20", help="tick: active strategies")
    parser.add_argument("--portfolios", default="1,5,20", help="tick: portfolios")
    parser.add_argument(
        "--ticks",
        type=int,
        default=4,
        help="tick: ticks timed per case; tick-reads: signal phases timed, with the last "
        "of --strategies on --count (100) tickers",
    )
    parser.add_argument("--presets", default="quick,standard,promotion", help="lab: presets")
    parser.add_argument("--budget", type=int, default=10, help="lab: tuning trials")
    parser.add_argument(
        "--workers", type=int, default=None, help="lab (1) and sweep (16): pool processes"
    )
    parser.add_argument(
        "--seconds", type=float, default=15.0, help="api: seconds per load; prices: seconds watched"
    )
    parser.add_argument(
        "--clients",
        type=int,
        default=None,
        help="api (4), reads (20) and prices (20): concurrent clients",
    )
    parser.add_argument(
        "--aged", action="store_true", help="reads: on a state file with a year of use in it"
    )
    parser.add_argument("--positions", type=int, default=100, help="risk, preview: positions")
    parser.add_argument(
        "--strategy-count", type=int, default=10, help="construction: strategies of the book"
    )
    parser.add_argument("--batch", type=int, default=50, help="tickets: tickets per approval")
    parser.add_argument("--versions", type=int, default=100, help="registry: versions each")
    parser.add_argument(
        "--samples",
        type=int,
        default=40,
        help="actions: calls timed of each; permutations: samples (20)",
    )
    parser.add_argument(
        "--broker-seconds", type=float, default=0.25, help="actions: time of one broker call"
    )
    parser.add_argument("--books", type=int, default=3, help="engine: books")
    parser.add_argument("--closes", type=int, default=60, help="engine: bar closes timed")
    parser.add_argument(
        "--count",
        type=int,
        default=None,
        help="ingest: tickers (5000); ingest-history: tickers (20); bars: tickers (50); "
        "construction: tickers (500); registry: strategies (10000); imports: rows (20000); "
        "books: fills (5000); books-large, books-tick: fills (50000); "
        "rules, permutations: tickers (10); options: contracts (200); "
        "flow: names (20); sweep: tasks (256); engine, swing: tickers (500)",
    )
    parser.add_argument(
        "--classic-baseline",
        type=float,
        default=None,
        help="swing: classic seconds of the release before the extension",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    from stonks.logging import configure_logging

    args = build_parser().parse_args(argv)
    configure_logging(level="ERROR")
    report: dict[str, Any] = {"machine": machine()}
    wanted = {"storage", "tick", "lab", "api"} if args.section == "all" else {args.section}
    if "storage" in wanted:
        report["storage"] = bench_storage(args.tickers, args.years or 5)
    if "tick" in wanted:
        report["tick"] = bench_tick(
            _ints(args.strategies), _ints(args.portfolios), ticks=args.ticks
        )
    if "lab" in wanted:
        report["lab"] = bench_lab(
            [p for p in args.presets.split(",") if p], budget=args.budget, workers=args.workers or 1
        )
    if "api" in wanted:
        report["api"] = bench_api(seconds=args.seconds, clients=args.clients or 4)
    if "memory" in wanted:
        report["memory"] = bench_memory()
    if "ingest" in wanted:
        report["ingest"] = bench_ingest(args.count or 5000, backend=args.backend or "duckdb")
    if "ingest-history" in wanted:
        report["ingest_history"] = bench_ingest_history(
            args.count or 20, years=args.years or 27, backend=args.backend or "parquet"
        )
    if "bars" in wanted:
        report["bars"] = bench_bars(args.count or 50)
    if "risk" in wanted:
        report["risk"] = bench_risk(args.positions)
    if "construction" in wanted:
        report["construction"] = bench_construction(args.count or 500, args.strategy_count)
        for warning in report["construction"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "tickets" in wanted:
        report["tickets"] = bench_tickets(args.batch)
    if "registry" in wanted:
        report["registry"] = bench_registry(args.count or 10_000, args.versions)
    if "imports" in wanted:
        report["imports"] = bench_imports(args.count or 20_000)
        for warning in report["imports"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "books" in wanted:
        report["books"] = bench_books(args.count or 5000)
        for warning in report["books"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "books-large" in wanted:
        report["books_large"] = bench_books_large(args.count or BOOKS_LARGE_FILLS)
        for warning in report["books_large"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "password" in wanted:
        report["password"] = bench_password()
        for warning in report["password"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "preview" in wanted:
        report["preview"] = bench_preview(args.positions)
    if "rules" in wanted:
        report["rules"] = bench_rules(args.count or 10)
    if "flow" in wanted:
        report["flow"] = bench_flow(args.count or 20)
    if "permutations" in wanted:
        report["permutations"] = bench_permutations(args.count or 10, samples=args.samples)
    if "swing" in wanted:
        report["swing"] = bench_swing(args.count or 500, classic_baseline=args.classic_baseline)
        for warning in report["swing"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "tick-full" in wanted:
        report["tick_full"] = bench_tick_full()
    if "tick-reads" in wanted:
        report["tick_reads"] = bench_tick_reads(
            _ints(args.strategies)[-1], args.count or 100, ticks=args.ticks
        )
    if "reads" in wanted:
        from tools.bench_api import bench_reads

        report["reads"] = bench_reads(args.clients or 20, args.seconds, aged=args.aged)
    if "prices" in wanted:
        from tools.bench_api import bench_prices

        report["prices"] = bench_prices(args.clients or 20, args.seconds)
    if "actions" in wanted:
        from tools.bench_api import bench_actions

        report["actions"] = bench_actions(
            args.samples, batch=args.batch, broker_seconds=args.broker_seconds
        )
    if "options" in wanted:
        report["options"] = bench_option_pricing(args.count or 200)
        if report["options"]["over_budget"]:
            print(
                f"warning: one expiry's IV and Greeks took {report['options']['p95_seconds']} s "
                f"at p95, over the {OPTION_PRICING_BUDGET} s budget",
                file=sys.stderr,
            )
    if "engine" in wanted:
        report["engine"] = bench_engine(args.count or 500, books=args.books, closes=args.closes)
        for warning in report["engine"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "books-tick" in wanted:
        from tools.bench_books import FILLS, bench_books_tick

        report["books_tick"] = bench_books_tick(args.count or FILLS, ticks=args.ticks)
        if report["books_tick"]["over_bar"]:
            print(
                f"warning: a books read slowed the tick by {report['books_tick']['slowdown']:.0%}, "
                f"over the {report['books_tick']['bar']:.0%} bar",
                file=sys.stderr,
            )
    if "aged" in wanted:
        from tools.bench_aged import bench_aged

        report["aged"] = bench_aged()
        for warning in report["aged"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "startup" in wanted:
        report["startup"] = bench_startup()
        for warning in report["startup"]["over_budget"]:
            print(f"warning: {warning}", file=sys.stderr)
    if "sweep" in wanted:
        from tools.bench_sweep import TASKS, WORKERS, bench_sweep

        report["sweep"] = bench_sweep(args.workers or WORKERS, args.count or TASKS)
        for warning in report["sweep"]["warnings"]:
            print(f"warning: {warning}", file=sys.stderr)
    text = json.dumps(report, indent=2)
    print(text)
    if args.out is not None:
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
