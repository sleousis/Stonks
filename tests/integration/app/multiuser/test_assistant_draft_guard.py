"""Chat safety on the server (design section 12): a halt or a live stage
refuses an assistant draft with its reason (CHAT-SAFE-21, CHAT-SAFE-22), the
caps are checked in their own currency (CHAT-SAFE-23), a disabled account or
a revoked session stops the turn and drops the queue (CHAT-SAFE-24), a
viewer gets no write tool (CHAT-SAFE-25), and an admin's own assistant has
the trader's caps, envelope and confirm rule (CHAT-SAFE-26)."""

from __future__ import annotations

import dataclasses
import time
from datetime import UTC, date, datetime
from threading import Event

import pandas as pd
import pytest

from stonks.accounts import Role
from stonks.app.errors import ConflictError
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import OrderDraftCreate, OrderDraftService
from stonks.assistant.fake import Script, call
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.production.halts import trip_halt
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    _chat,
    _send,
    _wait,
    model,
)
from tests.integration.app.multiuser.test_assistant_conduct import _holding
from tests.integration.app.multiuser.test_order_drafts_api import NOW, _body, _book

__all__ = ["model"]


@pytest.fixture
def drafts(app):
    """Order drafts priced at the fixed time the seeded prices cover, with
    the assistant's order tools on and no caps unless a test sets them."""
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)
    env = services.context.settings.assistant.envelope
    env.order_tools = True
    env.max_order_notional = None
    env.max_day_notional = None
    return services.order_drafts


def _assistant(person, role: Role = Role.TRADER) -> Principal:
    base = Principal.create(
        user_id=person["id"],
        kind="human",
        role=role,
        scopes=ROLE_SCOPES[role],
        mfa_fresh=True,
        via="session",
    )
    return dataclasses.replace(base, via="assistant", mfa_fresh=False)


def _stage(settings, pid: str, stage: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at)"
            " VALUES (?, 'sim_paper', ?, 'promote', 'user:test', 'test', '{}',"
            " '2026-12-01T00:00:00+00:00')",
            [pid, stage],
        )
        state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [stage, pid])


# ---- CHAT-SAFE-21 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "scope", "words"),
    [
        ("kill", "portfolio", "Stop trading"),
        ("day_loss", "user", "circuit breaker"),
        ("operational", "global", "operational halt"),
    ],
)
def test_a_halt_refuses_the_draft_with_its_reason(people, settings, drafts, kind, scope, words):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        trip_halt(
            state,
            kind,  # type: ignore[arg-type]
            reason="the desk said so",
            actor="user:test",
            scope=scope,  # type: ignore[arg-type]
            portfolio_id=pid if scope == "portfolio" else None,
            user_id=alice["id"] if scope == "user" else None,
            halt="all",
            on=NOW.date(),
        )
    with pytest.raises(ConflictError) as refused:
        drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid)))
    message = str(refused.value)
    assert words in message and "the desk said so" in message
    assert refused.value.code == "halted"  # type: ignore[attr-defined]
    assert refused.value.problem_extensions()["halt"]["kind"] == kind  # type: ignore[attr-defined]


def test_a_buys_only_halt_still_lets_a_sell_be_drafted(people, settings, drafts):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        trip_halt(
            state, "kill", reason="buys off", actor="user:test", portfolio_id=pid, halt="buys"
        )
    with pytest.raises(ConflictError, match="buys off"):
        drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid)))
    _holding(settings, pid, {"UP.US": 10})  # a sell closes a position, never a short
    sell = drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid, side="sell")))
    assert sell.status == "pending"


# ---- CHAT-SAFE-22 -------------------------------------------------------------------------


def test_a_stage_that_sends_no_orders_refuses_naming_the_stage_and_gate(people, settings, drafts):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    _stage(settings, pid, "gateway_readonly")
    with pytest.raises(ConflictError) as refused:
        drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid)))
    assert "gateway_readonly" in str(refused.value) and "broker_paper" in str(refused.value)
    assert refused.value.code == "stage_refused"  # type: ignore[attr-defined]


def test_a_live_stage_that_allows_orders_passes_after_the_soak(app, people, settings, drafts):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    _stage(settings, pid, "live_small")
    app.state.services.context.settings.assistant.envelope.live_suggestions = True
    made = drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid)))
    assert made.status == "pending"


# ---- CHAT-SAFE-23 -------------------------------------------------------------------------


def test_the_app_checks_the_caps_in_their_currency(app, people, settings, drafts):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services = app.state.services
    with services.context.lake() as lake:
        lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": date(2026, 4, 1),
                        "rate": 1.25,
                        "source": "test",
                    }
                ]
            )
        )
    env = services.context.settings.assistant.envelope
    env.cap_currency = "EUR"
    env.max_order_notional = 850.0  # about 997.5 USD is about 798 EUR: inside
    made = drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid)))
    with SqliteState(settings.state.path) as state:
        row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [made.id])[0]
    assert row["cap_currency"] == "EUR"
    assert row["cap_notional"] == pytest.approx(made.notional * 0.8)
    env.max_order_notional = 700.0
    with pytest.raises(ConflictError, match="EUR"):
        drafts.create(_assistant(alice), OrderDraftCreate(**_body(pid, retry_key="r2")))


