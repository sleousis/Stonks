"""ScratchLake: one scratch lake per worker for MCPT, vs_random and stress
samples, its bars swapped per sample (performance plan row 3).

The reference below is the old way, a new migrated lake for every sample
(``copy_universe_lake`` plus ``upsert_bars`` and ``aggregate_bars`` per
ticker). The scratch lake must hold the same rows, and the MCPT must
score the same on fixed seeds."""

from __future__ import annotations

import dataclasses
import pickle
import weakref
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.lab.dataset import LabDataset, data_tickers
from stonks.lab.lake_copy import CORPORATE_ACTION_TABLES, copy_universe_lake
from stonks.lab.parallel import PortableLake
from stonks.lab.scratch_lake import ScratchLake
from stonks.lab.survival.permutation import (
    BacktestScore,
    PermutationScorer,
    permutation_seeds,
    permute_bars_together,
)
from stonks.store.bars import checksums
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.momentum import Momentum

TICKERS = ["AAA.US", "BBB.US", "CCC.US"]
DAYS = pd.bdate_range("2024-01-02", periods=300)


def _old_lake(
    source: DuckDBLake,
    universe: list[str],
    bars_by_ticker: dict[str, pd.DataFrame],
    interval: Interval,
    coarser: list[Interval],
) -> DuckDBLake:
    """The lake each sample used to build (``permutation._modified_lake``)."""
    lake = copy_universe_lake(source, universe, skip_tables=("bars", *CORPORATE_ACTION_TABLES))
    for ticker, bars in bars_by_ticker.items():
        if bars.empty:
            continue
        lake.upsert_bars(bars, interval=interval)
        for target in coarser:
            lake.aggregate_bars(ticker, source=interval, target=target)
    return lake


def _bars(ticker: str, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, len(DAYS))))
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": DAYS,
            "open": close * (1 + rng.normal(0, 0.002, len(DAYS))),
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "adj_close": close,
            "volume": rng.integers(1_000, 1_000_000, len(DAYS)).astype(float),
        }
    )


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    for i, ticker in enumerate(TICKERS):
        lake.upsert_bars(_bars(ticker, i), interval=Interval.DAY_1)
        lake.aggregate_bars(ticker, source=Interval.DAY_1, target=Interval.WEEK_1)
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, 'equity', 'Tech')",
            [ticker],
        )
        lake.con.execute(
            "INSERT INTO dividends (ticker, ex_date, amount) VALUES (?, DATE '2024-06-03', 0.5)",
            [ticker],
        )
    yield lake
    lake.close()


def _sample(offset: int) -> dict[str, pd.DataFrame]:
    out = {t: _bars(t, 10 + offset + i) for i, t in enumerate(TICKERS)}
    out["CCC.US"] = out["CCC.US"].iloc[:0]  # an empty frame is skipped
    return out


def _all_bars(lake: DuckDBLake) -> pd.DataFrame:
    return lake.con.execute("SELECT * FROM bars ORDER BY interval, ticker, timestamp").fetchdf()


def test_sample_holds_the_rows_the_old_lake_held(lake):
    bars = _sample(0)
    coarser = [Interval.WEEK_1, Interval.MONTH_1]
    with _old_lake(lake, TICKERS, bars, Interval.DAY_1, coarser) as old:
        expected = _all_bars(old)
        expected_sums = checksums(old.con, "SELECT * FROM bars")
    with (
        ScratchLake(lake, TICKERS) as scratch,
        scratch.sample(bars, Interval.DAY_1, coarser) as new,
    ):
        got = _all_bars(new)
        assert checksums(new.con, "SELECT * FROM bars") == expected_sums
    pd.testing.assert_frame_equal(got, expected)
    assert set(got["interval"]) == {"1d", "1w", "1mo"}
    assert "CCC.US" not in set(got["ticker"])


def test_each_sample_replaces_every_bar(lake):
    with ScratchLake(lake, TICKERS) as scratch:
        with scratch.sample(_sample(0), Interval.DAY_1, [Interval.WEEK_1]):
            pass
        second = {"AAA.US": _bars("AAA.US", 99).iloc[:50]}
        with scratch.sample(second, Interval.DAY_1, [Interval.WEEK_1]) as new:
            got = _all_bars(new)
        with _old_lake(lake, TICKERS, second, Interval.DAY_1, [Interval.WEEK_1]) as old:
            pd.testing.assert_frame_equal(got, _all_bars(old))
        with scratch.sample({}, Interval.DAY_1) as empty:
            assert _all_bars(empty).empty


