"""Money in the major unit (fx.units.money_units): one read of each
instrument's currency, pence turned into pounds, options in their
underlying's currency."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from stonks.fx.units import MoneyUnits, major_unit, money_units


class _Lake:
    """Answers the one instruments query the helper makes."""

    def __init__(self, currencies: dict[str, str | None]) -> None:
        self.currencies = currencies
        self.calls: list[list[str]] = []

    def sql(self, query: str, params: list[Any]) -> pd.DataFrame:
        wanted = list(params[0])
        self.calls.append(wanted)
        rows = [
            {"id": t, "currency": c}
            for t, c in self.currencies.items()
            if t in wanted and c is not None
        ]
        return pd.DataFrame(rows, columns=["id", "currency"])


def test_pence_are_pounds_and_a_major_unit_stays() -> None:
    lake = _Lake({"VOD.LSE": "GBX", "SHEL.LSE": "GBp", "AAPL.US": "usd", "NONE.US": None})
    units = money_units(lake, ["VOD.LSE", "SHEL.LSE", "AAPL.US", "NONE.US"])
    assert units.currency("VOD.LSE") == "GBP"
    assert units.currency("SHEL.LSE") == "GBP"
    assert units.currency("AAPL.US") == "USD"
    assert units.currency("NONE.US") is None
    assert units.currency("NONE.US", "EUR") == "EUR"
    assert units.scale("VOD.LSE") == pytest.approx(0.01)
    assert units.scale("AAPL.US") == 1.0
    assert units.price("VOD.LSE", 250.0) == pytest.approx(2.5)
    assert units.price("AAPL.US", 250.0) == 250.0
    assert len(lake.calls) == 1


def test_an_option_takes_its_underlyings_currency_and_is_not_rescaled() -> None:
    lake = _Lake({"VOD.LSE": "GBX"})
    call = "VOD.LSE:2027-01-15:C:100"
    other = "ZZZ.US:2027-01-15:P:10"
    units = money_units(lake, [call, other])
    assert units.currency(call) == "GBP"
    assert units.currency(other) == "USD"  # the contract's own, no underlying known
    assert units.scale(call) == 1.0
    assert lake.calls == [["VOD.LSE", "ZZZ.US"]]


def test_bars_in_major_scales_only_minor_quoted_prices() -> None:
    units = MoneyUnits(currencies={"VOD.LSE": "GBP", "AAPL.US": "USD"}, scales={"VOD.LSE": 0.01})
    frame = pd.DataFrame(
        {
            "ticker": ["VOD.LSE", "AAPL.US"],
            "open": [100.0, 10.0],
            "high": [110.0, 11.0],
            "low": [90.0, 9.0],
            "close": [105.0, 10.5],
            "adj_close": [105.0, 10.5],
            "volume": [1000, 2000],
        }
    )
    out = units.bars_in_major(frame)
    assert out["close"].tolist() == pytest.approx([1.05, 10.5])
    assert out["high"].tolist() == pytest.approx([1.10, 11.0])
    assert out["volume"].tolist() == [1000, 2000]
    assert frame["close"].tolist() == [105.0, 10.5]  # the input is left as it was
    one = units.bars_in_major(frame.iloc[[0]].drop(columns="ticker"), ticker="VOD.LSE")
    assert one["low"].tolist() == pytest.approx([0.9])


def test_no_lake_or_no_tickers_reads_nothing() -> None:
    assert money_units(None, ["A.US"]).currency("A.US") is None
    lake = _Lake({})
    assert money_units(lake, []).scales == {}
    assert lake.calls == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("GBX", ("GBP", 0.01)),
        ("GBp", ("GBP", 0.01)),
        ("gbp", ("GBP", 1.0)),
        (" EUR ", ("EUR", 1.0)),
        ("ZAC", ("ZAR", 0.01)),
        ("", (None, 1.0)),
        (None, (None, 1.0)),
    ],
)
def test_major_unit_names_the_iso_code_and_the_factor(code, expected) -> None:
    assert major_unit(code) == expected
