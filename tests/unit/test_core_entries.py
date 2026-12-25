"""What a book paid for each open position, replayed from its fills
(REQ-FLOW-BLOCK-18)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from stonks.core.corporate_actions import Split
from stonks.core.entries import EntryFill, OpenLots, PositionEntry, naive_utc, replay_fills


def _at(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 3, day, hour)


def _fill(quantity: float, price: float, day: int, **kw) -> EntryFill:
    return EntryFill("A", quantity, price, _at(day), **kw)


def _entry(fills, splits=(), held=1.0, **kw) -> PositionEntry:
    return replay_fills(fills, splits, **kw).entries({"A": held})["A"]


def test_the_first_buy_sets_the_price_and_the_day() -> None:
    assert _entry([_fill(10, 100.0, 2)]) == PositionEntry(100.0, _at(2))


def test_a_second_buy_averages_the_price_and_keeps_the_day() -> None:
    assert _entry([_fill(10, 100.0, 2), _fill(30, 80.0, 4)]) == PositionEntry(85.0, _at(2))


def test_a_partial_sale_changes_nothing() -> None:
    """The same price to the last bit, however the sale splits the shares."""
    buys = [_fill(3, 100.1, 2), _fill(7, 93.7, 3)]
    before = _entry(buys)
    assert _entry([*buys, _fill(-3.3, 120.0, 4), _fill(-1.7, 90.0, 5)]) == before


def test_a_buy_after_a_full_sale_starts_afresh() -> None:
    fills = [_fill(0.1, 100.0, 2), _fill(0.2, 100.0, 2), _fill(-0.3, 90.0, 4), _fill(5, 80.0, 6)]
    assert _entry(fills) == PositionEntry(80.0, _at(6))


def test_a_fraction_left_over_does_not_date_the_next_buy() -> None:
    """One new share for ten old ones: 125 became 12.5, the broker paid the
    half in cash and the book sold the 12 it had."""
    fills = [_fill(125, 10.0, 2), _fill(-12, 90.0, 6), _fill(12, 80.0, 9)]
    reverse = [Split("A", date(2026, 3, 5), 0.1)]
    assert _entry(fills, reverse, held=12.0) == PositionEntry(80.0, _at(9))
    # more than a tenth of the buy is a holding of its own
    assert _entry([_fill(2, 100.0, 2), _fill(18, 90.0, 4)]) == PositionEntry(91.0, _at(2))


def test_a_sale_past_zero_opens_the_other_side() -> None:
    fills = [_fill(10, 100.0, 2), _fill(-15, 90.0, 4)]
    assert _entry(fills, held=-5.0) == PositionEntry(90.0, _at(4))


def test_a_split_divides_the_price_and_never_a_later_fill() -> None:
    fills = [_fill(10, 100.0, 2), _fill(10, 30.0, 5)]
    split = [Split("A", date(2026, 3, 5), 4.0)]
    # 40 shares at 25 and 10 at 30
    assert _entry(fills, split) == PositionEntry(26.0, _at(2))
    # a book that keeps its share count: 10 at 25 and 10 at 30
    assert _entry(fills, split, split_shares=False) == PositionEntry(27.5, _at(2))


def test_a_split_while_flat_is_not_carried_to_the_next_buy() -> None:
    fills = [_fill(10, 100.0, 2), _fill(-10, 100.0, 3), _fill(10, 30.0, 6)]
    split = [Split("A", date(2026, 3, 5), 4.0)]
    assert _entry(fills, split) == PositionEntry(30.0, _at(6))


def test_a_position_the_fills_do_not_explain_has_no_price() -> None:
    lots = replay_fills([_fill(10, 100.0, 2)])
    entries = lots.entries({"A": -3.0, "B": 2.0, "C": 0.0}, {"B": 0.01})
    assert entries == {"A": PositionEntry(), "B": PositionEntry(unit=0.01)}


@pytest.mark.parametrize("missing", [0.0, float("nan")])
def test_a_fill_booked_without_a_price_leaves_the_price_unknown(missing) -> None:
    """A broker can report the shares before their price. Zero is not what
    they cost: a rise from it would sell the position at once."""
    assert _entry([_fill(10, missing, 2)]) == PositionEntry()
    # nor is the average over the shares whose price is known
    assert _entry([_fill(10, 100.0, 2), _fill(10, missing, 3)]) == PositionEntry()
    assert _entry([_fill(10, missing, 2), _fill(-4, 90.0, 3)]) == PositionEntry()
    # a later buy from flat starts afresh
    fills = [_fill(10, missing, 2), _fill(-10, 90.0, 4), _fill(10, 80.0, 6)]
    assert _entry(fills) == PositionEntry(80.0, _at(6))


def test_shares_bought_by_hand_are_not_the_strategys() -> None:
    fills = [_fill(10, 100.0, 2), _fill(10, 40.0, 3, by_hand=True), _fill(5, 130.0, 4)]
    assert _entry(fills) == PositionEntry(110.0, _at(2))


def test_a_sale_by_hand_can_close_what_a_strategy_bought() -> None:
    fills = [_fill(10, 100.0, 2), _fill(-10, 95.0, 3, by_hand=True), _fill(10, 80.0, 6)]
    assert _entry(fills) == PositionEntry(80.0, _at(6))


def test_a_sale_by_hand_closes_the_persons_own_shares_first() -> None:
    fills = [
        _fill(10, 100.0, 2),
        _fill(4, 90.0, 3, by_hand=True),
        _fill(-4, 95.0, 4, by_hand=True),
        _fill(10, 80.0, 6),
    ]
    assert _entry(fills) == PositionEntry(90.0, _at(2))


def test_a_dropped_position_is_forgotten() -> None:
    lots = OpenLots()
    lots.fill("A", 10, 100.0, _at(2))
    lots.drop("A")
    assert lots.entries({"A": 1.0})["A"].price is None


def test_a_converted_entry_keeps_its_price_in_the_bars_unit() -> None:
    entry = PositionEntry(5.0, _at(2), unit=0.01).converted(1.25)
    assert entry.price == pytest.approx(6.25)
    assert entry.price / entry.unit == pytest.approx(500.0)
    assert PositionEntry(unit=0.01).converted(2.0) == PositionEntry(unit=0.02)


def test_times_are_naive_utc() -> None:
    east = timezone(timedelta(hours=2))
    assert naive_utc(datetime(2026, 3, 2, 16, tzinfo=east)) == _at(2, 14)
    assert naive_utc(datetime(2026, 3, 2, 14, tzinfo=UTC)) == _at(2, 14)
    assert naive_utc(_at(2, 14)) == _at(2, 14)
