"""Suggested order cards, second wave (CHAT-GENUI-19, 22, 24): the card reads
the ticket's server status while the chat is open, deleting a chat can
withdraw its pending drafts, and a draft records its currencies with the
converted notional and the FX rate date."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import OrderDraftService
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.multiuser.test_assistant_suggested_orders import DraftBridge
from tests.integration.app.multiuser.test_order_drafts_api import NOW, _body, _book
from tests.integration.app.stepup import allow_step_up

API = "/api/assistant"


@pytest.fixture
def setup(app, client, people, settings):
    """A chat whose model drafts one order (the suggested orders setup)."""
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
    with SqliteState(settings.state.path) as state:
        # the service clock is fixed in April 2026; the status read uses the real one
        state.execute(
            "UPDATE order_drafts SET source = 'assistant',"
            " expires_at = '2999-01-01T00:00:00+00:00' WHERE id = ?",
            [draft_id],
        )
    model = FakeChatModel()
    services.assistant.model_factory = lambda c: model
    services.assistant.bridge_factory = lambda a, p: DraftBridge(draft_id)
    return model, draft_id, pid


def _drafted(app, client, alice, model, text="Buy five UP", key="c-00000101") -> str:
    model.turns = [
        Script(calls=(call("search_instruments", {"q": "UP"}),)),  # a resolver ticker (CHAT-SAFE-4)
        Script(
            calls=(call("draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5}, id="d1"),)
        ),
        Script(text="Drafted for your approval."),
    ]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, text, key).json()["turn"]["id"]
    _wait(app, tid)
    return cid


def _statuses(client, alice, cid) -> dict[str, str]:
    resp = client.get(f"{API}/conversations/{cid}/suggested-orders", headers=alice)
    assert resp.status_code == 200, resp.text
    return {o["draftId"]: o["status"] for o in resp.json()}


# ---- CHAT-GENUI-19 ---------------------------------------------------------------


def test_the_card_reads_each_server_status_of_its_ticket(app, client, people, setup, settings):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _drafted(app, client, alice, model)
    assert _statuses(client, alice, cid) == {draft_id: "pending"}

    allow_step_up(app)
    assert client.post(f"/api/orders/drafts/{draft_id}/approve", headers=alice).status_code == 200
    with SqliteState(settings.state.path) as state:
        client_id = state.sql("SELECT client_id FROM order_drafts WHERE id = ?", [draft_id])[0][0]
    assert client_id
    for order_status, card in (
        ("pending", "submitted"),
        ("partially_filled", "working"),
        ("filled", "filled"),
        ("cancelled", "cancelled"),
    ):
        with SqliteState(settings.state.path) as state:
            state.execute(
                "UPDATE orders SET status = ? WHERE client_id = ?", [order_status, client_id]
            )
        assert _statuses(client, alice, cid) == {draft_id: card}


def test_an_expired_draft_shows_expired_without_any_action(app, client, people, setup, settings):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _drafted(app, client, alice, model)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE order_drafts SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
            [draft_id],
        )
    assert _statuses(client, alice, cid) == {draft_id: "expired"}


def test_another_person_never_reads_the_statuses(app, client, people, setup):
    model, _, _ = setup
    alice = people["alice"]["headers"]
    cid = _drafted(app, client, alice, model)
    other = next(p for name, p in people.items() if name != "alice")["headers"]
    assert (
        client.get(f"{API}/conversations/{cid}/suggested-orders", headers=other).status_code == 404
    )


# ---- CHAT-GENUI-22 ---------------------------------------------------------------


def test_deleting_with_discard_withdraws_the_pending_draft(app, client, people, setup):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _drafted(app, client, alice, model)
    resp = client.delete(f"{API}/conversations/{cid}?discard_orders=true", headers=alice)
    assert resp.status_code == 204, resp.text
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    assert next(d for d in items if d["id"] == draft_id)["status"] == "withdrawn"


def test_deleting_and_keeping_leaves_the_draft_with_a_deleted_link(app, client, people, setup):
    model, draft_id, _ = setup
    alice = people["alice"]["headers"]
    cid = _drafted(app, client, alice, model)
    assert client.delete(f"{API}/conversations/{cid}", headers=alice).status_code == 204
    listed = client.get("/api/orders/drafts", headers=alice).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    row = next(d for d in items if d["id"] == draft_id)
    assert row["status"] == "pending" and row["conversation_deleted"] is True


# ---- CHAT-GENUI-24 ---------------------------------------------------------------


def _currency_and_rate(settings) -> None:
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = 'EUR' WHERE id = 'UP.US'")
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": "EUR",
                    "quote_currency": "USD",
                    "observation_date": date(2026, 3, 31),
                    "rate": 1.1,
                    "source": "fake",
                }
            ]
        )
    )
    lake.close()


def test_a_draft_records_both_currencies_and_the_converted_notional(
    app, client, people, settings, setup
):
    _, _, pid = setup
    alice = people["alice"]["headers"]
    _currency_and_rate(settings)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = ?", [pid])
    made = client.post("/api/orders/drafts", json=_body(pid, retry_key="fx1"), headers=alice)
    assert made.status_code == 201, made.text
    with SqliteState(settings.state.path) as state:
        row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [made.json()["id"]])[0]
    assert row["instrument_currency"] == "EUR" and row["base_currency"] == "USD"
    assert row["fx_rate"] == 1.1 and row["fx_rate_date"] == "2026-03-31"
    assert abs(row["converted_notional"] - row["notional"] * 1.1) < 1e-6


def test_one_currency_needs_no_conversion(app, client, people, settings, setup):
    _, _, pid = setup
    alice = people["alice"]["headers"]
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    lake.close()
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = ?", [pid])
    made = client.post("/api/orders/drafts", json=_body(pid, retry_key="fx2"), headers=alice)
    with SqliteState(settings.state.path) as state:
        row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [made.json()["id"]])[0]
    assert row["instrument_currency"] == "USD" and row["base_currency"] == "USD"
    assert row["converted_notional"] is None and row["fx_rate_date"] is None
