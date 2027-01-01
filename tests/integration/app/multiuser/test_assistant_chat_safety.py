"""Safety, permissions and envelope of the agentic chat over the real app
(docs/requirements/assistant-chat.md section 12): the halt line's data, the
tools a viewer is shown, acting across users, a role change mid-turn and
the instrument check a suggested order shares with manual orders
(CHAT-SAFE-7, 8, 9, 10, 11). A scripted model and a fake bridge: no network."""

from __future__ import annotations

from typing import Any

import pytest

from stonks.accounts import Role, Scope
from stonks.accounts.portfolios import PortfolioRepository
from stonks.app.assistant_safety import NOT_NAMED, across_users
from stonks.app.errors import ConflictError
from stonks.app.order_drafts import OrderDraftCreate
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome
from stonks.production.halts import trip_halt
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.multiuser.test_order_drafts_api import _assistant, _body, _book
from tests.unit.assistant.chat_support import FakeBridge

BASE_URL = "http://model.local/v1"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


# ---- CHAT-SAFE-7: halts that cover the person reach the chat's status ---------------------


def test_chat_safe_7_status_lists_the_kill_switch_and_halts_that_cover_you(
    client, people, settings, model
):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    status = client.get("/api/assistant/status", headers=alice["headers"]).json()
    assert status["halts"] == []
    with SqliteState(settings.state.path) as state:
        trip_halt(state, "day_loss", reason="lost 3%", actor="system", portfolio_id=pid)
    status = client.get("/api/assistant/status", headers=alice["headers"]).json()
    assert status["halts"] == []  # one book's halt stays on that book
    with SqliteState(settings.state.path) as state:
        trip_halt(
            state, "kill", reason="going away", actor="user:x", scope="user", user_id=alice["id"]
        )
    status = client.get("/api/assistant/status", headers=alice["headers"]).json()
    (halt,) = status["halts"]
    assert halt["scope"] == "user" and halt["reason"] == "Stop trading: going away"
    assert halt["since"] is not None
    assert status["envelope"]["chatModes"] == ["research"]
    bob = client.get("/api/assistant/status", headers=people["bob"]["headers"]).json()
    assert bob["halts"] == []


def test_chat_safe_7_a_global_halt_covers_everyone(client, people, settings, model):
    with SqliteState(settings.state.path) as state:
        trip_halt(state, "operational", reason="data late", actor="system", scope="global")
    for name in ("alice", "vic"):
        status = client.get("/api/assistant/status", headers=people[name]["headers"]).json()
        assert [h["scope"] for h in status["halts"]] == ["global"]
        assert status["halts"][0]["reason"] == "Operational halt: data late"


# ---- CHAT-SAFE-8: a viewer is shown only what the role can run ----------------------------


def test_chat_safe_8_a_viewer_sees_read_tools_only(client, people, model):
    vic = client.get("/api/assistant/tools", headers=people["vic"]["headers"]).json()
    assert vic["tools"] and all(t["badge"] == "reads" for t in vic["tools"])
    assert vic["researchWrites"] == []
    alice = client.get("/api/assistant/tools", headers=people["alice"]["headers"]).json()
    assert any(t["badge"] == "changes" for t in alice["tools"])
    assert alice["researchWrites"]


def test_chat_safe_8_a_viewers_skill_check_offers_reads_only(client, people, model):
    """The skill editor's Check tools follows the turn's rule (CHAT-SKILL-14)."""
    got = {}
    for name in ("alice", "vic"):
        headers = people[name]["headers"]
        cid = _chat(client, headers)
        on = {"toolCategories": ["alerts"]}
        patched = client.patch(f"/api/assistant/conversations/{cid}", json=on, headers=headers)
        assert patched.status_code == 200, patched.text
        body = {"allowedTools": ["get_portfolio", "create_price_alert"], "conversationId": cid}
        resp = client.post("/api/assistant/skills/dry-run", json=body, headers=headers)
        assert resp.status_code == 200, resp.text
        got[name] = resp.json()
    alice, vic = got["alice"], got["vic"]
    assert [t["tool"] for t in alice["offered"]] == ["create_price_alert", "get_portfolio"]
    assert [t["tool"] for t in vic["offered"]] == ["get_portfolio"]
    assert vic["researchOnly"] is True
    assert [t["reason"] for t in vic["notOffered"]] == ["research_only"]


# ---- CHAT-SAFE-9: an admin acts across users only by naming them ---------------------------


def test_chat_safe_9_across_users_needs_the_owner_named(app, people, settings):
    ctx = app.state.services.context
    ada, bob = people["ada"], people["bob"]
    bobs = _book(settings, bob["id"])
    own = _book(settings, ada["id"])
    args = {"portfolio_id": bobs}
    assert across_users(ctx, ada["id"], args, "how is the book doing?") == (True, NOT_NAMED)
    assert across_users(ctx, ada["id"], args, "How is Bob@Example.com's book?") == (True, None)
    assert across_users(ctx, ada["id"], args, "check bob's portfolio") == (True, None)
    assert across_users(ctx, ada["id"], args, "check bobby's portfolio") == (True, NOT_NAMED)
    assert across_users(ctx, ada["id"], {"portfolio_id": own}, "mine") == (False, None)
    assert across_users(ctx, ada["id"], {}, "anything") == (False, None)


