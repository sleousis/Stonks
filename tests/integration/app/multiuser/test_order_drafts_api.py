"""Order drafts through the REST API (roadmap 20.4 safety): a proposal is
priced by the server, approved only with a fresh second factor, placed
through every check, private, and held by Stop trading until resume. The
assistant may draft only inside its envelope."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import OrderDraftCreate, OrderDraftService
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)


def _book(settings, user_id: str) -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name="Book", initial_cash=10_000.0)
            .id
        )


def _body(pid: str, **kw):
    return {
        "portfolio_id": pid,
        "ticker": "UP.US",
        "side": "buy",
        "quantity": 5,
        "reason": "worth a look",
        "retry_key": "r1",
    } | kw


def test_a_draft_is_priced_and_approved_only_with_a_fresh_second_factor(
    app, client, people, settings
):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    made = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"])
    assert made.status_code == 201, made.text
    draft = made.json()
    assert draft["status"] == "pending" and draft["source"] == "mcp"
    assert draft["reference_price"] == pytest.approx(199.5, abs=1.0)
    assert draft["notional"] == pytest.approx(5 * draft["reference_price"])
    assert draft["estimated_costs"]["total"] >= 0  # REQ-UX-MONEY-8
    again = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"])
    assert again.json()["id"] == draft["id"]
    # a token never approves
    denied = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert denied.status_code == 403 and denied.json()["code"] == "step_up_required"
    allow_step_up(app)
    ok = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert ok.status_code == 200, ok.text
    out = ok.json()
    assert out["draft"]["status"] == "placed" and out["order"]["status"] == "filled"
    assert out["draft"]["client_id"] == out["order"]["client_id"] == f"manual:{pid}:{draft['id']}"
    twice = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert twice.status_code == 409


def test_a_refused_placement_leaves_the_draft_rejected(app, client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    draft = client.post(
        "/api/orders/drafts", json=_body(pid, quantity=1000), headers=alice["headers"]
    ).json()
    allow_step_up(app)
    resp = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert resp.status_code == 409
    listed = client.get("/api/orders/drafts", headers=alice["headers"]).json()["items"]
    assert listed[0]["status"] == "rejected" and "not placed" in listed[0]["decision_note"]


def test_drafts_are_private_and_checked(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    pid = _book(settings, alice["id"])
    assert (
        client.post("/api/orders/drafts", json=_body(pid), headers=bob["headers"]).status_code
        == 404
    )
    draft = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"]).json()
    assert client.get("/api/orders/drafts", headers=bob["headers"]).json()["total"] == 0
    rej = client.post(f"/api/orders/drafts/{draft['id']}/reject", json={}, headers=bob["headers"])
    assert rej.status_code == 404
    band = client.post(
        "/api/orders/drafts",
        json=_body(pid, retry_key="r2", order_type="limit", limit_price=1.0),
        headers=alice["headers"],
    )
    assert band.status_code == 409 and "band" in band.json()["detail"]
    vic = client.post("/api/orders/drafts", json=_body(pid), headers=people["vic"]["headers"])
    assert vic.status_code == 403


def test_stop_trading_holds_pending_drafts_and_resume_gives_them_back(
    app, client, people, settings
):
    """REQ-UX-SAFE-4: a draft waiting for approval survives Stop trading."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    draft = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"]).json()
    kill = client.post(
        "/api/halts/kill", json={"scope": "user", "reason": "stop"}, headers=alice["headers"]
    )
    assert kill.status_code in (200, 201)
    halt = kill.json()
    assert halt["source"] == "api"
    listed = client.get("/api/orders/drafts", headers=alice["headers"]).json()["items"]
    assert [(d["status"], d["held_by_halt"]) for d in listed] == [("pending", halt["id"])]
    allow_step_up(app)
    held = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert held.status_code == 409 and "held by Stop trading" in held.json()["detail"]
    resumed = client.post(
        f"/api/halts/{halt['id']}/resume", json={"reason": "ok"}, headers=alice["headers"]
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["cleared_source"] == "console"
    listed = client.get("/api/orders/drafts", headers=alice["headers"]).json()["items"]
    assert [(d["status"], d["held_by_halt"]) for d in listed] == [("pending", None)]
    ok = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert ok.status_code == 200, ok.text


def _assistant(alice) -> Principal:
    base = Principal.create(
        user_id=alice["id"],
        kind="human",
        role=Role.TRADER,
        scopes=ROLE_SCOPES[Role.TRADER],
        mfa_fresh=True,
        via="session",
    )
    return dataclasses.replace(base, via="assistant", mfa_fresh=False)


def test_the_assistant_drafts_only_inside_its_envelope(app, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services = app.state.services
    principal = _assistant(alice)
    body = OrderDraftCreate(**_body(pid))
    with pytest.raises(PermissionDenied, match="research only"):
        services.order_drafts.create(principal, body)
    env = services.context.settings.assistant.envelope
    env.order_tools = True
    env.max_order_notional = 100.0
    from stonks.app.errors import ConflictError

    with pytest.raises(ConflictError, match="per-order cap"):
        services.order_drafts.create(principal, body)
    env.max_order_notional = None
    made = services.order_drafts.create(principal, body, conversation_id="cnv_x")
    assert made.source == "assistant" and made.conversation_id == "cnv_x"
    # the assistant can never approve
    with pytest.raises(PermissionDenied):
        services.order_drafts.approve(principal, made.id)


def test_a_rejected_order_leaves_the_draft_rejected_not_placed(app, client, people, settings):
    """A draft whose order the broker (here the simulated book) rejects is
    recorded as rejected, with the order's id and the reason."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    body = _body(pid, order_type="limit", limit_price=198.5, retry_key="low")
    draft = client.post("/api/orders/drafts", json=body, headers=alice["headers"]).json()
    allow_step_up(app)
    ok = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert ok.status_code == 200, ok.text
    out = ok.json()
    assert out["order"]["status"] == "rejected"
    assert out["draft"]["status"] == "rejected"
    assert out["draft"]["client_id"] == out["order"]["client_id"]


def test_a_large_draft_asks_for_its_amount_and_keeps_waiting(app, client, people, settings):
    """REQ-PORT-PRE-14: the approval names the amount to type. Nothing is
    placed and the draft is still there to approve once it is typed."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    draft = client.post(
        "/api/orders/drafts", json=_body(pid, quantity=20), headers=alice["headers"]
    ).json()  # about 4,000 of a 10,000 book
    allow_step_up(app)
    url = f"/api/orders/drafts/{draft['id']}/approve"

    def shown():
        [d] = client.get("/api/orders/drafts", headers=alice["headers"]).json()["items"]
        return d["status"], d["decided_at"], d["decision_note"]

    asked = client.post(url, headers=alice["headers"])
    assert asked.status_code == 409, asked.text
    problem = asked.json()
    assert problem["code"] == "large_order_unconfirmed"
    amount = problem["large_order"]["notional"]
    assert amount == pytest.approx(draft["notional"])
    assert shown() == ("pending", None, None)

    wrong = client.post(url, json={"confirm_amount": amount / 10}, headers=alice["headers"])
    assert wrong.status_code == 409 and wrong.json()["code"] == "large_order_unconfirmed"
    assert shown()[0] == "pending"
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM orders WHERE portfolio_id = ?", [pid])

    currency = problem["large_order"]["currency"]
    other = {"confirm_amount": amount, "currency": "JPY"}
    foreign = client.post(url, json=other, headers=alice["headers"])
    assert foreign.status_code == 409 and foreign.json()["code"] == "large_order_unconfirmed"
    assert shown()[0] == "pending"

    typed = {"confirm_amount": amount, "currency": currency}
    ok = client.post(url, json=typed, headers=alice["headers"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["draft"]["status"] == "placed" and ok.json()["order"]["status"] == "filled"


def test_a_draft_waits_when_another_send_is_running(app, client, people, settings, monkeypatch):
    from stonks.app.manual_orders import OrderBusyError

    alice = people["alice"]
    pid = _book(settings, alice["id"])
    draft = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"]).json()
    allow_step_up(app)

    def busy(*_a, **_kw):
        raise OrderBusyError("another order is being sent")

    monkeypatch.setattr(app.state.services.manual_orders, "place", busy)
    r = client.post(f"/api/orders/drafts/{draft['id']}/approve", headers=alice["headers"])
    assert r.status_code == 409 and "another order is being sent" in r.json()["detail"]
    [shown] = client.get("/api/orders/drafts", headers=alice["headers"]).json()["items"]
    assert shown["status"] == "pending"


def test_the_drafts_checks_say_that_the_order_is_large(app, client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    headers = alice["headers"]
    big = client.post("/api/orders/drafts", json=_body(pid, quantity=20), headers=headers).json()
    small = client.post(
        "/api/orders/drafts", json=_body(pid, quantity=1, retry_key="r2"), headers=headers
    ).json()
    who = _assistant(alice)
    drafts = app.state.services.order_drafts
    checked = drafts.risk_check(who, big["id"])
    assert checked["largeOrder"]["notional"] == pytest.approx(big["notional"])
    assert "largeOrder" not in drafts.risk_check(who, small["id"])
