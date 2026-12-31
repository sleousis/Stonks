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
from tests.integration.app.multiuser.test_order_drafts_api import NOW, _assistant, _body, _book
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
            ToolInfo("search_instruments", "find", {"type": "object"}, True, False, False),
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        if name == "draft_order":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"id": self.draft_id, "status": "pending"})
        if name == "search_instruments":  # a draft takes only a resolver ticker (CHAT-SAFE-4)
            return ToolOutcome(ok=True, content={"items": [{"id": "UP.US"}]})
        if name == "get_bars":  # the quote the draft was built from
            self.calls.append((name, dict(arguments)))
            bars = [{"date": "2026-04-01", "close": 10.0}]
            return ToolOutcome(ok=True, content={"ticker": arguments.get("ticker"), "bars": bars})
        return await super().call(name, arguments)


@pytest.fixture
def setup(app, client, people, settings):
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)
    services.order_drafts.on_change = services.assistant_chat.draft_changed
    services.order_drafts.on_recheck = services.assistant_chat.draft_rechecked
    services.assistant_chat.risk_check = services.order_drafts.risk_check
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
        Script(calls=(call("search_instruments", {"q": "UP"}),)),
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
    caller = next(m for m in detail["messages"] if (m.get("meta") or {}).get("suggestedOrders"))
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
    caller = next(m for m in detail["messages"] if (m.get("meta") or {}).get("suggestedOrders"))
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
        Script(calls=(call("search_instruments", {"q": "UP"}),)),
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
    caller = next(m for m in detail["messages"] if (m.get("meta") or {}).get("suggestedOrders"))
    assert caller["meta"]["suggestedOrders"][0]["status"] == "pending"  # keeps Discard


def _draft_turn(app, client, alice, model, key: str) -> str:
    model.turns = [
        Script(calls=(call("get_bars", {"ticker": "UP.US"}, id="b1"),)),
        Script(calls=(call("search_instruments", {"q": "UP"}, id="s1"),)),
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="I drafted it for your approval."),
    ]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "Buy five UP", key).json()["turn"]["id"]
    _wait(app, tid)
    return cid


def _cards(client, alice, cid: str) -> list[dict[str, Any]]:
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    caller = next(m for m in detail["messages"] if (m.get("meta") or {}).get("suggestedOrders"))
    return caller["meta"]["suggestedOrders"]


def test_the_card_carries_the_pre_trade_risk_result_and_its_sources(app, client, people, setup):
    """CHAT-GENUI-8: the risk line is the preview of every rule, nothing placed.
    CHAT-GENUI-9: the card links the steps it came from."""
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000021")
    (card,) = _cards(client, alice, cid)
    assert card["risk"]["passed"] is True
    assert {c["name"] for c in card["risk"]["checks"]} >= {"envelope", "risk_rules"}
    assert card["sources"] == ["b1", "s1", "d1"]
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    assert next(d for d in items if d["id"] == draft_id)["status"] == "pending"  # never placed


def test_a_check_that_cannot_run_is_a_red_line_never_a_pass(app, client, people, setup):
    model, _, _ = setup
    app.state.services.assistant_chat.risk_check = lambda principal, draft_id: None
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000022")
    (card,) = _cards(client, alice, cid)
    assert card["risk"]["passed"] is False
    assert "could not run" in card["risk"]["checks"][0]["reason"]


def test_an_expired_draft_is_checked_again_at_a_fresh_quote(app, client, people, setup, settings):
    """CHAT-GENUI-10: the server refuses the stale approval, Re-check price
    drafts again into a new card that needs its own review."""
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000023")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE order_drafts SET expires_at = '2026-04-01T00:00:00+00:00' WHERE id = ?",
            [draft_id],
        )
    allow_step_up(app)
    stale = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice)
    assert stale.status_code == 409, stale.text

    made = client.post(f"/api/orders/drafts/{draft_id}/recheck", headers=alice)
    assert made.status_code == 201, made.text
    fresh = made.json()
    assert fresh["id"] != draft_id and fresh["status"] == "pending"
    again = client.post(f"/api/orders/drafts/{draft_id}/recheck", headers=alice)
    assert again.status_code == 201 and again.json()["id"] == fresh["id"]  # one new draft

    old_card, new_card = _cards(client, alice, cid)
    assert old_card["draftId"] == draft_id and old_card["status"] == "expired"
    assert old_card["replacedBy"] == fresh["id"]
    assert new_card["draftId"] == fresh["id"] and new_card["status"] == "pending"
    assert new_card["toolCallId"] == old_card["toolCallId"]
    with SqliteState(settings.state.path) as state:
        payloads = [
            r["payload_json"]
            for r in state.sql(
                "SELECT payload_json FROM assistant_events WHERE conversation_id = ?", [cid]
            )
        ]
    assert any("suggested_order" in p and fresh["id"] in p for p in payloads)
    still_stale = client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice)
    assert still_stale.status_code == 409


def test_only_an_expired_or_moved_draft_can_be_checked_again(app, client, people, setup):
    _, draft_id, _ = setup
    bob = people["bob"]["headers"]
    alice = people["alice"]["headers"]
    pending = client.post(f"/api/orders/drafts/{draft_id}/recheck", headers=alice)
    assert pending.status_code == 409 and pending.json()["code"] == "draft_not_recheckable"
    other = client.post(f"/api/orders/drafts/{draft_id}/recheck", headers=bob)
    assert other.status_code in (403, 404)


