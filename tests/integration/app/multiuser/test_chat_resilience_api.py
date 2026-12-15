"""Chat failure and resilience over the API (CHAT-FAIL-23, -24, -25, -29,
-30): the stream gives server time at once, a missing chat model falls back
to the default with a line, the return lines, titles that never delay a
turn, and a chat deleted elsewhere takes no messages. A scripted model and a
fake tool bridge: no network."""

from __future__ import annotations

import json
import time
from threading import Event
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.ollama import ModelInfo
from tests.integration.auth.helpers import session_principal
from tests.unit.assistant.chat_support import FakeBridge

from .test_assistant_chat_api import API, BASE_URL, _chat, _send, _wait, _wire

#: The default catalog: Gemma is the default, a chat may pick Qwen.
QWEN = "qwen3.5:9b-q4_K_M"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def test_the_event_stream_starts_with_server_time(app, client, people, model):
    """CHAT-FAIL-23: the first frame is a heartbeat with the server clock, so
    expiries use server time from the moment a chat opens."""
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    chat = app.state.services.assistant_chat
    principal = session_principal(alice["id"], alice["role"])

    async def no() -> bool:
        return False

    async def first_frame() -> str:
        stream = await chat.open_events(
            principal, cid, after_seq=None, visible=True, disconnected=no
        )
        with anyio.fail_after(5):
            frame = await stream.__anext__()
        await stream.aclose()  # pyright: ignore[reportAttributeAccessIssue]
        return frame

    frame = anyio.run(first_frame)
    assert not frame.startswith("id:")  # no seq: Last-Event-ID stays put
    body = json.loads(frame.split("data: ", 1)[1])
    assert body["name"] == "stonks.heartbeat"
    assert abs(body["value"]["serverTime"] - time.time() * 1000) < 60_000


def test_a_chat_model_no_longer_installed_falls_back_with_a_line(app, client, people, model):
    """CHAT-FAIL-24: the default answers, the transcript says which model was
    missing, and the chat still opens."""
    services = app.state.services
    services.context.settings.assistant.model = "gemma"
    chat = services.assistant_chat
    asked: list[str | None] = []

    async def info(name: str | None = None) -> ModelInfo:
        asked.append(name)
        return ModelInfo(reachable=True, installed=name != QWEN)

    chat._model_info = info  # pyright: ignore[reportAttributeAccessIssue]
    alice = people["alice"]
    model.turns = [Script(text="Answered by the default.")]
    cid = _chat(client, alice["headers"], model="qwen")
    assert client.get(f"{API}/{cid}", headers=alice["headers"]).status_code == 200
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    notices = [w["value"] for w in _wire(app, cid) if w.get("name") == "stonks.notice"]
    fallback = {
        "kind": "model_fallback",
        "data": {"requested": "Qwen3.5 9B", "used": "Gemma 4 12B"},
    }
    assert fallback in [{"kind": n["kind"], "data": n["data"]} for n in notices]
    detail = client.get(f"{API}/{cid}", headers=alice["headers"])
    assert detail.status_code == 200
    assert detail.json()["messages"][-1]["content"] == "Answered by the default."
    assert detail.json().get("model") in (None, "gemma")
    assert QWEN in asked


def test_a_reachable_server_that_has_the_model_keeps_the_choice(app, client, people, model):
    services = app.state.services
    services.context.settings.assistant.model = "gemma"

    async def info(name: str | None = None) -> ModelInfo:
        return ModelInfo(reachable=True, installed=True)

    services.assistant_chat._model_info = info  # pyright: ignore[reportAttributeAccessIssue]
    alice = people["alice"]
    model.turns = [Script(text="Big answer.")]
    cid = _chat(client, alice["headers"], model="qwen")
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    assert not [w for w in _wire(app, cid) if w.get("name") == "stonks.notice"]
    assert client.get(f"{API}/{cid}", headers=alice["headers"]).json()["model"] == "qwen"


def test_the_fallback_title_is_the_first_six_words(app, client, people, model):
    """CHAT-FAIL-29: a title the model has not given, or failed to give."""
    alice = people["alice"]
    model.turns = [Script(text="ok")]
    cid = _chat(client, alice["headers"])
    text = "how much  cash do I have in my paper book today"
    tid = _send(client, alice["headers"], cid, text, "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["title"] == "how much cash do I have"
    assert detail["titleSource"] == "fallback"


def test_a_title_gives_way_to_the_next_turn(app, client, people, model):
    """CHAT-FAIL-29: titles run last and never delay a person's turn: a title
    still writing is dropped the moment a turn waits, and the first words stay."""
    services = app.state.services
    services.context.settings.assistant.auto_titles = True
    never = Event()
    model.turns = [
        Script(text="First answer."),
        Script(text="A slow title", gate=never),
        Script(text="Second answer."),
        Script(text="Counting words"),  # the title after the second answer
    ]
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one two three", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    end = time.monotonic() + 5
    while time.monotonic() < end and len(model.requests) < 2:
        time.sleep(0.02)  # the title job holds the model now
    assert len(model.requests) == 2
    second = _send(client, alice["headers"], cid, "four", "c-00000002").json()
    _wait(app, second["turn"]["id"], timeout=10)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]][-1] == "Second answer."
    end = time.monotonic() + 5
    while time.monotonic() < end and detail["titleSource"] != "auto":
        time.sleep(0.05)
        detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    never.set()
    # the slow title gave way and was dropped; the next one landed
    assert detail["title"] == "Counting words" and detail["titleSource"] == "auto"


def test_return_lines_come_from_what_happened_after_you_last_saw_the_chat(
    app, client, people, model
):
    """CHAT-FAIL-25 over the API: the detail and the away route list the
    answers that finished while you were away, after your last seen message."""
    alice = people["alice"]
    model.turns = [Script(text="First."), Script(text="Second.")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["whileAway"] is None  # never seen yet: no lines
    seen = client.put(
        f"{API}/{cid}/seen", json={"seq": detail["lastSeq"]}, headers=alice["headers"]
    )
    assert seen.status_code == 204
    assert client.get(f"{API}/{cid}/away", headers=alice["headers"]).json() is None
    time.sleep(0.01)
    second = _send(client, alice["headers"], cid, "two", "c-00000002").json()
    _wait(app, second["turn"]["id"])
    away = client.get(f"{API}/{cid}/away", headers=alice["headers"]).json()
    assert [i["kind"] for i in away["items"]] == ["answer_finished"]
    assert away["items"][0]["ref"] == second["turn"]["id"]
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["whileAway"]["items"] == away["items"]
    by_id = {m["id"]: m["content"] for m in detail["messages"]}
    assert by_id[detail["whileAway"]["afterMessageId"]] == "First."
    bob = people["bob"]
    assert client.get(f"{API}/{cid}/away", headers=bob["headers"]).status_code == 404


def test_nothing_can_be_sent_to_a_chat_deleted_elsewhere(app, client, people, model):
    """CHAT-FAIL-30: the server refuses a message to a deleted chat; Undo
    (restore) brings it back."""
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    assert client.delete(f"{API}/{cid}", headers=alice["headers"]).status_code == 204
    resp = _send(client, alice["headers"], cid, "hello?", "c-00000001")
    assert resp.status_code == 404
    assert client.post(f"{API}/{cid}/restore", headers=alice["headers"]).status_code == 200
    model.turns = [Script(text="Back.")]
    again: dict[str, Any] = _send(client, alice["headers"], cid, "hello?", "c-00000002").json()
    _wait(app, again["turn"]["id"])
