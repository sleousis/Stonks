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
from stonks.app.order_drafts import OrderDraftService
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
    r = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ids, "reason": "checked"},
        headers=dan["headers"],
    )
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


# ---- the server asks for the notices, as it does outside tests ------------------


@pytest.fixture
def asked(auth, settings) -> None:
    """The versions the running server asks for (``app/services.py``), so
    Dan has every notice still to accept."""
    auth._consent_versions = lambda: settings.accounts.signup.versions


def _holding(settings, pid: str, positions: dict[str, float]) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES ('t1', ?, ?, 'ok')",
            ["2026-04-01T22:00:00+00:00", "2026-04-01T22:00:00+00:00"],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES ('t1', '2026-04-01', '2026-04-01T22:00:00+00:00',"
            " 1000, ?, 5000, ?)",
            [json.dumps(positions), pid],
        )


@pytest.mark.parametrize("kind", ["broker", "simulated"])
def test_a_sale_goes_out_while_the_notices_wait(asked, client, settings, dan, brokers, kind):
    pid = _book(settings, dan["id"], name="Mine", kind=kind)
    brokers[pid] = WorkingBroker() if kind == "broker" else None
    if kind == "simulated":
        brokers.pop(pid)
    _holding(settings, pid, {"UP.US": 5.0})
    url, headers = "/api/orders/manual", dan["headers"]
    for path in (f"{url}/preview", url):
        opens = client.post(path, json=_body(pid), headers=headers)
        assert opens.status_code == 403, opens.text
        assert opens.json()["code"] == "consent_required"
        closes = client.post(path, json=_body(pid, side="sell"), headers=headers)
        assert closes.status_code != 403, closes.text


def test_changing_an_opening_order_waits_for_the_notices(asked, client, settings, dan, brokers):
    pid = _book(settings, dan["id"], name="Live", kind="broker")
    brokers[pid] = WorkingBroker()
    with SqliteState(settings.state.path) as state:
        for client_id, side in (("in", "buy"), ("out", "sell")):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, limit_price,"
                " status, created_at, updated_at, portfolio_id) VALUES (?, 'UP.US', ?, 1,"
                " 'limit', 9, 'pending', ?, ?, ?)",
                [client_id, side, "2026-04-02T14:00:00+00:00", "2026-04-02T14:00:00+00:00", pid],
            )
    body = {"portfolio_id": pid, "limit_price": 10, "reason": "nearer the market"}
    r = client.post("/api/orders/in/change", json=body, headers=dan["headers"])
    assert r.status_code == 403 and r.json()["code"] == "consent_required"
    r = client.post("/api/orders/out/change", json=body, headers=dan["headers"])
    assert r.status_code != 403, r.text


def test_approving_waits_for_the_notices_unless_it_only_closes(
    app, asked, client, settings, dan, monkeypatch
):
    _, ids = _book_with_tickets(settings, dan)
    allow_step_up(app)
    body = {"ticket_ids": ids, "reason": "checked"}
    r = client.post("/api/tickets/approve", json=body, headers=dan["headers"])
    assert r.status_code == 403 and r.json()["code"] == "consent_required"
    monkeypatch.setattr("stonks.production.submit._reduces", lambda ticket: True)
    r = client.post("/api/tickets/approve", json=body, headers=dan["headers"])
    assert r.status_code == 200, r.text


def test_a_follow_stops_or_steps_back_while_the_notices_wait(
    app, asked, client, settings, dan, seeded
):
    pid = _book(settings, dan["id"], name="Live", kind="broker")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, created_at,"
            " updated_at) VALUES ('sub_dan', ?, ?, ?, 'auto', '2026-12-01', '2026-12-01')",
            [dan["id"], seeded["active_id"], pid],
        )
    allow_step_up(app)

    def patch(**body):
        return client.patch("/api/subscriptions/sub_dan", json=body, headers=dan["headers"])

    assert patch(enabled=False).status_code == 200
    assert patch(enabled=True).json()["code"] == "consent_required"
    assert patch(mode="paper").status_code == 200  # automatic to paper is a step back
    assert patch(mode="notify").status_code == 200
    for starts in ("paper", "approve", "auto"):
        assert patch(mode=starts).json()["code"] == "consent_required", starts


def test_a_suggested_sale_goes_out_while_the_notices_wait(
    app, client, auth, settings, dan, brokers
):
    """A suggested buy stays waiting until the notices are accepted."""
    services = app.state.services
    services.order_drafts = OrderDraftService(
        services.context, services.manual_orders, clock=lambda: NOW
    )
    pid = _book(settings, dan["id"], name="Mine")
    _holding(settings, pid, {"UP.US": 5.0})
    url, headers = "/api/orders/drafts", dan["headers"]
    ids = {}
    for side in ("buy", "sell"):
        body = {"portfolio_id": pid, "ticker": "UP.US", "side": side, "quantity": 1}
        made = client.post(
            url, json=body | {"reason": "worth a look", "retry_key": side}, headers=headers
        )
        assert made.status_code == 201, made.text
        ids[side] = made.json()["id"]
    auth._consent_versions = lambda: settings.accounts.signup.versions
    r = client.post(f"{url}/{ids['buy']}/approve", headers=headers)
    assert r.status_code == 403 and r.json()["code"] == "consent_required"
    waiting = client.get(url, params={"status": "pending"}, headers=headers).json()["items"]
    assert {d["id"] for d in waiting} == set(ids.values())
    r = client.post(f"{url}/{ids['sell']}/approve", headers=headers)
    assert r.status_code != 403, r.text


def test_other_stops_go_through_while_the_notices_wait(app, asked, client, dan):
    """Nothing of that name exists, so each answers 404 and never 403."""
    allow_step_up(app)  # disconnecting a broker asks a fresh second factor
    calls = [
        ("DELETE", "/api/connections/conn_nothere", None),
        ("POST", "/api/orders/drafts/odr_nothere/reject", {"note": "not this one"}),
        ("POST", "/api/stream/engine-books/nothere/stop", {"reason": "stop it now"}),
    ]
    for method, path, body in calls:
        r = client.request(method, path, json=body, headers=dan["headers"])
        assert r.status_code == 404, (path, r.text)
    new = client.post("/api/portfolios", json={"name": "New"}, headers=dan["headers"])
    assert new.status_code == 403 and new.json()["code"] == "consent_required"
