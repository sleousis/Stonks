"""The ``lookahead`` survival test (REQ-LAB-SURV-18, P12).

It reruns a strategy's signals with the data after each cut point removed
and compares them with the signals on the whole lake. Honest strategies,
Studio rules among them, give the same scores. A strategy that reads past
its decision, however it got hold of the raw lake, does not.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.lab.survival.lookahead import _cut, _lake_copy
from stonks.lab.survival.registry import build_survival_test, survival_test_names
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.templates.sma_trend_following import TEMPLATE as RIDE_THE_TREND
from tests.fixtures.signal_research import (
    FutureReturnSignal,
    NextGapSignal,
    NoiseSignal,
    _LakeBars,
    dataset_for,
    signal_lake,
)

TICKERS = [f"T{i:02d}" for i in range(8)]


@pytest.fixture(scope="module")
def lake():
    lake = signal_lake(":memory:", TICKERS, periods=260, seed=11, drift=0.001)
    yield lake
    lake.close()


def _test(**options: Any):
    return build_survival_test("lookahead", {"n_cuts": 6, **options})


def _bar_count(lake) -> int:
    return int(lake.sql("SELECT COUNT(*) AS n FROM bars").iloc[0]["n"])


class PeekingRule(RuleStrategy):
    """A Studio rule evaluated a week late on the raw lake: the kind of
    date bug that reads past the decision."""

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        raw = getattr(lake, "pit_session", None)
        raw_lake = raw.lake if raw is not None else lake
        return super().estimate_return(ticker, as_of + timedelta(days=7), raw_lake)


class MemorizingSignal(_LakeBars):
    """Keeps the lake it was fitted on and scores each day by the close
    five bars later: look-ahead learned in ``fit``, not read through the
    decision's view."""

    id = "memorizing_fake"

    def fit(self, dataset: Any) -> None:
        self._memory = dataset.lake

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        frame, i = self.position(ticker, as_of, self._memory)
        if i is None or i + 5 >= len(frame):
            return None
        closes = frame["close"].to_numpy()
        return float(closes[i + 5] / closes[i] - 1.0)


class FirstBarAnchor(_LakeBars):
    """Honest but history-dependent: the close against the mean of every
    close seen so far, read through the decision's view. Its value moves
    when older history is dropped (a warm-up dependence)."""

    id = "first_bar_anchor_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        bars = lake.get_bars(ticker, Interval.DAY_1, pd.Timestamp("1900-01-01"), as_of)
        if bars.empty:
            return None
        closes = bars["close"].to_numpy()
        return float(closes[-1] / closes.mean() - 1.0)


def test_registered():
    assert "lookahead" in survival_test_names()


def test_honest_signal_passes(lake):
    report = _test().run(NoiseSignal({}), dataset_for(lake, TICKERS))
    assert report.test_id == "lookahead"
    assert report.passed, report.notes
    assert report.metrics["cuts"] == 6
    assert report.metrics["signals_checked"] > 0
    assert report.metrics["lookahead_mismatches"] == 0


def test_future_return_signal_fails(lake):
    report = _test().run(FutureReturnSignal({"horizon": 3}), dataset_for(lake, TICKERS))
    assert not report.passed
    assert report.metrics["lookahead_mismatches"] > 0
    assert report.metrics["lookahead_share"] > 0.5
    assert "T0" in report.notes


def test_next_gap_signal_fails(lake):
    report = _test().run(NextGapSignal({}), dataset_for(lake, TICKERS))
    assert not report.passed
    assert report.metrics["lookahead_mismatches"] > 0


def test_honest_studio_rule_passes(lake):
    strategy = RuleStrategy({"spec": RIDE_THE_TREND.spec})
    report = _test().run(strategy, dataset_for(lake, TICKERS))
    assert report.passed, report.notes
    assert report.metrics["signals_checked"] > 0


def test_peeking_studio_rule_fails(lake):
    strategy = PeekingRule({"spec": RIDE_THE_TREND.spec})
    report = _test().run(strategy, dataset_for(lake, TICKERS))
    assert not report.passed
    assert report.metrics["lookahead_mismatches"] > 0


def test_look_ahead_learned_in_fit_fails(lake):
    ds = dataset_for(lake, TICKERS)
    strategy = MemorizingSignal({})
    strategy.fit(ds)
    report = _test().run(strategy, ds)
    assert not report.passed
    assert report.metrics["lookahead_mismatches"] > 0


