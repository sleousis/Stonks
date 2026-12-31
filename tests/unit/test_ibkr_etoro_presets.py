"""IBKR Activity Statement and eToro account statement presets
(REQ-BOOKS-IMP-12). The fixtures under tests/fixtures/ibkr_activity and
tests/fixtures/etoro are made up: public listings, invented amounts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import pytest

from stonks.connections.statement_csv import StatementError, read_headers
from stonks.connections.statement_presets import registry
from stonks.connections.statement_presets.base import Listing

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
APPLE, ASML = "US0378331005", "NL0010273215"


class FakeResolver:
    known = {APPLE: "AAPL.US", ASML: "ASML.AS"}

    def __init__(self) -> None:
        self.asked: list[Listing] = []

    def resolve(self, listings: Sequence[Listing]) -> Mapping[Listing, str | None]:
        self.asked.extend(listings)
        return {li: self.known.get(li.isin) for li in listings}


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _parse(name: str, resolver=None):
    text = _text(name)
    found = registry.detect(read_headers(text, sniff=True))
    assert found is not None, name
    return found[0].parse(text, resolver or FakeResolver())


@pytest.mark.parametrize(
    ("name", "preset_id"),
    [
        ("ibkr_activity/activity_statement.csv", "ibkr_activity"),
        ("etoro/account_activity.csv", "etoro_account_activity"),
    ],
)
def test_each_export_is_found_from_its_headers(name, preset_id):
    found = registry.detect(read_headers(_text(name), sniff=True))
    assert found is not None and found[0].id == preset_id


def test_ibkr_trades_cash_and_dividends_become_activities():
    out = _parse("ibkr_activity/activity_statement.csv")
    assert out.kind == "activities"
    acts = [r.activity for r in out.rows if r.activity is not None]
    trades = [a for a in acts if a.kind == "trade"]
    assert [(a.ticker, a.quantity, a.price) for a in trades] == [
        ("AAPL.US", 10, 180.5),
        ("AAPL.US", -4, 200.0),
        ("ASML.AS", 2, 650.2),
    ]
    buy = trades[0]
    assert buy.raw_symbol == APPLE and buy.currency == "USD"
    assert buy.trade_date == date(2025, 1, 2)
    assert buy.fee == pytest.approx(1.0) and buy.amount == pytest.approx(-1806.0)
    by_kind = {a.kind: a for a in acts if a.kind != "trade"}
    assert by_kind["deposit"].amount == 5000.0 and by_kind["deposit"].currency == "EUR"
    assert by_kind["withdrawal"].amount == -200.0
    assert by_kind["interest"].amount == pytest.approx(0.42)
    assert by_kind["fee"].amount == pytest.approx(-1.5)
    dividends = [a for a in acts if a.kind == "dividend"]
    assert sorted(a.amount for a in dividends) == [-0.38, 2.5]
    assert {a.ticker for a in dividends} == {"AAPL.US"}
    # forex conversions, subtotals and totals are not activities
    skipped = [r.skipped for r in out.rows if r.activity is None]
    assert any("forex" in (s or "") for s in skipped)
    assert all(a.provider_activity_id.startswith("ibkr:") for a in acts)


@pytest.mark.parametrize(
    ("exchange", "suffix"),
    [
        ("LSEETF", "LSE"),
        ("IBIS2", "XETRA"),
        ("TSE", "TO"),
        ("ENEXT.BE", "BR"),
        ("FWB", "F"),
        ("NYSEARCA", "US"),
        ("PINK", "US"),
        ("TSEJ", None),
        ("", None),
    ],
)
def test_ibkr_statements_know_the_listings_the_sync_knows(exchange, suffix):
    text = (
        "Statement,Header,Field Name,Field Value\n"
        "Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,"
        "T. Price,Proceeds,Comm/Fee\n"
        'Trades,Data,Order,Stocks,EUR,FUND,"2025-01-02, 10:30:00",10,80,-800,-1\n'
        "Financial Instrument Information,Header,Asset Category,Symbol,Description,Security ID,"
        "Listing Exch\n"
        f"Financial Instrument Information,Data,Stocks,FUND,A FUND,IE00B5BMR087,{exchange}\n"
    )
    resolver = FakeResolver()
    registry.preset("ibkr_activity").parse(text, resolver)
    assert resolver.asked == [Listing("IE00B5BMR087", suffix, "EUR")]


_TRADES = (
    "Statement,Header,Field Name,Field Value\n"
    "Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,"
    "T. Price,Proceeds,Comm/Fee\n"
)
_ORDER = 'Trades,Data,Order,Stocks,USD,AAPL,"2025-01-02, 10:30:00",200,180,-36000,-1\n'
_EXECUTION = 'Trades,Data,Trade,Stocks,USD,AAPL,"2025-01-02, 10:30:00",100,180,-18000,-0.5\n'


@pytest.mark.parametrize(
    ("lines", "quantities"),
    [(_ORDER + _EXECUTION * 2, [200.0]), (_EXECUTION * 2, [100.0, 100.0])],
    ids=["an order with its executions", "executions only"],
)
def test_an_ibkr_order_and_its_executions_come_in_once(lines, quantities):
    out = registry.preset("ibkr_activity").parse(_TRADES + lines, FakeResolver())
    assert [r.activity.quantity for r in out.rows if r.activity] == quantities


def test_ibkr_ids_are_stable_and_match_the_sync_key():
    first = [r.activity.provider_activity_id for r in _parse(
        "ibkr_activity/activity_statement.csv").rows if r.activity]  # fmt: skip
    again = [r.activity.provider_activity_id for r in _parse(
        "ibkr_activity/activity_statement.csv").rows if r.activity]  # fmt: skip
    assert first == again and len(set(first)) == len(first)


def test_an_ibkr_file_that_is_not_an_activity_statement_is_refused():
    preset = registry.preset("ibkr_activity")
    with pytest.raises(StatementError):
        preset.parse("Statement,Header,Field Name,Field Value\n", FakeResolver())


def test_etoro_account_activity_becomes_activities_in_usd():
    out = _parse("etoro/account_activity.csv")
    acts = [r.activity for r in out.rows if r.activity is not None]
    kinds = [a.kind for a in acts]
    assert kinds == ["deposit", "trade", "dividend", "trade", "fee", "withdrawal", "fee"]
    buy, sell = (a for a in acts if a.kind == "trade")
    assert buy.raw_symbol == "AAPL" and buy.quantity == 10 and buy.price == pytest.approx(180.5)
    assert buy.amount == pytest.approx(-1805.0) and buy.currency == "USD"
    assert buy.trade_date == date(2025, 1, 3)
    assert sell.quantity == -4 and sell.price == pytest.approx(200.0)
    assert sell.amount == pytest.approx(800.0)
    dividend = next(a for a in acts if a.kind == "dividend")
    assert dividend.amount == pytest.approx(2.13)
    assert all(a.currency == "USD" for a in acts)
    assert all(a.provider_activity_id.startswith("etoro:") for a in acts)
    assert out.notes  # the file's limits are said
