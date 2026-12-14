"""How fresh a book's orders are (REQ-EXEC-ORD-13): the last broker sync,
the 15 minute limit and the orders in an unknown state."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.orders import OrdersService
from stonks.store.state import SqliteState

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    services.orders = OrdersService(services.context, clock=lambda: NOW)


def _book(settings, user_id: str, kind: str = "broker") -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name="Book",
                kind=kind,  # type: ignore[arg-type]
                initial_cash=10_000.0,
            )
            .id
        )


def _check(settings, pid: str, minutes_ago: int, status: str = "clean") -> None:
    at = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status)"
            " VALUES (?, ?, 'adhoc', '2026-04-02', ?, ?)",
            [f"rec_{pid}_{minutes_ago}", pid, at, status],
        )


def _sync(client, person, pid):
    r = client.get(
        "/api/orders/broker-sync", params={"portfolio_id": pid}, headers=person["headers"]
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_a_paper_book_is_never_stale(client, people, settings):
    alice = people["alice"]
    out = _sync(client, alice, _book(settings, alice["id"], kind="simulated"))
    assert out["at_broker"] is False and out["stale"] is False and out["last_sync_at"] is None


def test_a_broker_book_never_read_is_stale(client, people, settings):
    alice = people["alice"]
    out = _sync(client, alice, _book(settings, alice["id"]))
    assert out["at_broker"] is True and out["stale"] is True and out["last_sync_at"] is None


@pytest.mark.parametrize(("minutes", "stale"), [(15, False), (16, True)])
def test_stale_after_fifteen_minutes(client, people, settings, minutes, stale):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    _check(settings, pid, minutes)
    out = _sync(client, alice, pid)
    assert out["stale"] is stale
    assert datetime.fromisoformat(out["last_sync_at"]) == NOW - timedelta(minutes=minutes)


def test_a_check_that_met_an_outage_is_not_a_sync(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    _check(settings, pid, 40)
    _check(settings, pid, 2, status="outage")
    out = _sync(client, alice, pid)
    assert out["stale"] is True
    assert datetime.fromisoformat(out["last_sync_at"]) == NOW - timedelta(minutes=40)


def test_unknown_orders_are_listed(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        for cid, fine in (("lost", "unknown"), ("fine", "submitted")):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
                " created_at, updated_at, portfolio_id)"
                " VALUES (?, 'UP.US', 'buy', 3, 'market', 'pending', ?, ?, ?, ?)",
                [cid, fine, NOW.isoformat(), NOW.isoformat(), pid],
            )
    [order] = _sync(client, alice, pid)["unknown"]
    assert (order["client_id"], order["ticker"], order["quantity"]) == ("lost", "UP.US", 3)


def test_someone_elses_book_is_not_found(client, people, settings):
    pid = _book(settings, people["alice"]["id"])
    r = client.get(
        "/api/orders/broker-sync", params={"portfolio_id": pid}, headers=people["bob"]["headers"]
    )
    assert r.status_code == 404
