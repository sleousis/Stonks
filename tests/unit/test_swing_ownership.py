"""Insider and institutional evidence of the ``investments_swing``
playbook engine (design section 4.3; R-1050-1, R-1936-1, R-1937-1,
R-1938-1, R-1044-1, R-2083-1, R-3005-1)."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from stonks.strategies.examples._swing_ownership import ownership
from tests.unit._swing_lake import AS_OF, lake_factory, view


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _trade(ticker, day, code, owner, known, shares=100.0, price=10.0, link="", after=None):
    return {
        "ticker": ticker,
        "transaction_date": day,
        "filing_date": day,
        "owner_name": owner,
        "owner_cik": None,
        "owner_relation": "officer",
        "owner_title": None,
        "transaction_code": code,
        "acquired_disposed": "A" if code == "P" else "D",
        "post_transaction_amount": after,
        "shares": shares,
        "price": price,
        "value": shares * price,
        "sec_link": f"{ticker}{day}{code}{owner}{link}",
        "known_at": known,
    }


def _insiders(lake, rows):
    frame = pd.DataFrame(rows)
    frame["known_at"] = pd.to_datetime(frame["known_at"])
    lake.upsert_insider_transactions(frame)


def test_insider_buyers_cluster_and_amendments(make_lake):
    lake = make_lake({})
    k = datetime(2025, 6, 10, 21)
    _insiders(
        lake,
        [
            _trade("A.US", date(2025, 6, 2), "P", "Ann", k),
            _trade("A.US", date(2025, 6, 2), "P", "Ann", k, link="amended"),  # an amendment
            _trade("A.US", date(2025, 6, 5), "P", "Bob", k),
            _trade("A.US", date(2025, 6, 9), "P", "Cy", k),
            _trade("A.US", date(2025, 6, 9), "A", "Di", k),  # an award is not buying
            _trade("A.US", date(2025, 7, 1), "P", "Ed", datetime(2025, 7, 2, 21)),  # later
        ],
    )
    got = ownership(lake, ["A.US"], AS_OF, {})["A.US"]
    assert got["declared_buyers"] == 3
    assert got["open_market"] == "unconfirmed"  # code P alone does not confirm it (R-33-1)
    assert got["insider_cluster"] == 3
    assert got["sellers"] == 0
    assert got["status"] == "available"
    # through a point-in-time view the same
    assert ownership(view(lake, AS_OF), ["A.US"], AS_OF, {})["A.US"]["declared_buyers"] == 3


def test_size_is_judged_against_the_owner_holding_not_a_universal_threshold(make_lake):
    """R-1050-1: no invented dollar threshold; the share of the holding."""
    lake = make_lake({})
    k = datetime(2025, 6, 10, 21)
    _insiders(
        lake,
        [
            _trade("S.US", date(2025, 6, 2), "S", "Ann", k, shares=200_000.0, after=600_000.0),
            _trade("S.US", date(2025, 6, 3), "P", "Bob", k, shares=1_000.0, after=4_000.0),
        ],
    )
    got = ownership(lake, ["S.US"], AS_OF, {})["S.US"]
    assert "material_sales" not in got
    assert got["sellers"] == 1
    assert got["sale_holding_share"] == pytest.approx(0.25)
    assert got["purchase_holding_share"] == pytest.approx(0.25)


def _holding(filer, period, known, amount, acc):
    return {
        "accession_number": acc,
        "line": 1,
        "filer_cik": filer,
        "filer_name": filer,
        "report_period": period,
        "filing_date": known.date(),
        "known_at": known,
        "cusip": "000000000",
        "issuer_name": "A",
        "security_class": "COM",
        "ticker": "A.US",
        "amount": amount,
        "amount_type": "SH",
        "value_usd": amount * 10.0,
        "put_call": None,
        "investment_discretion": "SOLE",
        "source": "t",
    }


def test_13f_adding_filers_read_by_acceptance_time(make_lake):
    lake = make_lake({})
    q1, q2 = date(2025, 3, 31), date(2024, 12, 31)
    early, late = datetime(2025, 5, 10, 16), datetime(2025, 7, 10, 16)
    rows = [
        _holding("F1", q2, datetime(2025, 2, 10, 16), 100.0, "a1"),
        _holding("F1", q1, early, 150.0, "a2"),  # adding
        _holding("F2", q2, datetime(2025, 2, 10, 16), 100.0, "b1"),
        _holding("F2", q1, early, 80.0, "b2"),  # cutting
        _holding("F3", q1, early, 50.0, "c1"),  # new: adding
        _holding("F4", q1, early, 70.0, "d1"),  # new: adding
        _holding("F5", q1, late, 70.0, "e1"),  # accepted after the decision
    ]
    frame = pd.DataFrame(rows)
    frame["known_at"] = pd.to_datetime(frame["known_at"])
    lake.upsert_institutional_holdings(frame)
    got = ownership(lake, ["A.US"], AS_OF, {})["A.US"]
    assert got["inst_adding"] == 3
    assert got["inst_cutting"] == 1
    assert got["inst_corroborated"] is True
    assert got["inst_period"] == q1
    before = ownership(lake, ["A.US"], date(2025, 3, 1), {})["A.US"]
    assert before.get("inst_adding", 0) == 0


def test_a_restatement_that_drops_the_stock_ends_the_holding(make_lake):
    """The amended report has no line for the stock, so reading the stock's
    own lines alone would still count the holding (REQ-DATA-SRC-17)."""
    lake = make_lake({})
    q1, q4 = date(2025, 3, 31), date(2024, 12, 31)
    role = {"report_role": "restatement", "amendment_number": 1}
    rows = [
        _holding("F1", q4, datetime(2025, 2, 10, 16), 100.0, "a1"),
        _holding("F1", q1, datetime(2025, 5, 10, 16), 150.0, "a2"),
        _holding("F1", q1, datetime(2025, 6, 10, 16), 10.0, "a3")
        | role
        | {"ticker": "B.US", "cusip": "000000001"},
        _holding("F2", q4, datetime(2025, 2, 10, 16), 100.0, "b1"),
        _holding("F2", q1, datetime(2025, 5, 10, 16), 90.0, "b2"),
        # shares the first report left out are added to it
        _holding("F2", q1, datetime(2025, 6, 10, 16), 30.0, "b3")
        | role
        | {"report_role": "new_holdings"},
    ]
    lake.upsert_institutional_holdings(pd.DataFrame(rows))
    for source in (lake, view(lake, AS_OF)):
        got = ownership(source, ["A.US"], AS_OF, {})["A.US"]
        assert (got["inst_adding"], got["inst_cutting"]) == (1, 0)
    before = ownership(view(lake, date(2025, 6, 2)), ["A.US"], date(2025, 6, 2), {})["A.US"]
    assert (before["inst_adding"], before["inst_cutting"]) == (1, 1)


def test_missing_tables_are_unavailable(make_lake):
    assert ownership(make_lake({}), ["A.US"], AS_OF, {})["A.US"] == {"status": "unavailable"}
    assert ownership(object(), ["A.US"], AS_OF, {})["A.US"] == {"status": "unavailable"}
