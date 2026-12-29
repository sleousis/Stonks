"""A structured question that times out (CHAT-OBS-15, CHAT-TOOL-22) and a
change card that times out. Scripted model, no network.

A question's run ended when it asked, so the model was free all along. Its
window running out changes nothing for the person: answering later resumes
it as a new run with the same context. A change card past its window is
refused with a plain message and released, so a stale confirm never runs,
and the next message runs on a valid history (every tool call the model made
has its answer).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import API, _chat, _idle, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


QUESTION = {
    "prompt": "Which listing?",
    "kind": "choices",
    "choices": [{"id": "us", "label": "AAPL.US"}, {"id": "de", "label": "APC.XETRA"}],
}


def _expire(app, interrupt_id: str) -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    with SqliteState(app.state.services.context.settings.state.path) as state:
        state.execute(
            "UPDATE assistant_interrupts SET expires_at = ? WHERE id = ?", [past, interrupt_id]
        )


def _valid_history(model: FakeChatModel) -> None:
    messages = model.requests[-1][0]
    asked = {c.id for m in messages if m.role == "assistant" for c in m.tool_calls or ()}
    answered = {m.tool_call_id for m in messages if m.role == "tool"}
    assert asked <= answered, f"tool calls with no answer: {asked - answered}"


def test_a_question_answered_after_its_window_resumes_with_the_same_context(
    app, client, people, model
):
    alice = people["alice"]
    headers = alice["headers"]
    model.turns = [
        Script(calls=(call("ask_user", QUESTION, id="q1"),)),
        Script(text="The US listing, AAPL.US, then."),
    ]
    cid = _chat(client, headers)
    tid = _send(client, headers, cid, "apple", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    # the run ended when it asked: the model is free and no turn holds a slot
    turn = app.state.services.assistant_chat.store.turn(tid)
    assert turn.status == "paused" and turn.outcome == "awaiting_input"
    assert app.state.services.assistant_chat.store.running_turn(alice["id"]) is None
    card = client.get(f"{API}/{cid}", headers=headers).json()["pendingInterrupt"]
    assert card["reason"] == "question" and card["expired"] is False

    _expire(app, card["id"])
    shown = client.get(f"{API}/{cid}", headers=headers).json()["pendingInterrupt"]
    assert shown["id"] == card["id"] and shown["expired"] is True

    late = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "accept", "answer": {"choice": "us"}},
        headers=headers,
    )
    assert late.status_code == 202, late.text
    _wait(app, late.json()["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=headers).json()
    assert detail["messages"][-1]["content"] == "The US listing, AAPL.US, then."
    assert detail["pendingInterrupt"] is None
    # the same context: the person's message and the question, then the answer
    messages = model.requests[-1][0]
    assert any(m.role == "user" and "apple" in m.content for m in messages)
    (answer,) = [m for m in messages if m.role == "tool" and m.tool_call_id == "q1"]
    assert '"us"' in answer.content and "AAPL.US" in answer.content
    _valid_history(model)
    # answered once: a second device gets "already answered", never a run
    again = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "accept", "answer": {"choice": "us"}},
        headers=headers,
    )
    assert again.status_code == 409 and again.json()["code"] == "already_answered"


def test_a_change_card_that_times_out_is_refused_and_the_chat_moves_on(app, client, people, model):
    alice = people["alice"]
    headers = alice["headers"]
    model.turns = [
        Script(calls=(call("create_price_alert", {"ticker": "AAPL.US", "above": 300}, id="a1"),)),
        Script(text="No alert was set."),
    ]
    cid = _chat(client, headers)
    client.patch(f"{API}/{cid}", json={"toolCategories": ["alerts"]}, headers=headers)
    tid = _send(client, headers, cid, "alert me on AAPL", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    card = client.get(f"{API}/{cid}", headers=headers).json()["pendingInterrupt"]
    assert card["reason"] == "confirm"

    _expire(app, card["id"])
    late = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=headers,
    )
    assert late.status_code == 410 and late.json()["code"] == "card_expired"
    again = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=headers,
    )
    assert again.status_code == 409 and again.json()["code"] == "already_answered"
    assert client.get(f"{API}/{cid}", headers=headers).json()["pendingInterrupt"] is None

    # the chat is not stuck: the next message runs on a valid history
    sent = _send(client, headers, cid, "never mind", "c-00000002")
    assert sent.status_code == 202, sent.text
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=headers).json()
    assert detail["messages"][-1]["content"] == "No alert was set."
    _valid_history(model)
