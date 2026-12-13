"""Every real-money step over HTTP without an admin (Owner S10:
REQ-ACCT-REG-5, REQ-ACCT-REG-20): a person an admin created accepts the
risk notice before a new step, trading that runs goes on, and closing or
stopping never waits."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime

import pytest

from stonks.accounts import Role
from stonks.api.deps import CONSENT_EXEMPT
from stonks.app.manual_orders import ManualOrdersService
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.conftest import bearer
from tests.integration.app.multiuser.test_manual_orders_api import _body, _book
from tests.integration.app.multiuser.test_tickets_api import _book_with_tickets
from tests.integration.app.stepup import allow_step_up
from tests.integration.auth.helpers import add_user
from tests.unit.test_manual_orders import WorkingBroker

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture
def dan(settings, auth, people) -> dict:
    """A trader an admin created who never accepted the notice."""
    uid = add_user(settings.state.path, "dan@example.com", Role.TRADER)
    headers = bearer(auth, uid, Role.TRADER, ["read", "trade", "lab"])
    return {"id": uid, "headers": headers, "role": Role.TRADER}


@pytest.fixture
def brokers(app) -> dict:
    found: dict = {}
    services = app.state.services
    services.manual_orders = ManualOrdersService(
        services.context, clock=lambda: NOW, brokers=lambda p: found[p.id]
    )
    allow_step_up(app)
    return found


def test_a_first_real_money_order_needs_the_risk_notice(client, settings, dan, people, brokers):
    for who, code in ((dan, 409), (people["alice"], 200)):
        pid = _book(settings, who["id"], name="Live", kind="broker")
        brokers[pid] = WorkingBroker()
        r = client.post("/api/orders/manual", json=_body(pid), headers=who["headers"])
        assert r.status_code == code, r.text
        if code == 409:
            assert r.json()["code"] == "real_money_locked"
            assert r.json()["blockers"] == ["accept the terms and the risk notice"]


def test_a_book_that_trades_already_goes_on(client, settings, dan, brokers):
    pid = _book(settings, dan["id"], name="Live", kind="broker")
    brokers[pid] = WorkingBroker()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES ('old', 'UP.US', 'buy', 1, 'market',"
            " 'filled', '2026-03-01T15:00:00+00:00', '2026-03-01T15:00:00+00:00', ?)",
            [pid],
        )
    r = client.post("/api/orders/manual", json=_body(pid), headers=dan["headers"])
    assert r.status_code == 200, r.text


def test_closing_a_position_never_waits_for_the_notice(app, client, settings, dan, brokers):
    pid = _book(settings, dan["id"], name="Live", kind="broker")
    service = app.state.services.manual_orders
    with SqliteState(settings.state.path) as state:
        account = service._portfolio(state, _principal(dan), pid)
        short = dataclasses.replace(account, allow_short=True)
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES ('t1', ?, ?, 'ok')",
            ["2026-04-01T22:00:00+00:00", "2026-04-01T22:00:00+00:00"],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES ('t1', '2026-04-01', '2026-04-01T22:00:00+00:00',"
            " 1000, ?, 5000, ?)",
            [json.dumps({"UP.US": 5.0, "DN.US": -3.0}), pid],
        )
        # Without shorts every sell closes. With them it must fit the position.
        assert service._closes(state, account, "UP.US", "sell", 9)
        assert service._closes(state, short, "UP.US", "sell", 5)
        assert not service._closes(state, short, "UP.US", "sell", 6)
        assert service._closes(state, short, "DN.US", "buy", 3)
        assert not service._closes(state, short, "DN.US", "buy", 4)
        assert not service._closes(state, account, "UP.US", "buy", 1)
        # The account checks are skipped for it, the second factor is not.
        service._authorize(state, _principal(dan), True, False, account=account, closes=True)


def _principal(person: dict):
    from tests.integration.auth.helpers import session_principal

    return session_principal(person["id"], person["role"])


def test_a_running_follows_tickets_go_on(app, client, settings, dan):
    _, ids = _book_with_tickets(settings, dan)
    allow_step_up(app)
    r = client.post("/api/tickets/approve", json={"ticket_ids": ids}, headers=dan["headers"])
    assert r.status_code == 200, r.text


def test_stopping_never_waits_for_a_new_version_of_the_terms(app):
    stops = {
        ("POST", "/api/halts/kill"),
        ("POST", "/api/halts/strategy-stops"),
        ("POST", "/api/orders/{client_id}/cancel"),
        ("POST", "/api/portfolios/{portfolio_id}/live/stage/demote"),
        ("POST", "/api/tickets/{ticket_id}/reject"),
    }
    assert stops <= CONSENT_EXEMPT
    paths = app.openapi()["paths"]
    for method, path in CONSENT_EXEMPT:
        assert method.lower() in paths[path], (method, path)
