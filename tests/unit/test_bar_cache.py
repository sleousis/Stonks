"""Read-through, look-ahead-safe bar cache shared by bar-reading strategies."""

from __future__ import annotations

import copy
import gc
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake
from stonks.strategies._common import BarCache, LakeBarCaches, get_last_n_bars, session_bar_cache
from stonks.strategies.examples.donchian_breakout import DonchianBreakout
from stonks.strategies.examples.trendline_breakout import TrendlineBreakoutStrategy


def _hourly(ticker: str, days: pd.DatetimeIndex, seed: int = 0) -> pd.DataFrame:
    ts = [datetime(d.year, d.month, d.day, h) for d in days for h in range(14, 21)]
    closes = 100.0 + np.cumsum(np.random.default_rng(seed).normal(0, 0.5, len(ts)))
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": ts,
            "open": closes,
            "high": closes + 0.2,
            "low": closes - 0.2,
            "close": closes,
            "adj_close": closes,
            "volume": 1_000,
        }
    )


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    lake.upsert_bars(_hourly("X.US", pd.bdate_range("2026-01-05", "2026-02-27")), Interval.HOUR_1)
    yield lake
    lake.close()


class CountingLake:
    """Delegating lake proxy that counts ``get_bars`` calls."""

    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    def get_bars(self, *args, **kwargs):
        self.calls += 1
        return self._inner.get_bars(*args, **kwargs)


AS_OFS = [
    datetime(2026, 1, 5, 13),  # before the first bar
    datetime(2026, 1, 5, 14),  # exactly the first bar
    datetime(2026, 1, 20, 16, 30),
    datetime(2026, 2, 2, 15),  # Monday morning, after a weekend
    datetime(2026, 2, 7, 12),  # Saturday
    date(2026, 2, 10),  # plain date = midnight
    datetime(2026, 3, 30),  # after the last bar
]


@pytest.mark.parametrize("as_of", AS_OFS)
@pytest.mark.parametrize("n", [1, 7, 30, 10_000])
def test_last_n_bars_matches_the_query_helper(lake, as_of, n):
    expected = get_last_n_bars(lake, "X.US", Interval.HOUR_1, as_of, n)
    got = BarCache(lake).last_n_bars("X.US", Interval.HOUR_1, as_of, n)
    pd.testing.assert_frame_equal(got, expected, check_dtype=False)


def test_never_returns_bars_after_as_of_even_when_later_ones_are_cached(lake):
    cache = BarCache(lake)
    cache.last_n_bars("X.US", Interval.HOUR_1, datetime(2026, 3, 30), 50)  # warm with all
    as_of = datetime(2026, 1, 20, 16, 30)
    df = cache.last_n_bars("X.US", Interval.HOUR_1, as_of, 10_000)
    assert pd.to_datetime(df["timestamp"]).max() == pd.Timestamp("2026-01-20 16:00")
    closes = cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 10_000)
    assert len(closes) == len(df)
    window = cache.bars_between("X.US", Interval.HOUR_1, datetime(2026, 1, 1), as_of)
    assert pd.to_datetime(window["timestamp"]).max() <= pd.Timestamp(as_of)


def test_reads_the_lake_once_per_ticker_and_interval(lake):
    counting = CountingLake(lake)
    cache = BarCache(counting)
    for as_of in AS_OFS:
        cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 20)
        cache.last_n_bars("X.US", Interval.HOUR_1, as_of, 5)
    assert counting.calls == 1
    cache.last_n_closes("X.US", Interval.DAY_1, AS_OFS[-1], 5)
    cache.last_n_closes("Y.US", Interval.HOUR_1, AS_OFS[-1], 5)
    assert counting.calls == 3


def test_last_n_closes_is_a_float_array_of_the_close_column(lake):
    cache = BarCache(lake)
    as_of = datetime(2026, 2, 2, 15)
    closes = cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 12)
    expected = get_last_n_bars(lake, "X.US", Interval.HOUR_1, as_of, 12)["close"].to_numpy(float)
    assert closes.dtype == np.float64
    np.testing.assert_array_equal(closes, expected)


def test_last_close_is_the_latest_bar_at_or_before_as_of(lake):
    cache = BarCache(lake)
    as_of = datetime(2026, 2, 7, 12)  # Saturday -> Friday's 20:00 bar
    ts, close = cache.last_close("X.US", Interval.HOUR_1, as_of)
    expected = get_last_n_bars(lake, "X.US", Interval.HOUR_1, as_of, 1)
    assert ts == datetime(2026, 2, 6, 20)
    assert close == float(expected["close"].iloc[0])
    assert cache.last_close("X.US", Interval.HOUR_1, datetime(2026, 1, 5, 13)) is None
    assert cache.last_close("NOPE.US", Interval.HOUR_1, as_of) is None


def test_bars_between_is_inclusive_on_both_ends(lake):
    cache = BarCache(lake)
    start, end = datetime(2026, 1, 6, 15), datetime(2026, 1, 7, 15)
    got = cache.bars_between("X.US", Interval.HOUR_1, start, end)
    expected = lake.get_bars("X.US", Interval.HOUR_1, start=start, end=end)
    pd.testing.assert_frame_equal(got, expected, check_dtype=False)


