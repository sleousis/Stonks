"""The latest close of a holding (``fx.units.latest_marks``): one read, in
the major unit, dated by the close it holds."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.fx.units import Mark, MoneyUnits, latest_marks

D1, D2, D3 = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)


@pytest.fixture
def quoted(lake):
    for ticker, currency in (("VOD.LSE", "GBX"), ("AAPL.US", "USD"), ("NEW.US", None)):
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, currency) VALUES (?, 'equity', ?)",
            [ticker, currency],
        )
    closes = [
        ("VOD.LSE", D1, 80.0),
        ("VOD.LSE", D2, 90.0),
        ("VOD.LSE", D3, None),  # a bar with no close
        ("AAPL.US", D1, 200.0),
        ("AAPL.US", D3, 210.0),
        ("NEW.US", D2, 5.0),
        ("EMPTY.US", D3, None),
    ]
    for ticker, day, close in closes:
        lake.con.execute(
            "INSERT INTO bars (ticker, timestamp, interval, close) VALUES (?, ?, '1d', ?)",
            [ticker, datetime.combine(day, datetime.min.time()), close],
        )
    return lake


def test_a_mark_is_in_the_major_unit_and_dated_by_its_own_close(quoted):
    assert latest_marks(quoted, ["VOD.LSE", "AAPL.US", "NEW.US", "EMPTY.US", "GONE.US"]) == {
        "VOD.LSE": Mark(pytest.approx(0.9), D2, "GBP"),
        "AAPL.US": Mark(210.0, D3, "USD"),
        "NEW.US": Mark(5.0, D2, None),
    }


def test_a_mark_of_a_past_day_reads_nothing_later(quoted):
    found = latest_marks(quoted, ["VOD.LSE", "AAPL.US"], D2)
    assert {t: (m.price, m.day) for t, m in found.items()} == {
        "VOD.LSE": (pytest.approx(0.9), D2),
        "AAPL.US": (200.0, D1),
    }


def test_units_the_caller_has_are_used_as_given(quoted):
    assert latest_marks(quoted, ["VOD.LSE"], units=MoneyUnits())["VOD.LSE"].price == 90.0


def test_no_tickers_read_nothing():
    assert latest_marks(None, []) == {}
