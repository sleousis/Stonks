"""Business evidence of the ``investments_swing`` playbook engine (design
section 4.3; R-2051-1, R-1615-1, R-1618-1, R-1623-1, R-212-1, R-2061-1,
R-3255-1, R-1330-1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_fundamentals import fundamentals, fundamentals_of
from tests.unit._swing_lake import AS_OF, N, insert_reports, lake_factory, report, view

QUARTERS = pd.date_range("2022-03-31", periods=12, freq="QE").date


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _income(revenue, operating, net, freq="Q", ends=QUARTERS) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": "A.US",
            "period_end": list(ends)[: len(revenue)],
            "frequency": freq,
            "filing_date": [d + timedelta(days=30) for d in list(ends)[: len(revenue)]],
            "revenue": revenue,
            "operating_income": operating,
            "net_income": net,
            "ebit": operating,
        }
    )


def _cash(cfo, capex=None) -> pd.DataFrame:
    n = len(cfo)
    return pd.DataFrame(
        {
            "ticker": "A.US",
            "period_end": QUARTERS[:n],
            "frequency": "Q",
            "filing_date": [d + timedelta(days=30) for d in QUARTERS[:n]],
            "operating_cash_flow": cfo,
            "capital_expenditures": capex if capex is not None else [-1.0] * n,
            "stock_based_compensation": [0.5] * n,
        }
    )


def _balance(cash, debt) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": "A.US",
            "period_end": [QUARTERS[7]],
            "frequency": "Q",
            "filing_date": [QUARTERS[7] + timedelta(days=30)],
            "cash_and_short_term_investments": [cash],
            "short_long_term_debt_total": [debt],
            "total_assets": [500.0],
            "current_liabilities": [100.0],
            "total_stockholder_equity": [200.0],
        }
    )


def _shares(now: float, before: float) -> pd.DataFrame:
    return pd.DataFrame({"date": [date(2023, 6, 30), date(2024, 6, 30)], "shares": [before, now]})


def _eps(values) -> pd.DataFrame:
    return pd.DataFrame({"period_end": QUARTERS[: len(values)], "eps_actual": values})


GROWING = {
    "income": _income(
        [10.0 + 2 * i for i in range(8)],
        [1.0 + i for i in range(8)],
        [1.0 + 0.5 * i for i in range(8)],
    ),
    "balance": _balance(100.0, 20.0),
    "cash": _cash([2.0 + i for i in range(8)]),
    "eps": _eps([1.0, 1.0, 1.0, 1.0, 1.3, 1.35, 1.4, 1.5]),
    "shares": _shares(101.0, 100.0),
    "close": 50.0,
    "days_to_report": 20.0,
}


def test_growing_business_is_stronger():
    got = fundamentals_of(**GROWING)
    assert {k: v.state for k, v in got["checks"].items()} == {
        "revenue": "pass",
        "margins": "pass",
        "cash_flow": "pass",
        "cash_vs_debt": "pass",
        "dilution": "pass",
    }
    assert got["verdict"] == "stronger"
    assert got["canslim_c"].state == "pass"  # EPS +50% on the year-ago quarter
    assert got["earnings_quality"].state == "pass"
    assert got["ratios"]["roce"] == pytest.approx(sum(1.0 + i for i in range(4, 8)) / 400.0)
    assert got["runway"].state == "n/a" or got["runway"].state == "pass"


def test_weak_business_is_weaker_and_dilution_fails():
    got = fundamentals_of(
        income=_income([20.0 - i for i in range(8)], [2.0 - 0.3 * i for i in range(8)], [1.0] * 8),
        balance=_balance(10.0, 50.0),
        cash=_cash([3.0 - i for i in range(8)]),
        eps=_eps([1.0] * 8),
        shares=_shares(130.0, 100.0),
        close=5.0,
        days_to_report=None,
    )
    assert got["verdict"] == "weaker"
    assert got["checks"]["dilution"].state == "fail"
    assert got["canslim_c"].state == "fail"


def test_missing_data_is_unavailable_not_a_pass():
    empty = pd.DataFrame()
    got = fundamentals_of(empty, empty, empty, empty, empty, None, None)
    assert got["verdict"] == "unavailable"
    assert all(v.state == "unavailable" for v in got["checks"].values())
    assert got["canslim_c"].state == "unavailable"
    assert got["runway"].state == "unavailable"


def test_negative_eps_base_is_unavailable_with_a_note():
    got = fundamentals_of(**{**GROWING, "eps": _eps([-0.2, 1.0, 1.0, 1.0, 0.5])})
    assert got["canslim_c"].state == "unavailable"
    assert "negative" in got["canslim_c"].note


def test_small_cap_runway_r_2061_1():
    # market cap 100 x 1m shares = $100m; burning 3 a quarter with 4 of cash
    burning = fundamentals_of(
        income=GROWING["income"],
        balance=_balance(4.0, 0.0),
        cash=_cash([-2.0] * 8, capex=[-1.0] * 8),
        eps=GROWING["eps"],
        shares=_shares(1_000_000.0, 1_000_000.0),
        close=100.0,
        days_to_report=60.0,
    )
    assert burning["runway"].state == "fail"
    assert "watch-only" in burning["runway"].note
    funded = fundamentals_of(
        **{**GROWING, "balance": _balance(1000.0, 0.0), "cash": _cash([-2.0] * 8)},
    )
    assert funded["runway"].state in ("pass", "n/a")


def test_canslim_a_uses_annual_net_income():
    ends = [date(2020 + i, 12, 31) for i in range(5)]
    annual = _income([100.0] * 5, [10.0] * 5, [1.0, 1.3, 1.7, 2.2, 2.9], freq="A", ends=ends)
    got = fundamentals_of(**{**GROWING, "income": pd.concat([GROWING["income"], annual])})
    assert got["canslim_a"].state == "pass"
    assert "stands in" in got["canslim_a"].note


def _statement_lake(make_lake):
    lake = make_lake({"A.US": np.full(N, 50.0)})
    inc = _income([10.0 + 2 * i for i in range(8)], [1.0 + i for i in range(8)], [1.0] * 8)
    lake.upsert_income_statement(inc, known_at=datetime(2024, 1, 1))
    lake.upsert_cash_flow_statement(
        _cash([2.0 + i for i in range(8)]), known_at=datetime(2024, 1, 1)
    )
    lake.upsert_balance_sheet(_balance(100.0, 20.0), known_at=datetime(2024, 1, 1))
    insert_reports(
        lake,
        [
            report("A.US", q + timedelta(days=30), "after", actual=1.0 + 0.1 * i, period_end=q)
            for i, q in enumerate(QUARTERS[:8])
        ],
    )
    return lake


def test_fundamentals_reads_the_lake_point_in_time(make_lake):
    lake = _statement_lake(make_lake)
    got = fundamentals(lake, ["A.US"], AS_OF, {})["A.US"]
    assert got["checks"]["revenue"].state == "pass"
    # before the last quarter's filing only seven quarters are known
    q8_filed = QUARTERS[7] + timedelta(days=30)
    early = fundamentals(lake, ["A.US"], q8_filed - timedelta(days=1), {})["A.US"]
    assert early["checks"]["revenue"].state == "unavailable"
    v = view(lake, AS_OF)
    assert fundamentals(v, ["A.US"], AS_OF, {})["A.US"]["checks"]["revenue"].state == "pass"


def test_off_mode_reads_nothing_and_errors_fail_soft(make_lake):
    assert fundamentals(object(), ["A.US"], AS_OF, {"fundamentals_mode": "off"}) == {
        "A.US": {"verdict": "unavailable"}
    }
    got = fundamentals(object(), ["A.US"], AS_OF, {})
    assert got["A.US"]["verdict"] == "unavailable"