def test_unknown_ticker_yields_empty_results(lake):
    cache = BarCache(lake)
    assert cache.last_n_bars("NOPE.US", Interval.HOUR_1, AS_OFS[-1], 5).empty
    assert len(cache.last_n_closes("NOPE.US", Interval.HOUR_1, AS_OFS[-1], 5)) == 0
    assert cache.bars_between("NOPE.US", Interval.HOUR_1, AS_OFS[0], AS_OFS[-1]).empty


def test_non_positive_n_yields_empty(lake):
    cache = BarCache(lake)
    assert cache.last_n_bars("X.US", Interval.HOUR_1, AS_OFS[-1], 0).empty
    assert len(cache.last_n_closes("X.US", Interval.HOUR_1, AS_OFS[-1], 0)) == 0


def test_returned_frames_are_copies_callers_cannot_poison_the_cache(lake):
    cache = BarCache(lake)
    as_of = datetime(2026, 2, 2, 15)
    df = cache.last_n_bars("X.US", Interval.HOUR_1, as_of, 5)
    df.loc[:, "close"] = -1.0
    closes = cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 5)
    closes[:] = -2.0
    assert (cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 5) > 0).all()
    assert (cache.last_n_bars("X.US", Interval.HOUR_1, as_of, 5)["close"] > 0).all()
    window = cache.bars_between("X.US", Interval.HOUR_1, datetime(2026, 1, 1), as_of)
    window.iloc[:, window.columns.get_loc("close")] = -3.0
    assert (
        cache.bars_between("X.US", Interval.HOUR_1, datetime(2026, 1, 1), as_of)["close"] > 0
    ).all()


# ---- per-lake holder ------------------------------------------------------


def test_lake_bar_caches_gives_one_cache_per_lake(lake, tmp_path):
    caches = LakeBarCaches()
    assert caches.for_lake(lake) is caches.for_lake(lake)
    other = DuckDBLake(tmp_path / "other.duckdb")
    try:
        assert caches.for_lake(other) is not caches.for_lake(lake)
    finally:
        other.close()


def test_lake_bar_caches_drop_entries_when_the_lake_goes_away():
    class Lake:  # weak-referenceable stand-in
        def get_bars(self, *a, **k):
            return pd.DataFrame()

    caches = LakeBarCaches()
    tmp = Lake()
    caches.for_lake(tmp)
    assert len(caches) == 1
    del tmp
    gc.collect()
    assert len(caches) == 0


def test_lake_bar_caches_fall_back_to_uncached_reads_for_unweakrefable_lakes(lake):
    class Slotted:
        __slots__ = ("calls", "inner")

        def __init__(self, inner):
            self.inner = inner
            self.calls = 0

        def get_bars(self, *a, **k):
            self.calls += 1
            return self.inner.get_bars(*a, **k)

    slotted = Slotted(lake)
    caches = LakeBarCaches()
    caches.for_lake(slotted).last_n_closes("X.US", Interval.HOUR_1, AS_OFS[-1], 5)
    caches.for_lake(slotted).last_n_closes("X.US", Interval.HOUR_1, AS_OFS[-1], 5)
    assert slotted.calls == 2  # correct, just not cached


# ---- strategies read through the cache --------------------------------------


@pytest.mark.parametrize(
    "make",
    [
        lambda: DonchianBreakout({"ticker": "X.US", "interval": "1h", "lookback": 10}),
        lambda: TrendlineBreakoutStrategy({"ticker": "X.US", "interval": "1h", "lookback": 20}),
    ],
    ids=["donchian", "trendline"],
)
def test_bar_strategies_read_each_series_once_per_instance(lake, make):
    counting = CountingLake(lake)
    strategy = make()
    for as_of in AS_OFS:
        strategy.estimate_return("X.US", as_of, counting)
        strategy.extract_features("X.US", as_of, counting)
    assert counting.calls == 1


def test_a_fresh_point_in_time_session_sees_bars_written_since(lake):
    """The live intraday engine opens a new PitSession on every bar close so
    that new bars show up. The strategies' caches must follow the session,
    not the raw lake, or they read the first decision's history all day."""
    from stonks.store.pit import PitSession

    caches = LakeBarCaches()
    first_as_of = datetime(2026, 2, 27, 20)
    v1 = PitSession(lake).at(first_as_of, decision_interval=Interval.HOUR_1)
    assert caches.for_lake(v1).last_close("X.US", Interval.HOUR_1, first_as_of)[0] == first_as_of
    new = _hourly("X.US", pd.bdate_range("2026-03-02", "2026-03-02")).iloc[:1]
    new = new.assign(close=200.0, adj_close=200.0)
    lake.upsert_bars(new, Interval.HOUR_1)
    later = datetime(2026, 3, 2, 14)
    v2 = PitSession(lake).at(later + pd.Timedelta(hours=1), decision_interval=Interval.HOUR_1)
    stamp, close = caches.for_lake(v2).last_close("X.US", Interval.HOUR_1, later)
    assert stamp == later
    assert close == pytest.approx(200.0)


