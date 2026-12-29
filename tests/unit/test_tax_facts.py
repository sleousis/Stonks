"""What decides a market tax is read from the lake (REQ-LAB-DATA-21)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.backtest.tax_facts import with_tax_facts

COSTS = CostModelSettings.realistic()
START, END = date(2026, 1, 1), date(2026, 6, 30)
ISINS = {
    "GB": "GB00BH4HKS39",
    "FR": "FR0000121014",
    "IT": "IT0003132476",
    "IE": "IE00BYTBXV33",
    "US": "US0378331005",
}


def _add(lake, ticker: str, **values: Any) -> None:
    row = {"id": ticker, "asset_class": "equity", "security_type": "common_stock", **values}
    marks = ", ".join("?" for _ in row)
    lake.con.execute(
        f"INSERT INTO instruments ({', '.join(row)}) VALUES ({marks})", list(row.values())
    )


def _shares(lake, ticker: str, day: date, shares: float) -> None:
    lake.con.execute(
        "INSERT INTO shares_outstanding (ticker, date, shares) VALUES (?, ?, ?)",
        [ticker, day, shares],
    )


def _close(lake, ticker: str, day: date, close: float) -> None:
    lake.con.execute(
        "INSERT INTO bars (ticker, timestamp, interval, open, high, low, close, adj_close, volume)"
        " VALUES (?, ?, '1d', ?, ?, ?, ?, ?, 1)",
        [ticker, day, close, close, close, close, close],
    )


def _facts(lake, *tickers: str, start: date = START, end: date = END):
    return with_tax_facts(COSTS, lake, tickers, start=start, end=end).market_taxes.facts


def test_the_isin_names_the_company_country(lake):
    _add(lake, "VOD.LSE", isin=ISINS["GB"], ipo_date=date(1988, 10, 26))
    _add(lake, "AAPL.US", isin=ISINS["US"])
    facts = _facts(lake, "VOD.LSE", "AAPL.US")
    assert set(facts) == {"VOD.LSE"}  # an untaxed country needs no entry
    assert facts["VOD.LSE"].company_country == "GB"
    assert facts["VOD.LSE"].listed_on == date(1988, 10, 26)


def test_a_receipt_follows_the_company_address_not_the_bank(lake):
    _add(lake, "SNY.US", isin=ISINS["US"], security_type="adr", address_country="France")
    assert _facts(lake, "SNY.US")["SNY.US"].company_country == "FR"


def test_a_name_on_a_taxed_market_with_no_country_is_a_gap(lake):
    _add(lake, "X.LSE")
    costs = with_tax_facts(COSTS, lake, ["X.LSE", "Y.PA", "Z.US"], start=START, end=END)
    assert set(costs.market_taxes.facts) == {"X.LSE", "Y.PA"}
    assert costs.market_taxes.gap("X.LSE", "buy", START) == "company_unknown"


def test_a_coin_is_never_taxed(lake):
    _add(lake, "BTC.PA", asset_class="crypto", security_type=None)
    assert _facts(lake, "BTC.PA") == {}


def test_the_french_value_is_taken_on_the_first_of_december(lake):
    _add(lake, "S.PA", isin=ISINS["FR"], currency="EUR")
    _shares(lake, "S.PA", date(2025, 6, 30), 1e7)
    _shares(lake, "S.PA", date(2025, 12, 31), 9e9)  # known only after the day
    _close(lake, "S.PA", date(2025, 11, 28), 200.0)
    _close(lake, "S.PA", date(2025, 12, 1), 90.0)
    _close(lake, "S.PA", date(2025, 12, 2), 500.0)
    assert _facts(lake, "S.PA")["S.PA"].values_eur == {2026: pytest.approx(9e8)}


def test_the_italian_value_is_the_november_average(lake):
    _add(lake, "S.MI", isin=ISINS["IT"], currency="EUR")
    _shares(lake, "S.MI", date(2025, 6, 30), 1e7)
    _close(lake, "S.MI", date(2025, 11, 3), 40.0)
    _close(lake, "S.MI", date(2025, 11, 4), 60.0)
    _close(lake, "S.MI", date(2025, 12, 1), 900.0)
    assert _facts(lake, "S.MI")["S.MI"].values_eur == {2026: pytest.approx(5e8)}


def test_each_year_of_the_window_gets_its_own_value(lake):
    _add(lake, "S.PA", isin=ISINS["FR"], currency="EUR")
    _shares(lake, "S.PA", date(2020, 6, 30), 1e7)
    for year in (2023, 2024, 2025):
        _close(lake, "S.PA", date(year, 12, 1), float(year))
    values = _facts(lake, "S.PA", start=date(2025, 3, 1), end=date(2026, 3, 1))["S.PA"].values_eur
    assert set(values) == {2025, 2026}


def test_a_price_in_another_currency_gives_no_value(lake):
    _add(lake, "S.LSE", isin=ISINS["FR"], currency="GBX")
    _shares(lake, "S.LSE", date(2025, 6, 30), 1e7)
    _close(lake, "S.LSE", date(2025, 12, 1), 10.0)
    assert _facts(lake, "S.LSE")["S.LSE"].values_eur == {}


def test_facts_already_there_are_kept(lake):
    _add(lake, "VOD.LSE", isin=ISINS["GB"])
    once = with_tax_facts(COSTS, lake, ["VOD.LSE"], end=END)
    lake.con.execute("UPDATE instruments SET isin = NULL")
    again = with_tax_facts(once, lake, ["VOD.LSE"], end=END)
    assert again == once


def test_names_with_no_tax_leave_the_costs_as_they_are(lake):
    _add(lake, "AAPL.US", isin=ISINS["US"])
    assert with_tax_facts(COSTS, lake, ["AAPL.US"], start=START, end=END) is COSTS


def test_off_means_the_lake_is_not_asked():
    class Closed:
        def sql(self, *_args):
            raise AssertionError("asked")

    off = COSTS.model_copy(update={"market_taxes": MarketTaxSettings()})
    assert with_tax_facts(off, Closed(), ["VOD.LSE"]) is off


def test_a_lake_that_cannot_answer_never_stops_a_run():
    class Broken:
        def sql(self, *_args):
            raise RuntimeError("no such table")

    costs = with_tax_facts(COSTS, Broken(), ["VOD.LSE", "AAPL.US"], end=END)
    assert costs.market_taxes.gap("VOD.LSE", "buy") == "company_unknown"
    assert "AAPL.US" not in costs.market_taxes.facts
    assert with_tax_facts(COSTS, None, ["VOD.LSE"], end=END) is COSTS
