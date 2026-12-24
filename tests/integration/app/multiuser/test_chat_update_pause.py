"""Chat turns across an update (REQ-OPS-CD-53): a turn gets the grace
period, then pauses at its next step and goes on after the restart without
repeating a tool call, and a message sent while the app drains is kept."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.drain_participants.assistant import build
from stonks.app.services import Services
from stonks.assistant.fake import FakeChatModel, Script, call
from tests.integration.app.multiuser.conftest import BASE
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    BASE_URL,
    _chat,
    _idle,
    _names,
    _send,
    _wait,
    _wire,
)
from tests.integration.app.test_api import REMOTE
from tests.unit.assistant.chat_support import FakeBridge


def _wire_up(app, model: FakeChatModel, bridge: FakeBridge) -> None:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    services.assistant.model_factory = lambda cfg: model
    services.assistant.bridge_factory = lambda app, principal: bridge


@pytest.fixture
def model(app) -> FakeChatModel:
    return FakeChatModel()


@pytest.fixture
def bridge(app, model) -> FakeBridge:
    bridge = FakeBridge()
    _wire_up(app, model, bridge)
    return bridge


def _part(app, grace: float) -> Any:
    app.state.services.context.settings.deploy.chat_turn_grace_seconds = grace
    part = build(app.state.services)
    assert part is not None
    return part


def _restarted(settings, fake_source, auth, model, bridge):
    """The next release over the same state file."""
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    fresh = create_app(settings, services=svc)
    fresh.state.auth = auth
    _wire_up(fresh, model, bridge)
    return fresh


def _until(check, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("never happened")


def _answers(app, cid: str) -> list[str]:
    store = app.state.services.assistant_chat.store
    return [m.content for m in store.all_messages(cid) if m.role == "assistant" and m.content]


def _client(app) -> TestClient:
    return TestClient(app, client=REMOTE, base_url=BASE)


def test_a_turn_pauses_after_its_tool_and_goes_on_after_the_restart(
    app, settings, fake_source, auth, people, model, bridge
):
    alice = people["alice"]
    bridge.delay = 0.5
    model.turns = [
        Script(calls=(call("get_portfolio", id="c1"),)),
        Script(text="Your cash is 1000."),
    ]
    with _client(app) as client:
        part = _part(app, 0)
        cid = _chat(client, alice["headers"])
        tid = _send(client, alice["headers"], cid, "cash?", "c-00000001").json()["turn"]["id"]
        _until(lambda: bridge.calls)
        part.begin(None, long_jobs="wait")
        assert [i.state for i in part.items(None)] == ["busy"]
        _wait(app, tid)
        assert part.items(None) == [], "nothing holds the drain any more"
        store = app.state.services.assistant_chat.store
        turn = store.turn(tid)
        assert (turn.status, turn.outcome) == ("paused", "paused_update")
        names = _names(_wire(app, cid))
        assert names[-2:] == ["stonks.paused", "RUN_FINISHED"]
        paused = _wire(app, cid)[-2]["value"]
        assert paused == {
            "runId": tid,
            "resumeAfter": "update",
            "text": "Paused for an update, continues by itself",
        }
        # a reload during the update says so too
        detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
        assert detail["messages"][-1]["meta"]["ending"] == "paused_update"
    assert bridge.finished == ["get_portfolio"]

    fresh = _restarted(settings, fake_source, auth, model, bridge)
    with _client(fresh) as client:
        _until(lambda: _answers(fresh, cid) == ["Your cash is 1000."])
        _idle(fresh, alice["id"])
        assert bridge.finished == ["get_portfolio"], "the tool did not run again"
        seen = model.requests[-1][0]
        assert any(m.role == "tool" and "1000" in m.content for m in seen)
        turns = fresh.state.services.assistant_chat.store.turns_of(cid)
        assert len(turns) == 2
        second = next(t for t in turns if t.id != tid)
        assert second.parent_turn_id == tid and second.outcome == "answered"
        detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
        endings = [m["meta"].get("ending") for m in detail["messages"] if m["role"] == "assistant"]
        assert "paused_update" not in endings
        assert fresh.state.services.assistant_chat.store.paused_for_update() == []


def test_a_message_sent_while_draining_is_kept_and_answered_after(
    app, settings, fake_source, auth, people, model, bridge
):
    alice, vic = people["alice"], people["vic"]
    with _client(app) as client:
        _part(app, 120).begin(None, long_jobs="wait")
        cid = _chat(client, alice["headers"])
        first = _send(client, alice["headers"], cid, "one", "c-00000001")
        assert first.status_code == 202
        _wait(app, first.json()["turn"]["id"])
        second = _send(client, alice["headers"], cid, "two", "c-00000002").json()
        assert second["queueItem"]["state"] == "queued"
        # another person's message is kept as well
        other = _chat(client, vic["headers"])
        held = _send(client, vic["headers"], other, "hello", "c-00000003").json()
        _wait(app, held["turn"]["id"])
        assert model.requests == [], "nothing was asked of the model while draining"

    model.turns = [Script(text="A."), Script(text="A."), Script(text="A.")]
    fresh = _restarted(settings, fake_source, auth, model, bridge)
    with _client(fresh) as client:
        _until(lambda: _answers(fresh, cid) == ["A.", "A."] and _answers(fresh, other) == ["A."])
        _idle(fresh, alice["id"])
        detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
        assert [m["content"] for m in detail["messages"]] == ["one", "A.", "two", "A."]


def test_a_cancelled_drain_goes_on_at_once(app, client, people, model, bridge):
    alice = people["alice"]
    part = _part(app, 0)
    part.begin(None, long_jobs="wait")
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    assert _answers(app, cid) == []
    model.turns = [Script(text="Hello.")]
    part.lift()
    _until(lambda: _answers(app, cid) == ["Hello."])


def test_stop_on_a_paused_turn_means_it_never_goes_on(app, client, people, model, bridge):
    alice = people["alice"]
    part = _part(app, 0)
    part.begin(None, long_jobs="wait")
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    resp = client.post(f"/api/assistant/turns/{tid}/stop", headers=alice["headers"])
    assert resp.status_code == 202
    part.lift()
    time.sleep(0.2)
    assert model.requests == []
    assert app.state.services.assistant_chat.store.turn(tid).status == "stopped"


def test_a_person_disabled_meanwhile_gets_no_second_half(app, client, people, model, bridge):
    alice = people["alice"]
    part = _part(app, 0)
    part.begin(None, long_jobs="wait")
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    with app.state.services.context.state() as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice["id"]])
    part.lift()
    store = app.state.services.assistant_chat.store
    _until(lambda: store.turn(tid).status == "stopped")
    assert model.requests == []


def test_a_revoked_token_gets_no_second_half(app, client, people, model, bridge):
    alice = people["alice"]
    part = _part(app, 0)
    part.begin(None, long_jobs="wait")
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    with app.state.services.context.state() as state:
        state.execute(
            "UPDATE api_tokens SET revoked_at = '2026-12-22T00:00:00+00:00' WHERE user_id = ?",
            [alice["id"]],
        )
    part.lift()
    store = app.state.services.assistant_chat.store
    _until(lambda: store.turn(tid).status == "stopped")
    assert model.requests == []


def test_the_saved_person_never_gains_a_scope_or_a_second_factor():
    from stonks.accounts import Role
    from stonks.app.assistant_chat_update import restored_principal, saved_principal
    from stonks.auth.principal import Principal

    admin = Principal.create(
        user_id="usr_1",
        kind="human",
        role=Role.ADMIN,
        scopes=["read", "trade"],
        mfa_fresh=True,
        via="session",
        credential_id="cred",
        toolsets=["portfolio"],
    )
    back = restored_principal(saved_principal(admin), "viewer")
    assert back.role == Role.VIEWER and {s.value for s in back.scopes} == {"read"}
    assert back.mfa_fresh is False and back.toolsets == frozenset({"portfolio"})
    same = restored_principal(saved_principal(admin), "admin")
    assert {s.value for s in same.scopes} == {"read", "trade"}