def _expire(settings, draft_id: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE order_drafts SET expires_at = '2026-04-01T00:00:00+00:00' WHERE id = ?",
            [draft_id],
        )


def test_a_draft_in_a_closed_portfolio_is_never_checked_again(app, client, people, setup, settings):
    """A re-check drafts only into a portfolio that is still the person's
    and active, as a new draft does."""
    _, draft_id, pid = setup
    alice = people["alice"]["headers"]
    _expire(settings, draft_id)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = ?", [pid])
    refused = client.post(f"/api/orders/drafts/{draft_id}/recheck", headers=alice)
    assert refused.status_code in (404, 409, 422), refused.text
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT COUNT(*) AS n FROM order_drafts WHERE portfolio_id = ?", [pid])
    assert rows[0]["n"] == 1


def test_the_assistant_rechecking_a_console_draft_drafts_inside_its_envelope(
    app, client, people, setup, settings
):
    """The assistant re-checking a person's own draft never gets a looser
    envelope than a draft of its own: the new draft is an assistant draft."""
    _, draft_id, _ = setup
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE order_drafts SET source = 'console' WHERE id = ?", [draft_id])
    _expire(settings, draft_id)
    principal = _assistant(people["alice"])
    fresh = app.state.services.order_drafts.recheck(principal, draft_id)
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT source FROM order_drafts WHERE id = ?", [fresh.id])
    assert rows[0]["source"] == "assistant"


def test_mkt_10_the_card_waits_only_while_the_trading_run_writes(
    app, client, people, setup, settings
):
    model, _draft_id, _pid = setup
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000010")

    def waiting() -> bool:
        return _cards(client, alice, cid)[0]["waitingForTradingRun"]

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


def test_a_purged_chat_shows_conversation_deleted_on_approvals(
    app, client, people, setup, settings
):
    """CHAT-PRIV-3: after the hard purge the draft has no chat row to join,
    and Approvals still says Conversation deleted, never a dead link."""
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    model.turns = [
        # a draft takes only a resolver ticker (CHAT-SAFE-4)
        Script(calls=(call("search_instruments", {"q": "UP"}, id="s0"),)),
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="Drafted."),
    ]
    cid = _chat(client, alice)
    _wait(app, _send(client, alice, cid, "buy five UP", "c-00000001").json()["turn"]["id"])
    assert client.delete(f"{API}/conversations/{cid}", headers=alice).status_code in (200, 204)
    purged = client.post(f"{API}/conversations/{cid}/purge", headers=alice)
    assert purged.status_code in (200, 204), purged.text
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM assistant_conversations WHERE id = ?", [cid])
    listed = client.get("/api/orders/drafts", headers=alice).json()
    row = next(
        d for d in (listed["items"] if isinstance(listed, dict) else listed) if d["id"] == draft_id
    )
    assert row["conversation_id"] == cid
    assert row["conversation_deleted"] is True and row["user_quote"] is None


def _drafted(app, client, alice, model) -> tuple[str, dict[str, Any], str]:
    """A turn that drafted the order: the chat, its first message and turn."""
    model.turns = [
        # a draft takes only a resolver ticker (CHAT-SAFE-4)
        Script(calls=(call("search_instruments", {"q": "UP"}, id="s0"),)),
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
    caller_id = next(m for m in detail["messages"] if (m.get("meta") or {}).get("suggestedOrders"))[
        "id"
    ]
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


def _branch(client, alice, cid: str):
    last = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"][-1]
    return client.post(f"{API}/messages/{last['id']}/branch-to-new", headers=alice)


def test_a_branched_chat_leaves_the_order_card_with_the_chat_that_made_it(
    app, client, people, setup
):
    """The status of a card follows its order only in its own chat, so a copy
    would show an answered order as still waiting."""
    model, _, _ = setup
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000071")
    made = _branch(client, alice, cid)
    assert made.status_code == 201, made.text
    copied = client.get(f"{API}/conversations/{made.json()['id']}", headers=alice).json()
    assert copied["messages"][-1]["content"] == "I drafted it for your approval."
    assert not any((m.get("meta") or {}).get("suggestedOrders") for m in copied["messages"])
    assert len(_cards(client, alice, cid)) == 1  # the first chat keeps it


def test_a_branch_that_breaks_off_leaves_no_half_chat(app, client, people, setup, monkeypatch):
    model, _, _ = setup
    alice = people["alice"]["headers"]
    cid = _draft_turn(app, client, alice, model, "c-00000072")
    store = app.state.services.assistant_chat.store
    real, copied = store.add_message, []

    def breaks(*args: Any, **kwargs: Any) -> int:
        copied.append(1)
        if len(copied) == 3:
            raise RuntimeError("the state file is gone")
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "add_message", breaks)
    with pytest.raises(RuntimeError):
        _branch(client, alice, cid)
    listed = client.get(f"{API}/conversations", headers=alice).json()
    assert [c["id"] for c in listed["items"]] == [cid]
