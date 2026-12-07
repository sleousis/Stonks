"""The owner's chat decisions of 2026-12-06 through the app: chat drafts for
PAPER portfolios only until the first soak period ends (CHAT-SAFE-32), Delete forever
now in Recently deleted (CHAT-LIST-14), and PDF uploads (CHAT-ATT-18).
CHAT-QUEUE-9 is in test_assistant_suggested_orders.py, beside its fixture."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import SOAK_REFUSAL, OrderDraftCreate, OrderDraftService
from stonks.auth.errors import PermissionDenied
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat
from tests.integration.app.multiuser.test_order_drafts_api import NOW, _assistant, _body, _book
from tests.integration.app.stepup import allow_step_up
from tests.unit.assistant.pdf_support import text_pdf

API = "/api/assistant"


@pytest.fixture
def drafts(app):
    """Order drafts priced at the fixed time the seeded prices cover."""
    services = app.state.services
    manual = ManualOrdersService(services.context, clock=lambda: NOW)
    services.manual_orders = manual
    services.order_drafts = OrderDraftService(services.context, manual, clock=lambda: NOW)
    return services.order_drafts


def _named_book(settings, user_id: str, name: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=user_id, role=Role.TRADER)
        return PortfolioRepository(state).create(scope, name=name, initial_cash=10_000.0).id


def _stage(settings, pid: str, stage: str) -> None:
    """Move ``pid`` to ``stage`` the audited way (a live_stage_changes row first)."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at)"
            " VALUES (?, 'sim_paper', ?, 'promote', 'user:test', 'test', '{}',"
            " '2026-12-01T00:00:00+00:00')",
            [pid, stage],
        )
        state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [stage, pid])


# ---- CHAT-SAFE-32 -------------------------------------------------------------------------


def test_chat_drafts_paper_only_until_the_soak_period_ends(app, people, settings, drafts):
    alice = people["alice"]
    services = app.state.services
    env = services.context.settings.assistant.envelope
    env.order_tools = True
    env.max_order_notional = None
    principal = _assistant(alice)
    paper = _book(settings, alice["id"])
    live = _named_book(settings, alice["id"], "Live book")
    _stage(settings, live, "live_small")
    assert env.live_suggestions is False  # the soak period has not ended

    made = drafts.create(principal, OrderDraftCreate(**_body(paper)))
    assert made.status == "pending"
    with pytest.raises(PermissionDenied) as refused:
        drafts.create(principal, OrderDraftCreate(**_body(live, retry_key="r2")))
    assert "soak period" in str(refused.value) and SOAK_REFUSAL in str(refused.value)

    env.live_suggestions = True  # an admin ended the soak period
    ok = drafts.create(principal, OrderDraftCreate(**_body(live, retry_key="r3")))
    assert ok.portfolio_id == live


def test_ending_the_soak_period_is_an_audited_admin_override(app, client, people, settings):
    key = "assistant.envelope.live_suggestions"
    allow_step_up(app)
    trader = client.put(
        f"/api/settings/system/{key}",
        json={"value": True, "reason": "not mine to end"},
        headers=people["alice"]["headers"],
    )
    assert trader.status_code == 403
    resp = client.put(
        f"/api/settings/system/{key}",
        json={"value": True, "reason": "first soak period passed"},
        headers=people["ada"]["headers"],
    )
    assert resp.status_code == 200, resp.text
    assert app.state.services.context.settings.assistant.envelope.live_suggestions is True
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT details_json FROM audit_log WHERE details_json LIKE ?", ["%soak%"])
    assert rows


# ---- CHAT-LIST-14 -------------------------------------------------------------------------


def test_delete_forever_now_purges_a_chat_in_recently_deleted(app, client, people, settings):
    cfg = app.state.services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    cid = _chat(client, alice)
    early = client.post(f"{API}/conversations/{cid}/purge", headers=alice)
    assert early.status_code == 409 and early.json()["code"] == "not_deleted"
    assert client.delete(f"{API}/conversations/{cid}", headers=alice).status_code == 204
    assert client.post(f"{API}/conversations/{cid}/purge", headers=bob).status_code == 404
    gone = client.post(f"{API}/conversations/{cid}/purge", headers=alice)
    assert gone.status_code == 204, gone.text
    assert client.post(f"{API}/conversations/{cid}/restore", headers=alice).status_code == 404
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM assistant_conversations WHERE id = ?", [cid])
        assert state.sql("SELECT 1 FROM assistant_purges WHERE conversation_id = ?", [cid])


# ---- CHAT-ATT-18 --------------------------------------------------------------------------


def test_a_pdf_uploads_as_text(app, client, people):
    alice = people["alice"]["headers"]
    resp = client.post(
        f"{API}/attachments",
        files={"file": ("report.pdf", text_pdf("Quarterly revenue"), "application/pdf")},
        headers=alice,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["kind"] == "text" and body["mime"] == "application/pdf"
    assert body["meta"]["pages"] == 1
