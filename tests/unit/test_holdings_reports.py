"""Amended 13F reports (REQ-DATA-SRC-17): a restatement takes the place of the
quarter, new holdings are added to it, and an amendment that does not say
which is left out and flagged."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from stonks.store.holdings_reports import RESOLUTION, resolve
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake

Q3 = date(2020, 9, 30)


def _report(acc, role, filed, number=None, filer="F1", period=Q3):
    return {
        "accession_number": acc,
        "filer_cik": filer,
        "report_period": period,
        "filing_date": filed,
        "known_at": datetime(filed.year, filed.month, filed.day, 16),
        "report_role": role,
        "amendment_number": number,
    }


def _resolved(*reports):
    out = resolve(pd.DataFrame(list(reports)))
    return {a: out.at[a, "applied"] for a in out.index}, set(out[RESOLUTION])


FIRST = _report("a1", "original", date(2020, 11, 13))


def test_one_report_stands():
    assert _resolved(FIRST) == ({"a1": True}, {"original"})


def test_a_restatement_replaces_and_new_holdings_add():
    # both amendments were filed on one day: the number gives the order
    late = date(2026, 5, 4)
    applied, how = _resolved(
        _report("a3", "new_holdings", late, 2), _report("a2", "restatement", late, 1), FIRST
    )
    assert applied == {"a1": False, "a2": True, "a3": True}
    assert how == {"restated_and_extended"}
    # new holdings filed before the restatement are part of what it replaces
    applied, how = _resolved(
        FIRST,
        _report("a2", "new_holdings", date(2020, 12, 1), 1),
        _report("a3", "restatement", date(2021, 1, 5), 2),
    )
    assert applied == {"a1": False, "a2": False, "a3": True} and how == {"restated"}


@pytest.mark.parametrize(
    ("second", "how"), [("unspecified", "unclear_amendment"), ("original", "unclear_second_report")]
)
def test_a_report_that_does_not_say_what_it_changes_is_left_out(second, how):
    applied, got = _resolved(FIRST, _report("a2", second, date(2020, 12, 1)))
    assert applied == {"a1": True, "a2": False} and got == {how}


def test_a_fragment_says_so():
    assert _resolved(_report("a2", "new_holdings", date(2020, 12, 1), 1)) == (
        {"a2": True},
        {"additions_only"},
    )
    assert _resolved(_report("a2", "unspecified", date(2020, 12, 1))) == (
        {"a2": True},
        {"unclear_amendment_only"},
    )


def test_quarters_and_managers_are_apart():
    applied, _ = _resolved(
        FIRST,
        _report("b1", "restatement", date(2021, 2, 1), 1, period=date(2020, 12, 31)),
        _report("c1", "restatement", date(2020, 12, 1), 1, filer="F2"),
    )
    assert all(applied.values())


def test_reports_stored_before_the_kind_was_read_count_as_plain_reports():
    applied, how = _resolved(FIRST | {"report_role": None})
    assert applied == {"a1": True} and how == {"original"}


@pytest.fixture
def lake(tmp_path):
    db = DuckDBLake(tmp_path / "lake.duckdb")
    db.migrate()
    yield db
    db.close()


def _line(report, line, ticker, amount):
    return report | {
        "line": line,
        "cusip": f"{ticker:0<9}"[:9],
        "ticker": ticker,
        "amount": amount,
        "amount_type": "shares",
        "value_usd": amount,
        "source": "t",
    }


def test_a_holding_a_restatement_drops_is_gone_from_its_acceptance_on(lake):
    restated = _report("a2", "restatement", date(2021, 1, 5), 1)
    added = _report("a3", "new_holdings", date(2021, 2, 5), 2)
    lake.upsert_institutional_holdings(
        pd.DataFrame(
            [
                _line(FIRST, 0, "A.US", 100.0),
                _line(FIRST, 1, "B.US", 50.0),
                _line(restated, 0, "B.US", 60.0),
                _line(added, 0, "C.US", 5.0),
            ]
        )
    )

    def held(source):
        rows = source.get_institutional_holdings(filer_cik="F1")
        return dict(zip(rows["ticker"], rows["amount"], strict=True))

    assert held(PointInTimeLake(lake, date(2021, 1, 4))) == {"A.US": 100.0, "B.US": 50.0}
    assert held(PointInTimeLake(lake, date(2021, 1, 5))) == {"B.US": 60.0}
    assert held(PointInTimeLake(lake, date(2021, 2, 5))) == {"B.US": 60.0, "C.US": 5.0}
    assert held(lake) == {"B.US": 60.0, "C.US": 5.0}
    # asked for one stock, the report that dropped it still counts
    view = PointInTimeLake(lake, date(2021, 1, 5))
    assert view.get_institutional_holdings(ticker="A.US").empty
    assert lake.get_institutional_holdings(ticker="A.US").empty
    rows = lake.get_institutional_holdings(ticker="B.US")
    assert set(rows[RESOLUTION]) == {"restated_and_extended"}
    # every stored line stays readable
    assert len(lake.get_institutional_holding_versions(filer_cik="F1")) == 4
