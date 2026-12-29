"""Rank buckets with ties: names with the same value are treated the same,
whatever order they are listed in."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.factors.base import Factor
from stonks.factors.engine import PanelRequest
from stonks.factors.tearsheet import TearSheetOptions, _size_labels, factor_tearsheet
from stonks.lab.rank_test import bucket_targets
from stonks.lab.signal_eval import _quantile_returns, _turnover
from stonks.reporting.factors import render_factor_page
from stonks.stats.buckets import bucket_labels, bucket_shares, tied_buckets, tied_dates, tied_note
from stonks.store.lake import DuckDBLake


def _by_position(values: np.ndarray, n: int) -> np.ndarray:
    """The rule without ties: rank ``r`` of ``N`` goes to ``r * n // N``."""
    ranks = np.argsort(np.argsort(values, kind="stable"), kind="stable")
    return (ranks * n) // len(values)


@pytest.mark.parametrize(("size", "n"), [(5, 5), (7, 5), (23, 10), (100, 5), (3, 5)])
def test_distinct_values_fill_equal_count_buckets(size, n):
    values = np.random.default_rng(size).permutation(size).astype(float)
    expected = _by_position(values, n)
    shares = bucket_shares(values, n)
    assert shares.shape == (size, n)
    assert np.array_equal(shares, np.eye(n)[expected])
    assert np.array_equal(bucket_labels(values, n), expected)
    assert not tied_buckets(shares)


def test_tied_names_share_the_buckets_their_ranks_cover():
    # ranks 0..9 in five buckets of two: the 0s cover ranks 1 to 8
    values = np.array([-1.0, *[0.0] * 8, 1.0])
    shares = bucket_shares(values, 5)
    assert shares[0].tolist() == [1, 0, 0, 0, 0]
    assert shares[-1].tolist() == [0, 0, 0, 0, 1]
    assert np.allclose(shares[1:9], [1 / 8, 2 / 8, 2 / 8, 2 / 8, 1 / 8])
    assert np.allclose(shares.sum(axis=0), 2.0)  # still equal-count buckets
    assert tied_buckets(shares)  # the three in the middle hold only ties
    # a label cannot be split: the tied names go where their mean rank falls
    assert bucket_labels(values, 5).tolist() == [0, *[2] * 8, 4]


def test_ties_inside_one_bucket_are_not_too_few_values():
    values = np.array([0.0, 0.0, 1.0, 2.0, 3.0, 4.0])
    shares = bucket_shares(values, 3)
    assert shares[:2].tolist() == [[1, 0, 0], [1, 0, 0]]
    assert not tied_buckets(shares)


def _tied_panel(seed: int = 4, dates: int = 40, names: int = 30) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    scores = rng.choice([-1.0, 0.0, 1.0], p=[0.05, 0.9, 0.05], size=(dates, names))
    scores[rng.random(scores.shape) < 0.05] = np.nan
    return scores, rng.normal(0.0, 0.02, (dates, names))


def test_bucket_returns_and_turnover_do_not_depend_on_the_order_of_the_names():
    scores, fwd = _tied_panel()
    order = np.random.default_rng(1).permutation(scores.shape[1])
    before = _quantile_returns(scores, fwd, 5, 5)
    after = _quantile_returns(scores[:, order], fwd[:, order], 5, 5)
    assert np.isfinite(before).all()
    np.testing.assert_allclose(after, before, atol=1e-15)
    np.testing.assert_allclose(_turnover(scores[:, order], 5, 5), _turnover(scores, 5, 5))


def test_tied_dates_count_only_dates_with_enough_names():
    nan = np.nan
    rows = [[0, 0, 0, 0, 1], [1, 2, 3, 4, 5], [0, 0, 0, nan, nan], [nan] * 5]
    assert tied_dates(np.array(rows, dtype=float), 5, 2) == 1


def test_a_score_equal_for_every_name_has_no_spread_and_no_turnover():
    _, fwd = _tied_panel()
    flat = np.zeros_like(fwd)
    q = _quantile_returns(flat, fwd, 5, 5)
    np.testing.assert_allclose(q, np.repeat(fwd.mean(axis=1)[:, None], 5, axis=1))
    assert _turnover(flat, 5, 5)[1] == pytest.approx(0.0)