# ---- CHAT-SAFE-26 -------------------------------------------------------------------------


def test_an_admin_drafts_inside_the_same_caps_as_a_trader(app, people, settings, drafts):
    env = app.state.services.context.settings.assistant.envelope
    env.max_order_notional = 100.0
    for person, role in ((people["alice"], Role.TRADER), (people["ada"], Role.ADMIN)):
        pid = _book(settings, person["id"])
        with pytest.raises(ConflictError, match=r"per-order cap 100\.00"):
            drafts.create(_assistant(person, role), OrderDraftCreate(**_body(pid)))
    env.max_order_notional = None
    env.order_tools = False  # research only binds an admin too
    from stonks.auth.errors import PermissionDenied

    with pytest.raises(PermissionDenied, match="research only"):
        drafts.create(_assistant(people["ada"], Role.ADMIN), OrderDraftCreate(**_body(pid)))


def test_an_admin_turn_asks_before_a_change_like_a_trader(app, client, people, model):
    ada = people["ada"]
    model.turns = [Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),))]
    cid = _chat(client, ada["headers"])
    client.patch(f"{API}/{cid}", json={"toolCategories": ["risk"]}, headers=ada["headers"])
    tid = _send(client, ada["headers"], cid, "stop it", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    card = client.get(f"{API}/{cid}", headers=ada["headers"]).json()["pendingInterrupt"]
    assert card is not None and card["reason"] == "confirm" and card["toolCallId"] == "k1"


# ---- CHAT-SAFE-25 -------------------------------------------------------------------------


def _offered_to(app, client, person, model, settings) -> list[str]:
    cid = _chat(client, person["headers"])
    client.patch(f"{API}/{cid}", json={"toolCategories": ["alerts"]}, headers=person["headers"])
    with SqliteState(settings.state.path) as state:  # a chat left in auto mode
        state.execute("UPDATE assistant_conversations SET mode = 'auto' WHERE id = ?", [cid])
    model.requests.clear()
    model.turns = [Script(text="ok")]
    tid = _send(client, person["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    return model.requests[0][1]


def test_a_viewer_is_offered_no_write_tool_on_the_server(app, client, people, model, settings):
    trader = _offered_to(app, client, people["alice"], model, settings)
    assert "create_price_alert" in trader  # a research write a trader gets
    viewer = _offered_to(app, client, people["vic"], model, settings)
    assert "get_portfolio" in viewer
    assert not {"create_price_alert", "delete_price_alert"} & set(viewer)


# ---- CHAT-SAFE-24 -------------------------------------------------------------------------


def _held_turn(app, client, person, model):
    """A running turn held before its answer streams, and a queued message."""
    gate = Event()
    model.turns = [Script(text="one two three four", gate=gate), Script(text="never")]
    app.state.services.assistant_chat.runtime.session_check_seconds = 0.0
    cid = _chat(client, person["headers"])
    tid = _send(client, person["headers"], cid, "first", "c-00000001").json()["turn"]["id"]
    queued = _send(client, person["headers"], cid, "second", "c-00000002")
    assert queued.status_code == 202, queued.text
    return cid, tid, gate


def _ended_revoked(app, settings, model, cid: str, tid: str) -> None:
    _wait(app, tid)
    store = app.state.services.assistant_chat.store
    turn = store.turn(tid)
    assert turn is not None and turn.error_code == "session_revoked"
    end = time.monotonic() + 10
    while True:  # the queue is dropped once the person's slot is free
        with SqliteState(settings.state.path) as state:
            rows = state.sql(
                "SELECT state, drop_reason FROM assistant_queue WHERE conversation_id = ?", [cid]
            )
        got = [(r["state"], r["drop_reason"]) for r in rows]
        if got == [("dropped", "session_revoked")] or time.monotonic() > end:
            break
        time.sleep(0.05)
    assert got == [("dropped", "session_revoked")]
    assert [s.text for s in model.turns] == ["never"]  # the queued message never ran


def test_a_disabled_account_stops_the_turn_and_drops_the_queue(
    app,
    client,
    people,
    model,
    settings,
):
    alice = people["alice"]
    cid, tid, gate = _held_turn(app, client, alice, model)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice["id"]])
    gate.set()
    _ended_revoked(app, settings, model, cid, tid)


def test_a_revoked_token_stops_the_turn_and_drops_the_queue(
    app,
    client,
    people,
    model,
    settings,
):
    alice = people["alice"]
    cid, tid, gate = _held_turn(app, client, alice, model)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE user_id = ?",
            [datetime.now(UTC).isoformat(), alice["id"]],
        )
    gate.set()
    _ended_revoked(app, settings, model, cid, tid)
