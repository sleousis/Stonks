"""An order partly filled before a split and still working on its ex-date.
The broker counts that order in new shares, so its booked fill is moved to
them too. Whoever carries fills through splits must not split it again."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from stonks.app.tax import TaxService
from stonks.connections.outside_trades import _moves
from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.entries import replay_fills
from stonks.journal.trips import load_ledger
from stonks.production.corporate_actions import adjust_orders_for_splits
from stonks.production.entries import ledger_entry_fills
from stonks.production.live.broker_month import load_ledger as load_month_ledger
from stonks.production.live.checks import _booked_fills
from stonks.production.live.downtime import changes_while_off
from stonks.production.ownership import manual_positions, owned_positions
from stonks.records.ledger import _fills_by_day as recorded_fills

PF = "pf_default"
#: Nothing else in the seeded book trades it.
TICKER = "PART.US"
EX = date(2026, 3, 18)
SPLIT = Split(TICKER, EX, 4.0)
ON = date(2026, 3, 19)
ORDER = f"2026-03-17:x:{TICKER}:buy"
ACTIONS = CorporateActions.from_events([SPLIT])


def _order(state, client_id: str, *, status: str, quantity: float, origin: str) -> None:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " origin, created_at, updated_at, decided_at)"
        " VALUES (?, ?, 'buy', ?, 'market', ?, ?, ?, ?, ?, ?)",
        [client_id, TICKER, quantity, status, PF, origin, *["2026-03-17T14:00:00+00:00"] * 3],
    )


def _fill(state, client_id: str, quantity: float, price: float, day: str) -> None:
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, ?, 0, ?, ?)",
        [client_id, TICKER, quantity, price, f"{day}T15:00:00+00:00", PF],
    )


@pytest.fixture(params=["strategy", "manual"])
def origin(request) -> str:
    return request.param


@pytest.fixture
def crossed(services, origin):
    """4 of 10 bought at 100 before a 4:1 split, the rest still working."""
    with services.context.state() as state:
        _order(state, ORDER, status="partially_filled", quantity=10, origin=origin)
        _fill(state, ORDER, 4.0, 100.0, "2026-03-17")
        adjust_orders_for_splits(state, [ORDER], [SPLIT], now="now")
        state.execute(
            "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
            " quantity_before, quantity_after, cash_delta, applied_at)"
            " VALUES (?, ?, ?, 'split', 4.0, 4.0, 16.0, 0, '2026-03-18T21:00:00+00:00')",
            [PF, TICKER, EX.isoformat()],
        )
        yield state


def _of_ticker(fills) -> list[tuple[float, float]]:
    return [(f.quantity, f.price) for f in fills if f.ticker == TICKER]


def test_the_order_and_its_fill_count_in_the_same_shares(crossed):
    """What the next broker check compares: 16 of 40."""
    [order] = crossed.sql("SELECT quantity FROM orders WHERE client_id = ?", [ORDER])
    [fill] = crossed.sql("SELECT quantity, price FROM fills WHERE order_client_id = ?", [ORDER])
    assert (order["quantity"], fill["quantity"], fill["price"]) == (40.0, 16.0, 25.0)


def test_the_book_owns_the_shares_once(crossed, origin):
    positions = owned_positions if origin == "strategy" else manual_positions
    assert positions(crossed, PF, ACTIONS, on=ON)[TICKER] == 16.0
    # a caller that cannot read the splits gets what the order says
    assert positions(crossed, PF, None, on=ON)[TICKER] == 16.0


def test_the_average_cost_follows_the_split_once(crossed, services):
    assert services.portfolio._average_costs(PF)[TICKER] == pytest.approx(25.0)


def test_a_stop_counts_from_the_price_paid_split_once(crossed):
    fills = [replace(f, by_hand=False) for f in ledger_entry_fills(crossed, PF)]
    entry = replay_fills(fills, [SPLIT]).entries({TICKER: 16.0})[TICKER]
    assert entry.price == pytest.approx(25.0)


def test_the_tax_lots_start_from_the_shares_bought(crossed, services):
    inputs = TaxService(services.context)._lot_inputs(PF, datetime(2026, 4, 1, tzinfo=UTC))
    assert _of_ticker(inputs.fills) == [(4.0, 100.0)]


def test_the_journal_starts_from_the_shares_bought(crossed):
    assert _of_ticker(load_ledger(crossed, PF).fills) == [(4.0, 100.0)]


def test_the_behaviour_report_starts_from_the_shares_bought(crossed, services, origin):
    if origin != "manual":
        pytest.skip("the behaviour report reads orders placed by hand")
    fills, _ = services.insights._behaviour_fills(PF)
    assert _of_ticker(fills) == [(4.0, 100.0)]


def test_the_brokers_own_trade_list_still_matches_the_fill(crossed):
    """The broker lists 4 shares traded on the 17th, and so does the fill."""
    moves = _moves(crossed, PF, [], lambda s: s)[TICKER]
    assert [(day, qty, made.price) for day, qty, made in moves.trades] == [
        (date(2026, 3, 17), 4.0, 100.0)
    ]


def test_the_statement_check_reads_the_shares_traded(crossed):
    crossed.execute("UPDATE fills SET broker_exec_id = 'e1' WHERE order_client_id = ?", [ORDER])
    [booked] = _booked_fills(crossed, [PF])
    assert (booked.exec_id, booked.quantity) == ("e1", 4.0)


def test_the_monthly_statement_check_reads_the_shares_traded(crossed):
    assert _of_ticker(load_month_ledger(crossed, PF).fills) == [(4.0, 100.0)]


def test_the_time_off_list_shows_the_trade_as_it_was_made(crossed):
    changes = changes_while_off(crossed, PF, datetime(2026, 3, 17, tzinfo=UTC))
    assert [
        (c["quantity"], c["price"])
        for c in changes
        if c["kind"] == "fill" and c["ticker"] == TICKER
    ] == [(4.0, 100.0)]


def test_a_sealed_day_keeps_the_trade_as_it_was_made(crossed):
    [fill] = [f for f in recorded_fills(crossed, PF)["2026-03-17"] if f["ticker"] == TICKER]
    assert (fill["quantity"], fill["price"]) == (4.0, 100.0)


def test_a_fill_booked_on_the_ex_date_is_in_new_shares_already(services):
    """The split row can arrive a day late, after more of the order filled."""
    with services.context.state() as state:
        _order(state, ORDER, status="partially_filled", quantity=10, origin="strategy")
        _fill(state, ORDER, 4.0, 100.0, "2026-03-17")
        _fill(state, ORDER, 8.0, 25.0, "2026-03-18")
        adjust_orders_for_splits(state, [ORDER], [SPLIT], now="now")
        rows = state.sql(
            "SELECT quantity, price FROM fills WHERE order_client_id = ? ORDER BY id", [ORDER]
        )
        assert [(r["quantity"], r["price"]) for r in rows] == [(16.0, 25.0), (8.0, 25.0)]
        assert owned_positions(state, PF, ACTIONS, on=ON)[TICKER] == 24.0