def test_warm_up_dependence_is_reported_but_passes_by_default(lake):
    ds = dataset_for(lake, TICKERS)
    report = _test(warmup_bars=60).run(FirstBarAnchor({}), ds)
    assert report.passed, report.notes
    assert report.metrics["lookahead_mismatches"] == 0
    assert report.metrics["warmup_checked"] > 0
    assert report.metrics["warmup_mismatches"] > 0
    assert "warm-up" in report.notes.lower()


def test_warm_up_gate_fails_when_set(lake):
    ds = dataset_for(lake, TICKERS)
    report = _test(warmup_bars=60, max_warmup_share=0.0).run(FirstBarAnchor({}), ds)
    assert not report.passed


def test_rule_with_enough_warm_up_is_stable(lake):
    strategy = RuleStrategy({"spec": RIDE_THE_TREND.spec})
    report = _test(warmup_bars=120).run(strategy, dataset_for(lake, TICKERS))
    assert report.metrics["warmup_checked"] > 0
    assert report.metrics["warmup_mismatches"] == 0


def test_warm_up_check_can_be_turned_off(lake):
    report = _test(warmup_bars=0).run(NoiseSignal({}), dataset_for(lake, TICKERS))
    assert report.metrics["warmup_checked"] == 0


def test_no_signals_fails_for_lack_of_data(lake):
    class Silent(_LakeBars):
        id = "silent_fake"

        def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
            return None

    report = _test().run(Silent({}), dataset_for(lake, TICKERS))
    assert not report.passed
    assert report.metrics["signals_checked"] == 0
    assert "no signal" in report.notes.lower()


def test_leaves_the_real_lake_untouched(lake):
    before = _bar_count(lake)
    _test().run(FutureReturnSignal({"horizon": 1}), dataset_for(lake, TICKERS))
    assert _bar_count(lake) == before


def test_rejects_bad_options():
    with pytest.raises(ValueError):
        build_survival_test("lookahead", {"n_cuts": 0})
    with pytest.raises(ValueError):
        build_survival_test("lookahead", {"warmup_bars": -1})
    with pytest.raises(ValueError):
        build_survival_test("lookahead", {"window": "train"})


def test_cut_drops_later_bars_and_later_dated_rows():
    source = signal_lake(":memory:", ["A"], periods=30, seed=1)
    try:
        source.con.execute(
            "INSERT INTO dividends (ticker, ex_date, amount) VALUES"
            " ('A', DATE '2023-01-05', 0.1), ('A', DATE '2023-02-01', 0.2)"
        )
        bars = source.sql("SELECT * FROM bars")
        with _lake_copy(source, ["A"], bars) as copy:
            _cut(copy, datetime(2023, 1, 10), Interval.DAY_1)
            last = copy.sql("SELECT MAX(timestamp) AS t FROM bars").iloc[0]["t"]
            assert pd.Timestamp(last) == pd.Timestamp("2023-01-10")
            kept = copy.sql("SELECT ex_date FROM dividends")["ex_date"]
            assert [str(pd.Timestamp(d).date()) for d in kept] == ["2023-01-05"]
        assert _bar_count(source) == 30
    finally:
        source.close()


def test_cut_keeps_first_versions_the_view_shows():
    """The point-in-time view shows a figure's first version even when it
    was seen after the decision (a late load), so the cut lake keeps it.
    Later versions seen after the decision go."""
    source = signal_lake(":memory:", ["A"], periods=30, seed=1)
    try:
        source.con.execute(
            "INSERT INTO instrument_sector_versions (ticker, sector, gic_sector, known_at)"
            " VALUES ('A', 'Tech', NULL, TIMESTAMP '2026-01-01'),"
            " ('A', 'Energy', NULL, TIMESTAMP '2026-06-01')"
        )
        bars = source.sql("SELECT * FROM bars")
        with _lake_copy(source, ["A"], bars) as copy:
            copy.con.execute("DELETE FROM instrument_sector_versions WHERE ticker <> 'A'")
            _cut(copy, datetime(2023, 1, 10), Interval.DAY_1)
            kept = copy.sql("SELECT sector FROM instrument_sector_versions WHERE ticker = 'A'")
            assert list(kept["sector"]) == ["Tech"]
    finally:
        source.close()
