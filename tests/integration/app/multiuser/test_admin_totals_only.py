"""An admin sees other people's totals, never their positions, orders,
tickets, order drafts, journal, tax records, feed or tokens, over REST and
MCP (REQ-API-AUTH-18, REQ-QUAL-OPEN-24, accounts policy "admin totals only").

Bob's rows carry markers no other row has. The sweeps walk every GET route
and every MCP tool as Ada, an admin with every scope and a fresh second
factor, with Bob's ids wherever an id goes. A new route or tool is covered
without editing this file. Strategy drafts and jobs are not in the list:
admins run the lab and the Studio for everyone, by design."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.routing import APIRoute

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.accounts.audit import AuditLog
from stonks.api import routers
from stonks.core.types import Order
from stonks.engine.settings import EngineBookSettings
from stonks.plans.store import create_plan
from stonks.production.tickets import SubmitWindow, write_tickets
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_mcp_permissions import CASES, Bridge
from tests.integration.app.stepup import allow_step_up
from tests.unit.plan_helpers import plan_terms

NOW = "2026-03-20T15:00:00+00:00"
TICKER = "BOBSECRET.US"
MARKERS = (
    "BOBSECRET",
    "BOBJOURNAL",
    "BOBREVIEW",
    "BOBDRAFTREASON",
    "BOBTOKEN",
    "BOBFEED",
    "BOBFLOW",
    "BOBPLAN",
    "4242.42",  # his cash
    "7171.5",  # an amount he moved
)


@pytest.fixture
def bob_book(settings, people, auth) -> dict[str, str]:
    """Bob's private rows, and their ids by the names routes and tools use."""
    bob = people["bob"]["id"]
    bearer_name = auth.create_token(
        _session(bob, Role.TRADER), name="BOBTOKEN laptop", scopes=["read"]
    )[0]
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=bob, role=Role.TRADER)
        pid = PortfolioRepository(state).create(scope, name="Bob book").id
        [ticket] = write_tickets(
            state,
            [
                Order(
                    client_id=f"2026-03-20:{pid}:s1:{TICKER}:buy",
                    ticker=TICKER,
                    side="buy",
                    quantity=5.0,
                    strategy_id="s1",
                    portfolio_id=pid,
                    decision_price=20.0,
                    decision_context={"score": 0.1},
                )
            ],
            portfolio_id=pid,
            tick_id=None,
            as_of=date(2026, 3, 20),
            window=SubmitWindow(
                datetime.now(UTC) - timedelta(minutes=5), datetime.now(UTC) + timedelta(hours=1)
            ),
            hold=lambda _: "approve_mode",
            now=datetime.now(UTC),
        )
        for client_id, status in (("bob-filled", "filled"), ("bob-open", "pending")):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, ?, 'buy', 7, 'market', ?, ?, ?, ?)",
                [client_id, TICKER, status, NOW, NOW, pid],
            )
        fill = state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, filled_at, portfolio_id)"
            " VALUES ('bob-filled', ?, 7, 20.0, ?, ?)",
            [TICKER, NOW, pid],
        ).lastrowid
        note = state.execute(
            "INSERT INTO journal_notes (order_client_id, portfolio_id, author, note, created_at,"
            " updated_at) VALUES ('bob-filled', ?, ?, 'BOBJOURNAL note', ?, ?)",
            [pid, f"user:{bob}", NOW, NOW],
        ).lastrowid
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value,"
            " portfolio_id) VALUES (?, 4242.42, ?, 9999.0, ?)",
            [NOW, f'{{"{TICKER}": 7}}', pid],
        )
        state.execute(
            "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, retry_key, ticker, side,"
            " quantity, order_type, reason, reference_price, notional, created_at, expires_at)"
            " VALUES ('drf_bob', ?, ?, 'mcp', 'k', ?, 'buy', 3, 'market', 'BOBDRAFTREASON', 20, 60,"
            " ?, '2099-01-01T00:00:00+00:00')",
            [bob, pid, TICKER, NOW],
        )
        state.execute(
            "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
            " VALUES ('info', 'BOBFEED', 'for bob', ?, ?, 'system')",
            [NOW, bob],
        )
        state.execute(
            "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, note,"
            " created_at, created_by) VALUES (?, '2026-03-20', 'deposit', 7171.5,"
            " 'BOBFLOW', ?, ?)",
            [pid, NOW, f"user:{bob}"],
        )
        plan = create_plan(
            state,
            owner_id=bob,
            portfolio_id=pid,
            terms=plan_terms(name="BOBPLAN", target={"kind": "mix", "weights": {TICKER: 1.0}}),
            actor=f"user:{bob}",
            today=date(2026, 3, 1),
        )
        # What his own actions leave in the audit log.
        audit = AuditLog(state)
        actor = f"user:{bob}"
        with state.transaction():
            for action, kind, target, details in (
                ("order.place", "order", "bob-filled", {"ticker": TICKER, "quantity": 7}),
                ("order.cancel", "order", f"2026-03-20:{pid}:s1:{TICKER}:buy", {"reason": "x"}),
                ("ticket.reject", "order_ticket", ticket.id, {"client_id": ticket.client_id}),
                ("cash_flow.deposit", "portfolio", pid, {"amount": 7171.5}),
                ("holding.not_trading", "holding", TICKER, {"reason": "suspended"}),
                ("intraday.set", "portfolio", pid, {"tickers": [TICKER]}),
                ("journal.review", "trade", str(fill), {"review": "BOBREVIEW"}),
            ):
                audit.record(actor, action, kind, target, portfolio_id=pid, details=details)
            # A sync by the scheduler names no portfolio, yet it lists his symbols.
            audit.record(
                "service:scheduler",
                "connection.sync",
                "broker_connection",
                "con_bob",
                details={"unmapped": [TICKER]},
            )
    settings.engine.books = [
        EngineBookSettings(id="bob_bars", portfolio_id=pid, strategies=["momentum"])
    ]
    return {
        "portfolio_id": pid,
        "portfolio": pid,
        "ticket_id": ticket.id,
        "draft_id": "drf_bob",
        "client_id": "bob-filled",
        "note_id": str(note),
        "trade_id": str(fill),
        "token_id": bearer_name.id,
        "user_id": bob,
        "book_id": "bob_bars",
        "plan_id": plan.id,
        "plan": plan.id,
    }


