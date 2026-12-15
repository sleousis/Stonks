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
    assert caller["meta"]["suggestedOrders"][0]["status"] == "approved"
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


def _drafted(app, client, alice, model) -> tuple[str, dict[str, Any], str]:
    """A turn that drafted the order: the chat, its first message and turn."""
    model.turns = [
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="Drafted for your approval."),
    ]
    cid = _chat(client, alice)
    sent = _send(client, alice, cid, "Buy five UP", "c-00000021").json()
    _wait(app, sent["turn"]["id"])
    return cid, sent["message"], sent["turn"]["id"]


def _draft_status(client, alice, draft_id: str) -> str:
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    return next(d for d in items if d["id"] == draft_id)["status"]


def test_chat_queue_13_regenerate_without_the_confirm_is_refused(
    app, client, people, setup, settings
):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid, _, _ = _drafted(app, client, alice, model)
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    answer = detail["messages"][-1]
    resp = client.post(
        f"{API}/messages/{answer['id']}/regenerate",
        json={"clientMessageId": "c-00000022"},
        headers=alice,
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "drafts_pending"
    assert _draft_status(client, alice, draft_id) == "pending"


def test_chat_queue_13_a_confirmed_regenerate_withdraws_and_marks_the_version(
    app, client, people, setup, settings
):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid, _, _ = _drafted(app, client, alice, model)
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    caller_id = next(m for m in detail["messages"] if m.get("toolCalls"))["id"]
    answer = detail["messages"][-1]
    model.turns = [Script(text="On second thought, nothing to buy.")]
    resp = client.post(
        f"{API}/messages/{answer['id']}/regenerate",
        json={"clientMessageId": "c-00000022", "withdrawDraftIds": [draft_id]},
        headers=alice,
    )
    assert resp.status_code == 202, resp.text
    new_turn = resp.json()["turn"]["id"]
    _wait(app, new_turn)
    assert _draft_status(client, alice, draft_id) == "withdrawn"
    with SqliteState(settings.state.path) as state:
        row = state.sql(
            "SELECT replaced_by_turn_id, decision_note FROM order_drafts WHERE id = ?", [draft_id]
        )[0]
    assert row["replaced_by_turn_id"] == new_turn
    # the earlier version stays readable, its card says what replaced it
    back = client.put(
        f"{API}/conversations/{cid}/active-version",
        json={"messageId": caller_id},
        headers=alice,
    ).json()
    caller = next(m for m in back["messages"] if m["id"] == caller_id)
    card = caller["meta"]["suggestedOrders"][0]
    assert card["status"] == "withdrawn" and card["replacedByVersion"] == 2
    with SqliteState(settings.state.path) as state:
        payloads = [
            r["payload_json"]
            for r in state.sql(
                "SELECT payload_json FROM assistant_events WHERE conversation_id = ?", [cid]
            )
        ]
    assert any("replacedByVersion" in p and draft_id in p for p in payloads)


def test_chat_queue_13_a_confirmed_edit_withdraws_the_earlier_draft(
    app, client, people, setup, settings
):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid, first, _ = _drafted(app, client, alice, model)
    refused = _send(client, alice, cid, "Buy three UP", "c-00000023", editOf=first["id"])
    assert refused.status_code == 409 and refused.json()["code"] == "drafts_pending"
    model.turns = [Script(text="Fine, nothing yet.")]
    edit = _send(
        client,
        alice,
        cid,
        "Buy three UP",
        "c-00000024",
        editOf=first["id"],
        withdrawDraftIds=[draft_id],
    )
    assert edit.status_code == 202, edit.text
    _wait(app, edit.json()["turn"]["id"])
    assert _draft_status(client, alice, draft_id) == "withdrawn"
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    assert [d["id"] for d in items if d["status"] == "pending"] == []
