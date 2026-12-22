"""Answer-ready notices end to end (CHAT-PHONE-10, CHAT-PHONE-14): a person
who opted in and has no tab in sight gets one feed row and delivery with
the fixed sentence and a link to the answer. A scripted model, no network."""

from __future__ import annotations

import time
from typing import Any

import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.ready_notice import ANSWER_READY
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def _ask(app, client, headers, text: str) -> tuple[str, int]:
    cid = client.post(f"{API}/conversations", json={}, headers=headers).json()["id"]
    resp = client.post(
        f"{API}/conversations/{cid}/messages",
        json={"clientMessageId": "c-00000001", "text": text},
        headers=headers,
    )
    assert resp.status_code == 202, resp.text
    chat = app.state.services.assistant_chat
    turn_id = resp.json()["turn"]["id"]
    end = time.monotonic() + 10
    while time.monotonic() < end:
        turn = chat.store.turn(turn_id)
        if turn is not None and turn.status != "running" and not chat.runtime.is_running(turn_id):
            break
        time.sleep(0.02)
    answer = [m for m in chat.store.all_messages(cid) if m.role == "assistant"][-1]
    return cid, answer.id


def _feed(app, user_id: str) -> list[dict[str, Any]]:
    with app.state.services.context.state() as state:
        rows = state.sql(
            "SELECT title, message, category, context_json FROM alerts WHERE user_id = ?"
            " ORDER BY id",
            [user_id],
        )
    return [dict(r) for r in rows]


def test_chat_phone_10_an_opted_in_person_who_is_away_gets_the_notice(app, client, people, model):
    alice = people["alice"]
    resp = client.put(f"{API}/prefs", json={"notifyOnReady": True}, headers=alice["headers"])
    assert resp.status_code == 200, resp.text
    model.turns = [Script(text="AAPL closed at 231.50, up 2.1%.")]
    cid, mid = _ask(app, client, alice["headers"], "How did AAPL do?")
    rows = [r for r in _feed(app, alice["id"]) if r["title"] == ANSWER_READY]
    assert len(rows) == 1
    row = rows[0]
    assert row["category"] == "briefing"
    assert row["message"] == ""
    assert "AAPL" not in row["title"] and "231" not in row["title"]
    assert f'"/assistant/{cid}?m={mid}"' in row["context_json"]


def test_chat_phone_10_off_by_default(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="Hello.")]
    _ask(app, client, alice["headers"], "hi")
    assert not [r for r in _feed(app, alice["id"]) if r["title"] == ANSWER_READY]


def test_presence_route_takes_a_tab_report(app, client, people):
    alice = people["alice"]
    resp = client.put(
        f"{API}/presence",
        json={"clientId": "tab-abc123", "visible": False},
        headers=alice["headers"],
    )
    assert resp.status_code == 204, resp.text
    notices = app.state.services.assistant_chat.ready_notices
    assert notices.away(alice["id"], open_streams=1) is True
    bad = client.put(
        f"{API}/presence", json={"clientId": "", "visible": True}, headers=alice["headers"]
    )
    assert bad.status_code == 422


def test_chat_phone_10_a_failed_prefs_read_never_harms_the_turn(
    app, client, people, model, monkeypatch
):
    """The notice reads the opt-in after the answer is stored. When that read
    fails the turn still ends answered and no notice goes out."""
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    real = chat.ready_notices.after_turn
    seen: list[bool] = []

    def spy(**kw):
        seen.append(kw["opted_in"])
        return real(**kw)

    real_prefs = chat.store.prefs
    real_title = chat.maybe_title
    armed: list[bool] = []

    def title_then_arm(*args, **kw):
        armed.append(True)  # the answer is stored: later reads fail
        return real_title(*args, **kw)

    def broken(owner: str):
        if armed:
            raise RuntimeError("state locked")
        return real_prefs(owner)

    monkeypatch.setattr(chat, "maybe_title", title_then_arm)
    monkeypatch.setattr(chat.ready_notices, "after_turn", spy)
    monkeypatch.setattr(chat.store, "prefs", broken)
    model.turns = [Script(text="Hello.")]
    cid, _ = _ask(app, client, alice["headers"], "hi")
    assert seen == [False]
    assert not [r for r in _feed(app, alice["id"]) if r["title"] == ANSWER_READY]
