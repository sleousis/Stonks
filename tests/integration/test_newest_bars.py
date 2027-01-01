"""The production price reads open the years they need, and give what a read
of the whole history gives: a stopped, a young and an empty name included."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.fills import MarketStatsSpec
from stonks.core.corporate_actions import CorporateActions
from stonks.portfolio.returns import adjusted_closes
from stonks.production.corporate_actions import _last_bar_dates
from stonks.production.intraday_pnl import lake_reference_prices
from stonks.production.live.stops import load_atr
from stonks.production.paper_fills import load_open_bars
from stonks.production.prices import load_history, load_prices
from stonks.production.risk_metrics import _marks
from stonks.store import newest_bars
from stonks.store.lake import DuckDBLake

AS_OF = date(2026, 3, 20)
#: LIVE trades, STOPPED ended in 2021, YOUNG listed a month ago, GAP has no
#: bar for the last 40 days, NONE has no bars at all.
NAMES = ["GAP.US", "LIVE.US", "NONE.US", "STOPPED.US", "YOUNG.US"]


def _bars(ticker: str, first: str, last: date | str, seed: int) -> pd.DataFrame:
    days = pd.bdate_range(first, last)
    close = 50.0 + np.random.default_rng(seed).normal(0, 1, len(days)).cumsum() * 0.2
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": days.date,
            "open": close - 0.1,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "adj_close": close * 0.9,
            "volume": 10_000.0 + np.arange(len(days)),
        }
    )


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    lk = DuckDBLake(tmp_path_factory.mktemp("newest") / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    frames = [
        _bars("LIVE.US", "2018-01-02", "2026-04-30", 1),
        _bars("STOPPED.US", "2018-01-02", "2021-06-30", 2),
        _bars("YOUNG.US", "2026-02-20", "2026-04-30", 3),
        _bars("GAP.US", "2018-01-02", AS_OF - timedelta(days=40), 4),
    ]
    lk.upsert_prices(pd.concat(frames))
    # one more day of LIVE with a volume and no close: the close before counts
    lk.upsert_prices(
        pd.DataFrame(
            [{"ticker": "GAP.US", "date": AS_OF, "open": None, "high": None, "low": None,
              "close": None, "adj_close": None, "volume": 5.0}]
        )
    )  # fmt: skip
    assert lk.bar_series_ready()
    yield lk
    lk.close()


def _frame(rows: dict) -> object:
    return {k: v.reset_index() for k, v in rows.items()}


READS = {
    "prices": lambda lk: vars(
        load_prices(lk, NAMES, ["STOPPED.US", "GAP.US"], AS_OF, max_staleness_days=7)
    ),
    "history": lambda lk: _frame(load_history(lk, NAMES, AS_OF, bars=260)),
    "atr": lambda lk: load_atr(lk, NAMES, AS_OF, 20, CorporateActions()),
    "last days": lambda lk: _last_bar_dates(lk, NAMES, AS_OF),
    "open bars": lambda lk: load_open_bars(
        lk,
        NAMES,
        AS_OF - timedelta(days=60),
        AS_OF,
        lookback_bars=60,
        stats_spec=MarketStatsSpec(adv_window=20, vol_window=20),
    ),
    "prior closes": lambda lk: lake_reference_prices(lk)(NAMES, AS_OF),
    "marks": lambda lk: _marks(lk, NAMES, AS_OF),
    "closes between": lambda lk: adjusted_closes(lk, NAMES, date(2025, 11, 3), AS_OF),
}


def _same(a: object, b: object) -> None:
    if isinstance(a, dict):
        assert isinstance(b, dict) and a.keys() == b.keys()
        for key in a:
            _same(a[key], b[key])
    elif isinstance(a, tuple):
        assert isinstance(b, tuple) and len(a) == len(b)
        for one, other in zip(a, b, strict=True):
            _same(one, other)
    elif isinstance(a, pd.DataFrame):
        pd.testing.assert_frame_equal(a, b)
    else:
        assert a == b or (a != a and b != b)


@pytest.mark.parametrize("name", READS)
def test_a_read_of_the_newest_bars_gives_what_the_whole_history_gives(lake, monkeypatch, name):
    near = READS[name](lake)
    monkeypatch.setattr(newest_bars, "_indexed", lambda _lake: False)
    whole = READS[name](lake)
    assert len(near) > 0  # something to compare
    _same(near, whole)


@pytest.mark.parametrize("name", [n for n in READS if n != "history"])
def test_a_name_that_trades_opens_no_old_year(lake, monkeypatch, name):
    asked: list[list[str]] = []
    whole = lake.prices_for
    monkeypatch.setattr(lake, "prices_for", lambda names: asked.append(list(names)) or whole(names))
    READS[name](lake)
    assert "LIVE.US" not in {t for names in asked for t in names}


def test_a_long_history_opens_only_the_years_it_covers(lake, monkeypatch):
    years: list[tuple[int, int]] = []
    window = lake.prices_window

    def spy(names, start, end):
        years.append((start.year, end.year))
        return window(names, start, end)

    monkeypatch.setattr(lake, "prices_window", spy)
    assert len(load_history(lake, ["LIVE.US"], AS_OF, bars=260)["LIVE.US"]) == 260
    assert years == [(2025, 2026)]


def test_a_file_the_index_names_but_the_disk_lost_never_fails_the_read(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    lk.upsert_prices(_bars("LIVE.US", "2025-01-02", AS_OF, 1))
    try:
        root = lk.bars_root
        assert root is not None
        (root / "interval=1d" / "ticker=LIVE.US" / "year=2026" / "part-0.parquet").unlink()
        book = load_prices(lk, [], ["LIVE.US"], AS_OF, max_staleness_days=7)
        assert book.bar_dates == {"LIVE.US": date(2025, 12, 31)}
        assert book.fresh == frozenset()
    finally:
        lk.close()
