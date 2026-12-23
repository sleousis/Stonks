"""A holdings export, then a sale of those shares (review finding 30).

The export says 100 shares of FLAT.US were held on 2026-01-02 and no
imported trade bought them. Selling 100 later closes them: tax reports the
disposal with an unknown cost, and the journal shows a closed trade opened
at the export's price, never a 100 share short."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import DEFAULT_OWNER_ID
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.journal import JournalService
from stonks.app.pnl_agreement import PnlAgreementService
from stonks.app.tax import TaxService
from stonks.journal.ledger_cache import LEDGERS
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.tax.export import COST_UNKNOWN

PF = "pf_baseline"
NOW = datetime(2026, 3, 31, tzinfo=UTC)


def _rows(text: str) -> list[dict[str, str]]:
    return list(
        csv.DictReader(line for line in io.StringIO(text) if not line.startswith(("#", '"#')))
    )


def _activity(state, aid: int, qty: float, price: float, day: str) -> None:
    state.execute(
        "INSERT INTO broker_activities (id, connection_id, portfolio_id, external_account_id,"
        " provider_activity_id, kind, ticker, raw_symbol, quantity, price, amount, fee,"
        " currency, trade_date, synced_at, import_id) VALUES (?, 'con_csv_b', ?, 'csv', ?,"
        " 'trade', 'FLAT.US', 'US0000000001', ?, ?, ?, 0, 'EUR', ?, '2026-03-01', 'imp_t')",
        [aid, PF, f"x{aid}", qty, price, -qty * price, day],
    )


@pytest.fixture
def baseline(settings, seeded):
    LEDGERS.clear()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_csv_b', ?, 'csv', 'active', '2026-01-01', '2026-01-01')",
            [DEFAULT_OWNER_ID],
        )
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES (?, ?, 'Baseline', 'broker', 'EUR', '2026-01-01')",
            [PF, DEFAULT_OWNER_ID],
        )
        for imp, kind, as_of in (
            ("imp_h", "holdings", "2026-01-02"),
            ("imp_t", "activities", None),
        ):
            state.execute(
                "INSERT INTO statement_imports (id, user_id, portfolio_id, connection_id,"
                " mapping_json, rows_total, rows_added, rows_duplicate, rows_skipped,"
                " created_at, kind, as_of) VALUES (?, ?, ?, 'con_csv_b', '{}', 1, 1, 0, 0,"
                " '2026-03-01', ?, ?)",
                [imp, DEFAULT_OWNER_ID, PF, kind, as_of],
            )
        state.execute(
            "INSERT INTO statement_import_holdings (import_id, row_id, raw_symbol, ticker,"
            " quantity, price, market_value, currency, is_cash) VALUES"
            " ('imp_h', 'r1', 'US0000000001', 'FLAT.US', 100, 40, 4000, 'EUR', 0),"
            " ('imp_h', 'r2', 'CASH:EUR', NULL, 500, NULL, 500, 'EUR', 1)"
        )
        _activity(state, 9001, -100, 55.0, "2026-02-02")
    return seeded


def test_tax_closes_the_baseline_at_an_unknown_cost(settings, baseline):
    tax = TaxService(AppContext(settings))
    [gain] = _rows(tax.gains_csv(PF, 2026))
    assert gain["lot_kind"] == "long" and gain["quantity"] == "100"
    assert gain["proceeds"] == "5500.00"
    assert (gain["cost_basis"], gain["gain"]) == ("", "")
    assert gain["gap"] == COST_UNKNOWN
    assert _rows(tax.open_lots_csv(PF, date(2026, 3, 31))) == []  # no short is left open
    year = tax.year(PF, 2026)
    assert year.cost_unknown == 1 and year.disposals == 0 and year.estimated_tax == 0.0


def test_the_agreement_check_leaves_shares_of_unknown_cost_out(settings, baseline):
    """The journal counts them from the export's price and tax counts nothing,
    so the nightly check compares neither (REQ-BOOKS-PNL-16)."""
    with SqliteState(settings.state.path) as state:
        _activity(state, 9002, 10, 50.0, "2026-02-10")
        _activity(state, 9003, -10, 52.0, "2026-02-20")
    books = PnlAgreementService(AppContext(settings)).check_all(date(2026, 3, 31))
    [found] = [b for b in books if b.portfolio_id == PF]
    assert found.result.agrees, found.detail()
    assert found.result.journal == {"EUR": 20.0}  # the known 10 shares only


def test_the_baseline_is_held_until_it_is_sold(settings, baseline):
    tax = TaxService(AppContext(settings))
    [lot] = _rows(tax.open_lots_csv(PF, date(2026, 1, 31)))
    assert lot["lot_kind"] == "long" and lot["quantity"] == "100"
    assert lot["acquired"] == "2026-01-02" and lot["gap"] == COST_UNKNOWN
    with pytest.raises(ValidationError, match="unknown"):
        tax.preview(
            PF,
            ticker="FLAT.US",
            side="sell",
            quantity=10,
            price=50.0,
            now=datetime(2026, 1, 20, tzinfo=UTC),
        )


def test_trades_that_explain_the_export_add_no_opening_lot(settings, baseline):
    with SqliteState(settings.state.path) as state:
        _activity(state, 9000, 100, 30.0, "2025-12-01")
    tax = TaxService(AppContext(settings))
    [gain] = _rows(tax.gains_csv(PF, 2026))
    assert gain["cost_basis"] == "3000.00" and gain["gain"] == "2500.00"
    assert gain["gap"] == ""


def test_the_nightly_check_leaves_an_unknown_cost_out(settings, baseline):
    """REQ-BOOKS-PNL-16: tax has no gain on the export's shares and the
    journal counts from the export's price, which is no error to report. The
    trades with a known cost are still compared."""
    with SqliteState(settings.state.path) as state:
        _activity(state, 9002, 10, 50.0, "2026-02-10")
        _activity(state, 9003, -10, 60.0, "2026-02-20")
    service = PnlAgreementService(AppContext(settings))
    got = service.check(PF, date(2026, 1, 1), date(2026, 3, 31), "EUR")
    assert got.result.agrees, got.detail()
    assert got.result.journal == got.result.tax == {"EUR": 100.0}
    assert got.result.base == {"journal": 100.0, "tax": 100.0, "report": 100.0}


def test_the_journal_closes_a_trade_opened_by_the_export(settings, baseline):
    journal = JournalService(AppContext(settings), now=NOW)
    legs = journal.trades(PF).items
    assert [(t.side, t.is_open) for t in legs] == [("long", False)]
    [leg] = legs
    assert leg.quantity == pytest.approx(100)
    assert leg.entry_price == pytest.approx(40.0) and leg.exit_price == pytest.approx(55.0)
    assert leg.source == "import"
    assert leg.pnl == pytest.approx(1500.0)


def test_undoing_the_export_drops_the_opening(settings, baseline):
    journal = JournalService(AppContext(settings), now=NOW)
    assert len(journal.trades(PF).items) == 1
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE statement_imports SET undone_at = '2026-03-02' WHERE id = 'imp_h'")
    # the cached ledger notices the undo: the sale is a short again
    assert [(t.side, t.is_open) for t in journal.trades(PF).items] == [("short", True)]


def _in_dollars(settings) -> None:
    """A DEGIRO export prices a US share in dollars, its trades in euros."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE statement_import_holdings SET currency = 'USD' WHERE raw_symbol LIKE 'US%'"
        )
    LEDGERS.clear()


