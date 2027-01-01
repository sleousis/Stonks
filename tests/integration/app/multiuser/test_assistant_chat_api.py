"""The agentic chat routes end to end (design section 5.3): send answers 202,
the turn runs on the server, events replay from the log, the queue, stop,
versions and cards. A scripted model and a fake tool bridge: no network."""

from __future__ import annotations

import json
import time
from threading import Event
from typing import Any

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from tests.unit.assistant.chat_support import FakeBridge

BASE_URL = "http://model.local/v1"
API = "/api/assistant/conversations"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False  # scripted turns stay in order
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def _chat(client, headers, **body: Any) -> str:
    resp = client.post(API, json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _send(client, headers, cid: str, text: str, client_id: str, **extra: Any):
    return client.post(
        f"{API}/{cid}/messages",
        json={"clientMessageId": client_id, "text": text, **extra},
        headers=headers,
    )


def _wait(app, turn_id: str, timeout: float = 10.0) -> None:
    chat = app.state.services.assistant_chat
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        turn = chat.store.turn(turn_id)
        if turn is not None and turn.status != "running" and not chat.runtime.is_running(turn_id):
            return
        time.sleep(0.02)
    raise AssertionError(f"turn {turn_id} still running")


def _idle(app, owner_id: str, timeout: float = 10.0) -> None:
    store = app.state.services.assistant_chat.store
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if store.running_turn(owner_id) is None and store.next_queued_for(owner_id) is None:
            return
        time.sleep(0.02)
    raise AssertionError("still busy")


def _wire(app, cid: str) -> list[dict[str, Any]]:
    events = app.state.services.assistant_chat.events
    events.flush(cid)
    return events.replay(cid, 0) or []


def _names(wire):
    return [w["name"] if w["type"] == "CUSTOM" else w["type"] for w in wire]


def test_not_configured_is_503(client, people):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    resp = _send(client, alice, cid, "hi", "c-00000001")
    assert resp.status_code == 503 and resp.json()["code"] == "not_configured"


def test_send_is_202_and_the_answer_streams_into_the_log(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="Hello Alice.")]
    cid = _chat(client, alice["headers"])
    resp = _send(client, alice["headers"], cid, "hi there", "c-00000001")
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["message"]["role"] == "user" and body["message"]["clientMessageId"] == "c-00000001"
    tid = body["turn"]["id"]
    _wait(app, tid)
    names = _names(_wire(app, cid))
    assert names[:3] == ["stonks.conversation", "stonks.user_message", "RUN_STARTED"]
    assert "TEXT_MESSAGE_CONTENT" in names and "RUN_FINISHED" in names
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][-1]["content"] == "Hello Alice."
    assert detail["title"] == "hi there" and detail["titleSource"] == "fallback"
    assert detail["queue"] == {"conversationId": cid, "items": [], "hold": None}
    # the same client id again: the stored message, no second turn
    again = _send(client, alice["headers"], cid, "hi there", "c-00000001").json()
    assert again["message"]["id"] == body["message"]["id"] and again["turn"]["id"] == tid
    trace = client.get(f"/api/assistant/turns/{tid}/trace", headers=alice["headers"]).json()
    assert trace["outcome"] == "answered" and trace["errorDetail"] is None


