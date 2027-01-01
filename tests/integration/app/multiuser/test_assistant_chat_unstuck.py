"""Nothing a chat turn does may leave the person's other messages waiting for
ever (CHAT-QUEUE-11, CHAT-FAIL-20): a start that fails leaves no trace, a turn
row nobody works on is closed, and whatever ends a turn starts the next
message. A scripted model and a fake tool bridge: no network."""

from __future__ import annotations

import sqlite3
import time
from threading import Event, Thread
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    BASE_URL,
    _chat,
    _idle,
    _send,
    _wait,
)
from tests.unit.assistant.chat_support import FakeBridge


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def _once(monkeypatch, target: Any, name: str, *, when: Any = lambda *a, **k: True) -> list[int]:
    """The next matching call of ``target.name`` fails like a busy state file."""
    real = getattr(target, name)
    failed: list[int] = []

    def flaky(*args: Any, **kwargs: Any) -> Any:
        if not failed and when(*args, **kwargs):
            failed.append(1)
            raise sqlite3.OperationalError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, flaky)
    return failed


def _messages(client, headers, cid: str) -> list[str]:
    return [m["content"] for m in client.get(f"{API}/{cid}", headers=headers).json()["messages"]]


def _sweep(client, chat) -> None:
    """What the housekeeping does every 30 s, on the app's own loop. A row
    counts as left behind once two sweeps have seen it."""

    async def twice() -> None:
        chat.runtime.sweep()
        chat.runtime.sweep()

    client.portal.call(twice)


@pytest.mark.parametrize("step", ["add_message", "append", "launch"])
def test_a_start_that_fails_leaves_nothing_behind(
    app,
    client,
    people,
    model,
    monkeypatch,
    step,
):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="answer")]
    cid = _chat(client, alice["headers"])
    target = {"add_message": chat.store, "append": chat.events, "launch": chat.runtime}[step]
    failed = _once(monkeypatch, target, step)
    refused = _send(client, alice["headers"], cid, "hello", "c-00000001")
    assert failed and refused.status_code == 503, refused.text
    assert chat.store.running_turn(alice["id"]) is None
    assert _messages(client, alice["headers"], cid) == []
    # the same send again, as the composer repeats it, is an ordinary message
    again = _send(client, alice["headers"], cid, "hello", "c-00000001")
    assert again.status_code == 202, again.text
    _wait(app, again.json()["turn"]["id"])
    assert _messages(client, alice["headers"], cid) == ["hello", "answer"]


def test_a_retry_that_fails_to_start_does_not_hold_the_other_chats(
    app,
    client,
    people,
    model,
    monkeypatch,
):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="one"), Script(text="two")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "hello", "c-00000001").json()["turn"]["id"]
    _wait(app, first)
    _once(monkeypatch, chat.runtime, "launch")
    retry = {"clientMessageId": "c-00000009"}
    refused = client.post(
        f"/api/assistant/turns/{first}/retry", json=retry, headers=alice["headers"]
    )
    assert refused.status_code == 503, refused.text
    assert chat.store.running_turn(alice["id"]) is None
    other = _chat(client, alice["headers"])
    sent = _send(client, alice["headers"], other, "next", "c-00000002").json()
    assert sent["turn"] is not None
    _wait(app, sent["turn"]["id"])


def _left_running(chat, owner: str, cid: str) -> str:
    """A turn row that says running with nothing behind it."""
    return chat.store.start_turn(
        cid,
        owner,
        kind="message",
        user_message_id=None,
        model="fake",
        prompt_version="t",
        thinking=False,
    )


def test_the_sweep_closes_a_turn_nobody_works_on_and_starts_the_next_message(
    app,
    client,
    people,
    model,
):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="answer")]
    lost, cid = _chat(client, alice["headers"]), _chat(client, alice["headers"])
    tid = _left_running(chat, alice["id"], lost)
    sent = _send(client, alice["headers"], cid, "hello", "c-00000001").json()
    assert sent["queueItem"]["state"] == "waiting_other_chat"
    _sweep(client, chat)
    assert chat.store.turn(tid).status == "interrupted"
    _idle(app, alice["id"])
    assert _messages(client, alice["headers"], cid) == ["hello", "answer"]