def test_the_export_price_meets_the_trades_in_their_currency(settings, baseline):
    _in_dollars(settings)
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.con.execute("INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-01-02', 1.25, 'test')")
    finally:
        lake.close()
    [leg] = JournalService(AppContext(settings), now=NOW).trades(PF).items
    # 40 USD is 32 EUR on the export's day
    assert (leg.currency, leg.entry_price) == ("EUR", pytest.approx(32.0))
    assert leg.pnl == pytest.approx(2300.0)


def test_with_no_rate_the_first_sale_counts_no_profit(settings, baseline):
    """Never a P&L of euros less dollars."""
    _in_dollars(settings)
    [leg] = JournalService(AppContext(settings), now=NOW).trades(PF).items
    assert (leg.currency, leg.entry_price) == ("EUR", pytest.approx(55.0))
    assert leg.pnl == pytest.approx(0.0)


def test_shares_sold_before_the_export_are_a_disposal_of_that_day(settings, baseline):
    """The trades begin with a sale of shares bought long before, in the
    year before the export: the disposal stays in the sale's year."""
    with SqliteState(settings.state.path) as state:
        _activity(state, 9000, -50, 35.0, "2025-12-10")
    tax = TaxService(AppContext(settings))
    [before] = _rows(tax.gains_csv(PF, 2025))
    assert (before["lot_kind"], before["quantity"]) == ("long", "50")
    assert before["proceeds"] == "1750.00" and before["gap"] == COST_UNKNOWN
    [after] = _rows(tax.gains_csv(PF, 2026))
    assert (after["lot_kind"], after["quantity"]) == ("long", "100")
    legs = JournalService(AppContext(settings), now=NOW).trades(PF).items
    assert sorted((t.side, t.is_open, t.quantity) for t in legs) == [
        ("long", False, pytest.approx(50)),
        ("long", False, pytest.approx(100)),
    ]
