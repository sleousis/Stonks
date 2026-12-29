"""Tool rows through the API (CHAT-TOOL-7, CHAT-TOOL-9): a read that would
guess between the person's portfolios asks which with chips, and a research
write's Undo runs its inverse once, as the person. Scripted model, fake
bridge, no network."""

from __future__ import annotations

import json

import pytest

from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import ToolInfo
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.multiuser.test_assistant_chat_conv import _portfolio
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
CHATS = f"{API}/conversations"

#: get_portfolio's argument as the MCP server describes it: none means your own book.
OWN_BOOK = {
    "type": "object",
    "properties": {
        "portfolio_id": {"type": "string", "description": catalog.DEFAULT_BOOK_PHRASE},
    },
}


class BookBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        rest = [t for t in await super().tools() if t.name != "get_portfolio"]
        return [ToolInfo("get_portfolio", "your book", OWN_BOOK, True, False, False), *rest]


@pytest.fixture
def bridge() -> BookBridge:
    return BookBridge()


@pytest.fixture
def model(app, tmp_path, bridge) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda c: fake
    services.assistant.bridge_factory = lambda a, p: bridge
    return fake


def _turn(client, headers, cid: str, text: str, n: int) -> str:
    resp = _send(client, headers, cid, text, f"c-{n:08d}")
    assert resp.status_code == 202, resp.text
    return resp.json()["turn"]["id"]


# ---- CHAT-TOOL-7 --------------------------------------------------------------------


def test_two_portfolios_and_no_pin_ask_which_then_read_the_chosen_one(
    app, client, people, model, bridge
):
    alice = people["alice"]["headers"]
    growth = _portfolio(client, alice, "Growth")
    _portfolio(client, alice, "Income")
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="c1"),)),
        Script(text="Growth holds 1000 in cash."),
    ]
    cid = _chat(client, alice)
    tid = _turn(client, alice, cid, "how much cash do I have?", 1)
    _wait(app, tid)
    assert bridge.calls == []
    card = client.get(f"{CHATS}/{cid}", headers=alice).json()["pendingInterrupt"]
    assert card["reason"] == "question"
    labels = {c["label"] for c in card["payload"]["choices"]}
    assert {"Growth", "Income"} <= labels
    resp = client.post(
        f"{API}/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "accept", "answer": {"choice": growth}},
        headers=alice,
    )
    assert resp.status_code == 202, resp.text
    _wait(app, resp.json()["turn"]["id"])
    assert bridge.calls == [("get_portfolio", {"portfolio_id": growth})]
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    assert detail["messages"][-1]["content"] == "Growth holds 1000 in cash."


# ---- CHAT-TOOL-9 --------------------------------------------------------------------


def _alert_turn(app, client, headers, model) -> tuple[str, str]:
    model.turns = [
        Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}, id="w1"),)),
        Script(text="Alert set."),
    ]
    cid = _chat(client, headers)
    store = app.state.services.assistant_chat.store
    store.update(cid, tool_categories_json=json.dumps(["alerts"]))
    # A price alert asks first unless the person allowed it for this chat.
    store.allow_tool(cid, "create_price_alert")
    tid = _turn(client, headers, cid, "alert me on AAPL", 2)
    _wait(app, tid)
    return cid, tid


def _tool_meta(client, headers, cid: str, tool_call_id: str) -> dict:
    detail = client.get(f"{CHATS}/{cid}", headers=headers).json()
    found = [
        t
        for m in detail["messages"]
        for t in (m.get("meta") or {}).get("tools", [])
        if t["toolCallId"] == tool_call_id
    ]
    return found[-1]


def test_undo_runs_the_inverse_once_as_the_person(app, client, people, model, bridge):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    cid, _tid = _alert_turn(app, client, alice, model)
    assert bridge.calls == [("create_price_alert", {"ticker": "AAPL.US"})]
    meta = _tool_meta(client, alice, cid, "w1")
    assert meta["status"] == "done" and meta["change"]["undo"] is True
    assert client.post(f"{CHATS}/{cid}/tool-calls/w1/undo", headers=bob).status_code == 404
    done = client.post(f"{CHATS}/{cid}/tool-calls/w1/undo", headers=alice)
    assert done.status_code == 200, done.text
    assert done.json()["undone"] is True
    assert bridge.calls[-1] == ("delete_price_alert", {"alert_id": "alr_1", "confirm": True})
    again = client.post(f"{CHATS}/{cid}/tool-calls/w1/undo", headers=alice)
    assert again.status_code == 409 and again.json()["code"] == "already_undone"
    meta = _tool_meta(client, alice, cid, "w1")
    assert meta["change"]["undo"] is False and meta["change"]["undone"] is True
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    outcome = next(m["meta"]["outcome"] for m in detail["messages"] if "outcome" in m["meta"])
    assert outcome["changes"][0]["undo"] is False


def test_a_failed_undo_says_why_and_can_be_tried_again(app, client, people, model, bridge):
    alice = people["alice"]["headers"]
    cid, _tid = _alert_turn(app, client, alice, model)
    bridge.fail_with["delete_price_alert"] = "Not found: the alert is already gone"
    failed = client.post(f"{CHATS}/{cid}/tool-calls/w1/undo", headers=alice)
    assert failed.status_code == 409 and failed.json()["code"] == "undo_failed"
    assert "already gone" in failed.json()["detail"]
    del bridge.fail_with["delete_price_alert"]
    assert client.post(f"{CHATS}/{cid}/tool-calls/w1/undo", headers=alice).status_code == 200


def test_a_change_without_an_inverse_cannot_be_undone(app, client, people, model, bridge):
    alice = people["alice"]["headers"]
    model.turns = [Script(calls=(call("get_bars", {"ticker": "A"}, id="r1"),)), Script(text="x")]
    cid = _chat(client, alice)
    _wait(app, _turn(client, alice, cid, "bars of $A", 3))
    resp = client.post(f"{CHATS}/{cid}/tool-calls/r1/undo", headers=alice)
    assert resp.status_code == 409 and resp.json()["code"] == "cannot_undo"
    assert client.post(f"{CHATS}/{cid}/tool-calls/nope/undo", headers=alice).status_code == 404
