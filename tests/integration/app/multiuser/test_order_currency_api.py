"""Tickets, plans, manual and suggested orders, alerts and set-aside bars name
the currency of the instrument, not of the portfolio (REQ-UX-MONEY-10)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.app.manual_orders import ManualOrdersService
from stonks.store.lake import DuckDBLake
from tests.integration.app.multiuser.test_manual_orders_api import _body, _book

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    services.manual_orders = ManualOrdersService(services.context, clock=lambda: NOW)


def _quote_in(settings, currency: str) -> None:
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = ? WHERE id = 'UP.US'", [currency])
    lake.close()


def _post(client, person, path: str, body: dict) -> dict:
    r = client.post(path, json=body, headers=person["headers"])
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_a_manual_order_is_priced_in_the_instruments_currency(client, people, settings):
    _quote_in(settings, "EUR")
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    assert _post(client, alice, "/api/orders/manual/preview", _body(pid))["currency"] == "EUR"
    assert _post(client, alice, "/api/orders/manual", _body(pid))["currency"] == "EUR"


def test_a_plan_prices_pence_as_pounds(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    body = {
        "portfolio_id": pid,
        "source": "targets",
        "targets": [{"ticker": "UP.US", "weight": 0.4}],
    }
    _quote_in(settings, "GBP")
    (pounds,) = _post(client, alice, "/api/planner/plan", body)["lines"]
    _quote_in(settings, "GBX")
    (pence,) = _post(client, alice, "/api/planner/plan", body)["lines"]
    assert pounds["currency"] == pence["currency"] == "GBP"
    assert pence["price"] == pytest.approx(pounds["price"] / 100)
    assert pence["value"] == pytest.approx(pounds["value"], rel=0.02)


def test_tickets_name_the_instruments_currency(client, people, settings):
    _quote_in(settings, "EUR")
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    body = {
        "portfolio_id": pid,
        "source": "targets",
        "reason": "quarterly rebalance",
        "targets": [{"ticker": "UP.US", "weight": 0.05}],
    }
    _post(client, alice, "/api/planner/confirm", body)
    url = f"/api/tickets?portfolio_id={pid}"
    (ticket,) = client.get(url, headers=alice["headers"]).json()["items"]
    assert ticket["currency"] == "EUR"


def test_a_price_alerts_level_is_in_the_unit_the_exchange_quotes(client, people, settings):
    _quote_in(settings, "GBX")
    body = {"condition": "crosses_above", "ticker": "UP.US", "level": 150}
    assert _post(client, people["alice"], "/api/price-alerts", body)["currency"] == "GBX"
