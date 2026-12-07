"""Which stocks market breadth measures, and how it reads their bars, on a
Parquet lake (P49, roadmap 23.14).

- The default universe is the stored S&P 500 on the day, else US common
  stocks with recent bars: never funds, ETFs, other markets or names that
  stopped trading.
- The bars of the window are read in one pass over the partition files the
  ``bar_partitions`` index names: no listing of a series folder per ticker.
- A synthetic lake of 20,000 instruments measures in seconds.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from stonks.app.market import MarketDataService
from stonks.breadth import BreadthSettings
from stonks.store import bar_series
from stonks.store import bars as bars_module
from stonks.store.lake import DuckDBLake
from stonks.universes.base import IndexHistory
from stonks.universes.store import UniverseStore

DAY = date(2026, 12, 4)
SESSIONS = pd.bdate_range(end=DAY, periods=300)


def _closes(ticker: str, sessions: pd.DatetimeIndex, *, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(rng.normal(0, 0.01, len(sessions)).cumsum())
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [d.date() for d in sessions],
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "adj_close": close,
            "volume": rng.integers(1_000, 100_000, len(sessions)),
        }
    )


def _profiles(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _instrument(ticker: str, exchange: str | None, kind: str | None, **kw) -> dict:
    return {
        "id": ticker,
        "name": ticker,
        "asset_class": "equity",
        "exchange": exchange,
        "security_type": kind,
        "is_delisted": kw.get("delisted", False),
    }


def _market(lake: DuckDBLake, **settings) -> MarketDataService:
    @contextmanager
    def opened():
        yield lake

    ctx = SimpleNamespace(
        lake=opened, settings=SimpleNamespace(breadth=BreadthSettings(**settings))
    )
    return MarketDataService(ctx)  # type: ignore[arg-type]


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    yield lk
    lk.close()


@pytest.fixture
def no_series_listing(monkeypatch):
    """Fails the test when a bar read lists a series folder per ticker."""
    calls: list[str] = []

    def listed(series):
        calls.append(str(series))
        raise AssertionError(f"listed the series folder {series}")

    monkeypatch.setattr(bars_module, "_has_files", listed)
    return calls


def _small_lake(lake: DuckDBLake) -> None:
    recent = SESSIONS
    stopped = SESSIONS[:-40]  # last bar about two months before DAY
    frames = [
        _closes("AAA.US", recent, seed=1),
        _closes("BBB.US", recent, seed=2),
        _closes("ETF1.US", recent, seed=3),
        _closes("FUND1.EUFUND", recent, seed=4),
        _closes("LSE1.LSE", recent, seed=5),
        _closes("OLD.US", stopped, seed=6),
        _closes("SPY.US", recent, seed=7),
        _closes("HOLD.US", recent, seed=8),
    ]
    lake.upsert_prices(pd.concat(frames))
    lake.upsert_instrument_profile(
        _profiles(
            [
                _instrument("AAA.US", "NYSE", "common_stock"),
                # no exchange or type stored: the id's market code decides
                _instrument("BBB.US", None, None),
                _instrument("ETF1.US", "NYSE ARCA", "etf"),
                _instrument("FUND1.EUFUND", "EUFUND", "fund"),
                _instrument("LSE1.LSE", "LSE", "common_stock"),
                _instrument("OLD.US", "NASDAQ", "common_stock", delisted=True),
                _instrument("SPY.US", "NYSE ARCA", "etf"),
                _instrument("HOLD.US", "NYSE", "common_stock"),
            ]
        )
    )
    # a fund with a holdings list is not a stock, whatever its profile says
    lake.con.execute(
        "INSERT INTO fund_holdings (fund, holding, as_of, source, weight, known_at) "
        "VALUES ('HOLD.US', 'AAA.US', ?, 'test', 1.0, ?)",
        [DAY, DAY],
    )


def test_without_a_stored_index_it_measures_us_common_stocks_with_recent_bars(
    lake, no_series_listing
):
    _small_lake(lake)
    view = _market(lake).compute_breadth()
    assert view.universe == "US common stocks with recent prices"
    assert view.breadth.as_of == DAY
    assert view.breadth.members == 2  # AAA.US and BBB.US
    assert view.breadth.distribution_days is not None  # SPY.US read for the index
    assert no_series_listing == []


def test_the_stored_sp500_on_the_day_is_the_default_universe(lake, no_series_listing):
    _small_lake(lake)
    UniverseStore(lake).save_index_history(
        IndexHistory(
            index_id="sp500", as_of=DAY, constituents=("AAA.US", "LSE1.LSE"), source="test"
        )
    )
    view = _market(lake).compute_breadth()
    assert view.universe == "the S&P 500"
    assert view.breadth.members == 2
    # an earlier day the stored history does not vouch for: the stock rule
    before = _market(lake).compute_breadth(as_of=DAY - timedelta(days=3))
    assert before.universe == "US common stocks with recent prices"


def test_a_name_that_stopped_trading_counts_on_a_day_it_still_traded(lake):
    _small_lake(lake)
    early = SESSIONS[-60].date()
    view = _market(lake).compute_breadth(as_of=early)
    assert view.breadth.members == 3  # OLD.US traded then (point in time)


def test_a_partition_the_index_names_but_the_disk_lost_falls_back(lake):
    _small_lake(lake)
    store = lake.bar_store
    missing = store.partition_dir("1d", "AAA.US", DAY.year) / bars_module.PART_FILE
    missing.unlink()
    view = _market(lake).compute_breadth()
    assert view.breadth.members == 1  # BBB.US; AAA.US has no bar on DAY any more


# ---- performance on a synthetic lake of 20,000 instruments ---------------------------

N_INSTRUMENTS = 20_000
N_US = 1_500
N_SP = 500


def _synthetic_lake(lake: DuckDBLake) -> None:
    """20,000 instruments like the full EODHD lake: US common stocks, ETFs,
    other markets, delisted names and a large tail of European funds."""
    rng = np.random.default_rng(0)
    groups: list[tuple[str, str | None, str, bool, pd.DatetimeIndex | None, int]] = [
        ("US{:05d}.US", "NYSE", "common_stock", False, SESSIONS, N_US),
        ("ETF{:05d}.US", "NYSE ARCA", "etf", False, SESSIONS, 500),
        ("L{:05d}.LSE", "LSE", "common_stock", False, SESSIONS, 500),
        ("D{:05d}.US", "NASDAQ", "common_stock", True, SESSIONS[:-200], 300),
    ]
    used = sum(g[5] for g in groups)
    groups.append(("F{:05d}.EUFUND", "EUFUND", "fund", False, None, N_INSTRUMENTS - used))
    profiles: list[dict] = []
    frames: list[pd.DataFrame] = []
    for pattern, exchange, kind, delisted, sessions, n in groups:
        for i in range(n):
            ticker = pattern.format(i)
            profiles.append(_instrument(ticker, exchange, kind, delisted=delisted))
            if sessions is None:
                continue
            close = 100 * np.exp(rng.normal(0, 0.01, len(sessions)).cumsum())
            frames.append(
                pd.DataFrame(
                    {
                        "ticker": ticker,
                        "timestamp": sessions,
                        "interval": "1d",
                        "close": close,
                        "volume": 1_000,
                    }
                )
            )
    frames.append(
        pd.DataFrame(
            {
                "ticker": "SPY.US",
                "timestamp": SESSIONS,
                "interval": "1d",
                "close": np.linspace(400, 500, len(SESSIONS)),
                "volume": 1_000,
            }
        )
    )
    lake.upsert_instrument_profile(pd.DataFrame(profiles))
    bars = pd.concat(frames, ignore_index=True)
    bars["year"] = bars["timestamp"].dt.year
    root = lake.bars_root.as_posix()
    con = lake.con
    con.register("synthetic_bars", bars)
    try:
        # the store's own layout, written in one statement (a test shortcut)
        con.execute(
            "COPY (SELECT interval, ticker, year, CAST(timestamp AS TIMESTAMP) AS timestamp, "
            "close AS open, close AS high, close AS low, close, close AS adj_close, "
            "CAST(volume AS BIGINT) AS volume FROM synthetic_bars) "
            f"TO '{root}' (FORMAT parquet, PARTITION_BY (interval, ticker, year), "
            "FILENAME_PATTERN 'part-{i}', OVERWRITE_OR_IGNORE true)"
        )
        bar_series.fill_from_relation(
            con,
            "SELECT ticker, CAST(timestamp AS TIMESTAMP) AS timestamp, interval FROM synthetic_bars",
        )
    finally:
        con.unregister("synthetic_bars")
    UniverseStore(lake).save_index_history(
        IndexHistory(
            index_id="sp500",
            as_of=DAY,
            constituents=tuple(f"US{i:05d}.US" for i in range(N_SP)),
            source="test",
        )
    )


@pytest.mark.slow
def test_breadth_on_a_lake_of_20000_instruments_takes_seconds(lake, no_series_listing):
    _synthetic_lake(lake)
    assert int(lake.sql("SELECT count(*) AS n FROM instruments").n[0]) == N_INSTRUMENTS

    started = time.perf_counter()
    sp = _market(lake).compute_breadth()
    sp_seconds = time.perf_counter() - started
    assert sp.universe == "the S&P 500"
    assert sp.breadth.members == N_SP

    started = time.perf_counter()
    stocks = _market(lake, members_index=None).compute_breadth()
    stock_seconds = time.perf_counter() - started
    assert stocks.universe == "US common stocks with recent prices"
    assert stocks.breadth.members == N_US  # no ETF, fund, other market or delisted name
    assert stocks.breadth.above_200.eligible == N_US

    print(f"breadth: S&P 500 {sp_seconds:.2f} s, {N_US} US stocks {stock_seconds:.2f} s")  # noqa: T201
    # generous bounds for a loaded CI runner; locally both take a few seconds
    assert sp_seconds < 15.0
    assert stock_seconds < 30.0
    assert no_series_listing == []