def test_rank_test_books_do_not_depend_on_the_order_of_the_names():
    scores, _ = _tied_panel()
    names = [f"T{i:02d}" for i in range(scores.shape[1])]
    frame = pd.DataFrame(scores, index=pd.bdate_range("2024-01-01", periods=40), columns=names)
    books, universe = bucket_targets(frame, 5, 5)
    turned, turned_universe = bucket_targets(frame[names[::-1]], 5, 5)
    for a, b in zip(books, turned, strict=True):
        pd.testing.assert_frame_equal(b[names], a)
        assert np.allclose(a.sum(axis=1), 1.0)
    pd.testing.assert_frame_equal(turned_universe[names], universe)


def test_rank_test_weights_of_distinct_scores_are_equal_weights():
    scores = pd.DataFrame([[3.0, 1.0, 2.0, 5.0, 4.0, 0.0]], columns=list("ABCDEF"))
    books, _ = bucket_targets(scores, 3, 2, 0.9)
    assert books[0].iloc[0].tolist() == [0, 0.45, 0, 0, 0, 0.45]
    assert books[2].iloc[0].tolist() == [0, 0, 0, 0.45, 0.45, 0]


def test_names_of_the_same_size_get_the_same_size_group():
    size = pd.DataFrame([[1.0, 5.0, 5.0, 5.0, 5.0, 9.0]])
    assert _size_labels(size, 3)(0) == ["small", "mid", "mid", "mid", "mid", "large"]
    distinct = pd.DataFrame([[6.0, 1.0, 5.0, 2.0, np.nan, 3.0, 4.0]])
    assert _size_labels(distinct, 3)(0) == ["large", "small", "large", "small", None, "mid", "mid"]


# ---- a whole tear sheet ------------------------------------------------------------------

NAMES = [f"Q{i:02d}.US" for i in range(20)]
DATES = pd.bdate_range("2024-01-01", "2024-12-31")


class _Setup(Factor):
    """-1, 0 or 1, mostly 0, the same per name in any order."""

    kind = "expression"
    family = "test"
    description = "a setup"
    id = "setup"

    def panel(self, lake, request, dates=None):
        index = DATES if dates is None else dates
        out = pd.DataFrame(index=index, columns=list(request.universe), dtype=float)
        for name in request.universe:
            rng = np.random.default_rng(int(name[1:3]))
            values = rng.choice([-1.0, 0.0, 1.0], p=[0.06, 0.88, 0.06], size=len(DATES))
            out[name] = pd.Series(values, index=DATES).reindex(index)
        return out

    def values_at(self, lake, tickers, as_of, interval=None):  # pragma: no cover
        raise NotImplementedError


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    rng = np.random.default_rng(8)
    frames = []
    for name in NAMES:
        opens = 50.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, len(DATES))))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "date": [d.date() for d in DATES],
                    "open": opens,
                    "high": opens * 1.01,
                    "low": opens * 0.99,
                    "close": opens,
                    "adj_close": opens,
                    "volume": 1_000_000.0,
                }
            )
        )
    db = DuckDBLake(tmp_path_factory.mktemp("ties") / "lake.duckdb")
    db.migrate()
    db.upsert_prices(pd.concat(frames, ignore_index=True))
    yield db
    db.close()


def _sheet(lake, names):
    request = PanelRequest(tuple(names), date(2024, 1, 1), date(2024, 12, 31))
    return factor_tearsheet(_Setup(), lake, request, TearSheetOptions(horizons=(1, 5)))


def test_a_tear_sheet_of_a_setup_does_not_depend_on_the_order_of_the_tickers(lake):
    first, second = _sheet(lake, NAMES), _sheet(lake, NAMES[::-1])
    for a, b in zip(first.horizons, second.horizons, strict=True):
        assert b.spread_mean == pytest.approx(a.spread_mean, abs=1e-12)
        assert b.spread_t_hac == pytest.approx(a.spread_t_hac)
        assert b.quantile_means == pytest.approx(a.quantile_means)
        assert b.mean_ic == pytest.approx(a.mean_ic)
    assert second.alpha_beta.alpha_annual == pytest.approx(first.alpha_beta.alpha_annual)
    assert second.top_quantile_turnover == pytest.approx(first.top_quantile_turnover)


def test_a_tear_sheet_says_when_too_few_values_fill_the_buckets(lake):
    sheet = _sheet(lake, NAMES)
    assert sheet.tied_dates == sheet.n_dates
    note = tied_note(sheet.tied_dates, sheet.n_dates)
    assert note in render_factor_page(sheet)
