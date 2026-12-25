"""A rule strategy's stops count from what its book paid
(``Portfolio.entries``, REQ-FLOW-BLOCK-18)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from structlog.testing import capture_logs

from stonks.core.entries import PositionEntry
from stonks.core.types import Portfolio
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.sample import SampleLake
from tests.unit.test_rule_strategy import _frame, _spec, _SplitLake, _ts

STOP = {"stop_loss_pct": 0.1}
TRAIL = {"trailing_stop_atr_multiple": 1.0, "trailing_stop_period": 3}


def _exits(
    lake: Any,
    frame: Any,
    entry: PositionEntry | None,
    *,
    risk: dict[str, Any],
    day: int = -1,
    price: float | None = None,
    strategy: RuleStrategy | None = None,
) -> bool:
    """Whether an instance (new, unless given) sells H on bar ``day``."""
    s = strategy or RuleStrategy({"spec": _spec(risk=risk)})
    now: datetime = _ts(frame, day)
    score = s.estimate_return("H", now, lake)
    book = Portfolio(cash=0.0, positions={"H": 1.0}, entries={"H": entry} if entry else {})
    close = float(frame["close"].iloc[day]) if price is None else price
    orders = s.decide([(score, "H")] if score else [], book, {"H": close}, now)
    return [(o.side, o.ticker) for o in orders] == [("sell", "H")]


def test_a_stop_counts_from_the_buy_not_from_the_start_of_the_signal() -> None:
    """The signal has been on since 20. The book bought again at 32, so 30 is
    a small loss, and one that bought at 34 is stopped."""
    frame = _frame([5] * 5 + [20, 26, 34, 32, 31, 30])
    lake = SampleLake({"H": frame})
    assert not _exits(lake, frame, PositionEntry(32.0, _ts(frame, 8)), risk=STOP)
    assert _exits(lake, frame, PositionEntry(34.0, _ts(frame, 7)), risk=STOP)


def test_an_instance_that_saw_the_buy_uses_the_price_paid_too() -> None:
    """The kept instance decided at 20, the order filled at 24."""
    frame = _frame([5] * 5 + [20, 24, 21.5])
    lake = SampleLake({"H": frame})
    s = RuleStrategy({"spec": _spec(risk=STOP)})
    bought = _ts(frame, 5)
    score = s.estimate_return("H", bought, lake)
    assert s.decide([(score, "H")], Portfolio(100.0, entries={}), {"H": 20.0}, bought)
    assert _exits(lake, frame, PositionEntry(24.0, _ts(frame, 6)), risk=STOP, strategy=s)


def test_a_second_buy_moves_the_stop_of_a_running_instance() -> None:
    frame = _frame([5] * 5 + [30, 28, 26, 26])
    lake = SampleLake({"H": frame})
    s = RuleStrategy({"spec": _spec(risk=STOP)})
    opened = _ts(frame, 5)
    first = PositionEntry(28.5, opened)
    assert not _exits(lake, frame, first, risk=STOP, day=7, strategy=s)
    assert _exits(lake, frame, PositionEntry(29.5, opened), risk=STOP, day=8, strategy=s)


@pytest.mark.parametrize("kept", [False, True])
def test_a_trailing_stop_keeps_the_high_since_the_buy(kept) -> None:
    """The high of 30 came after the buy, the high of 60 before it."""
    closes = [5] * 5 + [60, 40, 24, 25, 28, 30, 29, 29.5, 26]
    frame = _frame(closes)
    lake = SampleLake({"H": frame})
    entry = PositionEntry(24.5, _ts(frame, 8))
    s = RuleStrategy({"spec": _spec(risk=TRAIL)}) if kept else None
    if kept:
        for day in range(8, len(closes) - 1):
            assert not _exits(lake, frame, entry, risk=TRAIL, day=day, strategy=s), day
    assert not _exits(lake, frame, entry, risk=TRAIL, day=len(closes) - 2)
    assert _exits(lake, frame, entry, risk=TRAIL, strategy=s)


def test_a_position_bought_today_trails_from_the_price_paid() -> None:
    frame = _frame([5] * 5 + [60, 40, 24, 25])
    lake = SampleLake({"H": frame})
    assert not _exits(lake, frame, PositionEntry(24.5, _ts(frame, 8)), risk=TRAIL)


def test_a_split_leaves_the_trail_in_todays_shares() -> None:
    frame = _frame([5] * 5 + [40, 44, 46, 47, 23, 23.2, 22.5])
    split = _ts(frame, 9).date()
    lake = _SplitLake({"H": frame}, [("H", split, 2.0)])
    entry = PositionEntry(20.0, _ts(frame, 5))  # 40 before the split
    assert not _exits(lake, frame, entry, risk=TRAIL, day=10)  # its stop is 23.1
    assert _exits(lake, frame, entry, risk=TRAIL, day=10, price=23.05)
    assert not _exits(lake, frame, entry, risk=STOP)
    assert _exits(lake, frame, entry, risk=STOP, price=17.9)


def test_a_dividend_does_not_move_the_price_paid() -> None:
    """The stored closes back of a dividend are not what anybody paid."""
    frame = _frame([5] * 5 + [30, 30, 27.5, 27.5])
    frame["adj_close"] = [c * 0.9 if i < 7 else c for i, c in enumerate(frame["close"])]
    lake = SampleLake({"H": frame})
    entry = PositionEntry(30.0, _ts(frame, 5))
    assert not _exits(lake, frame, entry, risk=STOP)
    assert _exits(lake, frame, entry, risk=STOP, price=26.9)


@pytest.mark.parametrize("risk", [STOP, TRAIL])
def test_a_price_in_pounds_compares_with_bars_in_pence(risk) -> None:
    """Bars in pence, book in pounds (times an FX rate of 1.25)."""
    unit = 0.01 * 1.25
    frame = _frame([500] * 5 + [2000, 2050, 2040])
    lake = SampleLake({"H": frame})
    entry = PositionEntry(2000 * unit, _ts(frame, 5), unit=unit)
    assert not _exits(lake, frame, entry, risk=risk, price=2040 * unit)
    assert _exits(lake, frame, entry, risk=risk, price=1500 * unit)


@pytest.mark.parametrize("entry", [None, PositionEntry()])
def test_a_position_with_no_known_price_follows_the_signal_and_says_so(entry) -> None:
    frame = _frame([5] * 5 + [30, 31, 30, 26])
    lake = SampleLake({"H": frame})
    with capture_logs() as logs:
        assert _exits(lake, frame, entry, risk=STOP)  # 10% under the 30 of the signal
    (said,) = [e for e in logs if e["event"] == "rule_strategy.entry_unknown"]
    assert (said["ticker"], said["fallback"], said["log_level"]) == ("H", "signal", "warning")


def test_a_position_with_neither_a_price_nor_a_signal_is_held_and_says_so() -> None:
    frame = _frame([9] * 8 + [2])
    lake = SampleLake({"H": frame})
    with capture_logs() as logs:
        assert not _exits(lake, frame, PositionEntry(), risk=STOP)
    (said,) = [e for e in logs if e["event"] == "rule_strategy.entry_unknown"]
    assert said["fallback"] == "no price stop"


def test_the_guess_is_the_same_for_a_running_instance() -> None:
    """No fill explains the position: an instance that decided a buy of its
    own must not remember a price the next day's instance cannot know."""
    frame = _frame([5] * 5 + [30, 40, 35])
    lake = SampleLake({"H": frame})
    s = RuleStrategy({"spec": _spec(risk=STOP)})
    day = _ts(frame, 6)
    score = s.estimate_return("H", day, lake)
    assert s.decide([(score, "H")], Portfolio(100.0, entries={}), {"H": 40.0}, day)
    assert not _exits(lake, frame, PositionEntry(), risk=STOP, strategy=s)
    assert not _exits(lake, frame, PositionEntry(), risk=STOP)


