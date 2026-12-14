"""Orders while the app prepares to restart (REQ-OPS-CD-51): nothing is
sent, a new manual order is kept as a held draft, its owner confirms it
again after the update and the price is checked fresh then. Approving a
draft or an order ticket while draining is refused and leaves it waiting."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import OrderDraftService
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    manual.order_gate = services.order_gate
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)


def _book(settings, user_id: str) -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name="Book", initial_cash=10_000.0)
            .id
        )


def _order(pid: str, **kw):
    return {
        "portfolio_id": pid,
        "ticker": "UP.US",
        "side": "buy",
        "quantity": 5,
        "reason": "worth a look",
        "client_id": "c1",
    } | kw


def _drafts(client, headers) -> list[dict]:
    return client.get("/api/orders/drafts", headers=headers).json()["items"]


def test_an_order_while_draining_is_held_as_a_draft_and_confirmed_after(
    app, client, people, settings
):
    services = app.state.services
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services.order_gate.close()
    held = client.post("/api/orders/manual", json=_order(pid), headers=alice["headers"])
    assert held.status_code == 409, held.text
    problem = held.json()
    assert problem["code"] == "order_held"
    assert "not sent" in problem["detail"]
    draft_id = problem["held_draft_id"]
    [draft] = _drafts(client, alice["headers"])
    assert draft["id"] == draft_id and draft["status"] == "pending"
    assert draft["ticker"] == "UP.US" and draft["quantity"] == 5
    assert draft["reason"].startswith("Held during an update")
    with SqliteState(settings.state.path) as state:
        assert (
            state.sql("SELECT COUNT(*) AS n FROM orders WHERE portfolio_id = ?", [pid])[0]["n"] == 0
        )
    # the same order again while draining keeps the one draft (a safe retry)
    again = client.post("/api/orders/manual", json=_order(pid), headers=alice["headers"])
    assert again.json()["held_draft_id"] == draft_id
    # approving it while draining is refused and the draft keeps waiting
    allow_step_up(app)
    early = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice["headers"])
    assert early.status_code == 409 and "updating" in early.json()["detail"]
    assert _drafts(client, alice["headers"])[0]["status"] == "pending"
    # after the update the owner confirms it and it is placed
    services.order_gate.open()
    ok = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice["headers"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["draft"]["status"] == "placed"
    assert ok.json()["order"]["status"] == "filled"


@pytest.mark.parametrize("order_type", ["stop", "stop_limit"])
def test_a_stop_order_while_draining_is_not_sent_and_keeps_no_draft(
    app, client, people, settings, order_type
):
    # a draft carries only market and limit orders, so a stop is refused unsent
    services = app.state.services
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services.order_gate.close()
    body = _order(pid, order_type=order_type, trigger_price=120.0)
    if order_type == "stop_limit":
        body["limit_price"] = 121.0
    held = client.post("/api/orders/manual", json=body, headers=alice["headers"])
    assert held.status_code == 409, held.text
    assert held.json()["code"] == "order_held"
    assert held.json().get("held_draft_id") is None
    assert _drafts(client, alice["headers"]) == []
    with SqliteState(settings.state.path) as state:
        assert (
            state.sql("SELECT COUNT(*) AS n FROM orders WHERE portfolio_id = ?", [pid])[0]["n"] == 0
        )


def test_a_held_draft_whose_price_moved_needs_a_fresh_look(app, client, people, settings):
    services = app.state.services
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services.order_gate.close()
    draft_id = client.post("/api/orders/manual", json=_order(pid), headers=alice["headers"]).json()[
        "held_draft_id"
    ]
    services.order_gate.open()
    with SqliteState(settings.state.path) as state:  # the price moved during the update
        state.execute(
            "UPDATE order_drafts SET reference_price = reference_price * 0.5 WHERE id = ?",
            [draft_id],
        )
    allow_step_up(app)
    resp = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice["headers"])
    assert resp.status_code == 409
    assert resp.json()["code"] == "price_moved"
    assert _drafts(client, alice["headers"])[0]["status"] == "needs_recheck"


def test_ticket_approval_while_draining_is_refused_and_the_ticket_waits(
    app, client, people, settings
):
    services = app.state.services
    alice = people["alice"]
    services.order_gate.close()
    allow_step_up(app)
    resp = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ["tkt_abc12345"], "reason": "checked"},
        headers=alice["headers"],
    )
    assert resp.status_code == 409, resp.text
    assert "updating" in resp.json()["detail"]
    services.order_gate.open()
    after = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ["tkt_abc12345"], "reason": "checked"},
        headers=alice["headers"],
    )
    assert after.status_code != 409 or "updating" not in after.json()["detail"]
