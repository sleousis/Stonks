"""Memory and context through the service and routes (CHAT-MEM-1, -6, -9,
-10, -11, -12): the per-turn context, the instructions version on the
answer, automatic summaries, the startup context check and explicit
memories. A scripted model and a fake tool bridge: no network."""

from __future__ import annotations

import io
import json
import time
import zipfile

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.model import ModelTurn
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait, _wire
from tests.unit.assistant.chat_support import FakeBridge, StreamModel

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


def _portfolio(app, owner_id: str, currency: str = "EUR", jurisdiction: str = "cy") -> str:
    with SqliteState(app.state.services.context.settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES ('pf_mem', ?, 'Growth', 'simulated', ?, '2026-12-01T00:00:00+00:00')",
            [owner_id, currency],
        )
        state.execute(
            "INSERT INTO portfolio_tax_settings (portfolio_id, jurisdiction, lot_method,"
            " wash_sales, updated_at, updated_by)"
            " VALUES ('pf_mem', ?, 'fifo', 0, '2026-12-01', 'service:test')",
            [jurisdiction],
        )
    return "pf_mem"


def _turn(app, client, headers, cid: str, text: str, client_id: str) -> str:
    resp = _send(client, headers, cid, text, client_id)
    assert resp.status_code == 202, resp.text
    tid = resp.json()["turn"]["id"]
    _wait(app, tid)
    return tid


def test_the_turn_context_holds_markets_the_pinned_portfolio_and_the_instructions_version(
    app, client, people, model
):
    alice = people["alice"]
    h = alice["headers"]
    client.put(
        f"{API}/prefs", json={"instructions": "Be brief.", "baseInstructionsVersion": 0}, headers=h
    )
    pid = _portfolio(app, alice["id"])
    cid = _chat(client, h, portfolioId=pid)
    model.turns = [Script(text="Fine.")]
    _turn(app, client, h, cid, "hi", "c-00000001")
    system = model.requests[0][0][0].content
    # CHAT-MEM-9: after the stable prefix, the date, the zone and the sessions
    assert system.index("Today is") > system.index("How you answer in the chat")
    # the configured exchanges join the markets the turn context names
    assert "Market XNYS" in system and "Market XETR" in system and "Market XLON" in system
    # CHAT-MEM-10: the pinned portfolio's currency and tax region
    assert "Pinned portfolio: Growth, base currency EUR, tax region Cyprus." in system
    assert "Every money figure" in system
    # CHAT-MEM-11: the answer records the instructions version it ran with
    store = app.state.services.assistant_chat.store
    answer = next(m for m in store.all_messages(cid) if m.role == "assistant")
    assert answer.meta["info"]["instructionsVersion"] == 1


def test_a_long_chat_is_summarised_past_70_percent_of_the_budget(app, client, people):
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    stream = StreamModel(
        calls=[
            [" ".join(f"word{i}" for i in range(1500)), ModelTurn("one", prompt_tokens=3000)],
            ["two", ModelTurn("two", prompt_tokens=3100)],
            ["three", ModelTurn("three", prompt_tokens=25_000)],
            ["They asked three things."],
        ]
    )
    services.assistant.model_factory = lambda cfg: stream
    h = people["alice"]["headers"]
    cid = _chat(client, h)
    for i, text in enumerate(("q1", "q2", "q3")):
        _turn(app, client, h, cid, text, f"c-0000001{i}")
    # CHAT-MEM-5: the meter's share survives a reload
    view = client.get(f"{API}/conversations/{cid}", headers=h).json()
    assert view["contextPct"] == round(100 * 25_000 / 32_768, 1)
    chat = services.assistant_chat
    path = chat.store.path(cid, chat.store.conversation(cid).active_leaf_id)
    summarized = None
    for _ in range(250):
        notices = [w["value"] for w in _wire(app, cid) if w.get("name") == "stonks.notice"]
        summarized = next((n for n in notices if n["kind"] == "summarized"), None)
        if summarized is not None:
            break
        time.sleep(0.02)
    assert summarized is not None
    found = chat.store.summary_range_for(cid, [m.id for m in path])
    assert found is not None and found[2] == "They asked three things."
    # the console can show the summary under its divider (CHAT-MEM-6)
    assert summarized["data"]["summary"] == "They asked three things."