def _session(user_id: str, role: Role):
    from tests.integration.auth.helpers import session_principal

    return session_principal(user_id, role)


def _get_routes() -> list[str]:
    mounted = [
        *routers.API_ROUTERS,
        *routers.TOKEN_ROUTERS,
        *routers.STREAM_ROUTERS,
        *routers.PUBLIC_ROUTERS,
    ]
    return sorted(
        {
            r.path
            for router in mounted
            for r in router.routes
            if isinstance(r, APIRoute) and "GET" in r.methods
        }
    )


#: Reads that stay open until the client leaves: they carry topics, not rows
#: (docs/security.md), and a walk would hang on them.
ENDLESS = {"/api/console/events"}


def test_no_get_route_shows_an_admin_another_persons_book(app, client, settings, people, bob_book):
    settings.api.rate_ceiling_per_minute = 0  # a 429 would hide the routes after it
    allow_step_up(app)
    ada = people["ada"]["headers"]
    leaks: list[str] = []
    for route in _get_routes():
        if route in ENDLESS:
            continue
        url = re.sub(r"\{(\w+)\}", lambda m: bob_book.get(m.group(1), "x"), route)
        for params in ({}, {"portfolio_id": bob_book["portfolio_id"]}):
            resp = client.get(url, params=params, headers=ada)
            assert resp.status_code != 429, route
            assert resp.status_code < 500 or resp.status_code == 503, (route, resp.text[:300])
            leaks += [f"{route} {params}: {m}" for m in MARKERS if m in resp.text]
    assert leaks == []


@pytest.mark.parametrize(
    "url",
    [
        "/api/portfolio?portfolio_id={portfolio_id}",
        "/api/portfolio/snapshots?portfolio_id={portfolio_id}",
        "/api/orders?portfolio_id={portfolio_id}",
        "/api/orders/fills?portfolio_id={portfolio_id}",
        "/api/pnl?portfolio_id={portfolio_id}",
        "/api/insights?portfolio_id={portfolio_id}",
        "/api/decisions?portfolio_id={portfolio_id}",
        "/api/tickets?portfolio_id={portfolio_id}",
        "/api/tickets/{ticket_id}",
        "/api/tca/journal?portfolio_id={portfolio_id}",
        "/api/tca/orders/{client_id}",
        "/api/journal/trades?portfolio_id={portfolio_id}",
        "/api/journal/trades/{trade_id}",
        "/api/portfolios/{portfolio_id}/cash-flows",
        "/api/tax/year?portfolio_id={portfolio_id}",
        "/api/risk/live?portfolio_id={portfolio_id}",
        "/api/portfolios/{portfolio_id}/live/stage",
    ],
)
def test_another_persons_detail_reads_are_404_for_an_admin(app, client, people, bob_book, url):
    """The owner reads it, so the 404 is about who asks and not the row."""
    allow_step_up(app)
    path = url.format(**bob_book)
    assert client.get(path, headers=people["bob"]["headers"]).status_code == 200, path
    resp = client.get(path, headers=people["ada"]["headers"])
    assert resp.status_code == 404, (path, resp.text[:300])


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("POST", "/api/orders/drafts/{draft_id}/approve", None),
        ("POST", "/api/orders/drafts/{draft_id}/reject", {}),
        ("POST", "/api/tickets/{ticket_id}/reject", {"reason": "not mine"}),
        ("POST", "/api/tca/orders/{client_id}/notes", {"note": "not mine"}),
        ("PUT", "/api/tca/notes/{note_id}", {"note": "not mine"}),
        ("DELETE", "/api/auth/tokens/{token_id}", None),
    ],
)
def test_an_admin_cannot_decide_or_write_on_another_persons_rows(
    app, client, people, bob_book, method, url, body
):
    allow_step_up(app)
    resp = client.request(
        method, url.format(**bob_book), json=body, headers=people["ada"]["headers"]
    )
    assert resp.status_code == 404, resp.text
    assert not [m for m in MARKERS if m in resp.text]


