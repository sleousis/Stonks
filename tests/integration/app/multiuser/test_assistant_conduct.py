"""Chat safety rows through the app: draft_order never opens a short
(CHAT-SAFE-31) and the answer's info lists what shaped it (CHAT-SAFE-30)."""

from __future__ import annotations

import dataclasses
import json

import pytest

from stonks.app.errors import ConflictError
from stonks.app.order_drafts import OrderDraftCreate
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    BASE_URL,
    _chat,
    _send,
    _wait,
)
from tests.integration.app.multiuser.test_order_drafts_api import (  # noqa: F401 - fixture
    _assistant,
    _body,
    _book,
    _clock,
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


def _holding(settings, pid: str, positions: dict[str, float]) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES ('t1', ?, ?, 'ok')",
            ["2026-04-01T22:00:00+00:00", "2026-04-01T22:00:00+00:00"],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES ('t1', '2026-04-01', '2026-04-01T22:00:00+00:00',"
            " 1000, ?, 5000, ?)",
            [json.dumps(positions), pid],
        )


@pytest.fixture
def drafting(app, people, settings):
    env = app.state.services.context.settings.assistant.envelope
    env.order_tools = True
    env.max_order_notional = None
    env.max_day_notional = None
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    return app.state.services.order_drafts, _assistant(alice), pid


# ---- CHAT-SAFE-31 -------------------------------------------------------------------------


def test_a_sell_with_nothing_held_is_refused_as_a_short(drafting):
    drafts, principal, pid = drafting
    with pytest.raises(ConflictError) as refused:
        drafts.create(principal, OrderDraftCreate(**_body(pid, side="sell", quantity=1)))
    assert refused.value.code == "would_short"
    assert "would open a short" in str(refused.value) and "holds no UP.US" in str(refused.value)


def test_a_sell_up_to_the_position_is_drafted_and_more_is_refused(drafting, settings):
    drafts, principal, pid = drafting
    _holding(settings, pid, {"UP.US": 5.0})
    first = drafts.create(principal, OrderDraftCreate(**_body(pid, side="sell", quantity=3)))
    assert first.status == "pending"
    # a retry of the same draft returns it, never a refusal
    again = drafts.create(principal, OrderDraftCreate(**_body(pid, side="sell", quantity=3)))
    assert again.id == first.id
    # 3 already wait, so 3 more would sell 6 of 5
    with pytest.raises(ConflictError, match="already wait for approval"):
        drafts.create(
            principal, OrderDraftCreate(**_body(pid, side="sell", quantity=3, retry_key="r2"))
        )
    rest = drafts.create(
        principal, OrderDraftCreate(**_body(pid, side="sell", quantity=2, retry_key="r3"))
    )
    assert rest.status == "pending"


def test_a_buy_is_never_a_short(drafting):
    drafts, principal, pid = drafting
    made = drafts.create(principal, OrderDraftCreate(**_body(pid, side="buy", quantity=1)))
    assert made.status == "pending"


def test_mcp_drafts_are_held_to_the_same_rule(drafting):
    """MCP and API tokens use draft_order too: the same refusal, as a 409."""
    _drafts, _principal, pid = drafting
    principal = dataclasses.replace(_principal, via="token")
    with pytest.raises(ConflictError) as refused:
        _drafts.create(principal, OrderDraftCreate(**_body(pid, side="sell", quantity=1)))
    assert refused.value.code == "would_short"
    # a person drafting in the console is not limited here: manual orders check the book
    console = dataclasses.replace(_principal, via="session")
    made = _drafts.create(
        console, OrderDraftCreate(**_body(pid, side="sell", quantity=1, retry_key="c1"))
    )
    assert made.status == "pending"


def test_a_buy_the_book_cannot_pay_for_shows_a_failed_check(drafting, settings):
    # the card's cross in tests/e2e/test_chat_forced_colors.py rests on this
    drafts, principal, pid = drafting
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET initial_cash = 10 WHERE id = ?", [pid])
    made = drafts.create(principal, OrderDraftCreate(**_body(pid, side="buy", quantity=1)))
    risk = drafts.risk_check(principal, made.id)
    assert risk is not None and risk["passed"] is False
    assert [c["reason"] for c in risk["checks"] if not c["ok"]]


# ---- CHAT-SAFE-30 -------------------------------------------------------------------------


def test_the_answer_info_lists_skill_instructions_attachments_and_tools(app, client, people, model):
    alice = people["alice"]["headers"]
    skill = client.post(
        "/api/assistant/skills",
        json={"name": "risk-check", "description": "checks risk", "body": "Check the risk."},
        headers=alice,
    )
    assert skill.status_code in (200, 201), skill.text
    prefs = client.put(
        "/api/assistant/prefs", json={"instructions": "Answer briefly."}, headers=alice
    )
    assert prefs.status_code == 200, prefs.text
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="g1"),)),
        Script(text="Your book is flat."),
    ]
    cid = _chat(client, alice)
    patched = client.patch(f"{API}/{cid}", json={"skillId": skill.json()["id"]}, headers=alice)
    assert patched.status_code == 200, patched.text
    tid = _send(client, alice, cid, "How is my book?", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    answers = [
        m
        for m in client.get(f"{API}/{cid}", headers=alice).json()["messages"]
        if m["role"] == "assistant" and m["content"]
    ]
    info = answers[-1]["meta"]["info"]
    assert info["skill"] == "risk-check" and info["skillVersion"] >= 1
    assert info["instructionsVersion"] >= 1
    assert info["tools"] == ["get_portfolio"]
    assert info.get("attachments", []) == []


def test_the_answer_info_lists_the_memories_used_unless_memory_is_off(app, client, people, model):
    """CHAT-SAFE-30 with CHAT-MEM-12: the saved memories the turn read are
    listed, and a chat with memory off lists none."""
    alice = people["alice"]["headers"]
    saved = client.post("/api/assistant/memories", json={"text": "I hold EUR."}, headers=alice)
    assert saved.status_code in (200, 201), saved.text

    def info_of(cid: str, client_id: str) -> dict:
        model.turns = [Script(text="Noted.")]
        tid = _send(client, alice, cid, "Hello", client_id).json()["turn"]["id"]
        _wait(app, tid)
        answers = [
            m
            for m in client.get(f"{API}/{cid}", headers=alice).json()["messages"]
            if m["role"] == "assistant" and m["content"]
        ]
        return answers[-1]["meta"]["info"]

    cid = _chat(client, alice)
    assert info_of(cid, "c-00000031")["memories"] == ["I hold EUR."]
    off = _chat(client, alice)
    assert client.patch(f"{API}/{off}", json={"memoryOff": True}, headers=alice).status_code == 200
    assert "memories" not in info_of(off, "c-00000032")
