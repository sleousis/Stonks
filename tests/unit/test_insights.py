"""Portfolio insights (roadmap 15.4): pure analysis over a book, its value
history and price returns. No stores involved."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from stonks.insights import (
    Book,
    Holding,
    allocation,
    beta,
    concentration,
    exposure,
    judge,
    period_pnl,
    realized_risk,
    returns_risk,
    strategy_agreement,
    weighted_returns,
)
from stonks.insights.returns import Flow


def _book() -> Book:
    return Book(
        cash=2_000.0,
        holdings=(
            Holding("AAA.US", "AAA.US", 10, 100.0, 1_000.0, "equity", "Tech", "USD"),
            Holding("BBB.US", "BBB.US", 20, 150.0, 3_000.0, "equity", "Energy", "USD"),
            Holding("BTC-USD.CC", "BTC-USD.CC", 0.1, 40_000.0, 4_000.0, "crypto", None, "USD"),
            Holding("SAP.XETRA", "SAP.XETRA", -5, 200.0, -1_000.0, "equity", "Tech", "EUR"),
            Holding("ZZZ", None, 3, None, None),
        ),
    )


# ---- book -------------------------------------------------------------------------


def test_book_value_skips_unpriced_holdings():
    book = _book()
    assert book.total_value == pytest.approx(9_000.0)
    assert [h.symbol for h in book.unpriced] == ["ZZZ"]
    assert [h.symbol for h in book.uncovered] == ["ZZZ"]


def test_holding_side():
    assert Holding("A", "A", 1, 1.0, 1.0).side == "long"
    assert Holding("A", "A", -1, 1.0, -1.0).side == "short"


# ---- allocation -------------------------------------------------------------------


def test_allocation_by_asset_class_includes_cash_and_sums_to_one():
    slices = allocation(_book(), "asset_class")
    by_key = {s.key: s for s in slices}
    assert set(by_key) == {"equity", "crypto", "cash"}
    assert by_key["equity"].value == pytest.approx(3_000.0)
    assert by_key["equity"].holdings == 3
    assert by_key["crypto"].weight == pytest.approx(4_000 / 9_000)
    assert sum(s.weight or 0 for s in slices) == pytest.approx(1.0)
    # Largest absolute value first.
    assert [s.key for s in slices] == ["crypto", "equity", "cash"]


def test_allocation_unknown_sector_and_currency():
    sectors = {s.key: s.value for s in allocation(_book(), "sector")}
    assert sectors == {"Tech": 0.0, "Energy": 3_000.0, "unknown": 4_000.0, "cash": 2_000.0}
    currencies = {s.key: s.value for s in allocation(_book(), "currency")}
    assert currencies == {"USD": 10_000.0, "EUR": -1_000.0}


def test_allocation_by_ticker_and_empty_book():
    tickers = [s.key for s in allocation(_book(), "ticker")]
    assert tickers[0] == "BTC-USD.CC" and "cash" in tickers and "ZZZ" not in tickers
    empty = allocation(Book(cash=0.0, holdings=()), "ticker")
    assert empty == []
    only_cash = allocation(Book(cash=100.0, holdings=()), "asset_class")
    assert [(s.key, s.weight) for s in only_cash] == [("cash", 1.0)]


def test_allocation_weight_is_none_when_total_is_zero():
    book = Book(cash=-100.0, holdings=(Holding("A", "A", 1, 100.0, 100.0, "equity"),))
    assert all(s.weight is None for s in allocation(book, "asset_class"))


# ---- exposure ---------------------------------------------------------------------


def test_exposure_long_short_gross_net_and_beta():
    betas = {"AAA.US": 1.0, "BBB.US": 2.0, "SAP.XETRA": 1.0}
    exp = exposure(_book(), betas=betas, benchmark="SPY.US")
    assert exp.long_value == pytest.approx(8_000.0)
    assert exp.short_value == pytest.approx(-1_000.0)
    assert exp.gross == pytest.approx(9_000 / 9_000)
    assert exp.net == pytest.approx(7_000 / 9_000)
    # Beta over the holdings that have one: (1000*1 + 3000*2 - 1000*1) / 9000.
    assert exp.beta == pytest.approx(6_000 / 9_000)
    assert exp.beta_coverage == pytest.approx(5_000 / 9_000)
    assert exp.benchmark == "SPY.US"


def test_exposure_without_betas_or_value():
    exp = exposure(Book(cash=0.0, holdings=()), betas={}, benchmark=None)
    assert exp.gross is None and exp.net is None and exp.beta is None
    assert exp.beta_coverage == 0.0


def test_beta_of_a_levered_copy_is_its_leverage():
    bench = [0.01, -0.02, 0.015, 0.0, -0.01] * 6
    assert beta([2 * r for r in bench], bench) == pytest.approx(2.0)
    assert beta(bench[:5], bench[:5]) is None  # too few observations
    assert beta([0.0] * 30, [0.0] * 30) is None  # benchmark has no variance
    with pytest.raises(ValueError):
        beta([0.1], [0.1, 0.2])


# ---- P&L over periods --------------------------------------------------------------


def test_period_pnl_uses_the_last_value_on_or_before_each_start():
    start = date(2025, 1, 1)
    points = [(start + timedelta(days=i), 100.0 + i) for i in range(400)]
    rows = {r.period: r for r in period_pnl(points)}
    end = points[-1]
    assert rows["1d"].change == pytest.approx(1.0)
    assert rows["1w"].start_day == end[0] - timedelta(days=7)
    assert rows["1m"].start_day == end[0] - timedelta(days=30)
    assert rows["ytd"].start_day == date(end[0].year - 1, 12, 31)
    assert rows["inception"].start_value == 100.0
    assert rows["inception"].change_pct == pytest.approx(end[1] / 100.0 - 1)
    assert rows["1y"].end_day == end[0]


def test_period_pnl_without_enough_history():
    points = [(date(2026, 3, 1), 100.0), (date(2026, 3, 2), 110.0)]
    rows = {r.period: r for r in period_pnl(points)}
    assert rows["1d"].change == pytest.approx(10.0)
    assert rows["1m"].change is None and rows["1m"].start_day is None
    assert rows["inception"].change == pytest.approx(10.0)
    assert period_pnl([]) == []
    zero = {r.period: r for r in period_pnl([(date(2026, 1, 2), 0.0), (date(2026, 1, 3), 5.0)])}
    assert zero["1d"].change == 5.0 and zero["1d"].change_pct is None


# ---- risk -------------------------------------------------------------------------


def _days(values: list[float]) -> list[tuple[date, float]]:
    return [(date(2026, 3, 2) + timedelta(days=i), v) for i, v in enumerate(values)]


def test_realized_risk_from_values():
    risk = realized_risk(_days([100.0, 110.0, 99.0, 104.0, 120.0, 108.0]), [])
    assert risk is not None
    assert risk.observations == 5
    assert risk.max_drawdown == pytest.approx(99 / 110 - 1)
    assert risk.current_drawdown == pytest.approx(108 / 120 - 1)
    assert risk.var_95 < 0 and risk.expected_shortfall_95 <= risk.var_95
    assert risk.volatility is not None and risk.volatility > 0
    assert realized_risk(_days([100.0, 101.0]), []) is None


def test_realized_risk_leaves_money_paid_in_and_out_of_it():
    """Ten percent up, ten down, ten up, whatever was paid in or out."""
    still = realized_risk(_days([100.0, 110.0, 99.0, 108.9]), [])
    # 60 taken out before the fall, 100 put in after it
    moved = realized_risk(
        _days([100.0, 110.0, 45.0, 159.5]),
        [Flow(date(2026, 3, 4), -60.0), Flow(date(2026, 3, 5), 100.0)],
    )
    assert still is not None and moved is not None
    assert moved.model_dump() == pytest.approx(still.model_dump())
    # emptied on the third day: nothing to measure a return on
    emptied = [Flow(date(2026, 3, 4), -110.0), Flow(date(2026, 3, 5), 50.0)]
    assert realized_risk(_days([100.0, 110.0, 0.0, 50.0]), emptied) is None


def test_returns_risk_and_weighted_returns():
    returns = {"A": [0.01, -0.01, 0.02, -0.02], "B": [0.0, 0.0, 0.0, 0.0]}
    combined = weighted_returns({"A": 0.5, "B": 0.5}, returns)
    assert combined == pytest.approx([0.005, -0.005, 0.01, -0.01])
    risk = returns_risk(combined)
    assert risk is not None and risk.observations == 4
    assert returns_risk([0.01]) is None
    assert weighted_returns({}, {}) == []
    assert weighted_returns({"A": 1.0}, {"A": []}) == []


def test_concentration():
    c = concentration(_book())
    weights = [4_000 / 9_000, 3_000 / 9_000, 1_000 / 9_000, 1_000 / 9_000]
    assert c.largest == "BTC-USD.CC"
    assert c.top_weight == pytest.approx(weights[0])
    assert c.top5_weight == pytest.approx(sum(weights))
    hhi = sum(w * w for w in weights)
    assert c.hhi == pytest.approx(hhi)
    assert c.effective_holdings == pytest.approx(1 / hhi)
    assert c.holdings == 4
    empty = concentration(Book(cash=10.0, holdings=()))
    assert empty.largest is None and empty.hhi is None and empty.holdings == 0


# ---- strategy agreement ------------------------------------------------------------


@pytest.mark.parametrize(
    ("side", "r", "stance"),
    [
        ("long", 0.02, "agree"),
        ("long", -0.01, "disagree"),
        ("long", 0.0, "no_view"),
        ("short", -0.01, "agree"),
        ("short", 0.03, "disagree"),
        ("long", None, "no_view"),
        ("long", math.nan, "no_view"),
    ],
)
def test_judge(side, r, stance):
    got, reason = judge(side, r)
    assert got == stance
    # No ticker, date or raw percentage: a score is not a return (PB-01).
    assert "AAA.US" not in reason and "2026" not in reason and "%" not in reason


def test_judge_says_which_way_a_strategy_leans():
    assert judge("long", 20.0) == ("agree", "Leans long.")
    assert judge("long", -0.3) == ("disagree", "Leans short.")
    assert judge("short", -0.3) == ("agree", "Leans short.")
    assert judge("long", 0.0)[1] == "No lean either way."


def test_judge_shows_a_number_only_for_a_real_return():
    assert judge("long", 0.031, is_return=True) == ("agree", "Expects +3.1%, leans long.")


class _Fixed:
    applicable_asset_classes = ("equity",)
    estimate_is_return = True

    def __init__(self, scores):
        self.scores = scores

    def estimate_return(self, ticker, as_of, lake):
        value = self.scores[ticker]
        if isinstance(value, Exception):
            raise value
        return value


def test_strategy_agreement_per_holding():
    book = _book()
    strategies = {
        "trend": _Fixed({"AAA.US": 0.05, "BBB.US": -0.02, "SAP.XETRA": 0.01}),
        "broken": _Fixed({"AAA.US": RuntimeError("boom"), "BBB.US": None, "SAP.XETRA": -0.01}),
    }
    rows = {r.symbol: r for r in strategy_agreement(book, strategies, date(2026, 3, 20), None)}
    aaa = {o.strategy_id: o for o in rows["AAA.US"].opinions}
    assert aaa["trend"].stance == "agree" and aaa["trend"].expected_return == 0.05
    assert aaa["broken"].stance == "error" and "RuntimeError" in aaa["broken"].reason
    assert rows["AAA.US"].agree == 1 and rows["AAA.US"].disagree == 0
    assert rows["BBB.US"].disagree == 1
    # Short position: a negative estimate agrees.
    sap = {o.strategy_id: o.stance for o in rows["SAP.XETRA"].opinions}
    assert sap == {"trend": "disagree", "broken": "agree"}
    btc = rows["BTC-USD.CC"].opinions
    assert {o.stance for o in btc} == {"not_applicable"}
    assert "crypto" in btc[0].reason
    zzz = rows["ZZZ"].opinions
    assert {o.stance for o in zzz} == {"not_applicable"} and "Not covered" in zzz[0].reason


def test_strategy_agreement_hides_a_score_that_is_not_a_return():
    class _Score(_Fixed):
        estimate_is_return = False

    rows = strategy_agreement(_book(), {"etf": _Score({"AAA.US": 20.0})}, date(2026, 3, 20), None)
    aaa = next(r for r in rows if r.symbol == "AAA.US").opinions[0]
    assert aaa.stance == "agree" and aaa.expected_return is None
    assert aaa.reason == "Leans long."


def test_strategy_agreement_without_a_date_has_no_views():
    rows = strategy_agreement(_book(), {"trend": _Fixed({})}, None, None)
    aaa = next(r for r in rows if r.symbol == "AAA.US")
    assert aaa.opinions[0].stance == "no_view" and "No prices" in aaa.opinions[0].reason


def test_period_pnl_1d_matches_the_daily_pnl_gap_rule():
    """The 1d row and the headline day change use one rule: no change
    across a gap longer than a long weekend."""
    points = [(date(2026, 9, 1), 100.0), (date(2026, 9, 24), 90.0)]
    rows = {r.period: r for r in period_pnl(points)}
    assert rows["1d"].change is None and rows["1d"].start_day is None


# ---- REQ-BOOKS-PNL-4 and -17: a week is a week, and a deposit is no gain ---------


def test_a_week_never_covers_twenty_six_days_and_a_deposit_is_never_a_gain():
    """The book of the usability check (U-04): $10,000 on 4 December, no saved
    value until $500 came in on the 30th. By hand: 10,500 - 10,000 - 500 = 0
    made, and the last value before 23 December is 19 days older than it."""
    points = [(date(2026, 12, 4), 10_000.0), (date(2026, 12, 30), 10_500.0)]
    rows = {r.period: r for r in period_pnl(points, [Flow(date(2026, 12, 30), 500.0)])}
    for period in ("1d", "1w", "1m", "3m", "ytd", "1y"):
        assert rows[period].start_day is None, period
        assert rows[period].gain is None and rows[period].change is None, period
    since = rows["inception"]
    assert (since.start_day, since.end_day) == (date(2026, 12, 4), date(2026, 12, 30))
    assert since.change == pytest.approx(500.0) and since.net_flows == pytest.approx(500.0)
    assert since.gain == pytest.approx(0.0) and since.twr == pytest.approx(0.0)


def test_what_a_week_made_leaves_the_deposit_out():
    """By hand: 1,000 grows 5% to 1,050. 500 comes in, 1,550 falls 2% to
    1,519. Made: 50 - 31 = 19 = 1,519 - 1,000 - 500. Return: 1.05 x 0.98 - 1."""
    points = [
        (date(2026, 12, 23), 1_000.0),
        (date(2026, 12, 29), 1_050.0),
        (date(2026, 12, 30), 1_519.0),
    ]
    rows = {r.period: r for r in period_pnl(points, [Flow(date(2026, 12, 30), 500.0)])}
    assert rows["1w"].start_day == date(2026, 12, 23)
    assert rows["1w"].gain == pytest.approx(19.0)
    assert rows["1w"].twr == pytest.approx(0.029)
    assert rows["1d"].gain == pytest.approx(-31.0)
    # cash nobody confirmed as a deposit is no gain either
    asked = [Flow(date(2026, 12, 30), 500.0, confirmed=False)]
    week = next(r for r in period_pnl(points, asked) if r.period == "1w")
    assert week.gain == pytest.approx(19.0) and week.not_final


@pytest.mark.parametrize(("days_before", "known"), [(0, True), (4, True), (5, False)])
def test_every_period_start_is_at_most_a_long_weekend_old(days_before, known):
    end = date(2027, 3, 1)
    starts = {"1w": 7, "1m": 30, "3m": 91, "1y": 365, "ytd": (end - date(2026, 12, 31)).days}
    for period, days in starts.items():
        first = end - timedelta(days=days + days_before)
        rows = {r.period: r for r in period_pnl([(first, 100.0), (end, 110.0)])}
        assert (rows[period].gain is not None) is known, period
        assert rows["inception"].gain == pytest.approx(10.0)