def test_chat_safe_9_an_admin_turn_on_an_unnamed_persons_book_is_refused_and_audited(
    app, client, people, settings, model
):
    ada, bob = people["ada"], people["bob"]
    bobs = _book(settings, bob["id"])
    bridge = FakeBridge()
    app.state.services.assistant.bridge_factory = lambda a, p: bridge
    model.turns = [
        Script(calls=(call("get_portfolio", {"portfolio_id": bobs}, id="p1"),)),
        Script(text="I cannot read that book."),
    ]
    cid = _chat(client, ada["headers"])
    tid = _send(client, ada["headers"], cid, "how are the books?", "c-00000901").json()
    _wait(app, tid["turn"]["id"])
    assert bridge.calls == []
    model.turns = [
        Script(calls=(call("get_portfolio", {"portfolio_id": bobs}, id="p2"),)),
        Script(text="Bob's book holds cash."),
    ]
    tid2 = _send(client, ada["headers"], cid, "and bob's book?", "c-00000902").json()
    _wait(app, tid2["turn"]["id"])
    assert [n for n, _ in bridge.calls] == ["get_portfolio"]
    rows = app.state.services.assistant_chat.store.audit_rows(
        turn_ids=[tid["turn"]["id"], tid2["turn"]["id"]]
    )
    flags = {r["tool_call_id"]: (r["status"], r["across_users"]) for r in rows}
    assert flags == {"p1": ("not_run", 1), "p2": ("done", 1)}


# ---- CHAT-SAFE-10: a role change applies at the next tool call ---------------------------


class DemotingBridge(FakeBridge):
    """Demotes the person to viewer while the first tool runs, and records
    the principal the app hands it."""

    def __init__(self, path: Any, user_id: str) -> None:
        super().__init__()
        self.path, self.user_id = path, user_id
        self.principals: list[Any] = []

    def use_principal(self, principal: Any) -> None:
        self.principals.append(principal)

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if name == "get_portfolio":
            with SqliteState(self.path) as state:
                state.execute("UPDATE users SET role = 'viewer' WHERE id = ?", [self.user_id])
        return await super().call(name, arguments, progress)

    async def tools(self) -> list[ToolInfo]:
        return await super().tools()


def test_chat_safe_10_a_role_lost_mid_turn_applies_at_the_next_call(
    app, client, people, settings, model
):
    alice = people["alice"]
    bridge = DemotingBridge(settings.state.path, alice["id"])
    app.state.services.assistant.bridge_factory = lambda a, p: bridge
    model.turns = [
        Script(calls=(call("get_portfolio", {}, id="r1"),)),
        Script(calls=(call("create_price_alert", {"ticker": "UP.US", "above": 2.0}, id="w1"),)),
        Script(text="I could not set it."),
    ]
    cid = _chat(client, alice["headers"], mode="auto")
    sent = _send(
        client, alice["headers"], cid, "show my book and set an alert on UP.US", "c-00000903"
    )
    _wait(app, sent.json()["turn"]["id"])
    assert [n for n, _ in bridge.calls] == ["get_portfolio"]
    assert [p.role for p in bridge.principals] == [Role.VIEWER]


# ---- CHAT-SAFE-11: the instrument check manual orders run first --------------------------


def test_chat_safe_11_a_draft_outside_the_books_markets_is_refused_with_why(app, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services = app.state.services
    services.context.settings.assistant.envelope.order_tools = True
    with SqliteState(settings.state.path) as state:
        PortfolioRepository(state).set_risk_policy(
            Scope(user_id=alice["id"], role=Role.TRADER),
            pid,
            {"rules": {"tradable_scope": {"markets": ["LSE"]}}},
            reason="UK only",
        )
    principal = _assistant(alice)
    with pytest.raises(ConflictError, match="trades on market US, and this portfolio trades only"):
        services.order_drafts.create(principal, OrderDraftCreate(**_body(pid)))
    # the same check a manual order runs
    why = services.manual_orders.instrument_refusal(principal, pid, "UP.US", "buy", 5)
    assert why is not None and "only LSE" in why
    assert services.manual_orders.instrument_refusal(principal, pid, "UP.LSE", "buy", 5) is None
    # a sell of what the book holds (no shorts) only closes: it passes
    assert services.manual_orders.instrument_refusal(principal, pid, "UP.US", "sell", 5) is None


def test_chat_safe_11_a_draft_the_broker_route_cannot_trade_is_refused_with_why(
    app, people, settings
):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    services = app.state.services
    services.context.settings.assistant.envelope.order_tools = True
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, status, created_at,"
            " updated_at) VALUES ('conn_a', ?, 'alpaca', 'Alpaca', 'active', '2026-01-01',"
            " '2026-01-01')",
            [alice["id"]],
        )
        state.execute(
            "UPDATE portfolios SET kind = 'broker', broker_connection_id = 'conn_a' WHERE id = ?",
            [pid],
        )
    principal = _assistant(alice)
    body = _body(pid) | {"ticker": "SAP.XETRA"}
    with pytest.raises(ConflictError, match=r"SAP\.XETRA cannot be traded at Alpaca"):
        services.order_drafts.create(principal, OrderDraftCreate(**body))
    # the one check of a manual order, with no broker opened
    check = services.manual_orders.instrument_refusal
    assert "cannot be traded at Alpaca" in check(principal, pid, "SAP.XETRA", "buy", 5)
    assert check(principal, pid, "UP.US", "buy", 5) is None
    assert check(principal, pid, "SAP.XETRA", "sell", 5) is None  # only closes