def test_decision_views_are_freed_once_the_backtest_drops_them(lake):
    """Incident 2026-12-08: the clamped cache kept its own key view alive,
    so every decision view of a run leaked (and every memo keyed by it)."""
    from stonks.store.pit import PitSession, PointInTimeLake

    caches = LakeBarCaches()
    session = PitSession(lake)
    for day in pd.bdate_range("2026-01-05", periods=50):
        view = session.at(day.to_pydatetime(), decision_interval=Interval.HOUR_1)
        caches.for_lake(view).last_close("X.US", Interval.HOUR_1, day.to_pydatetime())
        del view
    gc.collect()
    assert len(caches._views) == 0
    assert not [o for o in gc.get_objects() if isinstance(o, PointInTimeLake)]
    # the series stay cached per session: one read for the whole run
    assert len(session_bar_cache(session)._series) == 1


def test_a_clamped_cache_still_caps_reads_after_its_view_is_gone(lake):
    from stonks.store.pit import PitSession

    caches = LakeBarCaches()
    as_of = datetime(2026, 1, 6, 16)
    cache = caches.for_lake(PitSession(lake).at(as_of, decision_interval=Interval.HOUR_1))
    gc.collect()
    stamp, _ = cache.last_close("X.US", Interval.HOUR_1, datetime(2026, 2, 27, 20))
    assert stamp <= as_of


# ---- one base cache per point-in-time session (performance plan row 1) ------


def test_strategies_of_one_session_read_each_series_once(lake):
    """The tick scores every strategy on one session's view. Each strategy
    keeps its own LakeBarCaches, but the full-history reads behind them are
    the session's, so 20 strategies read a ticker once, not 20 times."""
    from stonks.store.pit import PitSession

    counting = CountingLake(lake)
    session = PitSession(counting)
    view = session.at(AS_OFS[-1], decision_interval=Interval.HOUR_1)
    first, second = LakeBarCaches(), LakeBarCaches()
    a = first.for_lake(view).last_n_closes("X.US", Interval.HOUR_1, AS_OFS[-1], 5)
    b = second.for_lake(view).last_n_closes("X.US", Interval.HOUR_1, AS_OFS[-1], 9)
    assert counting.calls == 1
    np.testing.assert_array_equal(a, b[-5:])


def test_memos_keyed_by_a_strategys_cache_stay_its_own(lake):
    """Memos keyed by the clamped cache (or its unclamped root) live on each
    strategy instance. The clamped caches must stay one per strategy, so a
    memo of one strategy's parameters is never found under another's key."""
    from stonks.store.pit import PitSession

    session = PitSession(lake)
    view = session.at(AS_OFS[-1], decision_interval=Interval.HOUR_1)
    first, second = LakeBarCaches(), LakeBarCaches()
    one, two = first.for_lake(view), second.for_lake(view)
    assert one is not two
    assert one._series is two._series  # the bars themselves are shared
    assert one.unclamped is two.unclamped


def test_a_new_session_never_shares_the_old_sessions_bars(lake):
    from stonks.store.pit import PitSession

    caches = LakeBarCaches()
    v1 = PitSession(lake).at(AS_OFS[-1], decision_interval=Interval.HOUR_1)
    v2 = PitSession(lake).at(AS_OFS[-1], decision_interval=Interval.HOUR_1)
    assert caches.for_lake(v1)._series is not caches.for_lake(v2)._series


def test_a_deep_copy_shares_the_bars_it_already_read(lake):
    """The series are raw bars nobody writes to, so a copy of a strategy
    must not hold a second set of them."""
    counting = CountingLake(lake)
    caches = LakeBarCaches()
    cache = caches.for_lake(counting)
    as_of = datetime(2026, 2, 10, 16)
    before = cache.last_n_closes("X.US", Interval.HOUR_1, as_of, 20)
    calls = counting.calls

    forked = copy.deepcopy(caches)
    twin = forked.for_lake(counting)
    assert forked is not caches
    assert twin is not cache
    assert twin._series is cache._series
    np.testing.assert_array_equal(twin.last_n_closes("X.US", Interval.HOUR_1, as_of, 20), before)
    assert counting.calls == calls


def test_a_deep_copy_of_a_clamped_cache_keeps_its_cutoff_and_its_root(lake):
    from stonks.store.pit import PitSession

    session = PitSession(lake)
    view = session.at(datetime(2026, 1, 20, 16), decision_interval=Interval.HOUR_1)
    clamped = session_bar_cache(session).clamped(view)
    twin = copy.deepcopy(clamped)
    later = datetime(2026, 2, 20, 16)
    assert twin.unclamped is clamped.unclamped
    assert twin.last_close("X.US", Interval.HOUR_1, later) == clamped.last_close(
        "X.US", Interval.HOUR_1, later
    )
    assert twin.last_close("X.US", Interval.HOUR_1, later)[0] <= datetime(2026, 1, 20, 16)