def test_stop_on_a_turn_nobody_works_on_starts_the_next_message(
    app,
    client,
    people,
    model,
):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="answer")]
    lost, cid = _chat(client, alice["headers"]), _chat(client, alice["headers"])
    tid = _left_running(chat, alice["id"], lost)
    _send(client, alice["headers"], cid, "hello", "c-00000001")
    stopped = client.post(f"/api/assistant/turns/{tid}/stop", headers=alice["headers"])
    assert stopped.status_code == 202, stopped.text
    assert chat.store.turn(tid).status == "stopped"
    _idle(app, alice["id"])
    assert _messages(client, alice["headers"], cid) == ["hello", "answer"]


def test_the_sweep_leaves_a_turn_that_runs_alone(
    app,
    client,
    people,
    model,
):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    gate = Event()
    model.turns = [Script(text="answer", gate=gate)]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hello", "c-00000001").json()["turn"]["id"]
    _sweep(client, chat)
    assert chat.store.turn(tid).status == "running"
    gate.set()
    _wait(app, tid)
    assert _messages(client, alice["headers"], cid) == ["hello", "answer"]


def test_a_message_sent_during_a_turn_of_the_old_route_starts_when_it_ends(
    app, client, people, model
):
    alice = people["alice"]
    services = app.state.services
    services.assistant.stop()  # no model server: no model slot either
    services.assistant.slot = None
    gate = Event()
    model.turns = [Script(text="old", gate=gate), Script(text="new")]
    old, cid = _chat(client, alice["headers"]), _chat(client, alice["headers"])
    got: list[Any] = []
    asking = Thread(
        target=lambda: got.append(
            client.post(
                f"{API}/{old}/legacy-messages", json={"content": "hi"}, headers=alice["headers"]
            )
        )
    )
    asking.start()
    store = services.assistant_chat.store
    deadline = time.monotonic() + 10
    while store.running_turn(alice["id"]) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    sent = _send(client, alice["headers"], cid, "hello", "c-00000001").json()
    assert sent["queueItem"]["state"] == "waiting_other_chat"
    _sweep(client, services.assistant_chat)
    first = store.running_turn(alice["id"])
    assert first is not None and first.conversation_id == old  # the sweep knows it runs
    # a second question to the same chat is refused and changes nothing for the first
    url = f"{API}/{old}/legacy-messages"
    refused = client.post(url, json={"content": "again"}, headers=alice["headers"])
    assert "Another answer is still running" in refused.text, refused.text
    _sweep(client, services.assistant_chat)
    still = store.running_turn(alice["id"])
    assert still is not None and still.id == first.id
    gate.set()
    asking.join(20)
    assert got and got[0].status_code == 200
    _idle(app, alice["id"])
    assert _messages(client, alice["headers"], cid) == ["hello", "new"]


def test_the_sweep_starts_a_message_that_nothing_else_would_start(app, client, people, model):
    alice = people["alice"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="answer")]
    lost, cid = _chat(client, alice["headers"]), _chat(client, alice["headers"])
    tid = _left_running(chat, alice["id"], lost)
    _send(client, alice["headers"], cid, "hello", "c-00000001")
    # it ended somewhere that starts nothing afterwards
    chat.store.finish_turn(tid, status="done", outcome="answered")
    _sweep(client, chat)
    _idle(app, alice["id"])
    assert _messages(client, alice["headers"], cid) == ["hello", "answer"]


def test_a_research_call_waits_while_a_person_is_answered(app, client, people, model):
    """The research loop runs in a job's thread, yet the model server
    answers one call at a time: its call takes a place in the same line."""
    alice = people["alice"]
    services = app.state.services
    services.assistant.stop()
    services.assistant.slot = None
    gate = Event()
    model.turns = [Script(text="for you", gate=gate), Script(text="research")]
    tid = _send(client, alice["headers"], _chat(client, alice["headers"]), "hi", "c-00000001")
    deadline = time.monotonic() + 10
    while not model.requests and time.monotonic() < deadline:
        time.sleep(0.02)
    scheduled = services.assistant.scheduled_model_factory(services.assistant.config)

    async def ask() -> None:
        async for _ in scheduled.stream([], [], max_tokens=10, temperature=0.0):
            pass

    asking = Thread(target=lambda: anyio.run(ask))
    asking.start()
    time.sleep(0.7)
    assert len(model.requests) == 1
    gate.set()
    _wait(app, tid.json()["turn"]["id"])
    asking.join(20)
    assert len(model.requests) == 2
