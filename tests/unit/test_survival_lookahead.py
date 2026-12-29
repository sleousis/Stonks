"""The ``lookahead`` survival test (REQ-LAB-SURV-18, P12).

It reruns a strategy's signals with the data after each cut point removed
and compares them with the signals on the whole lake. Honest strategies,
Studio rules among them, give the same scores. A strategy that reads past
its decision, however it got hold of the raw lake, does not, and neither
does one whose answers are random.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.lab.survival import lookahead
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


# ---- the repeat check ---------------------------------------------------------


class CoinFlip(_LakeBars):
    """Draws a new number each time it is asked: the same decision gives
    another answer."""

    id = "coin_flip_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return float(np.random.default_rng().normal())


class LearnedScale(_LakeBars):
    """Learns one number in ``fit`` from the train window (honest)."""

    id = "learned_scale_fake"
    fits = 0
    seeded = True

    def fit(self, dataset: Any) -> None:
        type(self).fits += 1
        end = dataset.train_window[1]
        self._scale = 0.0
        for ticker in dataset.universe:
            frame = self.bars(ticker, dataset.lake)
            train = frame[frame.index <= end]["close"]
            self._scale += float(train.std())
        if not self.seeded:
            self._scale *= float(np.random.default_rng().uniform(0.5, 1.5))

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        frame, i = self.position(ticker, as_of, lake)
        if i is None or i < 1:
            return None
        closes = frame["close"].to_numpy()
        return float(closes[i] / closes[i - 1] - 1.0) * self._scale


class UnseededModel(LearnedScale):
    """The same model trained without a seed: every fit differs."""

    id = "unseeded_model_fake"
    seeded = False


@pytest.mark.parametrize("cls", [CoinFlip, UnseededModel])
def test_random_results_fail_and_are_named_random(lake, cls):
    ds = dataset_for(lake, TICKERS)
    strategy = cls({})
    strategy.fit(ds)
    report = _test().run(strategy, ds)
    assert not report.passed
    assert report.metrics["random_signals"] > 0
    assert report.notes.startswith("Random results")


def test_random_results_fail_even_when_some_changes_are_allowed(lake):
    """``max_mismatch_share`` allows for hidden data, not for chance."""
    report = _test(max_mismatch_share=1.0).run(CoinFlip({}), dataset_for(lake, TICKERS))
    assert report.notes.startswith("Random results")
    assert not report.passed


def test_look_ahead_is_not_called_random(lake):
    report = _test().run(FutureReturnSignal({"horizon": 3}), dataset_for(lake, TICKERS))
    assert report.metrics["random_signals"] == 0
    assert report.notes.startswith("Look-ahead found")


# ---- learned models -----------------------------------------------------------


def test_an_honest_learned_model_passes_with_few_fits(lake):
    ds = dataset_for(lake, TICKERS)
    LearnedScale.fits = 0
    report = _test(n_cuts=6, fitted_cuts=2).run(LearnedScale({}), ds)
    assert report.passed, report.notes
    assert report.metrics["cuts"] == 2
    assert LearnedScale.fits == 4  # each day once on all data, once on the cut data


def test_the_full_window_never_cuts_inside_the_training_data(lake):
    """A day before the training end would train the two copies on different
    data, so an honest model would be accused."""
    ds = dataset_for(lake, TICKERS)
    report = _test(n_cuts=6, window="full").run(LearnedScale({}), ds)
    assert report.metrics["signals_checked"] > 0
    assert report.passed, report.notes


def test_a_fit_that_breaks_without_later_data_is_look_ahead(lake):
    last = lake.sql("SELECT MAX(timestamp) AS t FROM bars").iloc[0]["t"]

    class NeedsTheEnd(LearnedScale):
        id = "needs_the_end_fake"

        def fit(self, dataset: Any) -> None:
            super().fit(dataset)
            seen = dataset.lake.sql("SELECT MAX(timestamp) AS t FROM bars").iloc[0]["t"]
            if seen < last:
                raise ValueError("the last bar is missing")

    ds = dataset_for(lake, TICKERS)
    report = _test(n_cuts=3).run(NeedsTheEnd({}), ds)
    assert not report.passed
    assert report.metrics["lookahead_mismatches"] > 0


# ---- the days it checks -------------------------------------------------------


class RareSignal(_LakeBars):
    """Answers on one day of the window only, honestly."""

    id = "rare_signal_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        frame, i = self.position(ticker, as_of, lake)
        return 0.01 if i == 233 else None


class RarePeek(RareSignal):
    """The same one day, scored by tomorrow's close."""

    id = "rare_peek_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        frame, i = self.position(ticker, as_of, lake)
        if i != 233 or i + 1 >= len(frame):
            return None
        return float(frame["close"].iloc[i + 1] / frame["close"].iloc[i])


def test_a_rare_signal_is_found_and_checked(lake):
    ds = dataset_for(lake, TICKERS)
    report = _test(n_cuts=3).run(RareSignal({}), ds)
    assert report.passed, report.notes
    assert report.metrics["signals_checked"] == len(TICKERS)
    assert not _test(n_cuts=3).run(RarePeek({}), ds).passed


