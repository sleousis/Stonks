"""Model switching over the REST API (docs/requirements/assistant-chat.md,
section 23): the model routes, a chat turn that waits for its model to
load, a failed switch that leaves the message unsent, the per-chat choice,
the admin lock and the audit rows. The model server is a fake Ollama."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.fake_ollama import GEMMA, QWEN, FakeOllama
from stonks.assistant.slot import ModelSlot
from stonks.assistant.switch_store import SwitchStore
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up
from tests.integration.auth.helpers import session_principal

BASE_URL = "http://127.0.0.1:11434/v1"


def _events(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        for line in block.split("\n"):
            if line.startswith("data:"):
                out.append(json.loads(line[5:].strip()))
    return out


def _until(cond: Callable[[], Any], timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


@pytest.fixture
def world(app, settings):
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = BASE_URL
    cfg.model = "gemma"  # Gemma loaded and the default, Qwen one switch away
    cfg.slot.probe_timeout_seconds = 0.3
    cfg.slot.load_timeout_seconds = 1.0
    cfg.slot.debounce_seconds = 0.0
    cfg.slot.memory_check = "off"
    fake = FakeChatModel(supports_thinking=True)

    def factory(cfg):
        fake.thinking = cfg.thinking_on
        return fake

    services.assistant.model_factory = factory
    server = FakeOllama()
    server.holds(GEMMA)
    services.assistant.stop()
    slot = ModelSlot(
        lambda: services.assistant.config,
        SwitchStore(lambda: SqliteState(settings.state.path)),
        server_factory=lambda _cfg: server,
        free_ram=lambda: None,
        free_gpu=lambda: None,
    )
    services.assistant.slot = slot
    slot.start()
    _until(lambda: slot.snapshot()["known"])
    yield {
        "model": fake,
        "server": server,
        "slot": slot,
        "services": services,
        "settings": settings,
    }
    slot.stop()


def _conversation(client, headers) -> str:
    resp = client.post("/api/assistant/conversations", json={}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _say(client, headers, cid: str, **body: Any) -> list[dict[str, Any]]:
    resp = client.post(
        f"/api/assistant/conversations/{cid}/legacy-messages",
        json={"content": "hi", **body},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return _events(resp.text)


def test_the_picker_shows_each_models_state(client, people, world):
    alice = people["alice"]["headers"]
    view = client.get("/api/assistant/model", headers=alice).json()
    assert view["managed"] is True and view["loaded"] == "gemma"
    states = {m["id"]: m for m in view["models"]}
    assert states["gemma"]["state_text"] == "Loaded"
    assert states["qwen"]["state"] == "first_load"
    assert states["qwen"]["research"] is False and states["gemma"]["research"] is True
    assert view["admin"] is None  # CHAT-MODEL-33: the model block is for admins
    admin = client.get("/api/assistant/model", headers=people["ada"]["headers"]).json()
    assert admin["admin"]["version"] == "0.40.21"
    assert admin["admin"]["gpu_share"] == 1.0


def test_a_switch_is_followed_by_id(client, people, world):
    """CHAT-MODEL-2, -23."""
    alice = people["alice"]["headers"]
    resp = client.post("/api/assistant/model/switches", json={"model": "qwen"}, headers=alice)
    assert resp.status_code == 202, resp.text
    switch = resp.json()
    assert switch["mine"] is True and switch["to_model"] == "qwen"
    assert switch["from_label"] == "Gemma 4 12B" and switch["to_label"] == "Qwen3.5 9B"
    done = _until(
        lambda: (
            (
                v := client.get(
                    f"/api/assistant/model/switches/{switch['id']}", headers=alice
                ).json()
            )["status"]
            == "ready"
            and v
        )
    )
    assert {"waiting", "unloading", "loading", "warming", "ready"} <= set(done["phases"])
    assert done["error_detail"] is None
    # someone else cannot see it, an admin can
    bob = people["bob"]["headers"]
    assert (
        client.get(f"/api/assistant/model/switches/{switch['id']}", headers=bob).status_code == 404
    )
    mine = client.get("/api/assistant/model/switches", headers=alice).json()
    assert [s["id"] for s in mine["items"]] == [switch["id"]] and mine["total"] == 1
    assert client.get("/api/assistant/model/switches", headers=bob).json()["items"] == []


def test_an_unknown_model_is_a_field_error(client, people, world):
    alice = people["alice"]["headers"]
    resp = client.post("/api/assistant/model/switches", json={"model": "gpt"}, headers=alice)
    assert resp.status_code == 422


def test_a_turn_waits_for_its_model_and_streams_each_phase(client, people, world):
    """CHAT-MODEL-3, -8: the message runs once the model is ready."""
    world["model"].turns = [Script(text="From Qwen.")]
    alice = people["alice"]["headers"]
    cid = _conversation(client, alice)
    events = _say(client, alice, cid, model="qwen")
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "model" and events[0]["data"]["id"] == "qwen"
    phases = [e["data"]["status"] for e in events if e["kind"] == "model_switch"]
    assert phases[-1] == "ready" and "loading" in phases
    assert kinds.index("model_switch") < kinds.index("text")
    assert "".join(e["data"]["delta"] for e in events if e["kind"] == "text") == "From Qwen."
    turns = client.get(f"/api/assistant/conversations/{cid}/turns", headers=alice).json()
    turn = turns["items"][-1]
    assert turn["model_id"] == "qwen" and turn["switch_id"] is not None
    # the chat keeps the pick (CHAT-THINK-12)
    with SqliteState(world["settings"].state.path) as state:
        row = state.sql("SELECT model_id FROM assistant_conversations WHERE id = ?", [cid])
    assert row[0]["model_id"] == "qwen"


def test_a_failed_switch_leaves_the_message_unsent(client, people, world):
    """CHAT-MODEL-8, -12: nothing is stored, the error says why."""
    world["server"].down = True
    alice = people["alice"]["headers"]
    cid = _conversation(client, alice)
    events = _say(client, alice, cid, model="qwen")
    error = next(e for e in events if e["kind"] == "error")
    assert error["data"]["code"] == "unreachable"
    assert error["data"]["message"].startswith("The model server is not answering")
    done = events[-1]
    assert done["kind"] == "done" and done["data"]["unsent"] is True
    conv = client.get(f"/api/assistant/conversations/{cid}", headers=alice).json()
    assert conv["messages"] == []
    assert world["server"].did("unload") == []


def test_the_chat_keeps_its_thinking_choice(client, people, world):
    """CHAT-THINK-12, CHAT-THINK-1."""
    alice = people["alice"]["headers"]
    cid = _conversation(client, alice)
    resp = client.put(
        f"/api/assistant/conversations/{cid}/choice",
        json={"model": "gemma", "thinking": True},
        headers=alice,
    )
    assert resp.status_code == 200 and resp.json()["thinking"] is True
    world["model"].turns = [Script(text="Thought it over.", thinking="Hmm")]
    events = _say(client, alice, cid)
    assert events[0]["data"]["thinking"] is True
    assert any(e["kind"] == "thinking" for e in events)
    # thinking is off by default for a new chat
    other = _conversation(client, alice)
    assert _say(client, alice, other)[0]["data"]["thinking"] is False


def test_an_admin_lock_keeps_every_chat_on_the_default(client, people, world, settings, app):
    """CHAT-MODEL-38 with its audit row (CHAT-MODEL-33). Acting on the slot
    is a settings change: it needs a fresh second factor."""
    refused = client.post(
        "/api/assistant/model/admin",
        json={"action": "lock", "reason": "too many switches"},
        headers=people["ada"]["headers"],
    )
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"
    allow_step_up(app)
    ada = people["ada"]["headers"]
    alice = people["alice"]["headers"]
    resp = client.post(
        "/api/assistant/model/admin",
        json={"action": "lock", "reason": "too many switches"},
        headers=ada,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["lock_to_default"] is True
    refused = client.post("/api/assistant/model/switches", json={"model": "qwen"}, headers=alice)
    assert refused.status_code == 409 and refused.json()["code"] == "locked"
    cid = _conversation(client, alice)
    world["model"].turns = [Script(text="Gemma here.")]
    events = _say(client, alice, cid, model="qwen")
    notice = next(e for e in events if e["kind"] == "notice")
    assert notice["data"] == {
        "code": "locked",
        "message": "Your admin set Gemma 4 12B for all chats",
    }
    assert events[0]["data"]["id"] == "gemma"
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT action FROM audit_log WHERE action LIKE 'assistant.model.%'", [])
    assert [r["action"] for r in rows] == ["assistant.model.lock"]
    # only admins act on the slot
    denied = client.post(
        "/api/assistant/model/admin", json={"action": "unlock", "reason": "x" * 5}, headers=alice
    )
    assert denied.status_code == 403


def test_cancel_and_retry_are_the_requesters(client, people, world):
    """CHAT-MODEL-7, -12."""
    # The load never ends by itself here: on a busy machine a short one was
    # done before the cancel arrived, and a finished switch answers 409.
    world["services"].context.settings.assistant.slot.load_timeout_seconds = 600.0
    world["server"].load_seconds = 300.0
    alice = people["alice"]["headers"]
    switch = client.post(
        "/api/assistant/model/switches", json={"model": "qwen"}, headers=alice
    ).json()
    bob = people["bob"]["headers"]
    url = f"/api/assistant/model/switches/{switch['id']}"
    assert client.post(f"{url}/cancel", headers=bob).status_code == 404
    assert client.post(f"{url}/cancel", headers=alice).status_code == 200
    _until(lambda: client.get(url, headers=alice).json()["status"] == "cancelled")
    world["server"].load_seconds = 0.05
    retry = client.post(f"{url}/retry", headers=alice)
    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] != switch["id"]


def test_a_finished_switch_cannot_be_cancelled(client, people, world):
    """CHAT-MODEL-7: only a waiting or loading switch can be cancelled."""
    alice = people["alice"]["headers"]
    switch = client.post(
        "/api/assistant/model/switches", json={"model": "qwen"}, headers=alice
    ).json()
    url = f"/api/assistant/model/switches/{switch['id']}"
    _until(lambda: client.get(url, headers=alice).json()["status"] == "ready")
    late = client.post(f"{url}/cancel", headers=alice)
    assert late.status_code == 409 and "already ended" in late.text


def test_a_switch_route_without_a_slot_is_not_found(client, people, world):
    """A server Stonks does not manage has no switches to read or act on."""
    world["services"].assistant.slot = None
    alice = people["alice"]["headers"]
    for suffix in ("", "/cancel", "/retry"):
        method = client.get if not suffix else client.post
        assert (
            method(f"/api/assistant/model/switches/sw_x{suffix}", headers=alice).status_code == 404
        )
    world["services"].assistant.slot = world["slot"]


def test_answer_now_needs_your_own_chat(client, people, world):
    alice = people["alice"]["headers"]
    cid = _conversation(client, alice)
    assert (
        client.post(f"/api/assistant/conversations/{cid}/answer-now", headers=alice).status_code
        == 204
    )
    bob = people["bob"]["headers"]
    assert (
        client.post(f"/api/assistant/conversations/{cid}/answer-now", headers=bob).status_code
        == 404
    )


def test_the_event_stream_carries_every_phase(people, world):
    """CHAT-MODEL-2: an open chat gets each phase as it starts."""
    services = world["services"]
    principal = session_principal(people["alice"]["id"], people["alice"]["role"])

    async def go() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        stream = services.assistant_models.events(principal)
        with anyio.move_on_after(5.0):
            async for item in stream:
                out.append(item)
                if item["kind"] == "slot":
                    world["slot"].request_switch(QWEN, requester_id=principal.user_id)
                if item["kind"] == "switch" and item["switch"]["status"] == "ready":
                    break
        await stream.aclose()
        return out

    items = anyio.run(go)
    statuses = [i["switch"]["status"] for i in items if i["kind"] == "switch"]
    assert statuses[-1] == "ready" and "loading" in statuses


def test_the_agentic_chat_waits_for_its_model_and_shows_the_switch(people, world):
    """CHAT-MODEL-3 in the agentic chat: the runtime's gate holds the slot,
    streams ``status`` with phase ``loading_model`` and the switch, then
    lets the model call run."""
    from stonks.app.assistant import slot_gate

    emitted: list[tuple[str, dict[str, Any]]] = []
    ran: list[str] = []

    async def go() -> None:
        async with slot_gate(
            world["slot"], QWEN, people["alice"]["id"], lambda k, d: emitted.append((k, d))
        ):
            ran.append("model call")

    anyio.run(go)
    assert ran == ["model call"]
    phases = [d["switch"]["status"] for k, d in emitted if d.get("phase") == "loading_model"]
    assert {k for k, _ in emitted} == {"status"}
    assert "loading" in phases and phases[-1] == "ready"
    assert [m.name for m in world["server"].loaded_models] == [QWEN]


def test_the_agentic_chat_gate_fails_plainly_when_the_server_is_down(people, world):
    from stonks.app.assistant import slot_gate
    from stonks.assistant.model import ModelError

    world["server"].down = True

    async def go() -> None:
        async with slot_gate(world["slot"], QWEN, people["alice"]["id"], lambda k, d: None):
            raise AssertionError("the model call must not run")  # pragma: no cover

    with pytest.raises(ModelError, match="not answering"):
        anyio.run(go)


def _agentic(world, app) -> None:
    from tests.unit.assistant.chat_support import FakeBridge

    world["services"].context.settings.assistant.auto_titles = False
    world["services"].assistant.bridge_factory = lambda app, principal: FakeBridge()


def _answer_turn(app, turn_id: str) -> Any:
    store = app.state.services.assistant_chat.store
    runtime = app.state.services.assistant_chat.runtime
    return _until(
        lambda: (
            (t := store.turn(turn_id)) is not None
            and t.status != "running"
            and not runtime.is_running(turn_id)
            and t
        ),
        timeout=10.0,
    )


def test_regenerate_can_use_another_installed_model_for_that_one_version(
    app, client, people, world, monkeypatch
):
    """CHAT-MSG-9: Answer again with another model loads that model for the
    new version only; the chat keeps its own model."""
    _agentic(world, app)
    chat = app.state.services.assistant_chat
    # the scripted model stands in for the server; the slot still loads models
    monkeypatch.setattr(chat, "_managing_slot", lambda cfg: world["slot"])
    alice = people["alice"]["headers"]
    world["model"].turns = [Script(text="v1 from Gemma"), Script(text="v2 from Qwen")]
    cid = _conversation(client, alice)
    sent = client.post(
        f"/api/assistant/conversations/{cid}/messages",
        json={"clientMessageId": "c-00000001", "text": "q"},
        headers=alice,
    )
    assert sent.status_code == 202, sent.text
    first = _answer_turn(app, sent.json()["turn"]["id"])
    assert first.model == GEMMA
    detail = client.get(f"/api/assistant/conversations/{cid}", headers=alice).json()
    answer_id = detail["messages"][-1]["id"]
    regen = client.post(
        f"/api/assistant/messages/{answer_id}/regenerate",
        json={"clientMessageId": "c-00000002", "model": "qwen"},
        headers=alice,
    )
    assert regen.status_code == 202, regen.text
    second = _answer_turn(app, regen.json()["turn"]["id"])
    assert second.model == QWEN and second.status == "done"
    assert QWEN in [m.name for m in world["server"].loaded_models]
    detail = client.get(f"/api/assistant/conversations/{cid}", headers=alice).json()
    assert detail["messages"][-1]["content"] == "v2 from Qwen"
    assert detail["versions"][0]["count"] == 2
    assert detail.get("model") in (None, "gemma")  # the chat's own choice is untouched
    assert chat._turn_models == {}  # that one turn only


def test_regenerate_with_an_unknown_or_locked_model_is_refused(app, client, people, world):
    """CHAT-MSG-9 with CHAT-MODEL-38: an unknown model is a field error and
    an admin lock refuses another model plainly."""
    _agentic(world, app)
    alice = people["alice"]["headers"]
    world["model"].turns = [Script(text="v1")]
    cid = _conversation(client, alice)
    sent = client.post(
        f"/api/assistant/conversations/{cid}/messages",
        json={"clientMessageId": "c-00000001", "text": "q"},
        headers=alice,
    )
    _answer_turn(app, sent.json()["turn"]["id"])
    answer_id = client.get(f"/api/assistant/conversations/{cid}", headers=alice).json()["messages"][
        -1
    ]["id"]
    unknown = client.post(
        f"/api/assistant/messages/{answer_id}/regenerate",
        json={"clientMessageId": "c-00000002", "model": "nope"},
        headers=alice,
    )
    assert unknown.status_code == 422, unknown.text
    world["services"].context.settings.assistant.lock_to_default = True
    locked = client.post(
        f"/api/assistant/messages/{answer_id}/regenerate",
        json={"clientMessageId": "c-00000003", "model": "qwen"},
        headers=alice,
    )
    assert locked.status_code == 409 and locked.json()["code"] == "locked"


def test_an_error_before_the_answer_starts_gives_the_model_back(client, people, world, monkeypatch):
    """CHAT-MODEL-9: a switch waits for running answers, so one that failed
    before its first word must not count as running."""
    import sqlite3

    from stonks.app import assistant as assistant_app

    alice = people["alice"]
    cid = _conversation(client, alice["headers"])

    def locked(*_args: Any, **_kw: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(assistant_app.guard, "gate_for", locked)
        with pytest.raises(BaseException):  # noqa: B017 - the stream breaks off
            _say(client, alice["headers"], cid)
    rec = world["slot"].request_switch(QWEN, requester_id=alice["id"])
    _until(lambda: rec.status == "ready")