def test_an_unfilled_sale_keeps_the_entry() -> None:
    """The stop asks again the next day when its sale did not go through."""
    frame = _frame([5] * 5 + [30, 26, 26])
    lake = SampleLake({"H": frame})
    s = RuleStrategy({"spec": _spec(risk=STOP)})
    entry = PositionEntry(30.0, _ts(frame, 5))
    assert _exits(lake, frame, entry, risk=STOP, day=6, strategy=s)
    assert _exits(lake, frame, entry, risk=STOP, day=7, strategy=s)


@pytest.mark.parametrize("universe", [{"tickers": ["A"]}, {"asset_classes": ["crypto"]}])
def test_shares_the_rule_could_not_buy_are_left_alone(universe) -> None:
    """A shared book holds what another strategy bought outside this rule's
    universe: its price stops do not sell it."""
    frame = _frame([5] * 5 + [30, 20])
    lake = SampleLake({"H": frame})
    s = RuleStrategy({"spec": _spec(risk=STOP, universe=universe)})
    entry = PositionEntry(30.0, _ts(frame, 5))
    assert _exits(lake, frame, entry, risk=STOP)
    assert not _exits(lake, frame, entry, risk=STOP, strategy=s)


def test_without_stored_bars_the_price_paid_still_stops_and_the_high_is_missed_aloud() -> None:
    frame = _frame([5] * 5 + [30, 26])
    now = _ts(frame, 6)
    entry = PositionEntry(30.0, _ts(frame, 5))

    def decide(risk: dict[str, Any]) -> list[str]:
        book = Portfolio(0.0, {"H": 1.0}, {"H": entry})
        orders = RuleStrategy({"spec": _spec(risk=risk)}).decide([], book, {"H": 26.0}, now)
        return [o.side for o in orders]

    assert decide(STOP) == ["sell"]
    with capture_logs() as logs:
        assert decide(TRAIL) == []
    assert [(e["event"], e["ticker"]) for e in logs] == [("rule_strategy.high_unknown", "H")]
