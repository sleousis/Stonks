"""The conversation list through the app: pin and archive with archived chats
still found by search (CHAT-LIST-7), the marks for a running turn and a
suggested order waiting (CHAT-LIST-8), and chips that point at something
deleted or archived (CHAT-LIST-11). A scripted model: no network."""

from __future__ import annotations

import threading

import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    _chat,
    _send,
    _wait,
)
from tests.integration.app.multiuser.test_assistant_owner_decisions import _named_book
from tests.unit.assistant.chat_support import FakeBridge


@pytest.fixture
def model(app) -> FakeChatModel:
    """A scripted model and a fake tool bridge, as in test_assistant_chat_api.py."""
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def _row(client, headers, cid: str, **query: str) -> dict:
    params = "&".join(f"{k}={v}" for k, v in query.items())
    page = client.get(f"{API}?{params}", headers=headers).json()
    return next(c for c in page["items"] if c["id"] == cid)


# ---- CHAT-LIST-7 --------------------------------------------------------------------------


def test_pinned_chats_lead_and_archived_ones_are_still_found_by_search(app, client, people, model):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="Apple looks steady.")]
    old = _chat(client, alice)
    tid = _send(client, alice, old, "how is apple", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    newer = _chat(client, alice)
    assert client.patch(f"{API}/{old}", json={"pinned": True}, headers=alice).status_code == 200
    ids = [c["id"] for c in client.get(API, headers=alice).json()["items"]]
    assert ids.index(old) < ids.index(newer)

    resp = client.patch(f"{API}/{old}", json={"archived": True}, headers=alice)
    assert resp.status_code == 200 and resp.json()["archived"] is True
    assert old not in [c["id"] for c in client.get(API, headers=alice).json()["items"]]
    assert _row(client, alice, old, archived="true")["archived"] is True
    hits = client.get("/api/assistant/search?q=apple", headers=alice).json()["items"]
    assert {h["conversationId"] for h in hits} == {old}


def test_a_title_search_ignores_case_and_accents_and_reaches_archived_chats(client, people):
    alice = people["alice"]["headers"]

    def made(title: str) -> str:
        return client.post(API, json={"title": title}, headers=alice).json()["id"]

    greek, english, percent = made("Πτώση στο Main"), made("Drawdown in Main"), made("Up 100% now")
    assert client.patch(f"{API}/{greek}", json={"archived": True}, headers=alice).status_code == 200

    def found(q: str, **query: str) -> list[str]:
        page = client.get(API, params={"q": q, **query}, headers=alice).json()
        assert page["total"] == len(page["items"])
        return [c["id"] for c in page["items"]]

    assert found("πτωση") == []  # archived chats are asked for by name
    assert found("ΠΤΩΣΗ", archived="true") == [greek]
    assert found("DRAWDOWN") == [english]
    assert found("0%") == [percent]
    # The page is cut after the match, so the total counts matches only.
    page = client.get(API, params={"q": "n", "limit": 1, "offset": 1}, headers=alice).json()
    assert page["total"] == 2 and len(page["items"]) == 1


# ---- CHAT-LIST-8 --------------------------------------------------------------------------


def _draft(settings, owner: str, pid: str, cid: str, draft_id: str, status: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, conversation_id,"
            " retry_key, ticker, side, quantity, order_type, reason, reference_price,"
            " notional, status, created_at, expires_at)"
            " VALUES (?, ?, ?, 'assistant', ?, ?, 'AAPL.US', 'buy', 1, 'market', 'test',"
            " 100, 100, ?, '2026-12-15T10:00:00+00:00', '2099-01-01T00:00:00+00:00')",
            [draft_id, owner, pid, cid, draft_id, status],
        )


def test_the_list_marks_a_suggested_order_waiting(client, people, settings):
    alice = people["alice"]
    cid = _chat(client, alice["headers"])
    assert _row(client, alice["headers"], cid)["pendingOrders"] == 0
    pid = _named_book(settings, alice["id"], "Growth")
    _draft(settings, alice["id"], pid, cid, "d-1", "pending")
    _draft(settings, alice["id"], pid, cid, "d-2", "needs_recheck")
    _draft(settings, alice["id"], pid, cid, "d-3", "placed")
    _draft(settings, alice["id"], pid, cid, "d-4", "rejected")
    assert _row(client, alice["headers"], cid)["pendingOrders"] == 2
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["pendingOrders"] == 2


def test_the_list_marks_a_running_turn(app, client, people, model):
    from threading import Event

    alice = people["alice"]["headers"]
    gate = Event()
    model.turns = [Script(text="slow", gate=gate)]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "hi", "c-00000001").json()["turn"]["id"]
    try:
        assert _row(client, alice, cid)["running"] is True
    finally:
        gate.set()
    _wait(app, tid)
    assert _row(client, alice, cid)["running"] is False


