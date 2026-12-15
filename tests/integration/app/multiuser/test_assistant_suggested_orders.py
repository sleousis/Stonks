"""Suggested orders in the chat (design 6.9; CHAT-GENUI-11, C-ORD-13,
C-ORD-14): the card comes from the stored draft, Approvals quotes the
request, and a decision pushes the new status back into the chat."""

from __future__ import annotations

from typing import Any

import pytest

from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import OrderDraftService
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import ToolInfo, ToolOutcome
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.multiuser.test_order_drafts_api import NOW, _body, _book
from tests.integration.app.stepup import allow_step_up
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
#: draft_order's arguments (a write refuses arguments its schema does not list).
DRAFT = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "side": {"type": "string"},
        "quantity": {"type": "number"},
    },
}


class DraftBridge(FakeBridge):
    def __init__(self, draft_id: str) -> None:
        super().__init__()
        self.draft_id = draft_id

    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("draft_order", "draft an order", DRAFT, False, False, False),
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        if name == "draft_order":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"id": self.draft_id, "status": "pending"})
        return await super().call(name, arguments)


@pytest.fixture
def setup(app, client, people, settings):
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)
    services.order_drafts.on_change = services.assistant_chat.draft_changed
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.envelope.order_tools = True
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    made = client.post("/api/orders/drafts", json=_body(pid), headers=alice["headers"])
    assert made.status_code == 201, made.text
    draft_id = made.json()["id"]
    with SqliteState(settings.state.path) as state:  # as if the assistant drafted it
        state.execute("UPDATE order_drafts SET source = 'assistant' WHERE id = ?", [draft_id])
    model = FakeChatModel()
    services.assistant.model_factory = lambda c: model
    services.assistant.bridge_factory = lambda a, p: DraftBridge(draft_id)
    return model, draft_id, pid


def test_the_card_quote_and_status_push(app, client, people, setup, settings):
    model, draft_id, pid = setup
    alice = people["alice"]["headers"]
    model.turns = [
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="I drafted it for your approval."),
    ]
    cid = _chat(client, alice)
    request = "Please buy five shares of UP " + "because it looks cheap " * 10
    tid = _send(client, alice, cid, request, "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    caller = next(m for m in detail["messages"] if m.get("toolCalls"))
    (card,) = caller["meta"]["suggestedOrders"]
    assert card["draftId"] == draft_id and card["toolCallId"] == "d1"
    assert card["stamp"] == "PAPER" and card["status"] == "pending"
    assert card["portfolioId"] == pid and card["notional"] > 0

    listed = client.get("/api/orders/drafts", headers=alice).json()
    row = next(
        d for d in (listed["items"] if isinstance(listed, dict) else listed) if d["id"] == draft_id
    )
    assert row["user_quote"].startswith("Please buy five shares of UP")
    assert len(row["user_quote"]) <= 140 and row["message_id"] == caller["id"]
    assert row["conversation_deleted"] is False

    allow_step_up(app)
    ok = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice)
    assert ok.status_code == 200, ok.text
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    caller = next(m for m in detail["messages"] if m.get("toolCalls"))
    # the simulated broker books the fill at once, so the card says filled
    # (CHAT-MKT-11: only a booked fill reads filled, an unfilled order working)
    assert caller["meta"]["suggestedOrders"][0]["status"] == "filled"
    with SqliteState(settings.state.path) as state:
        payloads = [
            r["payload_json"]
            for r in state.sql(
                "SELECT payload_json FROM assistant_events WHERE conversation_id = ?", [cid]
            )
        ]
    assert any("order_status" in p and draft_id in p for p in payloads)


def test_a_voided_draft_is_refused_with_its_reason(app, client, people, setup, settings):
    _, draft_id, _ = setup
    alice = people["alice"]["headers"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE order_drafts SET status = 'voided', void_reason = 'split' WHERE id = ?",
            [draft_id],
        )
    allow_step_up(app)
    resp = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice)
    assert resp.status_code == 409
    assert resp.json()["code"] == "draft_voided" and resp.json()["voided_reason"] == "split"


def test_a_moved_price_needs_a_recheck(app, client, people, setup, settings):
    _, draft_id, _ = setup
    alice = people["alice"]["headers"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE order_drafts SET reference_price = reference_price * 0.8 WHERE id = ?",
            [draft_id],
        )
    allow_step_up(app)
    resp = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice)
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "price_moved" and body["moved_pct"] == pytest.approx(25.0, abs=0.5)


def test_a_new_message_never_discards_a_pending_draft(app, client, people, setup):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    model.turns = [
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="Drafted for your approval."),
        Script(text="Something else, then."),
    ]
    cid = _chat(client, alice)
    first = _send(client, alice, cid, "Buy five UP", "c-00000011").json()["turn"]["id"]
    _wait(app, first)
    second = _send(client, alice, cid, "Actually, what is the weather", "c-00000012")
    assert second.status_code in (200, 201, 202), second.text
    turn = (second.json().get("turn") or {}).get("id")
    if turn:
        _wait(app, turn)
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    assert next(d for d in items if d["id"] == draft_id)["status"] == "pending"
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    caller = next(m for m in detail["messages"] if m.get("toolCalls"))
    assert caller["meta"]["suggestedOrders"][0]["status"] == "pending"  # keeps Discard


def test_mkt_10_the_card_waits_only_while_the_trading_run_writes(
    app, client, people, setup, settings
):
    model, _draft_id, _pid = setup
    alice = people["alice"]["headers"]
    model.turns = [
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="I drafted it for your approval."),
    ]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "Buy five UP", "c-00000010").json()["turn"]["id"]
    _wait(app, tid)

    def waiting() -> bool:
        detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
        caller = next(m for m in detail["messages"] if m.get("toolCalls"))
        return caller["meta"]["suggestedOrders"][0]["waitingForTradingRun"]

    assert waiting() is False
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('t-run', ?, 'running')",
            [NOW.isoformat()],
        )
    assert waiting() is True
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE tick_runs SET status = 'ok' WHERE id = 't-run'")
    assert waiting() is False  # the line goes once the run ends
