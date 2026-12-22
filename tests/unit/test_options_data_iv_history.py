"""At-the-money implied vol history and IV rank (REQ-ADV-OPTDATA-10)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.options.data.iv_history import (
    MIN_HISTORY_DAYS,
    IvHistoryStore,
    atm_ivs,
    iv_rank_percentile,
)
from stonks.options.ingest import ingest_option_quotes
from stonks.options.store import OptionStore
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource

D0 = date(2026, 1, 5)


def test_rank_and_percentile():
    rank, pct = iv_rank_percentile([0.2, 0.3, 0.4, 0.25], 0.25)
    assert rank == pytest.approx(25.0)
    assert pct == pytest.approx(25.0)  # one of four days lower
    assert iv_rank_percentile([0.2, 0.2], 0.2) == (0.0, 0.0)


def test_ingest_stores_the_days_atm_vol_per_bucket(lake):
    src = SyntheticOptionSource(
        {"UP.US": {D0: 100.0}}, SyntheticChainSpec(vol=0.3, horizon_days=200)
    )
    ingest_option_quotes(src, lake, ["UP.US"])
    rows = lake.con.execute(
        "SELECT bucket_days, atm_iv, source FROM option_iv_history "
        "WHERE underlying = 'UP.US' AND as_of = ? ORDER BY bucket_days",
        [D0],
    ).fetchall()
    buckets = {b: v for b, v, _ in rows}
    assert set(buckets) == {30, 60, 90, 180}
    assert all(v == pytest.approx(0.3, abs=0.01) for v in buckets.values())
    assert {s for _, _, s in rows} == {"synthetic"}


def test_a_bucket_far_past_the_listed_expiries_is_left_out(lake):
    # expiries up to about 75 days: 90 and 180 are too far to read
    src = SyntheticOptionSource({"UP.US": {D0: 100.0}}, SyntheticChainSpec(horizon_days=100))
    ingest_option_quotes(src, lake, ["UP.US"])
    assert set(atm_ivs(OptionStore(lake).chain("UP.US", D0))) == {30, 60}


def test_atm_ivs_are_empty_without_a_surface(lake):
    assert atm_ivs(OptionStore(lake).chain("NONE.US", D0)) == {}


def test_stats_read_only_days_known_on_the_day(lake):
    history = IvHistoryStore(lake)
    days = [D0 + timedelta(days=i) for i in range(MIN_HISTORY_DAYS + 5)]
    for i, day in enumerate(days):
        history.upsert("X.US", day, {30: 0.2 + 0.01 * i}, "eodhd")
    asked = days[MIN_HISTORY_DAYS - 1]
    stats = history.stats("X.US", asked, bucket_days=30)
    assert stats is not None
    assert stats.as_of == asked
    assert stats.days == MIN_HISTORY_DAYS  # later rows never leak back
    assert stats.rank == pytest.approx(100.0)
    assert stats.percentile == pytest.approx(100.0 * (MIN_HISTORY_DAYS - 1) / MIN_HISTORY_DAYS)


def test_a_real_day_is_never_ranked_against_generated_chains(lake):
    """Generated chains are for trying the tools. Once real quotes arrive for
    the same underlying, their vols must not set its rank."""
    history = IvHistoryStore(lake)
    for i in range(MIN_HISTORY_DAYS):
        history.upsert("X.US", D0 + timedelta(days=i), {30: 0.9}, "synthetic")
    real = D0 + timedelta(days=MIN_HISTORY_DAYS)
    history.upsert("X.US", real, {30: 0.2}, "eodhd")
    stats = history.stats("X.US", real)
    assert stats is not None and stats.days == 1 and stats.rank is None
    assert (stats.low, stats.high) == (0.2, 0.2)
    # A generated chain is still ranked, on its own kind of day.
    before = history.stats("X.US", real - timedelta(days=1))
    assert before is not None and before.days == MIN_HISTORY_DAYS and before.rank is not None


def test_stats_need_enough_history(lake):
    history = IvHistoryStore(lake)
    history.upsert("X.US", D0, {30: 0.2}, "eodhd")
    stats = history.stats("X.US", D0 + timedelta(days=3))
    assert stats is not None and stats.as_of == D0
    assert (stats.rank, stats.percentile, stats.days) == (None, None, 1)
    assert history.stats("X.US", D0 - timedelta(days=1)) is None


def test_upsert_replaces_a_days_value(lake):
    history = IvHistoryStore(lake)
    history.upsert("X.US", D0, {30: 0.2}, "eodhd")
    history.upsert("X.US", D0, {30: 0.25}, "eodhd")
    assert history.series("X.US", 30, D0, D0) == [(D0, pytest.approx(0.25))]
