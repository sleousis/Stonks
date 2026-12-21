"""The sampled second-source check (REQ-LEAD-HIST-13): stored statement
values against the SEC's figures, stored prices, splits and dividends
against a second price source, a match rate per half and the gate."""

from __future__ import annotations

from datetime import date

import pandas as pd

from stonks.production.price_check import SecondBar
from stonks.production.sample_check import (
    PricePoint,
    SampleHalf,
    compare_price_points,
    compare_statement_values,
)


def _values(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(
        rows, columns=["ticker", "statement", "frequency", "period_end", "line_item", "value"]
    )


def _facts(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(
        rows, columns=["ticker", "line_item", "period_start", "period_end", "value"]
    )


FACTS = _facts(
    [
        ("A.US", "net_income", date(2026, 1, 1), date(2026, 3, 28), 100.0),
        ("A.US", "net_income", date(2025, 3, 30), date(2026, 3, 28), 400.0),
        ("A.US", "total_assets", None, date(2026, 3, 28), 5000.0),
        ("A.US", "capital_expenditure", date(2026, 1, 1), date(2026, 3, 28), 30.0),
    ]
)


def test_a_statement_value_matches_the_figure_of_its_period_length():
    values = _values(
        [
            ("A.US", "income_statement", "Q", date(2026, 3, 31), "net_income", 100.2),
            ("A.US", "income_statement", "A", date(2026, 3, 31), "net_income", 400.0),
            ("A.US", "balance_sheet", "Q", date(2026, 3, 31), "total_assets", 5000.0),
        ]
    )
    half = compare_statement_values(values, FACTS, tolerance=0.005)
    assert (half.sampled, half.compared, half.matched) == (3, 3, 3)
    assert half.misses == []


def test_a_value_off_by_more_than_the_tolerance_is_a_miss():
    values = _values([("A.US", "income_statement", "Q", date(2026, 3, 28), "net_income", 90.0)])
    half = compare_statement_values(values, FACTS, tolerance=0.005)
    assert (half.compared, half.matched) == (1, 0)
    [miss] = half.misses
    assert miss["reference"] == 100.0 and miss["value"] == 90.0 and miss["reason"] == "differs"


def test_a_value_only_signed_the_other_way_matches():
    values = _values([("A.US", "cash_flow", "Q", date(2026, 3, 28), "capital_expenditure", -30.0)])
    assert compare_statement_values(values, FACTS).matched == 1


def test_a_value_the_sec_does_not_hold_is_not_compared():
    values = _values(
        [
            ("A.US", "income_statement", "Q", date(2025, 6, 28), "net_income", 1.0),
            ("B.US", "income_statement", "Q", date(2026, 3, 28), "net_income", 1.0),
        ]
    )
    half = compare_statement_values(values, FACTS)
    assert (half.sampled, half.compared, half.unknown) == (2, 0, 2)
    assert half.passed is False and half.alert is False


def test_the_gate_alerts_under_the_minimum_rate():
    half = SampleHalf("statements", sampled=100, compared=100, matched=96, min_match_rate=0.97)
    assert half.match_rate == 0.96 and half.alert is True and half.passed is False
    ok = SampleHalf("prices", sampled=300, compared=300, matched=297, min_match_rate=0.99)
    assert ok.passed is True and ok.alert is False


def _vendor() -> dict[str, pd.DataFrame]:
    days = [date(2026, 3, d) for d in (2, 3, 4, 5)]
    # a 2:1 split on 2026-03-04: raw closes halve, adjusted ones do not
    return {
        "A.US": pd.DataFrame(
            {
                "date": days,
                "close": [200.0, 202.0, 101.5, 102.0],
                "adj_close": [100.0, 101.0, 101.5, 102.0],
            }
        )
    }


def test_a_point_matches_when_both_adjusted_returns_agree():
    second = {
        "A.US": [
            SecondBar(date(2026, 3, 3), 101.0, 50.5),
            SecondBar(date(2026, 3, 4), 101.5, 50.75),
        ]
    }
    points = [PricePoint("A.US", date(2026, 3, 4), "split")]
    half = compare_price_points(points, _vendor(), second, tolerance=0.005)
    assert (half.compared, half.matched) == (1, 1)


def test_a_split_the_vendor_missed_is_a_miss():
    vendor = _vendor()
    vendor["A.US"]["adj_close"] = vendor["A.US"]["close"]  # the split never applied
    second = {
        "A.US": [
            SecondBar(date(2026, 3, 3), 101.0, 101.0),
            SecondBar(date(2026, 3, 4), 101.5, 101.5),
        ]
    }
    points = [PricePoint("A.US", date(2026, 3, 4), "split")]
    half = compare_price_points(points, vendor, second, tolerance=0.005)
    assert (half.compared, half.matched) == (1, 0)
    assert half.misses[0]["kind"] == "split"


def test_a_point_the_second_source_cannot_price_is_unknown():
    points = [
        PricePoint("A.US", date(2026, 3, 5), "close"),
        PricePoint("B.US", date(2026, 3, 5), "dividend"),
    ]
    second = {"A.US": [SecondBar(date(2026, 3, 5), 102.0, 102.0)], "B.US": RuntimeError("down")}
    half = compare_price_points(points, _vendor(), second)
    assert (half.sampled, half.compared, half.unknown) == (2, 0, 2)


# ---- stored runs and the monthly due check ---------------------------------------------


def _check(price_matched: int, statement_matched: int):
    from stonks.production.sample_check import SampleCheck

    return SampleCheck(
        "yahoo",
        SampleHalf("prices", 300, 200, price_matched, 0.99),
        SampleHalf("statements", 300, 100, statement_matched, 0.97),
    )


def test_a_run_is_stored_with_both_match_rates_and_read_back(tmp_path):
    from datetime import UTC, datetime

    from stonks.production.sample_check import latest_sample_check, record_sample_check
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        assert latest_sample_check(state) is None
        at = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
        run_id = record_sample_check(state, _check(199, 90), ran_at=at, seed=7)
        row = latest_sample_check(state)
    assert row is not None and row["id"] == run_id
    assert row["source"] == "yahoo" and row["seed"] == 7
    assert row["price_match_rate"] == 199 / 200 and row["statement_match_rate"] == 0.9
    assert row["alert"] is True
    assert row["check"]["statements"]["alert"] is True


def test_the_job_is_due_once_the_last_run_is_older_than_the_period(tmp_path):
    from datetime import UTC, datetime, timedelta

    from stonks.production.sample_check import record_sample_check, sample_check_due
    from stonks.store.state import SqliteState

    at = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        assert sample_check_due(state, now=at, every_days=28)
        record_sample_check(state, _check(200, 100), ran_at=at, seed=1)
        assert not sample_check_due(state, now=at + timedelta(days=27), every_days=28)
        assert sample_check_due(state, now=at + timedelta(days=28), every_days=28)