def test_a_second_message_queues_then_starts_by_itself(app, client, people, model):
    alice = people["alice"]
    answer = Event()
    model.turns = [Script(text="first", gate=answer), Script(text="second")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    queued = _send(client, alice["headers"], cid, "two", "c-00000002")
    assert queued.status_code == 202
    q = queued.json()
    assert q["message"] is None and q["queueItem"]["state"] == "queued"
    # CHAT-FAIL-7: a retried POST with the same id finds the same queued row
    again = _send(client, alice["headers"], cid, "two", "c-00000002").json()
    assert again["queueItem"]["id"] == q["queueItem"]["id"]
    answer.set()
    _wait(app, first["turn"]["id"])
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["one", "first", "two", "second"]
    assert "stonks.queue" in _names(_wire(app, cid))


def test_queue_edit_and_remove(app, client, people, model):
    alice = people["alice"]
    answer = Event()
    model.turns = [Script(text="slow", gate=answer)]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    item = _send(client, alice["headers"], cid, "two", "c-00000002").json()["queueItem"]
    edited = client.patch(
        f"{API}/{cid}/queue/{item['id']}", json={"text": "two edited"}, headers=alice["headers"]
    )
    assert edited.status_code == 200 and edited.json()["text"] == "two edited"
    gone = client.delete(f"{API}/{cid}/queue/{item['id']}", headers=alice["headers"])
    assert gone.status_code == 204
    assert client.get(f"{API}/{cid}/queue", headers=alice["headers"]).json()["items"] == []
    answer.set()
    _wait(app, first["turn"]["id"])


def test_chat_queue_2_a_row_open_for_editing_waits_until_released(app, client, people, model):
    """CHAT-QUEUE-2: a queued row held for editing never starts under the person's
    hands. The hold shows as waiting_edit; Save (the patch) or a release lets it go."""
    alice = people["alice"]
    answer = Event()
    model.turns = [Script(text="first", gate=answer), Script(text="second")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    item = _send(client, alice["headers"], cid, "two", "c-00000002").json()["queueItem"]
    held = client.post(f"{API}/{cid}/queue/{item['id']}/hold", headers=alice["headers"])
    assert held.status_code == 200, held.text
    assert held.json()["state"] == "waiting_edit"
    answer.set()
    _wait(app, first["turn"]["id"])
    time.sleep(0.3)
    store = app.state.services.assistant_chat.store
    assert store.running_turn(alice["id"]) is None
    snap = client.get(f"{API}/{cid}/queue", headers=alice["headers"]).json()
    assert [i["state"] for i in snap["items"]] == ["waiting_edit"]
    edited = client.patch(
        f"{API}/{cid}/queue/{item['id']}", json={"text": "two edited"}, headers=alice["headers"]
    )
    assert edited.status_code == 200
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["one", "first", "two edited", "second"]


def test_chat_queue_2_releasing_a_hold_without_saving_starts_the_row(app, client, people, model):
    alice = people["alice"]
    answer = Event()
    model.turns = [Script(text="first", gate=answer), Script(text="second")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    item = _send(client, alice["headers"], cid, "two", "c-00000002").json()["queueItem"]
    assert (
        client.post(f"{API}/{cid}/queue/{item['id']}/hold", headers=alice["headers"]).status_code
        == 200
    )
    answer.set()
    _wait(app, first["turn"]["id"])
    gone = client.delete(f"{API}/{cid}/queue/{item['id']}/hold", headers=alice["headers"])
    assert gone.status_code == 204
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["one", "first", "two", "second"]


def test_stop_is_202_at_once_and_idempotent(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="never finishes", delay=30)]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "go", "c-00000001").json()["turn"]["id"]
    time.sleep(0.2)
    started = time.monotonic()
    first = client.post(f"/api/assistant/turns/{tid}/stop", headers=alice["headers"])
    assert first.status_code == 202
    assert first.json() == {"turnId": tid, "stopping": True}
    assert time.monotonic() - started < 2
    _wait(app, tid)
    again = client.post(f"/api/assistant/turns/{tid}/stop", headers=alice["headers"])
    assert again.status_code == 202
    # a finished turn answers too, with nothing left to stop
    assert again.json() == {"turnId": tid, "stopping": False}
    names = _names(_wire(app, cid))
    assert names.index("stonks.stop_ack") < names.index("RUN_FINISHED")
    turn = app.state.services.assistant_chat.store.turn(tid)
    assert turn.status == "stopped"
    # another person cannot see or stop it
    bob = people["bob"]["headers"]
    assert client.post(f"/api/assistant/turns/{tid}/stop", headers=bob).status_code == 404


def test_edit_makes_a_version_and_switching_moves_the_leaf(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="answer one"), Script(text="answer two")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "question", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    edit = _send(
        client,
        alice["headers"],
        cid,
        "better question",
        "c-00000002",
        editOf=first["message"]["id"],
    ).json()
    _wait(app, edit["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["better question", "answer two"]
    (version,) = detail["versions"]
    assert version["count"] == 2 and version["index"] == 2
    back = client.put(
        f"{API}/{cid}/active-version",
        json={"messageId": first["message"]["id"]},
        headers=alice["headers"],
    )
    assert back.status_code == 200, back.text
    assert [m["content"] for m in back.json()["messages"]] == ["question", "answer one"]


def test_regenerate_adds_a_sibling_answer(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="v1"), Script(text="v2")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "q", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    answer_id = detail["messages"][-1]["id"]
    regen = client.post(
        f"/api/assistant/messages/{answer_id}/regenerate",
        json={"clientMessageId": "c-00000009"},
        headers=alice["headers"],
    )
    assert regen.status_code == 202, regen.text
    _wait(app, regen.json()["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["q", "v2"]
    assert detail["versions"][0]["count"] == 2


def test_confirm_card_resume_and_first_answer_wins(app, client, people, model):
    alice = people["alice"]
    model.turns = [
        Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),)),
        Script(text="Stopped."),
    ]
    cid = _chat(client, alice["headers"])
    client.patch(f"{API}/{cid}", json={"toolCategories": ["risk"]}, headers=alice["headers"])
    tid = _send(client, alice["headers"], cid, "stop it", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    card = detail["pendingInterrupt"]
    assert card["reason"] == "confirm" and card["toolCallId"] == "k1"
    assert detail["queue"]["hold"] == "card"
    resp = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=alice["headers"],
    )
    assert resp.status_code == 202, resp.text
    again = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "cancel"},
        headers=alice["headers"],
    )
    assert again.status_code == 409 and again.json()["code"] == "already_answered"
    _wait(app, resp.json()["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["messages"][-1]["content"] == "Stopped."
    assert detail["pendingInterrupt"] is None and detail["queue"]["hold"] is None
    tool = next(m for m in detail["messages"] if m["role"] == "tool")
    assert json.loads(tool["content"])["ok"] is True


def test_events_of_a_deleted_chat_end_with_a_reset(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="hi")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "x", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    assert client.delete(f"{API}/{cid}", headers=alice["headers"]).status_code == 204
    resp = client.get(f"{API}/{cid}/events?after=0", headers=alice["headers"])
    assert resp.status_code == 200
    assert resp.headers["x-stonks-agui"] == "1"
    frames = [f for f in resp.text.split("\n\n") if f.strip()]
    assert frames[0].startswith("id: 1\n")
    last = json.loads(frames[-1].split("data: ", 1)[1])
    assert last["name"] == "stonks.reset" and last["value"] == {"reason": "deleted"}
    restored = client.post(f"{API}/{cid}/restore", headers=alice["headers"])
    assert restored.status_code == 200 and restored.json()["deleted"] is False


def test_search_finds_your_messages_only(app, client, people, model):
    alice, bob = people["alice"], people["bob"]
    model.turns = [Script(text="Apple looks steady."), Script(text="nothing")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "how is apple", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    hits = client.get("/api/assistant/search?q=apple", headers=alice["headers"]).json()
    assert {h["conversationId"] for h in hits["items"]} == {cid}
    assert len(hits["items"]) == 2
    assert client.get("/api/assistant/search?q=apple", headers=bob["headers"]).json()["items"] == []


def test_search_and_history_find_greek_without_its_accents(app, client, people, model):
    """REQ-QUAL-I18N-10: the index keeps Greek accents, people do not type them."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    model.turns = [Script(text="Το μέρισμα πληρώνεται τον Μάιο, με τις τιμές της ημέρας.")]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "Πότε έρχεται το Μέρισμα;", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)

    def found(q: str, who=alice) -> list[dict]:
        return client.get("/api/assistant/search", params={"q": q}, headers=who).json()["items"]

    assert len(found("μερισμα")) == len(found("ΜΕΡΙΣΜΑ")) == len(found("μέρισμα")) == 2
    (hit,) = found("τιμεσ μερισ")
    assert hit["snippet"][hit["matchStart"] : hit["matchEnd"]] == "μέρισμα"
    assert found("ερισμα") == [], "a word is matched from its start, as in the index"
    assert found("μερισμα", bob) == []
    page = client.get("/api/assistant/prompt-history", params={"q": "μερισμα"}, headers=alice)
    assert [r["text"] for r in page.json()["items"]] == ["Πότε έρχεται το Μέρισμα;"]


def test_unknown_tool_category_is_refused(client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    resp = client.patch(f"{API}/{cid}", json={"toolCategories": ["nope"]}, headers=alice)
    assert resp.status_code == 422


# ---- native Ollama (fake server) ---------------------------------------------------------


@pytest.fixture
def ollama(app):
    from tests.fakes.ollama_server import FakeOllama

    services = app.state.services
    services.context.settings.assistant.base_url = "http://ollama.lan:11434"
    # the fake serves Qwen only; Gemma, the shipped default, is not in it
    services.context.settings.assistant.model = "qwen"
    fake = FakeOllama()
    services.assistant_chat.transport = fake.transport()
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def test_status_reads_the_model_server(app, client, people, ollama):
    ollama.version = "0.11.0"
    ollama.loaded["qwen3.5:9b-q4_K_M"] = {"size": 10, "size_vram": 8, "context_length": 8192}
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    status = client.get("/api/assistant/status", headers=ada).json()
    assert status["configured"] and status["reachable"] and status["loaded"]
    assert status["capabilities"] == {"tools": True, "vision": False, "thinking": True}
    assert status["gpuShare"] == 0.8 and status["contextFloorOk"] is False
    codes = {w["code"] for w in status["warnings"]}
    assert {"ollama_version", "context_floor", "gpu_share"} <= codes
    assert status["modelDigest"] == "sha256:abc123"
    # people who are not admins get the codes but no fixes or digest
    plain = client.get("/api/assistant/status", headers=alice).json()
    assert plain["modelDigest"] is None
    assert all(w["adminFix"] is None for w in plain["warnings"])


def test_status_when_the_server_is_down(app, client, people, ollama):
    ollama.down = True
    status = client.get("/api/assistant/status", headers=people["alice"]["headers"]).json()
    assert status["configured"] is True and status["reachable"] is False


def test_status_says_the_usual_load_time(app, client, people, ollama, monkeypatch):
    """CHAT-STREAM-6: the status check carries the model's usual load time,
    so the chat can say "usually about N s" before any turn event."""

    class Slot:
        def estimate(self, model: str) -> float | None:
            return 12.0

        def start(self) -> None:
            return None

        def stop(self) -> None:
            return None

    svc = app.state.services.assistant_chat
    alice = people["alice"]["headers"]
    monkeypatch.setattr(svc._legacy, "slot", None, raising=False)
    assert client.get("/api/assistant/status", headers=alice).json()["loadEstimateSeconds"] is None
    monkeypatch.setattr(svc._legacy, "slot", Slot(), raising=False)
    assert client.get("/api/assistant/status", headers=alice).json()["loadEstimateSeconds"] == 12.0


def test_warm_loads_the_model_once_a_minute(app, client, people, ollama):
    alice = people["alice"]["headers"]
    assert client.post("/api/assistant/warm", headers=alice).status_code == 204
    assert client.post("/api/assistant/warm", headers=alice).status_code == 204
    generates = [p for p, _ in ollama.requests if p == "/api/generate"]
    assert generates == ["/api/generate"]


def test_a_slow_warm_answers_at_once_and_the_load_goes_on(app, client, people, ollama):
    """Incident 2026-12-08: the warm route held the request 90 s, then closed
    the connection and Ollama aborted the load. Now it answers within about a
    second, the status says loading, and the load is never cut short."""
    import threading
    import time as _time

    import anyio
    import httpx2

    release, aborted, finished = threading.Event(), [], []

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path != "/api/generate":
            return ollama.handle(request)
        try:
            while not release.is_set():  # noqa: ASYNC110 - the fake stands in for a slow disk
                await anyio.sleep(0.02)
        except BaseException:
            aborted.append(True)
            raise
        finished.append(True)
        return ollama.handle(request)

    app.state.services.assistant_chat.transport = httpx2.MockTransport(handler)
    alice = people["alice"]["headers"]
    started = _time.monotonic()
    assert client.post("/api/assistant/warm", headers=alice).status_code == 204
    assert _time.monotonic() - started < 5
    status = client.get("/api/assistant/status", headers=alice).json()
    assert status["loading"] is True and status["loadingSince"] is not None
    assert status["loaded"] is False
    release.set()
    deadline = _time.monotonic() + 5
    while not finished and _time.monotonic() < deadline:
        client.get("/api/assistant/starters", headers=alice)  # lets the app's loop run
        _time.sleep(0.02)
    assert finished and not aborted
    status = client.get("/api/assistant/status", headers=alice).json()
    assert status["loading"] is False


def test_a_turn_through_native_ollama(app, client, people, ollama):
    from tests.fakes.ollama_server import fixture

    ollama.chats.append(fixture("plain"))
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "cash?", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["messages"][-1]["content"] == "Your cash is 1,000 EUR."
    _, body = next((p, b) for p, b in ollama.requests if p == "/api/chat")
    assert body["options"]["num_ctx"] == 32768 and body["think"] is False


def _ask(app, client, headers, client_id: str) -> str | None:
    cid = _chat(client, headers)
    tid = _send(client, headers, cid, "cash?", client_id).json()["turn"]["id"]
    _wait(app, tid)
    return client.get(f"{API}/{cid}", headers=headers).json()["messages"][-1]["content"]


def test_warming_the_model_and_then_asking_answers_with_one_load(app, client, people, ollama):
    """The warm-up asks for the chat's window, so the first message fits and
    the model is not loaded a second time."""
    alice = people["alice"]["headers"]
    assert client.post("/api/assistant/warm", headers=alice).status_code == 204
    model = "qwen3.5:9b-q4_K_M"
    deadline = time.monotonic() + 5
    while model not in ollama.loaded and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ollama.loaded[model]["context_length"] == 32768
    assert _ask(app, client, alice, "c-00000001") == "ok"
    assert ollama.loads == 1


def test_a_small_window_another_program_loaded_does_not_refuse_the_message(
    app, client, people, ollama
):
    """The chat's own request brings its window, so a model left loaded with
    a small one is loaded again, not a reason to refuse."""
    model = "qwen3.5:9b-q4_K_M"
    ollama.loaded[model] = {"size": 10, "size_vram": 10, "context_length": 4096}
    assert _ask(app, client, people["alice"]["headers"], "c-00000001") == "ok"
    assert ollama.loaded[model]["context_length"] == 32768


def test_a_missing_model_is_a_plain_error(app, client, people, ollama):
    ollama.models.clear()
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    last = next(w for w in reversed(_wire(app, cid)) if w["type"] == "RUN_ERROR")
    assert last["code"] == "model_not_found"
    trace = client.get(f"/api/assistant/turns/{tid}/trace", headers=people["ada"]["headers"])
    assert trace.status_code == 404  # another person's turn


def test_a_chat_keeps_its_picked_model_and_answers_on_it(app, client, people, model):
    """CHAT-MODEL-9, CHAT-MODEL-10: the picker sets the chat's model, its
    turns run on that model, and each answer records the model that answered."""
    alice = people["alice"]["headers"]
    services = app.state.services
    served: list[str] = []

    def factory(cfg):
        served.append(cfg.model_name)
        return model

    services.assistant.model_factory = factory
    model.turns = [Script(text="On Qwen."), Script(text="On Gemma.")]
    cid = _chat(client, alice, model="qwen")
    assert client.get(f"{API}/{cid}", headers=alice).json()["model"] == "qwen"
    bad = client.patch(f"{API}/{cid}", json={"model": "nope"}, headers=alice)
    assert bad.status_code == 422 and "gemma" in bad.text
    first = _send(client, alice, cid, "one", "c-00000001").json()["turn"]["id"]
    _wait(app, first)
    picked = client.patch(f"{API}/{cid}", json={"model": "gemma"}, headers=alice).json()
    assert picked["model"] == "gemma"
    second = _send(client, alice, cid, "two", "c-00000002").json()["turn"]["id"]
    _wait(app, second)
    assert served == ["qwen3.5:9b-q4_K_M", "gemma4:12b-it-q4_K_M"]
    answers = [
        m
        for m in client.get(f"{API}/{cid}", headers=alice).json()["messages"]
        if m["role"] == "assistant"
    ]
    assert [a["meta"]["info"]["modelLabel"] for a in answers] == ["Qwen3.5 9B", "Gemma 4 12B"]
    assert answers[0]["meta"]["info"]["thinking"] is False
    back = client.patch(f"{API}/{cid}", json={"clearModel": True}, headers=alice).json()
    assert back["model"] is None


def test_an_admin_lock_runs_every_chat_on_the_default(app, client, people, model):
    """CHAT-MODEL-38: a chat that picked another model answers on the default."""
    alice = people["alice"]["headers"]
    services = app.state.services
    served: list[str] = []

    def factory(cfg):
        served.append(cfg.model_name)
        return model

    services.assistant.model_factory = factory
    services.context.settings.assistant.lock_to_default = True
    model.turns = [Script(text="On Gemma.")]
    cid = _chat(client, alice, model="qwen")
    turn = _send(client, alice, cid, "one", "c-00000001").json()["turn"]["id"]
    _wait(app, turn)
    assert served == ["gemma4:12b-it-q4_K_M"]


# ---- live events: modes, send now, history, summaries, side questions ---------------------


def test_mode_is_patched_and_derives_ask_before_change(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    assert client.get(f"{API}/{cid}", headers=alice).json()["mode"] == "auto"
    resp = client.patch(f"{API}/{cid}", json={"mode": "ask"}, headers=alice)
    assert resp.status_code == 200, resp.text
    assert resp.json()["mode"] == "ask" and resp.json()["askBeforeChange"] is True
    # an older console's switch still works, and maps to a mode
    resp = client.patch(f"{API}/{cid}", json={"askBeforeChange": False}, headers=alice)
    assert resp.json()["mode"] == "auto" and resp.json()["askBeforeChange"] is False
    resp = client.patch(f"{API}/{cid}", json={"mode": "research"}, headers=alice)
    assert resp.json()["mode"] == "research"
    change = [w["value"] for w in _wire(app, cid) if w.get("name") == "stonks.conversation"][-1]
    assert change == {"mode": "research", "askBeforeChange": False}


def test_a_viewer_cannot_leave_research(client, people, model):
    vic = people["vic"]["headers"]
    cid = _chat(client, vic)
    resp = client.patch(f"{API}/{cid}", json={"mode": "auto"}, headers=vic)
    assert resp.status_code == 409 and resp.json()["code"] == "mode_locked"
    assert client.patch(f"{API}/{cid}", json={"mode": "research"}, headers=vic).status_code == 200
    status = client.get("/api/assistant/status", headers=vic).json()
    assert status["envelope"]["chatModes"] == ["research"]


def test_running_turn_carries_its_start_seq_and_phase(app, client, people, model):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="slow answer", delay=30)]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "go", "c-00000001").json()["turn"]["id"]
    time.sleep(0.3)
    detail = client.get(f"{API}/{cid}", headers=alice).json()
    running = detail["runningTurn"]
    assert running["id"] == tid and running["startSeq"] >= 1
    assert running["status"]["phase"] == "queued"
    assert detail["lastSeq"] >= running["startSeq"]
    client.post(f"/api/assistant/turns/{tid}/stop", headers=alice)
    _wait(app, tid)


def test_send_now_joins_the_running_turn(app, client, people, model):
    alice = people["alice"]
    model.turns = [
        Script(calls=(call("get_portfolio", id="c1"),)),
        Script(text="Both answered."),
    ]
    app.state.services.assistant.bridge_factory = lambda app, principal: FakeBridge(delay=0.6)
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "first", "c-00000001").json()["turn"]["id"]
    time.sleep(0.3)
    resp = _send(client, alice["headers"], cid, "also this", "c-00000002", deliver="steer")
    assert resp.status_code == 202 and resp.json()["queueItem"] is not None
    _wait(app, tid)
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    users = [m["content"] for m in detail["messages"] if m["role"] == "user"]
    assert users == ["first", "also this"]
    assert detail["queue"]["items"] == []
    turns = app.state.services.assistant_chat.store.turns_of(cid)
    assert len(turns) == 1, "the steered message joined the same turn"


def test_prompt_history_is_yours_newest_first_and_merged(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="a"), Script(text="b"), Script(text="c")]
    cid = _chat(client, alice["headers"])
    for i, text in enumerate(["same", "same", "other"]):
        tid = _send(client, alice["headers"], cid, text, f"c-0000000{i}").json()["turn"]["id"]
        _wait(app, tid)
    page = client.get("/api/assistant/prompt-history", headers=alice["headers"]).json()
    rows = page["items"]
    assert [r["text"] for r in rows] == ["other", "same"]
    assert page["total"] == 2
    assert rows[0]["conversationId"] == cid and rows[0]["sentAt"]
    second = client.get(
        "/api/assistant/prompt-history",
        params={"limit": 1, "offset": 1},
        headers=alice["headers"],
    ).json()
    assert [r["text"] for r in second["items"]] == ["same"] and second["total"] == 2
    only = client.get(
        "/api/assistant/prompt-history",
        params={"scope": "chat", "conversationId": cid, "q": "oth"},
        headers=alice["headers"],
    ).json()
    assert [r["text"] for r in only["items"]] == ["other"]
    bob = people["bob"]["headers"]
    assert client.get("/api/assistant/prompt-history", headers=bob).json()["items"] == []
    resp = client.get(
        "/api/assistant/prompt-history",
        params={"scope": "chat", "conversationId": cid},
        headers=bob,
    )
    assert resp.status_code == 404


def test_summarize_takes_a_message_range(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    resp = client.post(
        f"{API}/{cid}/summarize", json={"fromMessageId": 1, "uptoMessageId": 2}, headers=alice
    )
    assert resp.status_code == 422
    resp = client.post(f"{API}/{cid}/summarize", json={"uptoMessageId": 999999}, headers=alice)
    assert resp.status_code == 404


def test_side_question_waits_while_another_answer_runs(app, client, people, model):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="slow", delay=30)]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "go", "c-00000001").json()["turn"]["id"]
    time.sleep(0.2)
    resp = client.post(f"{API}/{cid}/btw", json={"text": "what was that?"}, headers=alice)
    assert resp.status_code == 202 and resp.json()["waiting"] is True
    client.post(f"/api/assistant/turns/{tid}/stop", headers=alice)
    _wait(app, tid)
    model.turns = [Script(text="A side answer.")]
    before = len(app.state.services.assistant_chat.store.all_messages(cid))
    resp = client.post(f"{API}/{cid}/btw", json={"text": "what was that?"}, headers=alice)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"text": "A side answer.", "waiting": False}
    assert len(app.state.services.assistant_chat.store.all_messages(cid)) == before


def test_mentions_find_factors_and_chats(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice, title="Momentum notes")
    page = client.get(
        "/api/assistant/mentions", params={"q": "Momentum", "kinds": ["chat"]}, headers=alice
    ).json()
    assert [(i["kind"], i["id"]) for i in page["items"]] == [("chat", cid)]
    page = client.get(
        "/api/assistant/mentions", params={"q": "ROC", "kinds": ["factor"]}, headers=alice
    ).json()
    assert page["items"] and all(i["kind"] == "factor" for i in page["items"])


def _disclaimers(wire: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        w["value"]
        for w in wire
        if w["type"] == "CUSTOM"
        and w["name"] == "stonks.notice"
        and w["value"].get("kind") == "disclaimer"
    ]


def test_chat_conv_25_a_buy_or_sell_view_repeats_the_disclaimer(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="I would buy Apple at this level.")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "Apple?", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    answer = detail["messages"][-1]
    notices = _disclaimers(_wire(app, cid))
    assert notices == [{"kind": "disclaimer", "messageId": answer["id"], "data": {}}]
    # kept on the answer, so a reload shows it again
    assert answer["meta"]["notices"] == notices


def test_chat_conv_25_a_plain_answer_does_not_repeat_it(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="Your portfolio is worth 12,500 USD.")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "worth?", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    assert _disclaimers(_wire(app, cid)) == []
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert "notices" not in (detail["messages"][-1].get("meta") or {})