class LatePeek(_LakeBars):
    """Honest in the first part of the window, scored by tomorrow's close
    in the rest."""

    id = "late_peek_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        frame, i = self.position(ticker, as_of, lake)
        if i is None:
            return None
        ahead = 1 if i >= 215 and i + 1 < len(frame) else 0
        return float(frame["close"].iloc[i + ahead] / frame["close"].iloc[i - 1])


def test_no_day_is_spent_on_the_last_bar(lake):
    """The window ends with the data, so its last day has nothing to hide
    and would pass any strategy."""
    assert not _test(n_cuts=2).run(LatePeek({}), dataset_for(lake, TICKERS)).passed


def test_a_strategy_that_only_raises_gives_no_signal(lake):
    class Broken(_LakeBars):
        id = "broken_fake"

        def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
            raise RuntimeError("no")

    report = _test(n_cuts=2).run(Broken({}), dataset_for(lake, TICKERS))
    assert not report.passed
    assert report.metrics["signals_checked"] == 0


# ---- what it copies -----------------------------------------------------------


class HourlyClose(_LakeBars):
    """A daily strategy that scores by the last hourly bar of the day, read
    honestly through the decision's view."""

    id = "hourly_close_fake"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        bars = lake.get_bars(ticker, Interval.HOUR_1, pd.Timestamp("1900-01-01"), None)
        return None if bars.empty else float(bars["close"].iloc[-1])


@pytest.fixture(scope="module")
def hourly_lake():
    lake = signal_lake(":memory:", TICKERS[:2], periods=260, seed=5)
    daily = lake.sql("SELECT ticker, timestamp, close FROM bars")
    frame = pd.concat(
        [
            pd.DataFrame(
                {
                    "ticker": daily["ticker"],
                    "timestamp": daily["timestamp"] + pd.Timedelta(hours=h),
                    **dict.fromkeys(("open", "high", "low", "close"), daily["close"] + h),
                    "adj_close": daily["close"] + h,
                    "volume": 1000,
                }
            )
            for h in (14, 15)
        ]
    )
    lake.upsert_bars(frame, interval=Interval.HOUR_1)
    yield lake
    lake.close()


def _copied(monkeypatch) -> list[set[str]]:
    seen: list[set[str]] = []
    real = lookahead._bars_up_to

    def spy(*args: Any, **kwargs: Any) -> pd.DataFrame:
        frame = real(*args, **kwargs)
        seen.append(set(frame["interval"]))
        return frame

    monkeypatch.setattr(lookahead, "_bars_up_to", spy)
    return seen


def test_finer_bars_are_not_copied_when_the_strategy_does_not_need_them(hourly_lake, monkeypatch):
    seen = _copied(monkeypatch)
    report = _test(n_cuts=2).run(NoiseSignal({}), dataset_for(hourly_lake, TICKERS[:2]))
    assert report.passed, report.notes
    assert seen == [{"1d"}]


def test_a_strategy_that_reads_finer_bars_is_judged_on_all_of_them(hourly_lake, monkeypatch):
    seen = _copied(monkeypatch)
    report = _test(n_cuts=2).run(HourlyClose({}), dataset_for(hourly_lake, TICKERS[:2]))
    assert report.passed, report.notes
    assert report.metrics["signals_checked"] == 4
    assert seen == [{"1d"}, {"1d", "1h"}]


# ---- warm-up ------------------------------------------------------------------


def test_warm_up_never_drops_history_the_strategy_asks_for(lake):
    class LongAnchor(FirstBarAnchor):
        """Reads 200 bars back and says so."""

        id = "long_anchor_fake"
        required_history_bars = 200

        def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
            bars = lake.get_bars(ticker, Interval.DAY_1, pd.Timestamp("1900-01-01"), as_of)
            closes = bars["close"].to_numpy()[-200:]
            return None if len(closes) < 200 else float(closes[-1] / closes.mean() - 1.0)

    report = _test(warmup_bars=60).run(LongAnchor({}), dataset_for(lake, TICKERS))
    assert report.metrics["warmup_bars"] == 200
    assert report.metrics["warmup_checked"] > 0
    assert report.metrics["warmup_mismatches"] == 0


def test_a_tiny_warm_up_change_is_not_reported(lake):
    class Average(_LakeBars):
        """An average that forgets old bars bit by bit."""

        id = "average_fake"

        def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
            bars = lake.get_bars(ticker, Interval.DAY_1, pd.Timestamp("1900-01-01"), as_of)
            return float(bars["close"].ewm(span=20, adjust=False).mean().iloc[-1])

    ds = dataset_for(lake, TICKERS)
    assert _test(warmup_bars=120).run(Average({}), ds).metrics["warmup_mismatches"] == 0
    strict = _test(warmup_bars=120, warmup_tolerance=0.0)
    assert strict.run(Average({}), ds).metrics["warmup_mismatches"] > 0
