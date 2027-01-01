"""Business evidence of the ``investments_swing`` playbook engine (design
section 4.3; R-2051-1, R-1615-1, R-1618-1, R-1623-1, R-212-1, R-2061-1,
R-3255-1, R-1330-1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.strategies._fundamentals import FundamentalsReader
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
    "figures": {"market_cap": 5_050.0},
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
        figures={},
        days_to_report=None,
    )
    assert got["verdict"] == "weaker"
    assert got["checks"]["dilution"].state == "fail"
    assert got["canslim_c"].state == "fail"


def test_missing_data_is_unavailable_not_a_pass():
    empty = pd.DataFrame()
    got = fundamentals_of(empty, empty, empty, empty, empty, {}, None)
    assert got["verdict"] == "unavailable"
    assert all(v.state == "unavailable" for v in got["checks"].values())
    assert got["canslim_c"].state == "unavailable"
    assert got["runway"].state == "unavailable"


def test_negative_eps_base_is_unavailable_with_a_note():
    got = fundamentals_of(**{**GROWING, "eps": _eps([-0.2, 1.0, 1.0, 1.0, 0.5])})
    assert got["canslim_c"].state == "unavailable"
    assert "negative" in got["canslim_c"].note


def test_small_cap_runway_r_2061_1():
    # burning 3 a quarter with 4 of cash
    burning = fundamentals_of(
        income=GROWING["income"],
        balance=_balance(4.0, 0.0),
        cash=_cash([-2.0] * 8, capex=[-1.0] * 8),
        eps=GROWING["eps"],
        shares=_shares(1_000_000.0, 1_000_000.0),
        figures={"market_cap": 1e8},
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


# ---- one set of figures with the other strategies ---------------------------------


def _company_lake(make_lake, *, cash=None, balance_day=date(2025, 3, 31), shares=()):
    """A company with eight quarters to March 2025, trading at 50."""
    lake = make_lake({"A.US": np.full(N, 50.0)})
    quarters = list(pd.date_range(end=balance_day, periods=8, freq="QE").date)
    income = _income([100.0] * 8, [10.0] * 8, [5.0] * 8, ends=quarters)
    flows = _cash([-20.0] * 8, capex=[-10.0] * 8) if cash is None else cash
    flows = flows.assign(
        period_end=quarters[: len(flows)],
        filing_date=[q + timedelta(days=30) for q in quarters[: len(flows)]],
    )
    balance = _balance(1_000.0, 20.0).assign(
        period_end=[quarters[-1]],
        filing_date=[quarters[-1] + timedelta(days=30)],
        common_stock_shares_outstanding=[8e7],
    )
    known = datetime(2024, 1, 1)
    lake.upsert_income_statement(income, known_at=known)
    lake.upsert_cash_flow_statement(flows, known_at=known)
    lake.upsert_balance_sheet(balance, known_at=known)
    if shares:
        counts = pd.DataFrame(shares, columns=["date", "shares"]).assign(ticker="A.US")
        lake.upsert_shares_outstanding(counts)
    return lake


def _shared(lake) -> dict[str, float | None]:
    return FundamentalsReader().metrics("A.US", AS_OF, lake)


def _assert_same_figures(got, shared) -> None:
    assert got["market_cap"] == shared.get("market_cap")
    assert got["ratios"].get("fcf_yield") == shared.get("fcf_yield")
    assert got["ratios"].get("roe") == shared.get("roe")


def test_a_split_leaves_the_market_cap_and_is_no_dilution(make_lake):
    lake = _company_lake(make_lake, shares=[(date(2024, 3, 31), 8e7), (date(2025, 3, 31), 8e7)])
    lake.upsert_stock_splits(
        pd.DataFrame({"ticker": ["A.US"], "date": [date(2025, 5, 1)], "ratio": [10.0]})
    )
    got = fundamentals(lake, ["A.US"], AS_OF, {})["A.US"]
    # 80m shares before a 10 for 1 split, at 50 after it
    assert got["market_cap"] == pytest.approx(4e10)
    assert got["runway"].state == "n/a"
    assert got["checks"]["dilution"].state == "pass"
    _assert_same_figures(got, _shared(lake))


def test_a_split_between_two_share_counts_is_no_dilution(make_lake):
    lake = _company_lake(make_lake, shares=[(date(2024, 3, 31), 8e6), (date(2025, 3, 31), 8e7)])
    lake.upsert_stock_splits(
        pd.DataFrame({"ticker": ["A.US"], "date": [date(2024, 9, 2)], "ratio": [10.0]})
    )
    for source in (lake, view(lake, AS_OF)):
        got = fundamentals(source, ["A.US"], AS_OF, {})["A.US"]
        assert got["checks"]["dilution"].state == "pass"


def test_a_missing_quarter_gives_no_sum_over_the_wrong_year(make_lake):
    lake = _company_lake(make_lake)
    lake.con.execute("DELETE FROM cash_flow_statement WHERE period_end = '2024-12-31'")
    lake.con.execute("DELETE FROM cash_flow_statement_versions WHERE period_end = '2024-12-31'")
    lake.con.execute("DELETE FROM income_statement WHERE period_end = '2023-12-31'")
    lake.con.execute("DELETE FROM income_statement_versions WHERE period_end = '2023-12-31'")
    got = fundamentals(lake, ["A.US"], AS_OF, {})["A.US"]
    assert "fcf_yield" not in got["ratios"] and "fcf" not in got["ratios"]
    assert got["value_screen"] == "unavailable"
    assert got["checks"]["cash_flow"].state == "unavailable"
    # this year is whole, the one before it is not
    assert got["ratios"]["roe"] == pytest.approx(20.0 / 200.0)
    assert got["checks"]["revenue"].state == "unavailable"
    _assert_same_figures(got, _shared(lake))


def test_a_company_that_stopped_reporting_has_no_figures(make_lake):
    lake = _company_lake(
        make_lake,
        balance_day=date(2021, 6, 30),
        shares=[(date(2020, 6, 30), 8e7), (date(2021, 6, 30), 8e7)],
    )
    for source in (lake, view(lake, AS_OF)):
        got = fundamentals(source, ["A.US"], AS_OF, {})["A.US"]
        assert got["ratios"] == {}
        assert got["market_cap"] is None
        assert got["verdict"] == "unavailable"
        assert {c.state for c in got["checks"].values()} == {"unavailable"}
        assert got["runway"].state == "unavailable"
