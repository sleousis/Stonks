"""Conversation and composer rows of the agentic chat (CHAT-CONV-9,
CHAT-CONV-11, CHAT-CONV-16, CHAT-CONV-17): starters from the person's own
state, @ refs resolved on the server with an owner check, a chat pinned to
one portfolio, and follow-up chips after an answer. Scripted model, fake
bridge, no network."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import ToolInfo
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import (
    _chat,
    _names,
    _send,
    _wait,
    _wire,
)
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
CHATS = f"{API}/conversations"
NUDGE = re.compile(r"\b(buy|sell|short|draft|order|orders)\b", re.IGNORECASE)

PORTFOLIO_SCHEMA = {
    "type": "object",
    "properties": {"portfolio_id": {"type": "string"}},
}


class PortfolioBridge(FakeBridge):
    """The fake bridge, its portfolio read taking a portfolio id."""

    async def tools(self) -> list[ToolInfo]:
        base = await super().tools()
        return [
            ToolInfo("get_portfolio", "your book", PORTFOLIO_SCHEMA, True, False, False),
            *[t for t in base if t.name != "get_portfolio"],
        ]


@pytest.fixture
def bridge() -> PortfolioBridge:
    return PortfolioBridge()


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


def _portfolio(client, headers, name: str) -> str:
    made = client.post("/api/portfolios", json={"name": name}, headers=headers)
    assert made.status_code in (200, 201), made.text
    return made.json()["id"]


def _starters(client, headers) -> list[dict[str, Any]]:
    resp = client.get(f"{API}/starters", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---- CHAT-CONV-9: starters ------------------------------------------------------------


def test_starters_come_from_the_persons_own_state(client, people, model):
    alice = people["alice"]["headers"]
    _portfolio(client, alice, "Growth")
    made = client.post("/api/watchlists", json={"name": "Chips", "tickers": []}, headers=alice)
    assert made.status_code in (200, 201), made.text
    items = _starters(client, alice)
    assert 3 <= len(items) <= 4
    texts = [s["text"] for s in items]
    assert any("Growth" in t for t in texts), texts
    assert any("Chips" in t for t in texts), texts
    # Each starter carries its catalogue template and values, so a Greek desk
    # shows (and sends) it in Greek.
    for s in items:
        filled = s["template"].format(**s["params"])
        assert filled == s["text"]
    # Bob sees nothing of Alice's.
    bob = " ".join(s["text"] for s in _starters(client, people["bob"]["headers"]))
    assert "Growth" not in bob and "Chips" not in bob


def test_a_drawdown_starter_asks_about_the_cause(app, client, people, model, settings):
    alice = people["alice"]["headers"]
    pid = _portfolio(client, alice, "Growth")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO risk_halts (kind, scope, user_id, portfolio_id, halt, reason,"
            " tripped_by, tripped_at) VALUES ('drawdown', 'portfolio', ?, ?, 'buys',"
            " 'drawdown past 20%', 'circuit_breaker', ?)",
            [people["alice"]["id"], pid, datetime.now(UTC).isoformat()],
        )
    texts = [s["text"] for s in _starters(client, alice)]
    assert texts[0] == "What drove the drawdown in Growth?"


def test_no_starter_proposes_a_trade(client, people, model):
    """Even a portfolio named to nudge never turns into a trade starter."""
    alice = people["alice"]["headers"]
    _portfolio(client, alice, "Buy the dip")
    for who in ("alice", "bob", "vic", "ada"):
        items = _starters(client, people[who]["headers"])
        assert 3 <= len(items) <= 4, who
        for s in items:
            assert not NUDGE.search(s["text"]), (who, s["text"])


def test_a_viewer_gets_no_approval_starter(client, people, model):
    """A viewer cannot approve anything, so no starter is about approvals."""
    texts = [s["text"] for s in _starters(client, people["vic"]["headers"])]
    assert not any("approv" in t.lower() for t in texts), texts
    trader = [s["text"] for s in _starters(client, people["alice"]["headers"])]
    assert any("approv" in t.lower() for t in trader), trader


# ---- CHAT-CONV-11: @ refs resolved on the server --------------------------------------


def test_refs_are_resolved_with_an_owner_check(app, client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    mine = _portfolio(client, alice, "Growth")
    theirs = _portfolio(client, bob, "Secret book")
    model.turns = [Script(text="ok")]
    cid = _chat(client, alice)
    resp = _send(
        client,
        alice,
        cid,
        "compare @Growth and the other one",
        "c-00000001",
        contextRefs=[
            {"kind": "portfolio", "id": mine},
            {"kind": "portfolio", "id": theirs},
        ],
    )
    assert resp.status_code in (200, 201, 202), resp.text
    _wait(app, resp.json()["turn"]["id"])
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    user = next(m for m in detail["messages"] if m["role"] == "user")
    refs = {r["id"]: r for r in user["contextRefs"]}
    assert refs[mine]["label"] == "Growth" and refs[mine]["gone"] is False
    # Bob's book is not Alice's: kept as a gone chip, its name never shown.
    assert refs[theirs]["gone"] is True and refs[theirs]["label"] == theirs
    sent = model.requests[0][0]
    user_text = next(m.content for m in reversed(sent) if m.role == "user")
    assert f"portfolio {mine} (Growth)" in user_text
    assert theirs not in user_text.split("compare")[0]
    assert "Secret book" not in "".join(m.content for m in sent)


def test_an_unknown_ref_kind_is_refused(client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    resp = _send(
        client, alice, cid, "hi", "c-00000002", contextRefs=[{"kind": "secrets", "id": "x"}]
    )
    assert resp.status_code == 422, resp.text


# ---- CHAT-CONV-16: a chat pinned to one portfolio -------------------------------------


def test_a_chat_can_be_pinned_only_to_your_own_portfolio(client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    theirs = _portfolio(client, bob, "Secret book")
    cid = _chat(client, alice)
    refused = client.patch(f"{CHATS}/{cid}", json={"portfolioId": theirs}, headers=alice)
    assert refused.status_code == 404, refused.text
    made = client.post(CHATS, json={"portfolioId": theirs}, headers=alice)
    assert made.status_code == 404, made.text


def test_the_pinned_portfolio_shows_with_its_stamp(client, people, model):
    alice = people["alice"]["headers"]
    pid = _portfolio(client, alice, "Growth")
    cid = _chat(client, alice, portfolioId=pid)
    view = client.get(f"{CHATS}/{cid}", headers=alice).json()
    assert view["portfolio"] == {"id": pid, "name": "Growth", "stamp": "PAPER", "gone": False}
    listed = client.get(CHATS, headers=alice).json()["items"]
    assert next(c for c in listed if c["id"] == cid)["portfolio"]["name"] == "Growth"


def test_tool_calls_default_to_the_pinned_portfolio(app, client, people, model, bridge):
    alice = people["alice"]["headers"]
    pid = _portfolio(client, alice, "Growth")
    other = _portfolio(client, alice, "Income")
    cid = _chat(client, alice, portfolioId=pid)
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="c1"),)),
        Script(calls=(call("get_portfolio", {"portfolio_id": other}, id="c2"),)),
        Script(text="done"),
    ]
    resp = _send(client, alice, cid, "what do I hold", "c-00000003")
    _wait(app, resp.json()["turn"]["id"])
    asked = [args for name, args in bridge.calls if name == "get_portfolio"]
    # The pin fills a missing id, and never overrides one the model named.
    assert asked == [{"portfolio_id": pid}, {"portfolio_id": other}]
    system = model.requests[0][0][0].content
    assert pid in system and "Growth" in system


def test_a_switch_mid_chat_is_written_into_the_transcript(app, client, people, model):
    alice = people["alice"]["headers"]
    pid = _portfolio(client, alice, "Growth")
    other = _portfolio(client, alice, "Income")
    cid = _chat(client, alice, portfolioId=pid)
    model.turns = [Script(text="Growth is up.")]
    resp = _send(client, alice, cid, "how is it", "c-00000004")
    _wait(app, resp.json()["turn"]["id"])
    patched = client.patch(f"{CHATS}/{cid}", json={"portfolioId": other}, headers=alice)
    assert patched.status_code == 200, patched.text
    assert patched.json()["portfolio"]["name"] == "Income"
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    answer = [m for m in detail["messages"] if m["role"] == "assistant"][-1]
    notices = answer["meta"].get("notices", [])
    assert {"kind": "portfolio_changed", "data": {"portfolio": "Income", "stamp": "PAPER"}} in [
        {"kind": n["kind"], "data": n["data"]} for n in notices
    ]
    # Pinning the same portfolio again writes nothing new.
    client.patch(f"{CHATS}/{cid}", json={"portfolioId": other}, headers=alice)
    again = client.get(f"{CHATS}/{cid}", headers=alice).json()
    answer = [m for m in again["messages"] if m["role"] == "assistant"][-1]
    assert len(answer["meta"]["notices"]) == len(notices)


# ---- CHAT-CONV-17: follow-up chips after an answer ------------------------------------


def _answers(client, headers, cid: str) -> list[dict[str, Any]]:
    detail = client.get(f"{CHATS}/{cid}", headers=headers).json()
    return [m for m in detail["messages"] if m["role"] == "assistant" and m["content"]]


def test_an_answer_gets_follow_up_chips_that_never_repeat(app, client, people, model):
    alice = people["alice"]["headers"]
    _portfolio(client, alice, "Growth")
    cid = _chat(client, alice)
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="c1"),)),
        Script(text="Growth is up 2% this month."),
        Script(text="Mostly two holdings."),
    ]
    first = _send(client, alice, cid, "how is Growth", "c-00000017")
    _wait(app, first.json()["turn"]["id"])
    chips = _answers(client, alice, cid)[-1]["meta"]["followUps"]
    assert 1 <= len(chips) <= 3
    assert chips[0]["kind"] == "check" and chips[0]["text"] == "Show the data behind this."
    assert "What drove the change in this portfolio?" in [c["text"] for c in chips]
    for c in chips:
        assert not NUDGE.search(c["text"]), c
    # Sent live too, so the chips show without a reload.
    assert "stonks.follow_ups" in _names(_wire(app, cid))
    # The next answer offers none of the chips shown before.
    second = _send(client, alice, cid, "why", "c-00000018")
    _wait(app, second.json()["turn"]["id"])
    again = _answers(client, alice, cid)[-1]["meta"]["followUps"]
    assert again and again[0]["kind"] == "check"
    assert not {c["text"] for c in chips} & {c["text"] for c in again}


def test_a_failed_answer_gets_no_chips(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    model.turns = [Script(text="")]
    resp = _send(client, alice, cid, "hello", "c-00000019")
    _wait(app, resp.json()["turn"]["id"])
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    for m in detail["messages"]:
        assert "followUps" not in (m.get("meta") or {})


def test_a_failed_read_still_sets_the_topic(app, client, people, model, bridge):
    """The answer speaks about the portfolio even when the read failed."""
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    model.turns = [
        Script(calls=(call("get_portfolio", {"portfolio_id": "pf_missing"}, id="c1"),)),
        Script(text="I could not read that portfolio."),
    ]
    bridge.fail_with["get_portfolio"] = "Not found"
    resp = _send(client, alice, cid, "how is it", "c-00000020")
    _wait(app, resp.json()["turn"]["id"])
    chips = [c["text"] for c in _answers(client, alice, cid)[-1]["meta"]["followUps"]]
    assert "What drove the change in this portfolio?" in chips
