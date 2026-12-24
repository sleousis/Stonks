"""Intraday portfolios people set up in the console (REQ-LEAD-INTRA-1):
one row per portfolio, read wherever the engine's books are."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.config import Settings
from stonks.engine.process import engine_universe, resolve_strategies
from stonks.engine.sessions import SessionRules
from stonks.engine.settings import EngineBookSettings, strategy_base
from stonks.engine.stored_books import StoredBook, StoredBooks, with_stored_books


@pytest.fixture
def owner(state) -> Scope:
    """The person who runs the install, so the holder of its data key."""
    return Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)


@pytest.fixture
def stored(state, owner) -> StoredBook:
    book = PortfolioRepository(state).create(owner, name="Day trading")
    row = StoredBook(
        portfolio_id=book.id,
        strategy_id="intraday_orb",
        tickers=("A.US", "B.US"),
        sessions=SessionRules(entry_delay_minutes=15, flatten_at_close=True),
        loss_limit=0.01,
        close_at_limit=True,
        initial_cash=25_000.0,
        enabled=True,
        created_by=str(owner.user_id),
        created_at="2026-09-28T10:00:00+00:00",
        updated_at="2026-09-28T10:00:00+00:00",
    )
    StoredBooks(state).save(row)
    return row


@pytest.fixture
def settings(state) -> Settings:
    out = Settings()
    out.state.path = state.path
    return out


def test_a_stored_book_becomes_an_engine_book(state, stored, settings):
    assert StoredBooks(state).get(stored.portfolio_id) == stored
    [book] = with_stored_books(settings).engine.books
    assert book.id == f"intraday-{stored.portfolio_id}" and book.broker == "simulated"
    assert book.strategies == ["intraday_orb@A.US", "intraday_orb@B.US"]
    assert book.strategy_ids == ["intraday_orb"]
    assert book.tickers == ["A.US", "B.US"] and book.initial_cash == 25_000.0
    assert (book.loss_limit, book.close_at_limit) == (0.01, True)
    assert book.sessions.entry_delay_minutes == 15 and book.sessions.flatten_at_close
    assert engine_universe(with_stored_books(settings)) == ["A.US", "B.US"]


def test_one_strategy_runs_per_ticker(state, stored, settings):
    [book] = with_stored_books(settings).engine.books
    pool = resolve_strategies(book.strategies, state, settings)
    assert [s.params["ticker"] for s in pool.values()] == ["A.US", "B.US"]  # type: ignore[attr-defined]
    assert strategy_base("momentum") == "momentum"


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE intraday_books SET enabled = 0",
        "UPDATE portfolios SET status = 'archived' WHERE name = 'Day trading'",
        f"UPDATE users SET status = 'disabled' WHERE id = '{DEFAULT_OWNER_ID}'",
    ],
)
def test_a_book_that_is_off_or_whose_owner_left_does_not_trade(state, stored, settings, sql):
    state.execute(sql)
    assert with_stored_books(settings).engine.books == []


def test_a_book_trades_only_on_live_prices_its_owner_may_see(state, stored, settings):
    """REQ-LEAD-INTRA-1, LEAD7: the live prices belong to the holder of the
    data key. A book whose owner is somebody else by now stops."""
    assert len(with_stored_books(settings).engine.books) == 1
    UserRepository(state).create(display_name="Bo", role=Role.ADMIN, actor="t", email="bo@x.io")
    state.execute("UPDATE users SET role = 'trader' WHERE id = ?", [DEFAULT_OWNER_ID])
    assert with_stored_books(settings).engine.books == []


def test_a_book_in_the_file_wins_on_the_same_portfolio(state, stored, settings):
    settings.engine.books = [
        EngineBookSettings(id="mine", portfolio_id=stored.portfolio_id, strategies=["momentum"])
    ]
    assert [b.id for b in with_stored_books(settings).engine.books] == ["mine"]


def test_a_change_keeps_the_day_it_was_set_up(state, stored):
    later = replace(stored, tickers=("C.US",), created_at="x", updated_at="2026-10-01")
    StoredBooks(state).save(later)
    row = StoredBooks(state).get(stored.portfolio_id)
    assert row is not None and row.tickers == ("C.US",)
    assert row.created_at == stored.created_at


def test_a_broken_row_stops_no_other_book(state, stored, settings, owner):
    other = PortfolioRepository(state).create(owner, name="Broken")
    StoredBooks(state).save(replace(stored, portfolio_id=other.id))
    # readable, and no engine book: it names no ticker
    state.execute(
        "UPDATE intraday_books SET tickers_json = '[]' WHERE portfolio_id = ?", [other.id]
    )
    assert [b.portfolio_id for b in with_stored_books(settings).engine.books] == [
        stored.portfolio_id
    ]


def test_no_state_file_means_no_books(tmp_path):
    settings = Settings()
    settings.state.path = tmp_path / "missing.sqlite"
    assert with_stored_books(settings).engine.books == []
    assert not settings.state.path.exists()
