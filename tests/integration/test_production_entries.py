"""What a production book paid for its positions, read from the ledger and
the lake (REQ-FLOW-BLOCK-18)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID as PF
from stonks.core.entries import PositionEntry
from stonks.core.types import Fill, Order
from stonks.production.entries import (
    as_entry_fill,
    book_entries,
    ledger_entry_fills,
    unknown_entries,
)
from stonks.production.tick import _record_fill, _record_order
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.unit.engine.engine_fixtures import add_portfolio

DAYS = [date(2026, 3, d) for d in (2, 3, 4, 5, 6)]
SPLIT = date(2026, 3, 5)


@pytest.fixture
def lake(tmp_path) -> Iterator[DuckDBLake]:
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    for ticker in ("A.US", "L.LSE"):
        frame = pd.DataFrame({"ticker": ticker, "date": DAYS, "close": 100.0, "volume": 1.0})
        for col in ("open", "high", "low", "adj_close"):
            frame[col] = frame["close"]
        lake.upsert_prices(frame)
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency)"
        " VALUES ('A.US', 'equity', 'USD'), ('L.LSE', 'equity', 'GBX')"
    )
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": "A.US", "date": SPLIT, "ratio": 4.0}]))
    yield lake
    lake.close()


def _fill(
    state: SqliteState,
    quantity: float,
    price: float,
    at: datetime,
    *,
    ticker: str = "A.US",
    portfolio_id: str = PF,
    origin: str = "strategy",
) -> Fill:
    side = "buy" if quantity > 0 else "sell"
    order = Order(f"{portfolio_id}:{at.isoformat()}:{ticker}:{side}", ticker, side, abs(quantity))
    _record_order(state, order, status="filled", portfolio_id=portfolio_id)
    state.execute("UPDATE orders SET origin = ? WHERE client_id = ?", [origin, order.client_id])
    fill = Fill(order.client_id, ticker, abs(quantity), price, 1.0, at, side)
    _record_fill(state, fill, portfolio_id=portfolio_id)
    return fill


def test_each_book_reads_its_own_fills(state, lake) -> None:
    add_portfolio(state, "pf_other")
    _fill(state, 10, 120.0, datetime(2026, 3, 2))
    _fill(state, 10, 90.0, datetime(2026, 3, 3), portfolio_id="pf_other")
    got = {
        pid: book_entries(lake, ledger_entry_fills(state, pid), {"A.US": 10.0}, DAYS[2])["A.US"]
        for pid in (PF, "pf_other")
    }
    assert got == {
        PF: PositionEntry(120.0, datetime(2026, 3, 2)),
        "pf_other": PositionEntry(90.0, datetime(2026, 3, 3)),
    }


def test_the_clock_of_a_broker_fill_is_utc_whatever_its_text(state, lake) -> None:
    """Booked in another order than they traded, one stamp with a zone."""
    _fill(state, 10, 80.0, datetime(2026, 3, 3, 15, tzinfo=UTC))
    _fill(state, -10, 95.0, datetime(2026, 3, 3, 14))
    _fill(state, 10, 100.0, datetime(2026, 3, 2, 14, tzinfo=UTC))
    entry = book_entries(lake, ledger_entry_fills(state, PF), {"A.US": 10.0}, DAYS[1])["A.US"]
    assert entry == PositionEntry(80.0, datetime(2026, 3, 3, 15))


def test_shares_a_person_bought_are_left_out(state, lake) -> None:
    _fill(state, 10, 100.0, datetime(2026, 3, 2))
    _fill(state, 5, 40.0, datetime(2026, 3, 3), origin="manual")
    entry = book_entries(lake, ledger_entry_fills(state, PF), {"A.US": 10.0}, DAYS[2])["A.US"]
    assert entry.price == 100.0


def test_a_split_counts_once_the_price_shows_it(state, lake) -> None:
    """A split whose first bar is not stored yet: the price is still in the
    old shares, so what was paid stays in them too."""
    _fill(state, 10, 100.0, datetime(2026, 3, 2))
    fills = ledger_entry_fills(state, PF)

    def paid(as_of: date, **kw) -> float | None:
        return book_entries(lake, fills, {"A.US": 10.0}, as_of, **kw)["A.US"].price

    assert paid(date(2026, 3, 4)) == 100.0
    assert paid(SPLIT) == 25.0
    assert paid(SPLIT, bar_dates={"A.US": date(2026, 3, 4)}) == 100.0


def test_a_pence_quote_carries_its_unit(state, lake) -> None:
    _fill(state, 10, 1.1, datetime(2026, 3, 2), ticker="L.LSE")
    entry = book_entries(lake, ledger_entry_fills(state, PF), {"L.LSE": 10.0}, DAYS[2])["L.LSE"]
    assert (entry.price, entry.unit) == (1.1, 0.01)


def test_a_position_without_a_fill_is_named(state, lake) -> None:
    _fill(state, 10, 100.0, datetime(2026, 3, 2))
    entries = book_entries(
        lake, ledger_entry_fills(state, PF), {"A.US": 10.0, "L.LSE": 3.0}, DAYS[2]
    )
    assert unknown_entries(entries) == ["L.LSE"]
    assert entries["L.LSE"] == PositionEntry(unit=0.01)


def test_a_fill_of_this_run_counts_before_it_is_booked(state, lake) -> None:
    booked = _fill(state, 10, 100.0, datetime(2026, 3, 2))
    just_now = replace(booked, order_client_id="new", price=80.0, filled_at=datetime(2026, 3, 3))
    fills = [*ledger_entry_fills(state, PF), as_entry_fill(just_now)]
    assert book_entries(lake, fills, {"A.US": 20.0}, DAYS[1])["A.US"].price == 90.0


def test_no_position_reads_nothing() -> None:
    assert book_entries(None, [], {"A.US": 0.0}, DAYS[0]) == {}
