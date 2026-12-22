"""A London book in pounds (review finding 26 and 27): Stonks fills are in
the major unit, the lake quotes London closes in pence. Tax files, the
journal and TCA label the money in pounds and mark it at closes in pounds,
so no gain shrinks 100 times."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import DEFAULT_PORTFOLIO_ID, Scope
from stonks.app.context import AppContext
from stonks.app.journal import JournalService, TradeFilter
from stonks.app.tax import TaxService
from stonks.app.tca import TcaService
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

NOW = datetime(2026, 3, 31, tzinfo=UTC)
OPERATOR = Scope.service("cli")


def _rows(text: str) -> list[dict[str, str]]:
    return list(
        csv.DictReader(line for line in io.StringIO(text) if not line.startswith(("#", '"#')))
    )


def _fill(state, cid: str, side: str, qty: float, price: float, ts: str) -> None:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin) VALUES (?, 'FLAT.US', ?, ?, 'market', 'filled', ?, ?,"
        " ?, 'manual')",
        [cid, side, qty, ts, ts, DEFAULT_PORTFOLIO_ID],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES (?, 'FLAT.US', ?, ?, 0, ?, ?)",
        [cid, qty, price, ts, DEFAULT_PORTFOLIO_ID],
    )


@pytest.fixture
def london(settings, seeded):
    """FLAT.US closes at 50 every day, now read as 50 pence. A GBP book
    buys 1,000 at 0.40 GBP and sells 400 at 0.55 GBP: a 60 GBP gain, and
    600 shares worth 300 GBP left."""
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id IN ('FLAT.US', 'UP.US')")
    finally:
        lake.close()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE portfolios SET base_currency = 'GBP' WHERE id = ?", [DEFAULT_PORTFOLIO_ID]
        )
        _fill(state, "gb1", "buy", 1000, 0.40, "2026-03-23T15:00:00")
        _fill(state, "gb2", "sell", 400, 0.55, "2026-03-24T15:00:00")
    return seeded


def test_tax_gains_are_in_pounds(settings, london):
    tax = TaxService(AppContext(settings))
    [gain] = [
        r for r in _rows(tax.gains_csv(DEFAULT_PORTFOLIO_ID, 2026)) if r["ticker"] == "FLAT.US"
    ]
    assert gain["currency"] == "GBP"
    assert float(gain["gain"]) == pytest.approx(60.0)
    assert float(gain["gain_base"]) == pytest.approx(60.0)


def test_tax_open_lots_mark_at_the_close_in_pounds(settings, london):
    tax = TaxService(AppContext(settings))
    rows = _rows(tax.open_lots_csv(DEFAULT_PORTFOLIO_ID, date(2026, 3, 31)))
    [lot] = [r for r in rows if r["ticker"] == "FLAT.US"]
    assert lot["currency"] == "GBP"
    assert float(lot["price"]) == pytest.approx(0.50)
    assert float(lot["market_value"]) == pytest.approx(300.0)
    assert float(lot["unrealized_gain_base"]) == pytest.approx(60.0)


def test_tax_preview_prices_at_the_close_in_pounds(settings, london):
    tax = TaxService(AppContext(settings))
    view = tax.preview(DEFAULT_PORTFOLIO_ID, ticker="FLAT.US", side="sell", quantity=100, now=NOW)
    assert view.currency == "GBP"
    assert view.price == pytest.approx(0.50)
    assert view.realized_gain == pytest.approx(10.0)


def test_journal_money_and_marks_are_in_pounds(settings, london):
    service = JournalService(AppContext(settings), now=NOW)
    legs = service.trades(DEFAULT_PORTFOLIO_ID, TradeFilter(sleeve="manual")).items
    closed = next(t for t in legs if not t.is_open)
    still = next(t for t in legs if t.is_open)
    assert closed.currency == "GBP"
    assert closed.pnl == pytest.approx(60.0)
    assert closed.pnl_base == pytest.approx(60.0)
    assert still.exit_price == pytest.approx(0.50)
    # the bars hold steady at 50p: the excursion is a small move, not 100 times it
    assert still.mfe_pct is not None and abs(still.mfe_pct) < 100.0


def test_tca_money_in_base_stays_in_pounds(settings, london, services):
    tca = TcaService(services.context)
    view = tca.summary(DEFAULT_PORTFOLIO_ID)
    assert view.base_currency == "GBP" and view.fx_missing == []
    group, money = view.groups[0], view.groups_base[0]
    assert money.filled_notional == pytest.approx(group.filled_notional)