def test_sample_keeps_other_tables_and_drops_corporate_actions(lake):
    with (
        ScratchLake(lake, ["AAA.US"]) as scratch,
        scratch.sample(_sample(0), Interval.DAY_1) as new,
    ):
        ids = new.con.execute("SELECT id FROM instruments").fetchall()
        assert ids == [("AAA.US",)]
        assert new.con.execute("SELECT COUNT(*) FROM dividends").fetchone() == (0,)


def test_sample_writes_no_revisions_or_write_records(lake):
    """The copied write records stay as copied: a sample adds none."""
    copied = lake.con.execute("SELECT COUNT(*) FROM bar_series_writes").fetchone()
    with ScratchLake(lake, TICKERS) as scratch:
        for offset in range(2):
            with scratch.sample(_sample(offset), Interval.DAY_1, [Interval.WEEK_1]) as new:
                assert new.con.execute("SELECT COUNT(*) FROM bar_revisions").fetchone() == (0,)
                writes = new.con.execute("SELECT COUNT(*) FROM bar_series_writes").fetchone()
                assert writes == copied


def test_each_sample_is_a_new_lake_object(lake):
    """A strategy memo keyed on the lake (``WeakKeyDictionary``) must not
    carry one sample's values into the next."""
    memo: weakref.WeakKeyDictionary[DuckDBLake, int] = weakref.WeakKeyDictionary()
    with ScratchLake(lake, TICKERS) as scratch:
        for offset in range(3):
            with scratch.sample(_sample(offset), Interval.DAY_1) as new:
                assert new not in memo
                memo[new] = offset
                assert new.get_bars("AAA.US", Interval.DAY_1, DAYS[0], DAYS[-1]).shape[0] == len(
                    DAYS
                )


def test_one_sample_at_a_time(lake):
    with (
        ScratchLake(lake, TICKERS) as scratch,
        scratch.sample(_sample(0), Interval.DAY_1),
        pytest.raises(RuntimeError, match="one at a time"),
        scratch.sample(_sample(1), Interval.DAY_1),
    ):
        pass


def test_coarser_must_be_coarser(lake):
    with (
        ScratchLake(lake, TICKERS) as scratch,
        pytest.raises(ValueError, match="coarser"),
        scratch.sample(_sample(0), Interval.WEEK_1, [Interval.DAY_1]),
    ):
        pass


def test_portable_lake_builds_one_scratch_and_never_pickles_it(lake):
    handle = PortableLake(lake, TICKERS)
    first = handle.scratch()
    assert handle.scratch() is first
    clone = pickle.loads(pickle.dumps(handle))
    assert clone._scratch is None
    assert clone.scratch() is not first
    clone.close()
    handle.close()
    assert handle._scratch is None
    assert lake.con.execute("SELECT COUNT(*) FROM instruments").fetchone() == (3,)  # still open


def _old_score(scorer: PermutationScorer, seed: int) -> float:
    """``score_permutation`` as it was: a new lake for the sample."""
    permuted = permute_bars_together(
        {t: (bars, max(n_before - 1, 0)) for t, (bars, n_before) in scorer.history.items()},
        seed=seed,
    )
    with _old_lake(
        scorer.source.lake,
        data_tickers(scorer.context),
        permuted,
        scorer.interval,
        scorer.coarser,
    ) as old:
        dataset = dataclasses.replace(scorer.context, lake=old)
        return scorer.evaluate(scorer.strategy.strategy, dataset)


def test_permutation_scores_match_the_old_lake_on_fixed_seeds(lake):
    window = (date(2024, 7, 1), DAYS[-1].date())
    dataset = LabDataset(lake=lake, universe=TICKERS, start=DAYS[0].date(), end=DAYS[-1].date())
    scorer = PermutationScorer.build(Momentum({}), dataset, window, BacktestScore("sharpe", window))
    assert scorer is not None
    assert scorer.coarser == [Interval.WEEK_1]
    seeds = permutation_seeds(4, seed=123)
    try:
        new = [scorer.score_permutation(s) for s in seeds]
        old = [_old_score(scorer, s) for s in seeds]
    finally:
        scorer.close()
    assert new == old
    assert len(set(new)) > 1  # the seeds really differ