def test_an_admin_still_reads_the_totals(client, people, bob_book):
    ada = people["ada"]["headers"]
    for url in ("/api/portfolio/totals", "/api/insights/totals"):
        resp = client.get(url, headers=ada)
        assert resp.status_code == 200, resp.text
        assert not [m for m in MARKERS if m in resp.text]
        assert client.get(url, headers=people["bob"]["headers"]).status_code == 403


# ---- the two reads that cover every person ----------------------------------------


def test_the_audit_log_names_the_act_but_not_what_was_traded(client, people, bob_book):
    """Who did what and when stays readable (REQ-UX-AUDIT-2). What the order,
    ticket, flow or review said does not."""
    ada = people["ada"]["headers"]
    rows = client.get("/api/audit?limit=200", headers=ada).json()["items"]
    by_action = {r["action"]: r for r in rows}
    for action in ("order.place", "order.cancel", "ticket.reject", "cash_flow.deposit"):
        row = by_action[action]
        assert row["actor_name"] == "bob" and row["portfolio_id"] == bob_book["portfolio_id"]
        assert "hidden" in row["details"], row
    assert by_action["ticket.reject"]["target_id"] == bob_book["ticket_id"]
    assert "hidden" in by_action["connection.sync"]["details"]
    csv = client.get("/api/audit/export", headers=ada).text
    assert "order.place" in csv and not [m for m in MARKERS if m in csv]


def test_an_admin_reads_their_own_orders_in_the_audit_log(client, people, settings):
    ada = people["ada"]
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=ada["id"], role=Role.ADMIN)
        pid = PortfolioRepository(state).create(scope, name="Ada book").id
        with state.transaction():
            for actor in (f"user:{ada['id']}", "service:tick"):
                AuditLog(state).record(
                    actor, "order.place", "order", "ada-1", portfolio_id=pid, details={"ticker": "ADA.US"}
                )  # fmt: skip
    rows = client.get("/api/audit?action=order.place", headers=ada["headers"]).json()["items"]
    assert [r["details"] for r in rows] == ['{"ticker": "ADA.US"}'] * 2
    assert {r["target_id"] for r in rows} == {"ada-1"}


def test_an_admin_sees_how_many_orders_an_engine_book_has_not_which(client, people, bob_book):
    """Admins see and stop every engine book (ADV4), so they need to know
    that orders are open, never what they buy."""
    url = "/api/stream/engine-books"
    [mine] = client.get(url, headers=people["bob"]["headers"]).json()["items"]
    assert [o["client_id"] for o in mine["open_orders"]] == ["bob-open"]
    assert mine["open_orders_count"] == 1
    [theirs] = client.get(url, headers=people["ada"]["headers"]).json()["items"]
    assert theirs["open_orders"] == [] and theirs["open_orders_count"] == 1
    stopped = client.post(
        f"{url}/bob_bars/stop", json={"reason": "odd fills"}, headers=people["ada"]["headers"]
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["open_orders"] == [] and stopped.json()["stopped"] is True


# ---- the same over MCP --------------------------------------------------------------


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_no_mcp_tool_shows_an_admin_another_persons_book(client, people, bob_book):
    """Every tool as Ada, with Bob's ids (writes confirmed): no marker, and
    an error on every read that names his portfolio."""
    from mcp import Client

    from stonks.mcp.client import ApiClient
    from stonks.mcp.server import build_server

    bridge = Bridge(client)
    token = people["ada"]["headers"]["Authorization"].removeprefix("Bearer ")
    server = build_server(
        ApiClient("http://127.0.0.1:8000", token=token, transport=bridge.transport()),
        max_wait_seconds=1,
    )
    ids = bob_book | dict.fromkeys(
        ("draft", "subscription", "job", "connection", "watchlist", "screen", "ranking", "tick")
        + ("ranking_model", "proposal"),
        "none",
    )
    problems: list[str] = []
    async with Client(server) as mcp:
        for name, case in CASES.items():
            args = case.args(ids)
            result = await mcp.call_tool(name, args)
            text = " ".join(c.text for c in result.content if hasattr(c, "text"))
            problems += [f"{name}: {m}" for m in MARKERS if m in text]
            missing = result.is_error and "not found" in text.lower()
            if case.route[0] == "GET" and bob_book["portfolio"] in args.values() and not missing:
                problems.append(f"{name}: no 404, {text[:120]}")
        for name, args in (
            ("get_ticket", {"ticket_id": bob_book["ticket_id"]}),
            ("get_order_tca", {"client_id": bob_book["client_id"]}),
            ("get_round_trip", {"trade_id": int(bob_book["trade_id"])}),
        ):
            result = await mcp.call_tool(name, args)
            assert result.is_error and "not found" in result.content[0].text.lower(), name
    assert problems == []