# ---- CHAT-LIST-11 -------------------------------------------------------------------------


def test_a_chip_to_an_archived_or_deleted_thing_reads_gone_and_never_fails_the_turn(
    app, client, people, settings, model
):
    alice = people["alice"]
    headers = alice["headers"]
    kept = _named_book(settings, alice["id"], "Growth")
    archived = _named_book(settings, alice["id"], "Old")
    model.turns = [Script(text="Noted."), Script(text="Still fine.")]
    cid = _chat(client, headers)
    refs = [
        {"kind": "portfolio", "id": kept},
        {"kind": "portfolio", "id": archived},
        {"kind": "strategy", "id": "never-registered"},
        # a kind with no owner record (factor) is never marked when the chat is read
        {"kind": "factor", "id": "BETA20"},
    ]
    sent = _send(client, headers, cid, "look at these", "c-00000001", contextRefs=refs)
    assert sent.status_code == 202, sent.text
    _wait(app, sent.json()["turn"]["id"])
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = ?", [archived])

    detail = client.get(f"{API}/{cid}", headers=headers).json()
    chips = {r["id"]: r["gone"] for r in detail["messages"][0]["contextRefs"]}
    assert chips == {kept: False, archived: True, "never-registered": True, "BETA20": False}

    # a second message naming the archived book still runs to its answer
    again = _send(client, headers, cid, "and now", "c-00000002", contextRefs=[refs[1]])
    assert again.status_code == 202, again.text
    _wait(app, again.json()["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=headers).json()
    assert detail["messages"][-1]["content"] == "Still fine."


def test_another_persons_portfolio_reads_gone(app, client, people, settings, model):
    alice, bob = people["alice"], people["bob"]
    theirs = _named_book(settings, bob["id"], "Bob's")
    model.turns = [Script(text="ok")]
    cid = _chat(client, alice["headers"])
    sent = _send(
        client,
        alice["headers"],
        cid,
        "x",
        "c-00000001",
        contextRefs=[{"kind": "portfolio", "id": theirs}],
    )
    _wait(app, sent.json()["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert detail["messages"][0]["contextRefs"][0]["gone"] is True


# ---- the cost of a page ---------------------------------------------------------------------


def test_a_page_of_chats_takes_one_state_connection_off_the_event_loop(
    app, client, people, model, monkeypatch
):
    """The console reads 50 chats each time the assistant opens. A connection
    per small read made that seconds, and every stream waited for it."""
    from stonks.app import context

    alice = people["alice"]["headers"]
    for i in range(5):
        _chat(client, alice, title=f"chat {i}")
    chat = app.state.services.assistant_chat
    opened: list[int] = []
    threads: list[int] = []
    real_state, real_list = context.SqliteState, chat.list

    def counted(*args, **kwargs):
        opened.append(1)
        return real_state(*args, **kwargs)

    def listed(*args, **kwargs):
        threads.append(threading.get_ident())
        opened.clear()
        page = real_list(*args, **kwargs)
        threads.append(len(opened))
        return page

    async def loop_thread() -> int:
        return threading.get_ident()

    monkeypatch.setattr(context, "SqliteState", counted)
    monkeypatch.setattr(chat, "list", listed)
    assert len(client.get(API, headers=alice).json()["items"]) == 5
    thread, connections = threads
    assert connections == 1
    assert thread != client.portal.call(loop_thread)
