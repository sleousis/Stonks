"""The amounts of a portfolio's own history name the currency they are in
(REQ-API-CORE-14). A simulated book settles each fill in the instrument's
currency, so once it traded a foreign one its amounts are in no single
currency, and the answer says so with null instead of guessing."""

from __future__ import annotations

import pytest

from stonks.app.journal import JournalService
from stonks.app.leaderboard import LeaderboardService
from stonks.app.price_currency import book_currency
from stonks.app.risk_monitor import RiskMonitorService
from stonks.app.tca import TcaService
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

BOOK = "pf_default"


def _quote_in(settings, ticker: str, currency: str | None) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE instruments SET currency = ? WHERE id = ?", [currency, ticker])


def _book(settings, currency: str, kind: str = "simulated") -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE portfolios SET base_currency = ?, kind = ? WHERE id = ?",
            [currency, kind, BOOK],
        )


def _currency(services, **kwargs) -> str | None:
    with services.context.state() as state:
        return book_currency(services.context, state, BOOK, **kwargs)


@pytest.mark.parametrize(
    ("instrument", "base", "expected"),
    [
        ("EUR", "EUR", "EUR"),
        ("USD", "EUR", None),
        ("GBX", "GBP", "GBP"),
        (None, "CHF", "CHF"),
    ],
    ids=["same", "foreign", "pence", "unknown"],
)
def test_a_paper_book_has_a_currency_while_it_trades_only_its_own(
    settings, seeded, services, instrument, base, expected
):
    _quote_in(settings, "UP.US", instrument)
    _book(settings, base)
    assert _currency(services) == expected


def test_a_broker_book_is_valued_in_its_own_currency(settings, seeded, services):
    _quote_in(settings, "UP.US", "USD")
    _book(settings, "EUR", kind="broker")
    assert _currency(services) == "EUR"
    # intraday marks are never converted, not even at a broker
    assert _currency(services, converted=False) is None


def test_a_book_that_never_traded_is_in_its_own_currency(settings, seeded, services, monkeypatch):
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " SELECT 'pf_new', owner_id, 'New', 'simulated', 'EUR', created_at"
            " FROM portfolios WHERE id = ?",
            [BOOK],
        )
    monkeypatch.setattr(services.context, "lake", lambda: pytest.fail("no reason to ask the lake"))
    with services.context.state() as state:
        assert book_currency(services.context, state, "pf_new") == "EUR"


def test_a_lake_that_does_not_open_leaves_it_unknown(settings, seeded, services, monkeypatch):
    def broken():
        raise RuntimeError("busy")

    monkeypatch.setattr(services.context, "lake", broken)
    assert _currency(services) is None


@pytest.mark.parametrize(("instrument", "expected"), [("EUR", "EUR"), ("USD", None)])
def test_history_pnl_and_insights_say_the_same(settings, seeded, services, instrument, expected):
    _quote_in(settings, "UP.US", instrument)
    _book(settings, "EUR")
    page = services.portfolio.snapshots(limit=5, offset=0, portfolio_id=BOOK)
    assert page.items and {s.currency for s in page.items} == {expected}
    pnl = services.operations.pnl(portfolio_id=BOOK)
    assert pnl.currency == expected and pnl.base_currency == "EUR"
    assert pnl.day_change is not None and pnl.day_change.currency == expected
    insights = services.insights.insights(BOOK)
    assert insights.currency == "EUR"
    assert insights.history_currency == expected
    assert insights.day_change is not None and insights.day_change.currency == expected
    risk = RiskMonitorService(services.context).latest(BOOK)
    assert risk.portfolio is None or risk.portfolio.currency == expected


def test_cost_groups_name_a_currency_only_when_their_orders_share_one(settings, seeded, services):
    _quote_in(settings, "UP.US", "USD")
    _book(settings, "EUR")
    (group,) = TcaService(services.context).summary(BOOK).groups
    assert group.currency == "USD"


def test_a_journal_trade_names_the_currency_of_its_result(settings, seeded, services):
    _quote_in(settings, "UP.US", "USD")
    _book(settings, "EUR")
    journal = JournalService(services.context)
    leg = journal.trades(BOOK).items[0]
    assert journal.trade(BOOK, leg.trade_id).currency == leg.currency == "USD"


def test_model_book_figures_name_their_currency(settings, seeded, services):
    _quote_in(settings, "DOWN.US", "EUR")
    sid = seeded["shadow_id"]
    board = LeaderboardService(services.context, services.strategies)
    sheet = board.tear_sheet(sid)
    assert sheet.paper.currency == sheet.currency
    row = next(r for r in board.leaderboard().rows if r.strategy_id == sid)
    assert row.paper.currency == sheet.currency
    assert services.operations.shadow_pnl(sid).currency == sheet.currency