def test_explicit_memories_are_listed_edited_turned_off_per_chat_and_deleted(
    app, client, people, model
):
    h = people["alice"]["headers"]
    cid = _chat(client, h)
    saved = client.post(
        f"{API}/memories", json={"text": "I hold EUR.", "conversationId": cid}, headers=h
    )
    assert saved.status_code == 201, saved.text
    mid = saved.json()["id"]
    # the chat shows "Saved to memory"
    notices = [w["value"] for w in _wire(app, cid) if w.get("name") == "stonks.notice"]
    assert any(n["kind"] == "memory_saved" for n in notices)
    listed = client.get(f"{API}/memories", headers=h).json()
    assert [m["text"] for m in listed] == ["I hold EUR."]
    edited = client.patch(f"{API}/memories/{mid}", json={"text": "I hold GBP."}, headers=h)
    assert edited.status_code == 200 and edited.json()["text"] == "I hold GBP."
    # nobody else sees or changes it
    bob = people["bob"]["headers"]
    assert client.get(f"{API}/memories", headers=bob).json() == []
    assert client.delete(f"{API}/memories/{mid}", headers=bob).status_code == 404
    # it reaches the prompt as untrusted data
    model.turns = [Script(text="Noted."), Script(text="Fine.")]
    _turn(app, client, h, cid, "hi", "c-00000021")
    assert '<memory trust="untrusted">\n- I hold GBP.' in model.requests[0][0][0].content
    # off for this chat
    off = client.patch(f"{API}/conversations/{cid}", json={"memoryOff": True}, headers=h)
    assert off.status_code == 200 and off.json()["memoryOff"] is True
    _turn(app, client, h, cid, "again", "c-00000022")
    assert "<memory" not in model.requests[1][0][0].content
    # your export carries them
    export = client.get(f"{API}/export", headers=h)
    with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
        kept = json.loads(archive.read("memories.json"))
    assert [m["text"] for m in kept] == ["I hold GBP."]
    assert client.delete(f"{API}/memories/{mid}", headers=h).status_code == 204
    assert client.get(f"{API}/memories", headers=h).json() == []


def test_a_memory_is_never_empty_or_too_long(client, people, model):
    h = people["alice"]["headers"]
    assert client.post(f"{API}/memories", json={"text": "  "}, headers=h).status_code == 422
    assert client.post(f"{API}/memories", json={"text": "x" * 501}, headers=h).status_code == 422


@pytest.fixture
def ollama(app):
    from tests.fakes.ollama_server import FakeOllama

    services = app.state.services
    services.context.settings.assistant.base_url = "http://ollama.lan:11434"
    services.context.settings.assistant.model = "qwen"
    fake = FakeOllama()
    services.assistant_chat.transport = fake.transport()
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def test_the_startup_check_reads_the_loaded_context(app, ollama):
    chat = app.state.services.assistant_chat
    ollama.loaded["qwen3.5:9b-q4_K_M"] = {"size": 10, "size_vram": 10, "context_length": 8192}
    assert anyio.run(chat.check_context) == 8192
    ollama.loaded["qwen3.5:9b-q4_K_M"]["context_length"] = 32768
    chat._info_cache = None
    assert anyio.run(chat.check_context) is None


def test_a_temporary_chat_neither_saves_nor_reads_memories(app, client, people, model):
    """CHAT-PRIV-9 with CHAT-MEM-12: a temporary chat is never used for memory."""
    h = people["alice"]["headers"]
    kept = client.post(f"{API}/memories", json={"text": "I hold EUR."}, headers=h)
    assert kept.status_code == 201, kept.text
    cid = _chat(client, h, temporary=True)
    refused = client.post(
        f"{API}/memories", json={"text": "From a temporary chat.", "conversationId": cid}, headers=h
    )
    assert refused.status_code == 409 and refused.json()["code"] == "temporary"
    assert [m["text"] for m in client.get(f"{API}/memories", headers=h).json()] == ["I hold EUR."]
    model.turns = [Script(text="Fine.")]
    _turn(app, client, h, cid, "hi", "c-00000009")
    system = model.requests[0][0][0].content
    assert "I hold EUR." not in system and "<memory trust" not in system
