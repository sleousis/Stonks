"""Cash that went up at a broker with no listed deposit is never profit and
never called a deposit (REQ-LEAD-CASH-5)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.insights.flows import external_flows, recorded_flows
from stonks.insights.labels import monthly_returns
from stonks.insights.pnl import period_pnl
from stonks.insights.returns import net_flows, twr, value_change
from stonks.insights.unconfirmed import explained, unconfirmed_inflows, unexplained_moves
from stonks.store.state import SqliteState
from tests.fixtures.synced_book import link, listed, sync
from tests.integration.auth.helpers import add_user


def D(n: int) -> date:
    return date(2026, 3, n)


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as s:
        scope = Scope.for_user(UserRepository(s).get(owner))
        s.pid = PortfolioRepository(s).create(scope, name="B").id  # type: ignore[attr-defined]
        link(s, s.pid)  # type: ignore[attr-defined]
        yield s


def _found(s) -> list[tuple[date, float]]:
    return [(m.day, m.amount) for m in unconfirmed_inflows(s, s.pid)]


def test_money_the_broker_does_not_list_is_found(book) -> None:
    sync(book, book.pid, D(2), 100.0, {"AAA.US": (10, 100.0)})
    sync(book, book.pid, D(3), 600.0, {"AAA.US": (10, 101.0)})
    assert _found(book) == [(D(3), 500.0)]
    assert recorded_flows(book, book.pid) == []  # it is no deposit


@pytest.mark.parametrize("day", [D(3), D(5), date(2026, 2, 28)])
def test_a_listed_deposit_explains_it_even_a_few_days_off(book, day) -> None:
    sync(book, book.pid, date(2026, 2, 26), 100.0)
    sync(book, book.pid, D(2), 100.0)
    sync(book, book.pid, D(3), 600.0)
    sync(book, book.pid, D(6), 600.0)
    listed(book, book.pid, "deposit", day, amount=500.0)
    assert _found(book) == []


def test_trades_dividends_and_fees_are_not_new_money(book) -> None:
    sync(book, book.pid, D(2), 1_000.0, {"AAA.US": (10, 100.0)})
    listed(book, book.pid, "trade", D(3), ticker="AAA.US", quantity=-5.0, price=102.0, amount=509.0)
    listed(book, book.pid, "dividend", D(3), ticker="AAA.US", amount=30.0)
    listed(book, book.pid, "fee", D(3), amount=-12.0)
    sync(book, book.pid, D(3), 1_527.0, {"AAA.US": (5, 102.0)})
    assert _found(book) == []


def test_a_sale_the_broker_does_not_list_is_not_new_money(book) -> None:
    sync(book, book.pid, D(2), 0.0, {"AAA.US": (10, 100.0)})
    sync(book, book.pid, D(3), 503.0, {"AAA.US": (5, 102.0)})  # sold 5 at 100.6
    assert _found(book) == []


def test_new_money_spent_before_the_next_sync_is_still_new(book) -> None:
    sync(book, book.pid, D(2), 100.0, {"AAA.US": (10, 100.0)})
    sync(book, book.pid, D(9), 100.0, {"AAA.US": (15, 100.0)})
    assert _found(book) == [(D(9), 500.0)]


def test_a_split_and_a_rising_price_are_not_new_money(book) -> None:
    sync(book, book.pid, D(2), 50.0, {"AAA.US": (10, 100.0)})
    sync(book, book.pid, D(3), 50.0, {"AAA.US": (40, 25.5)})
    sync(book, book.pid, D(4), 50.0, {"AAA.US": (40, 60.0)})
    assert _found(book) == []


def test_small_change_is_noise(book) -> None:
    sync(book, book.pid, D(2), 10_000.0)
    sync(book, book.pid, D(3), 10_020.0)
    assert _found(book) == []


def test_without_an_exchange_rate_nothing_is_claimed(book) -> None:
    sync(book, book.pid, D(2), 100.0, {"SAP.XETRA": (10, 100.0)}, currency="EUR")
    sync(book, book.pid, D(3), 900.0, {"SAP.XETRA": (10, 100.0)}, currency="EUR")
    assert _found(book) == []


def test_a_simulated_and_a_csv_portfolio_are_never_read(book) -> None:
    owner = book.sql("SELECT owner_id FROM portfolios WHERE id = ?", [book.pid])[0][0]
    scope = Scope.for_user(UserRepository(book).get(owner))
    simulated = PortfolioRepository(book).create(scope, name="S").id
    imported = PortfolioRepository(book).create(scope, name="C").id
    link(book, imported, provider="csv")
    for pid in (simulated, imported):
        sync(book, pid, D(2), 100.0)
        sync(book, pid, D(3), 600.0)
        assert unconfirmed_inflows(book, pid) == []


def test_the_return_leaves_it_out_and_says_it_is_not_final(book) -> None:
    sync(book, book.pid, D(2), 1_000.0)
    sync(book, book.pid, D(3), 1_500.0)
    sync(book, book.pid, date(2026, 4, 2), 1_500.0)
    flows = external_flows(book, book.pid)
    assert [(f.amount, f.confirmed) for f in flows] == [(500.0, False)]
    points = [(D(2), 1_000.0), (D(3), 1_500.0), (date(2026, 4, 2), 1_515.0)]
    assert twr(points, flows) == pytest.approx(0.01)
    assert net_flows(points, flows) == 0.0 and value_change(points, flows) == pytest.approx(15.0)
    rows = {r.period: r for r in period_pnl(points, flows)}
    since_start, month = rows["inception"], rows["1m"]
    assert since_start.not_final and since_start.unconfirmed_flows == 500.0
    assert since_start.net_flows == 0.0 and not month.not_final
    march, april = monthly_returns(points, flows)
    assert march.not_final and march.value == pytest.approx(0.0) and not april.not_final


def test_only_a_move_the_account_made_bears_out_a_statement(book) -> None:
    sync(book, book.pid, D(2), 1_000.0)
    sync(book, book.pid, D(3), 1_500.0)
    moves = unexplained_moves(book, book.pid)
    assert explained(moves, [(D(2), 500.0)]) == {0}
    assert explained(moves, [(D(3), 300.0), (D(3), 200.0), (D(3), 200.0)]) == {0, 1}
    assert explained(moves, [(D(3), 5_000.0)]) == set()
    assert explained(moves, [(D(3), -500.0)]) == set()
    assert explained(moves, [(D(20), 500.0)]) == set()
