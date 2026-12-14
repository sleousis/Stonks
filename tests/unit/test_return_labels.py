"""Return labels, benchmark lines and period reports (REQ-BOOKS-PNL-10,
PNL-11, PNL-13): the pure parts."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.insights.benchmark import benchmark_return, with_benchmark
from stonks.insights.labels import monthly_returns, return_figures, return_label
from stonks.insights.models import PeriodPnl
from stonks.insights.period_report import parse_period, period_points
from stonks.insights.returns import Flow, largest_drawdown, twr, twr_index

D = date(2026, 3, 2)


def _days(*values: float, step: int = 1) -> list[tuple[date, float]]:
    return [(D + timedelta(days=i * step), v) for i, v in enumerate(values)]


def test_a_label_names_the_method_the_dates_and_annualized_only_when_it_is():
    end = date(2027, 3, 2)
    assert return_label("TWR", D, end) == "TWR 2026-03-02 to 2027-03-02"
    assert return_label("MWR", D, end, annualized=True).endswith("2027-03-02, annualized")


@pytest.mark.parametrize(("days", "annual"), [(200, False), (364, False), (365, True)])
def test_only_a_money_weighted_return_of_a_year_is_annualized(days, annual):
    points = [(D, 100.0), (D + timedelta(days=days), 110.0)]
    time_weighted, money_weighted = return_figures(points, [])
    assert time_weighted.method == "TWR" and not time_weighted.annualized
    assert money_weighted.method == "MWR" and money_weighted.annualized is annual
    assert ("annualized" in money_weighted.label) is annual


def test_a_return_that_cannot_be_measured_is_left_out_not_zero():
    assert return_figures([(D, 100.0)], []) == []
    assert return_figures([(D, 0.0), (D + timedelta(days=1), 5.0)], []) == []


def test_a_month_says_which_dates_it_covers():
    points = [(date(2026, 1, 30), 100.0), (date(2026, 2, 27), 110.0), (date(2026, 3, 5), 99.0)]
    january, february, march = monthly_returns(points, [])
    assert january.value is None and january.start_day is None  # one value measures nothing
    assert (february.start_day, february.end_day) == (date(2026, 1, 30), date(2026, 2, 27))
    assert march.value == pytest.approx(-0.1) and march.method == "TWR"


def test_the_benchmark_covers_the_same_dates():
    closes = [(date(2026, 2, 27), 100.0), (date(2026, 3, 4), 105.0), (date(2026, 3, 6), 110.0)]
    got = benchmark_return(closes, date(2026, 3, 1), date(2026, 3, 5))  # a Sunday start
    assert got is not None and got.value == pytest.approx(0.05)
    assert (got.start_day, got.end_day) == (date(2026, 2, 27), date(2026, 3, 4))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 1, 1), date(2026, 3, 5)),  # no close that early
        (date(2026, 2, 27), date(2026, 3, 30)),  # the last close is too old
        (date(2026, 2, 28), date(2026, 3, 1)),  # one close stands for both
    ],
)
def test_no_benchmark_return_without_recent_closes(start, end):
    closes = [(date(2026, 2, 27), 100.0), (date(2026, 3, 4), 105.0)]
    assert benchmark_return(closes, start, end) is None


def test_a_period_row_keeps_its_place_without_a_benchmark():
    known = PeriodPnl(
        period="1w", start_day=date(2026, 2, 27), end_day=date(2026, 3, 4),
        start_value=1, end_value=1, change=0, change_pct=0,
    )  # fmt: skip
    empty = known.model_copy(update={"period": "1y", "start_day": None})
    rows = with_benchmark([known, empty], [(date(2026, 2, 27), 100.0), (date(2026, 3, 4), 90.0)])
    assert rows[0].benchmark_return == pytest.approx(-0.1)
    assert rows[1] == empty


@pytest.mark.parametrize(
    ("key", "start", "end"),
    [
        ("2026-02", date(2026, 2, 1), date(2026, 2, 28)),
        ("2026-Q4", date(2026, 10, 1), date(2026, 12, 31)),
        ("2026", date(2026, 1, 1), date(2026, 12, 31)),
    ],
)
def test_periods(key, start, end):
    got = parse_period(key)
    assert (got.start, got.end) == (start, end)


@pytest.mark.parametrize("key", ["2026-13", "2026-Q5", "26", "2026-3", "", "2026-Q1 "])
def test_anything_else_is_not_a_period(key):
    with pytest.raises(ValueError, match="not a period"):
        parse_period(key)


def test_a_period_opens_at_the_last_value_before_it():
    points = _days(1, 2, 3, 4, 5)
    start, end = D + timedelta(days=2), D + timedelta(days=3)
    assert [v for _, v in period_points(points, start, end)] == [2, 3, 4]
    assert period_points(points, D + timedelta(days=30), D + timedelta(days=60)) == []


def test_the_largest_drawdown_ignores_a_withdrawal():
    points = _days(100, 120, 60, 54, 70)
    flows = [Flow(D + timedelta(days=2), -60.0)]  # half the book taken out, nothing lost
    fall = largest_drawdown(points, flows)
    assert fall is not None
    assert fall[0] == pytest.approx(-0.1)
    assert fall[1:] == (D + timedelta(days=1), D + timedelta(days=3)) or fall[1:] == (
        D + timedelta(days=2),
        D + timedelta(days=3),
    )


def test_the_index_ends_on_the_twr():
    points = _days(100, 120, 60, 54, 70)
    flows = [Flow(D + timedelta(days=2), -60.0)]
    index = twr_index(points, flows)
    total = twr(points, flows)
    assert index is not None and total is not None
    assert index[-1][1] == pytest.approx(1 + total)
    assert largest_drawdown(_days(1, 2, 3), []) == (0.0, D, D)
