"""After the fills, each plan date's planned and real cost are compared, and
the total cost so far is a share of all money put in (REQ-LEAD-COST-4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from stonks.portfolio.contributions import PlanLedger
from stonks.production.plan_costs import review_plan_costs

JAN = date(2027, 1, 4)
FEB = date(2027, 2, 1)
MAR = date(2027, 3, 1)


def _ledger() -> PlanLedger:
    ledger = PlanLedger()
    ledger.record(JAN, 200.0, [("AAPL.US", 0.5, 180.0, 1.0), ("VWCE.XETRA", 1.0, 100.0, 1.25)])
    ledger.record(FEB, 200.0, [("VWCE.XETRA", 1.9, 100.0, 1.25)])
    return ledger


def test_each_filled_date_compares_planned_and_real_cost():
    review = review_plan_costs(
        planned={JAN: 4.25, FEB: 1.25}, ledger=_ledger(), conversions={JAN: 2.02}
    )
    jan, feb = review.dates
    assert (jan.due, jan.planned, jan.actual) == (JAN, Decimal("4.25"), Decimal("4.27"))
    assert jan.difference == Decimal("0.02")
    assert (feb.planned, feb.actual, feb.difference) == (
        Decimal("1.25"),
        Decimal("1.25"),
        Decimal("0.00"),
    )


def test_total_cost_so_far_is_a_share_of_all_money_put_in():
    review = review_plan_costs(
        planned={JAN: 4.25, FEB: 1.25}, ledger=_ledger(), conversions={JAN: 2.02}
    )
    assert review.deposited == Decimal("400.00")
    assert review.cost == Decimal("5.52")
    assert review.planned == Decimal("5.50")
    assert review.share == pytest.approx(5.52 / 400.0)


def test_a_date_not_filled_yet_waits_and_counts_in_no_total():
    review = review_plan_costs(planned={JAN: 4.25, FEB: 1.25, MAR: 1.25}, ledger=_ledger())
    mar = review.dates[-1]
    assert mar.due == MAR and mar.actual is None and mar.difference is None
    assert review.planned == Decimal("6.75")
    assert review.cost == Decimal("3.50")
    # the planned total of filled dates only, to compare like with like
    assert review.planned_filled == Decimal("5.50")


def test_a_filled_date_with_no_plan_shows_its_real_cost_alone():
    review = review_plan_costs(planned={FEB: 1.25}, ledger=_ledger())
    jan = review.dates[0]
    assert jan.planned is None and jan.actual == Decimal("2.25") and jan.difference is None


def test_no_money_in_yet_is_a_share_of_zero_not_a_crash():
    review = review_plan_costs(planned={JAN: 4.25}, ledger=PlanLedger())
    assert review.deposited == Decimal("0.00")
    assert review.share == 0.0
    assert [d.due for d in review.dates] == [JAN]


def test_dates_come_in_order():
    review = review_plan_costs(planned={MAR: 1.0, JAN: 4.25}, ledger=_ledger())
    assert [d.due for d in review.dates] == [JAN, FEB, MAR]
