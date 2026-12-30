"""Performance and local model rows over the API (CHAT-PERF-7, CHAT-PERF-8,
CHAT-PERF-10, CHAT-PERF-13). Scripted model and a fake Ollama server only."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import anyio
import anyio.to_thread
import pytest
import structlog
from structlog.testing import capture_logs

from stonks.app import assistant_chat, assistant_chat_more
from stonks.app import context as app_context
from stonks.assistant import tool_index
from stonks.assistant.fake import FakeChatModel, Script
from stonks.store.state import BUSY_TIMEOUT_SECONDS, SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.multiuser.test_assistant_chat_extras import SKILL_MD
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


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


# ---- CHAT-PERF-7: the Ollama version at startup -----------------------------------------


def _check(app, monkeypatch):
    chat = app.state.services.assistant_chat
    with capture_logs() as logs:
        monkeypatch.setattr(assistant_chat, "_log", structlog.get_logger(assistant_chat.__name__))
        version = anyio.run(chat.check_server_version)
    return version, [entry for entry in logs if entry["event"] == "assistant.ollama_version_old"]


def test_startup_warns_when_ollama_is_older_than_the_minimum(app, ollama, monkeypatch):
    ollama.version = "0.20.6"
    version, warned = _check(app, monkeypatch)
    assert version == "0.20.6"
    assert len(warned) == 1 and warned[0]["log_level"] == "warning"
    assert warned[0]["minimum"] == "0.32.1" and "Update Ollama" in warned[0]["detail"]


def test_startup_is_quiet_on_a_current_ollama_and_never_raises(app, ollama, monkeypatch):
    ollama.version = "0.40.21"
    assert _check(app, monkeypatch) == ("0.40.21", [])
    ollama.down = True
    version, warned = _check(app, monkeypatch)
    assert version is None and warned == []


def test_the_version_check_runs_beside_the_start_and_never_holds_it(app, ollama):
    """serve() yields at once while the read waits on a slow server."""
    chat = app.state.services.assistant_chat
    started: list[float] = []

    async def slow_version() -> str | None:
        await anyio.sleep(30)
        return None

    async def go():
        chat.check_server_version = slow_version  # pyright: ignore[reportAttributeAccessIssue]
        t0 = time.monotonic()
        async with chat.serve():
            started.append(time.monotonic() - t0)

    anyio.run(go)
    assert started and started[0] < 5


@pytest.mark.parametrize("on", [True, False])
def test_the_tool_list_is_built_at_the_start_not_by_the_first_message(app, ollama, monkeypatch, on):
    """The first build loads the MCP package and took over 5 s on a busy
    server, with every page waiting behind the first message. It runs beside
    the start and never holds it. With the assistant off nothing is built."""
    asked, release = threading.Event(), threading.Event()

    def slow_index(*_a):
        asked.set()
        release.wait(30)

    monkeypatch.setattr(tool_index, "tool_index", slow_index)
    chat = app.state.services.assistant_chat
    if not on:
        app.state.services.context.settings.assistant.base_url = None
    started: list[float] = []

    async def go():
        t0 = time.monotonic()
        async with chat.serve():
            started.append(time.monotonic() - t0)
            await anyio.to_thread.run_sync(asked.wait, 5 if on else 0.3)
            release.set()

    anyio.run(go)
    assert asked.is_set() is on
    assert started and started[0] < 5


# ---- CHAT-PERF-8: side work never loads a second model ----------------------------------


def test_a_chats_title_is_written_by_the_chats_own_model(app, client, people, model):
    """A chat on Qwen gets its title from Qwen, not the default Gemma: the
    title never makes the server swap models behind the slot."""
    alice = people["alice"]["headers"]
    served: list[str] = []

    def factory(cfg):
        served.append(cfg.model_name)
        return model

    app.state.services.assistant.model_factory = factory
    model.turns = [Script(text="Here is your cash."), Script(text="Cash overview")]
    cid = _chat(client, alice, model="qwen")
    tid = _send(client, alice, cid, "how much cash do I have", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    end = time.monotonic() + 5
    while time.monotonic() < end:
        conv = client.get(f"{API}/conversations/{cid}", headers=alice).json()
        if conv["titleSource"] == "auto":
            break
        time.sleep(0.05)
    assert conv["title"] == "Cash overview"
    assert served == ["qwen3.5:9b-q4_K_M", "qwen3.5:9b-q4_K_M"]


def test_side_work_uses_the_model_the_slot_holds(app):
    chat = app.state.services.assistant_chat

    class Slot:
        def snapshot(self):
            return {"loaded": "qwen3.5:9b-q4_K_M"}

    chat._managing_slot = lambda cfg: Slot()  # pyright: ignore[reportAttributeAccessIssue]
    app.state.services.context.settings.assistant.base_url = "http://ollama.lan:11434"
    assert chat.side_config(None).model_name == "qwen3.5:9b-q4_K_M"


# ---- CHAT-PERF-10: opening a chat -------------------------------------------------------


def _filled(app, client, headers) -> str:
    """A chat with a few answers, seen a while ago: every read of the page runs."""
    cid = _chat(client, headers)
    store = app.state.services.assistant_chat.store
    parent: int | None = None
    for i in range(6):
        parent = store.add_message(cid, "user", f"Question {i}", parent_id=parent)
        parent = store.add_message(cid, "assistant", f"Answer {i}", parent_id=parent)
    client.put(f"{API}/conversations/{cid}/seen", json={"seq": 0}, headers=headers)
    return cid


def _open_chat(app, person, cid):
    from stonks.auth.principal import ROLE_SCOPES, Principal, Role

    scopes = ROLE_SCOPES[Role.TRADER]
    me = Principal(person["id"], "human", Role.TRADER, scopes, mfa_fresh=True, via="session")
    return app.state.services.assistant_chat.detail(
        me, cid, before_id=None, limit=40, focus_message_id=None
    )


def _connections_of_opening(app, person, cid, monkeypatch) -> int:
    """State connections this thread opens to answer one opened chat."""
    opened: list[int] = []
    real = SqliteState.__init__

    def counted(self, *args, **kwargs):
        opened.append(threading.get_ident())
        real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(SqliteState, "__init__", counted)
        view = _open_chat(app, person, cid)
    assert len(view.messages) == 12
    return opened.count(threading.get_ident())


def test_opening_a_chat_uses_one_state_connection(app, client, people, monkeypatch):
    """Each connection costs milliseconds, so a page built from a dozen
    small reads opens one, not a dozen. The settings are fresh here: the app
    reads them again every two seconds, on a connection of its own (below)."""
    cid = _filled(app, client, people["alice"]["headers"])
    monkeypatch.setattr(app_context, "OVERRIDES_TTL_SECONDS", float("inf"))
    _ = app.state.services.context.settings
    assert _connections_of_opening(app, people["alice"], cid, monkeypatch) == 1


def test_settings_due_for_a_reread_add_one_connection_not_one_per_read(
    app, client, people, monkeypatch
):
    cid = _filled(app, client, people["alice"]["headers"])
    monkeypatch.setattr(app_context, "OVERRIDES_TTL_SECONDS", float("inf"))
    app.state.services.context.invalidate_settings()
    assert _connections_of_opening(app, people["alice"], cid, monkeypatch) == 2


def test_opening_a_chat_never_waits_for_a_writer(app, client, people):
    """It only reads, so a job that holds the write lock does not hold it up."""
    cid = _filled(app, client, people["alice"]["headers"])
    path = app.state.services.context.settings.state.path
    with SqliteState(path) as writer, writer.transaction():
        started = time.monotonic()
        view = _open_chat(app, people["alice"], cid)
        waited = time.monotonic() - started
    assert len(view.messages) == 12
    assert waited < BUSY_TIMEOUT_SECONDS / 2


# ---- CHAT-PERF-13: a stable prompt prefix -----------------------------------------------


def test_two_turns_share_the_prompt_prefix_and_the_time_comes_last(
    app, client, people, model, monkeypatch
):
    alice = people["alice"]["headers"]
    skill = client.post(f"{API}/skills/import", json={"text": SKILL_MD}, headers=alice).json()
    cid = _chat(client, alice)
    client.patch(f"{API}/conversations/{cid}", json={"skillId": skill["id"]}, headers=alice)
    clock = [datetime(2026, 12, 16, 9, 30, tzinfo=UTC), datetime(2026, 12, 16, 9, 47, tzinfo=UTC)]

    class Moving(datetime):
        @classmethod
        def now(cls, tz=None):  # pyright: ignore[reportIncompatibleMethodOverride]
            # the first turn reads 09:30, every later read 09:47
            return (clock.pop(0) if len(clock) > 1 else clock[0]).astimezone(tz)

    monkeypatch.setattr(assistant_chat_more, "datetime", Moving)
    model.turns = [Script(text="One."), Script(text="Two.")]
    first = _send(client, alice, cid, "cash?", "c-00000001").json()["turn"]["id"]
    _wait(app, first)
    second = _send(client, alice, cid, "and now?", "c-00000002").json()["turn"]["id"]
    _wait(app, second)
    (one, tools_one, _), (two, tools_two, _) = model.requests[0], model.requests[-1]
    a, b = one[0].content, two[0].content
    assert "09:30" in a and "09:47" in b
    shared = len(a[: a.index("Today is")])
    # the system prompt, the skill body and every stable line come first
    assert a[:shared] == b[:shared]
    assert a.index('<skill trust="user" name="cash-check"') < a.index("Today is")
    assert a.rstrip().endswith(".")  # the per-turn line is the last one
    assert tools_one == tools_two


def test_the_market_state_goes_in_the_per_turn_tail(app, people, monkeypatch):
    # the market lines change with the clock, so they sit after the stable prefix
    chat = app.state.services.assistant_chat
    monkeypatch.setattr(
        chat, "market_lines", lambda owner_id, now, zone, exchanges: ["NYSE is open."]
    )
    stable, tail, _ = chat.turn_context(people["alice"]["id"], None)
    assert "NYSE is open." not in stable and "Today is" not in stable
    assert tail.startswith("Today is") and tail.endswith("NYSE is open.")


# ---- CHAT-PERF-14: the status line within 300 ms of send ---------------------------------

STATUS_WITHIN_MS = 300


def test_chat_perf_14_a_warm_turn_starts_its_status_line_within_300_ms_of_send(
    app, client, people, model
):
    """The server half of the fluency target: with the model warm and the
    default tools, the turn's RUN_STARTED (from which the console's status
    line has words, CHAT-STREAM-4) is in the log within 300 ms of the send.
    The console shows its own line from the moment you send. The fastest of
    three sends counts, so a busy test runner cannot fail it by itself."""
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    model.turns = [Script(text="Warm."), *(Script(text=f"Ready {i}.") for i in range(3))]
    _wait(app, _send(client, alice, cid, "warm up", "c-00000001").json()["turn"]["id"])
    events = app.state.services.assistant_chat.events
    waits: list[float] = []
    for i in range(3):
        sent_at = time.time() * 1000
        turn = _send(client, alice, cid, "and now?", f"c-0000001{i}").json()["turn"]["id"]
        _wait(app, turn)
        events.flush(cid)
        started = next(
            w
            for w in events.replay(cid, 0) or []
            if w.get("type") == "RUN_STARTED" and w.get("runId") == turn
        )
        waits.append(started["timestamp"] - sent_at)
    assert min(waits) < STATUS_WITHIN_MS, waits
