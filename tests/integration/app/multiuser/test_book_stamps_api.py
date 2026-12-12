"""Every order, ticket, preview and portfolio response carries ``mode`` and
``live`` (REQ-API-WRITE-5), from one answer (``production/live/stamp.py``)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.app.manual_orders import ManualOrdersService
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_manual_orders_api import _body, _book
from tests.integration.app.multiuser.test_tickets_api import _book_with_tickets

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    services.manual_orders = ManualOrdersService(services.context, clock=lambda: NOW)


def _stamp(view: dict) -> tuple[str, bool]:
    return view["mode"], view["live"]


def _go_live(settings, pid: str) -> None:
    with SqliteState(settings.state.path) as state:
        for to in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, pid, to, actor="user:test", reason="test",  # type: ignore[arg-type]
                gate_report={"target": to, "passed": True},
            )  # fmt: skip


def test_order_preview_and_portfolio_views_carry_mode_and_live(client, people, settings):
    alice = people["alice"]
    h = alice["headers"]
    pid = _book(settings, alice["id"])
    preview = client.post("/api/orders/manual/preview", json=_body(pid), headers=h).json()
    assert _stamp(preview) == ("paper", False)
    placed = client.post("/api/orders/manual", json=_body(pid, client_id="s1"), headers=h).json()
    assert _stamp(placed) == ("paper", False)

    q = {"portfolio_id": pid}
    [order] = client.get("/api/orders", params=q, headers=h).json()["items"]
    assert _stamp(order) == ("paper", False) and order["portfolio_id"] == pid
    [fill] = client.get("/api/orders/fills", params=q, headers=h).json()["items"]
    assert _stamp(fill) == ("paper", False)
    assert _stamp(client.get("/api/portfolio", params=q, headers=h).json()) == ("paper", False)
    snaps = client.get("/api/portfolio/snapshots", params=q, headers=h).json()["items"]
    assert all(_stamp(s) == ("paper", False) for s in snaps)
    books = {p["id"]: p for p in client.get("/api/portfolios", headers=h).json()["items"]}
    assert _stamp(books[pid]) == ("paper", False)
    modes = client.get("/api/portfolios/trading-modes", headers=h).json()["items"]
    mine = next(m for m in modes if m["portfolio_id"] == pid)
    assert _stamp(mine) == ("paper", False) and mine["trading"] == "paper"


def test_tickets_and_a_live_book_read_live(client, people, settings):
    alice = people["alice"]
    h = alice["headers"]
    pf, ids = _book_with_tickets(settings, alice)
    items = client.get("/api/tickets", headers=h).json()["items"]
    assert {_stamp(t) for t in items} == {("paper", False)}
    _go_live(settings, pf)
    one = client.get(f"/api/tickets/{ids[0]}", headers=h).json()
    # A live book that follows nothing sends straight to the broker: auto.
    assert _stamp(one) == ("auto", True)
    books = {p["id"]: p for p in client.get("/api/portfolios", headers=h).json()["items"]}
    assert _stamp(books[pf]) == ("auto", True) and books[pf]["trading"] == "live"
    assert _stamp(client.get("/api/portfolio", params={"portfolio_id": pf}, headers=h).json()) == (
        "auto",
        True,
    )
