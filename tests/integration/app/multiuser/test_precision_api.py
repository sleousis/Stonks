"""REQ-API-CORE-16: prices, quantities and money keep their full precision
end to end. A fractional quantity sent through REST and an 8-decimal crypto
price on the ledger come back through REST unchanged."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.app.manual_orders import ManualOrdersService
from tests.integration.app.multiuser.test_insights_api import _manual_fill
from tests.integration.app.multiuser.test_manual_orders_api import _body, _book

QUANTITY = 0.12345678
PRICE = 64123.12345678
#: A day the seeded lake has a recent close for (as in test_book_stamps_api).
NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    services.manual_orders = ManualOrdersService(services.context, clock=lambda: NOW)


def test_a_fractional_manual_order_fills_and_reads_back_unchanged(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    placed = client.post(
        "/api/orders/manual",
        json=_body(pid, client_id="frac1", quantity=QUANTITY),
        headers=alice["headers"],
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["quantity"] == QUANTITY
    q = {"portfolio_id": pid}
    [order] = client.get("/api/orders", params=q, headers=alice["headers"]).json()["items"]
    assert order["quantity"] == QUANTITY
    [fill] = client.get("/api/orders/fills", params=q, headers=alice["headers"]).json()["items"]
    assert fill["quantity"] == QUANTITY


def test_an_eight_decimal_fill_reads_back_unchanged(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Crypto")
    at = "2026-03-02T15:00:00+00:00"
    _manual_fill(settings.state.path, pid, "manual:p:1", "buy", QUANTITY, PRICE, at)
    q = {"portfolio_id": pid}
    [fill] = client.get("/api/orders/fills", params=q, headers=alice["headers"]).json()["items"]
    assert (fill["quantity"], fill["price"]) == (QUANTITY, PRICE)
    assert fill["filled_at"] == at
