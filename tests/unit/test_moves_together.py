"""What moves together and what carries the risk (REQ-BOOKS-TOG-1 to -8)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from stonks.funds import Constituent, FundSnapshot
from stonks.insights.together import (
    GROUP_LIKENESS,
    alike_order,
    company_risk,
    days_per_year,
    likeness_range,
    likeness_table,
    move_groups,
    pairs_of,
    same_companies,
    split_risk,
)

DAYS = pd.bdate_range("2025-01-02", periods=400)
N = len(DAYS)


def _noise(seed: int, scale: float = 0.01) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, scale, N)


@pytest.fixture(scope="module")
def returns() -> pd.DataFrame:
    """Two chip makers that move together, a utility on its own and gold that
    moves against the chips."""
    chips = _noise(1, 0.02)
    return pd.DataFrame(
        {
            "AMD.US": chips + _noise(2, 0.008),
            "GOLD.US": -0.4 * chips + _noise(3, 0.006),
            "NVDA.US": chips + _noise(4, 0.008),
            "POWER.US": _noise(5, 0.008),
        },
        index=DAYS,
    )


def _fund(name: str, **weights: float) -> FundSnapshot:
    parts = tuple(Constituent(k.replace("_", "."), w) for k, w in weights.items())
    return FundSnapshot(name, date(2026, 6, 1), "fake", parts)


# ---- likeness ------------------------------------------------------------------------


def test_the_range_is_wide_for_few_days_and_narrow_for_many() -> None:
    # the same range as scipy gives for data with a likeness of exactly 0.5
    first, other = np.random.default_rng(0).normal(size=(2, 40))
    first = (first - first.mean()) / first.std()
    other = other - other.mean() - first * (first @ other) / (first @ first)
    paired = stats.pearsonr(first, 0.5 * first + 0.75**0.5 * other / other.std())
    assert paired.statistic == pytest.approx(0.5)
    expected = paired.confidence_interval(0.95)
    assert likeness_range(0.5, 40) == pytest.approx((expected.low, expected.high))
    tight = likeness_range(0.5, 750)
    assert tight[1] - tight[0] < 0.12
    assert likeness_range(1.0, 40) == (1.0, 1.0)
    assert likeness_range(0.5, 3) == (-1.0, 1.0)


def test_pairs_come_most_alike_first_and_can_be_read_the_other_way(returns) -> None:
    table = likeness_table(returns)
    best = pairs_of(table, N, {}, take=1)[0]
    assert {best.a, best.b} == {"AMD.US", "NVDA.US"}
    assert best.alike == pytest.approx(np.corrcoef(returns["AMD.US"], returns["NVDA.US"])[0, 1])
    assert best.low < best.alike < best.high and best.same_companies is None
    least = pairs_of(table, N, {}, take=1, least=True)[0]
    assert "GOLD.US" in (least.a, least.b) and least.alike < 0
    assert len(pairs_of(table, N, {})) == 6


def test_a_price_that_never_moves_is_like_nothing(returns) -> None:
    table = likeness_table(returns.assign(CASHFUND=0.0))
    assert "CASHFUND" not in table.columns
    assert likeness_table(returns[["AMD.US"]].assign(CASHFUND=0.0)).empty


def test_names_that_move_alike_stand_next_to_each_other(returns) -> None:
    order = alike_order(likeness_table(returns))
    assert abs(order.index("AMD.US") - order.index("NVDA.US")) == 1
    assert sorted(order) == sorted(returns.columns)


def test_a_group_says_what_it_holds_of_the_money_and_of_the_risk(returns) -> None:
    values = {"AMD.US": 20.0, "NVDA.US": 20.0, "POWER.US": 60.0, "GOLD.US": 0.0}
    split = split_risk(returns, values, total=100.0, per_year=252)
    groups = move_groups(likeness_table(returns), values, 100.0, split.shares)
    assert [set(g.tickers) for g in groups] == [{"AMD.US", "NVDA.US"}]
    chips = groups[0]
    assert chips.alike > GROUP_LIKENESS
    assert chips.money_share == pytest.approx(0.4)
    assert chips.risk_share == pytest.approx(split.shares["AMD.US"] + split.shares["NVDA.US"])
    assert chips.risk_share > 0.6


def test_no_group_when_nothing_moves_together() -> None:
    apart = pd.DataFrame({"A": _noise(1), "B": _noise(2), "C": _noise(3)}, index=DAYS)
    values = dict.fromkeys("ABC", 1.0)
    assert move_groups(likeness_table(apart), values, 3.0, values) == []


# ---- risk shares ---------------------------------------------------------------------


def test_risk_shares_sum_to_one_and_a_hedge_is_negative(returns) -> None:
    values = {"AMD.US": 30.0, "NVDA.US": 30.0, "POWER.US": 20.0, "GOLD.US": 10.0}
    split = split_risk(returns, values, total=100.0, per_year=252)
    assert sum(split.shares.values()) == pytest.approx(1.0)
    assert split.shares["GOLD.US"] < 0  # it moves against the chips
    assert split.shares["NVDA.US"] > 0.3
    book = sum(returns[t] * v / 100.0 for t, v in values.items())
    assert split.whole.yearly_swing == pytest.approx(float(book.std(ddof=1)) * 252**0.5)
    assert split.swings["AMD.US"] == pytest.approx(float(returns["AMD.US"].std(ddof=1)) * 252**0.5)
    assert split.whole.largest in {"AMD.US", "NVDA.US"}
    assert 1.0 < split.whole.independent_bets < 3.0


def test_a_short_holding_takes_risk_away_from_what_it_mirrors(returns) -> None:
    long_only = split_risk(returns, {"AMD.US": 50.0}, total=100.0, per_year=252)
    hedged = split_risk(returns, {"AMD.US": 50.0, "NVDA.US": -30.0}, total=100.0, per_year=252)
    assert hedged.whole.yearly_swing < long_only.whole.yearly_swing
    assert hedged.shares["NVDA.US"] < 0


def test_the_whole_gets_no_figure_when_too_little_is_measured(returns) -> None:
    values = {"AMD.US": 50.0, "POWER.US": 20.0}
    split = split_risk(returns, values, total=100.0, per_year=252, unmeasured=30.0)
    assert split.whole.measured_share == pytest.approx(0.7)
    assert split.whole.independent_bets is None and split.whole.yearly_swing is None
    assert sum(split.shares.values()) == pytest.approx(1.0)  # of the part that is
    enough = split_risk(returns, values, total=100.0, per_year=252, unmeasured=10.0)
    assert enough.whole.independent_bets is not None


def test_nothing_held_and_a_book_worth_nothing(returns) -> None:
    empty = split_risk(returns, {}, total=0.0, per_year=252)
    assert empty.shares == {} and empty.whole.independent_bets is None
    margin = split_risk(returns, {"AMD.US": 50.0}, total=-10.0, per_year=252)
    assert margin.whole.yearly_swing is None  # no share of a value under zero
    assert margin.shares == {"AMD.US": pytest.approx(1.0)}


def test_the_year_follows_the_calendar_of_the_days() -> None:
    share = pd.DataFrame({"A": 0.0}, index=DAYS[1:])
    assert days_per_year(share, DAYS[0]) == pytest.approx(261, abs=1.5)
    every = pd.date_range("2025-01-01", periods=300)
    assert days_per_year(pd.DataFrame({"A": 0.0}, index=every[1:]), every[0]) == pytest.approx(
        365.25
    )


# ---- inside funds --------------------------------------------------------------------


def test_funds_with_the_same_companies_say_how_much() -> None:
    funds = {
        "SPY.US": _fund("SPY.US", NVDA_US=0.08, AMD_US=0.02, KO_US=0.01),
        "QQQ.US": _fund("QQQ.US", NVDA_US=0.10, AMD_US=0.03),
    }
    assert same_companies("SPY.US", "QQQ.US", funds) == pytest.approx(0.10)
    assert same_companies("NVDA.US", "SPY.US", funds) == pytest.approx(0.08)
    assert same_companies("KO.US", "QQQ.US", funds) == 0.0
    assert same_companies("KO.US", "NVDA.US", funds) is None


def test_a_fund_is_split_into_its_companies_and_the_rest(returns) -> None:
    """AMD held directly and through a fund is one line, and the lines still
    sum to the whole risk (REQ-BOOKS-TOG-7)."""
    fund = 0.5 * returns["AMD.US"] + 0.3 * returns["NVDA.US"] + 0.2 * returns["POWER.US"]
    held = pd.DataFrame({"AMD.US": returns["AMD.US"], "CHIP.US": fund})
    values = {"AMD.US": 20.0, "CHIP.US": 60.0}
    funds = {"CHIP.US": _fund("CHIP.US", AMD_US=0.5, NVDA_US=0.3, HIDDEN_US=0.2)}
    rows = company_risk(
        held,
        values,
        funds,
        returns[["AMD.US", "NVDA.US"]],
        total=100.0,
        names={"NVDA.US": "Nvidia"},
    )
    by = {(r.kind, r.ticker): r for r in rows}
    assert set(by) == {
        ("company", "AMD.US"),
        ("company", "NVDA.US"),
        ("rest_of_fund", "CHIP.US"),
    }
    amd = by[("company", "AMD.US")]
    assert amd.money_share == pytest.approx(0.5)  # 20 direct and 30 through the fund
    assert amd.direct_share == pytest.approx(0.2) and amd.funds == ["CHIP.US"]
    assert by[("company", "NVDA.US")].name == "Nvidia"
    rest = by[("rest_of_fund", "CHIP.US")]
    assert rest.money_share == pytest.approx(0.12)
    assert sum(r.risk_share for r in rows) == pytest.approx(1.0)
    assert sum(r.money_share for r in rows) == pytest.approx(0.8)
    whole = split_risk(held, values, total=100.0, per_year=252)
    # the split moves risk between names and never changes the whole
    assert whole.shares["AMD.US"] < amd.risk_share
    # what the rest did is exactly what the utility inside the fund did
    book = 0.2 * returns["AMD.US"] + 0.6 * fund
    rest_gain = 0.12 * returns["POWER.US"]
    assert rest.risk_share == pytest.approx(np.cov(rest_gain, book)[0, 1] / book.var(ddof=1))


def test_the_smallest_companies_are_summed_into_one_line(returns) -> None:
    values = {"AMD.US": 30.0, "NVDA.US": 30.0, "POWER.US": 20.0, "GOLD.US": 10.0}
    rows = company_risk(returns, values, {}, pd.DataFrame(), total=100.0, names={}, top=2)
    assert [r.kind for r in rows] == ["company", "company", "others"]
    assert rows[-1].count == 2 and rows[-1].money_share == pytest.approx(0.3)
    assert sum(r.risk_share for r in rows) == pytest.approx(1.0)


def test_a_list_past_100_percent_never_counts_more_than_the_fund() -> None:
    snap = _fund("F.US", A_US=0.9, B_US=0.3)
    assert sum(snap.shares().values()) == pytest.approx(1.0)
    assert snap.shares()["A.US"] == pytest.approx(0.75)
