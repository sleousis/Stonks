"""A partly filled order over the API (REQ-EXEC-ORD-10): it shows what
filled, what is left and the average fill price, and the rest cancelled at
the end of the session is booked as cancelled, never as filled."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.execution.order_state import write_state
from stonks.store.state import SqliteState

CID = "manual:pf:partial"


def _book_with_a_partial_order(settings, user_id: str, *, fills: bool = True) -> str:
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name="Book", initial_cash=10_000.0)
            .id
        )
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, limit_price,"
            " status, state, created_at, updated_at, portfolio_id, origin)"
            " VALUES (?, 'UP.US', 'buy', 10, 'limit', 12.5, 'partially_filled',"
            " 'partially_filled', '2026-04-02T14:00:00+00:00', '2026-04-02T14:05:00+00:00',"
            " ?, 'manual')",
            [CID, pid],
        )
        for qty, price, at in ((3.0, 10.0, "14:01"), (2.0, 12.0, "14:04")) if fills else ():
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'UP.US', ?, ?, 0, ?, ?)",
                [CID, qty, price, f"2026-04-02T{at}:00+00:00", pid],
            )
    return pid


def _order(client, headers, pid):
    r = client.get("/api/orders", params={"portfolio_id": pid}, headers=headers)
    assert r.status_code == 200, r.text
    [order] = r.json()["items"]
    return order


def test_a_partial_fill_shows_filled_remaining_and_the_average_price(client, people, settings):
    alice = people["alice"]
    pid = _book_with_a_partial_order(settings, alice["id"])
    order = _order(client, alice["headers"], pid)
    assert order["status"] == "partially_filled"
    assert order["filled_quantity"] == pytest.approx(5.0)
    assert order["remaining_quantity"] == pytest.approx(5.0)
    assert order["avg_fill_price"] == pytest.approx((3 * 10.0 + 2 * 12.0) / 5)


def test_the_rest_cancelled_at_session_end_is_booked_as_cancelled(client, people, settings):
    alice = people["alice"]
    pid = _book_with_a_partial_order(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        # The broker ends the day order with 5 of 10 filled.
        assert write_state(state, CID, "expired", reason="day order ended")
    order = _order(client, alice["headers"], pid)
    assert (order["status"], order["state"]) == ("cancelled", "expired")
    assert order["filled_quantity"] == pytest.approx(5.0)
    assert order["remaining_quantity"] == pytest.approx(5.0)
    assert order["avg_fill_price"] == pytest.approx(10.8)


def test_an_order_with_no_fill_has_no_average(client, people, settings):
    alice = people["alice"]
    pid = _book_with_a_partial_order(settings, alice["id"], fills=False)
    order = _order(client, alice["headers"], pid)
    assert order["filled_quantity"] == 0 and order["remaining_quantity"] == 10
    assert order["avg_fill_price"] is None
