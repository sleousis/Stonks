"""The fixed mix target and the split of money over names
(REQ-LEAD-DRAW-2, REQ-LEAD-DRAW-3)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stonks.core.types import Portfolio
from stonks.portfolio.contributions import allocate_contribution
from stonks.portfolio.mix import FixedMix, fill_in, share_out

# ---- the target ----------------------------------------------------------------------


def test_a_mix_reads_from_text_and_writes_it_back():
    mix = FixedMix.parse("spy.us 60%, AGG.US 25.5%")
    assert mix.weights == {"SPY.US": 0.6, "AGG.US": pytest.approx(0.255)}
    assert mix.cash == pytest.approx(0.145)
    assert mix.text() == "SPY.US 60%, AGG.US 25.5%"
    assert FixedMix.parse(mix.text()) == mix


def test_a_mix_reads_from_shares_as_fractions():
    assert FixedMix.parse({"SPY.US": 0.6, "AGG.US": 0.4}) == FixedMix.parse("SPY.US 60% AGG.US 40%")


def test_thirds_that_add_up_to_100_after_rounding_are_fine():
    assert FixedMix.parse("A 33.34%, B 33.33%, C 33.33%").cash == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("SPY.US 60%, AGG.US 50%", "110%"),
        ("SPY.US 60%, SPY.US 20%", "twice"),
        ("SPY.US 60", "percent sign"),
        ("SPY.US 0.6", "percent sign"),
        ("SPY.US 0%", "above 0%"),
        ("SPY.US -5%", "percent sign"),
        ("", "at least one"),
        ({"SPY.US": float("nan")}, "above 0%"),
        ({"SPY.US": 1.2}, "at most 100%"),
        ({}, "at least one"),
        (["SPY.US"], "mix"),
    ],
)
def test_a_bad_mix_is_refused_in_words(text, says):
    with pytest.raises(ValueError, match=says):
        FixedMix.parse(text)


def test_drift_is_the_furthest_a_name_is_from_its_share():
    mix = FixedMix.parse("SPY.US 60%, AGG.US 40%")
    book = Portfolio(cash=0.0, positions={"SPY.US": 7.0, "AGG.US": 3.0})
    assert mix.drift(book, {"SPY.US": 10.0, "AGG.US": 10.0}) == pytest.approx(0.1)
    # a name outside the mix counts in full
    other = Portfolio(cash=0.0, positions={"SPY.US": 6.0, "XLE.US": 4.0})
    assert mix.drift(other, {"SPY.US": 10.0, "XLE.US": 10.0, "AGG.US": 10.0}) == pytest.approx(0.4)


def test_drift_is_unknown_when_a_held_name_has_no_price():
    mix = FixedMix.parse("SPY.US 60%, AGG.US 40%")
    book = Portfolio(cash=0.0, positions={"SPY.US": 7.0, "AGG.US": 3.0})
    assert mix.drift(book, {"SPY.US": 10.0}) is None
    assert mix.drift(Portfolio(cash=0.0), {"SPY.US": 10.0}) is None  # an empty book


def test_the_money_of_a_plan_takes_the_same_target():
    mix = FixedMix.parse("SPY.US 60%, AGG.US 40%")
    plan = allocate_contribution(
        1000.0, targets=mix.weights, positions={}, prices={"SPY.US": 10.0, "AGG.US": 10.0}
    )
    assert {line.ticker: line.amount for line in plan.lines} == pytest.approx(
        {"SPY.US": 600.0, "AGG.US": 400.0}
    )


# ---- a name that is not held yet -----------------------------------------------------

HALVES, PRICES = {"A": 0.5, "B": 0.5}, {"A": 10.0, "B": 10.0}


@pytest.mark.parametrize(
    ("cash", "positions", "targets"),
    [
        (400.0, {"A": 60.0}, {"A": 0.6, "B": 0.5}),  # the cash pays for most of it
        (0.0, {"A": 100.0}, HALVES),  # the money sits in A
        (0.0, {"A": 50.0, "B": 50.0}, None),
        (1000.0, {}, HALVES),
        (0.0, {}, None),
    ],
)
def test_what_is_missing_is_bought_from_the_spare_cash(cash, positions, targets):
    got = fill_in(HALVES, Portfolio(cash=cash, positions=positions), PRICES)
    assert got == (None if targets is None else pytest.approx(targets))


def test_a_missing_name_without_a_price_waits():
    assert fill_in(HALVES, Portfolio(cash=500.0, positions={"A": 50.0}), {"A": 10.0}) is None


# ---- splitting money -----------------------------------------------------------------


def test_shares_follow_the_amounts():
    assert share_out({"A": 3.0, "B": 1.0}) == pytest.approx({"A": 0.75, "B": 0.25})


def test_a_name_without_an_amount_gets_an_equal_part():
    got = share_out({"A": 3.0, "B": 1.0, "C": None})
    assert got == pytest.approx({"A": 0.5, "B": 1 / 6, "C": 1 / 3})


def test_no_amount_at_all_is_equal_parts():
    assert share_out({"A": None, "B": 0.0}) == pytest.approx({"A": 0.5, "B": 0.5})
    assert share_out({}) == {}


@given(
    st.dictionaries(
        st.sampled_from("ABCDEFGH"),
        st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True)),
        min_size=1,
    )
)
def test_shares_are_never_negative_and_add_up_to_one(amounts):
    got = share_out(amounts)
    assert set(got) == set(amounts)
    assert all(0.0 <= v <= 1.0 for v in got.values())
    assert sum(got.values()) == pytest.approx(1.0)
