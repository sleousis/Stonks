"""A temporary chat (CHAT-PRIV-9): never kept as a conversation, never in
lists, search, history, exports or the review set, gone with its events,
turns and files once its last turn ends plus the reattach window, while the
audit rows of its tool calls stay. Scripted model, fake bridge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
WORD = "TEMPzq42"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda c: fake
    services.assistant.bridge_factory = lambda a, p: FakeBridge()
    return fake


def _temporary_turn(app, client, headers, model) -> tuple[str, str]:
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="t1"),)),
        Script(text=f"You hold 3 AAPL. {WORD}"),
    ]
    cid = _chat(client, headers, temporary=True)
    sent = _send(client, headers, cid, f"what do I hold {WORD}", "c-00000001")
    assert sent.status_code == 202, sent.text
    tid = sent.json()["turn"]["id"]
    _wait(app, tid)
    return cid, tid


def test_a_temporary_chat_says_so_and_stays_out_of_every_list(app, client, people, model):
    alice = people["alice"]["headers"]
    cid, _ = _temporary_turn(app, client, alice, model)
    detail = client.get(f"{API}/conversations/{cid}", headers=alice)
    assert detail.status_code == 200 and detail.json()["temporary"] is True
    for path in (
        "/conversations",
        "/conversations?archived=true",
        "/conversations?deleted=true",
        f"/search?q={WORD}",
        f"/prompt-history?q={WORD}",
    ):
        got = client.get(f"{API}{path}", headers=alice)
        assert got.status_code == 200, (path, got.text)
        assert cid not in got.text and WORD not in got.text, path
    everything = client.get(f"{API}/export", headers=alice)
    assert everything.status_code == 200 and WORD.encode() not in everything.content


def test_a_normal_chat_is_not_temporary(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    assert client.get(f"{API}/conversations/{cid}", headers=alice).json()["temporary"] is False


def test_a_temporary_answer_is_never_shared_for_review(app, client, people, model):
    alice = people["alice"]["headers"]
    cid, _ = _temporary_turn(app, client, alice, model)
    msgs = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"]
    answer = next(m for m in msgs if m["role"] == "assistant")
    shared = client.put(
        f"{API}/messages/{answer['id']}/feedback",
        json={"rating": "down", "shareForReview": True},
        headers=alice,
    )
    assert shared.status_code == 409, shared.text
    assert shared.json()["code"] == "temporary"
    with SqliteState(app.state.services.context.settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM assistant_cases")


def test_a_temporary_chat_reads_no_saved_memory_and_saves_none(app, client, people, model):
    alice = people["alice"]["headers"]
    note = {"text": "I prefer dividend payers"}
    assert client.post(f"{API}/memories", json=note, headers=alice).status_code == 201
    cid, _ = _temporary_turn(app, client, alice, model)
    system = model.requests[0][0][0].content
    assert "dividend payers" not in system and "<memory" not in system
    refused = client.post(
        f"{API}/memories", json={"text": "from here", "conversationId": cid}, headers=alice
    )
    assert refused.status_code == 409 and refused.json()["code"] == "temporary", refused.text
    kept = client.get(f"{API}/memories", headers=alice).json()
    assert [m["text"] for m in kept] == ["I prefer dividend payers"]
    # a normal chat still reads the note
    model.turns = [Script(text="Noted.")]
    normal = _chat(client, alice)
    _wait(app, _send(client, alice, normal, "hi", "c-00000002").json()["turn"]["id"])
    assert "dividend payers" in model.requests[-1][0][0].content


def test_a_branch_of_a_temporary_chat_is_temporary(app, client, people, model):
    alice = people["alice"]["headers"]
    cid, _ = _temporary_turn(app, client, alice, model)
    msgs = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"]
    made = client.post(f"{API}/messages/{msgs[-1]['id']}/branch-to-new", headers=alice)
    assert made.status_code == 201, made.text
    assert made.json()["temporary"] is True


def _left(state: SqliteState, cid: str, tid: str) -> dict[str, int]:
    tables = [
        r["name"]
        for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")
        if not str(r["name"]).startswith("sqlite_")
    ]
    left: dict[str, int] = {}
    for table in tables:
        cols = {c["name"] for c in state.sql(f"PRAGMA table_info('{table}')")}
        for col, value in (("conversation_id", cid), ("turn_id", tid)):
            if col in cols:
                n = state.sql(f"SELECT COUNT(*) AS n FROM {table} WHERE {col} = ?", [value])
                if n[0]["n"]:
                    left[table] = left.get(table, 0) + int(n[0]["n"])
    return left


def test_a_temporary_chat_is_erased_after_the_reattach_window(app, client, people, model):
    alice = people["alice"]["headers"]
    chat = app.state.services.assistant_chat
    window = chat.config.reattach_window_seconds
    cid, tid = _temporary_turn(app, client, alice, model)
    soon = datetime.now(UTC) + timedelta(seconds=window / 2)
    assert chat.purge_temporary(now=soon) == 0
    assert client.get(f"{API}/conversations/{cid}", headers=alice).status_code == 200
    later = datetime.now(UTC) + timedelta(seconds=window + 60)
    assert chat.purge_temporary(now=later) == 1
    assert client.get(f"{API}/conversations/{cid}", headers=alice).status_code == 404
    with SqliteState(chat._ctx.settings.state.path) as state:
        assert set(_left(state, cid, tid)) <= {"assistant_tool_audit", "assistant_purges"}
        audit = state.sql("SELECT tool FROM assistant_tool_audit WHERE turn_id = ?", [tid])
        assert [a["tool"] for a in audit] == ["get_portfolio"]
        tomb = state.sql(
            "SELECT counts_json FROM assistant_purges WHERE conversation_id = ?", [cid]
        )
        assert tomb and WORD not in str(tomb[0]["counts_json"])


def test_a_normal_chat_is_never_erased_by_the_temporary_sweep(app, client, people, model):
    alice = people["alice"]["headers"]
    chat = app.state.services.assistant_chat
    model.turns = [Script(text="kept")]
    cid = _chat(client, alice)
    _wait(app, _send(client, alice, cid, "hi", "c-00000001").json()["turn"]["id"])
    assert chat.purge_temporary(now=datetime.now(UTC) + timedelta(days=1)) == 0
    assert client.get(f"{API}/conversations/{cid}", headers=alice).status_code == 200


def test_the_daily_purge_also_erases_an_idle_temporary_chat(app, client, people, model, settings):
    alice = people["alice"]["headers"]
    chat = app.state.services.assistant_chat
    cid, _ = _temporary_turn(app, client, alice, model)
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE assistant_conversations SET updated_at = ?", [old])
        state.execute("UPDATE assistant_turns SET started_at = ?, finished_at = ?", [old, old])
    assert chat.purge() == 1
    assert client.get(f"{API}/conversations/{cid}", headers=alice).status_code == 404


def test_the_runtime_sweep_runs_the_temporary_purge(app, monkeypatch):
    chat = app.state.services.assistant_chat
    ran: list[int] = []
    monkeypatch.setattr(chat, "purge_temporary", lambda: ran.append(1))
    chat.runtime.sweep()
    assert ran == [1]
