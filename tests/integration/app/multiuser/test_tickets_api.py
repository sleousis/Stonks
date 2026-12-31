"""Order tickets over the API (roadmap 19.8): read your own, approve with a
fresh second factor (tokens never can), reject with a reason, and an
operator sends the due ones."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.accounts import PortfolioRepository, Scope, UserRepository
from stonks.accounts.credential import acting_through
from stonks.core.types import Order
from stonks.production.tickets import SubmitWindow, decide_tickets, write_tickets
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up


def _book_with_tickets(settings, person: dict, *, n: int = 2, hold: str | None = "approve_mode"):
    now = datetime.now(UTC)
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        pf = PortfolioRepository(state).create(scope, name="Growth", kind="broker").id
        orders = [
            Order(
                client_id=f"2026-03-17:{pf}:s1:T{i}.US:buy",
                ticker=f"T{i}.US",
                side="buy",
                quantity=5.0,
                strategy_id="s1",
                portfolio_id=pf,
                decision_price=20.0,
                decision_context={"score": 0.1 * (i + 1)},
            )
            for i in range(n)
        ]
        tickets = write_tickets(
            state,
            orders,
            portfolio_id=pf,
            tick_id=None,
            as_of=date(2026, 3, 17),
            window=SubmitWindow(now - timedelta(minutes=5), now + timedelta(hours=1)),
            hold=lambda _: hold,  # type: ignore[arg-type,return-value]
            now=now,
        )
    return pf, [t.id for t in tickets]


def test_you_see_only_your_own_tickets(client, settings, people):
    pf, ids = _book_with_tickets(settings, people["alice"])
    mine = client.get("/api/tickets", headers=people["alice"]["headers"])
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert body["total"] == 2 and {t["id"] for t in body["items"]} == set(ids)
    first = body["items"][0]
    assert first["portfolio_name"] == "Growth" and first["hold"] == "approve_mode"
    assert first["notional"] == 100.0 and first["reference_price"] == 20.0
    # The cost model's estimate rides on every ticket (REQ-UX-MONEY-8).
    assert first["estimated_costs"]["total"] >= 0
    # Send-by shows in your zone with the exchange's zone in its tooltip (REQ-UX-DS-7).
    assert first["exchange_time_zone"] == "America/New_York"
    assert first["status"] == "awaiting_approval"

    bob = client.get("/api/tickets", headers=people["bob"]["headers"]).json()
    assert bob["total"] == 0
    assert client.get(f"/api/tickets/{ids[0]}", headers=people["bob"]["headers"]).status_code == 404
    hidden = client.get(f"/api/tickets?portfolio_id={pf}", headers=people["bob"]["headers"])
    assert hidden.status_code == 404

    summary = client.get("/api/tickets/summary", headers=people["alice"]["headers"]).json()
    assert summary == {"awaiting_approval": 2, "by_portfolio": {pf: 2}}
    one = client.get(f"/api/tickets/{ids[0]}", headers=people["alice"]["headers"])
    assert one.status_code == 200 and one.json()["id"] == ids[0]


def test_approving_needs_a_fresh_second_factor(app, client, settings, people):
    _, ids = _book_with_tickets(settings, people["alice"])
    alice = people["alice"]["headers"]
    token = client.post(
        "/api/tickets/approve", json={"ticket_ids": ids, "reason": "checked"}, headers=alice
    )
    assert token.status_code == 403 and token.json()["code"] == "step_up_required"

    allow_step_up(app)
    ok = client.post(
        "/api/tickets/approve", json={"ticket_ids": ids, "reason": "checked"}, headers=alice
    )
    assert ok.status_code == 200, ok.text
    assert {t["status"] for t in ok.json()["items"]} == {"approved"}
    again = client.post(
        "/api/tickets/approve", json={"ticket_ids": ids[:1], "reason": "checked"}, headers=alice
    )
    assert again.status_code == 409  # decided already
    # REQ-EXEC-TKT-16: the second press says who approved it and when.
    assert f"already approved by user:{people['alice']['id']} at" in again.json()["detail"]
    assert again.json()["detail"].endswith(" UTC")
    with SqliteState(settings.state.path) as state:
        UserRepository(state).set_timezone(
            people["alice"]["id"], "Europe/Athens", actor="service:test"
        )
    later = client.post(
        "/api/tickets/approve", json={"ticket_ids": ids[:1], "reason": "checked"}, headers=alice
    )
    assert later.json()["detail"].endswith(" Athens time")  # REQ-ACCT-ID-9
    with SqliteState(settings.state.path) as state:
        actions = [r["action"] for r in state.sql("SELECT action FROM audit_log")]
    assert actions.count("ticket.approve") == 2


def test_nobody_approves_another_persons_ticket(app, client, settings, people):
    _, ids = _book_with_tickets(settings, people["alice"])
    allow_step_up(app)
    bob = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ids, "reason": "checked"},
        headers=people["bob"]["headers"],
    )
    assert bob.status_code == 404
    viewer = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ids, "reason": "checked"},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403


def test_reject_needs_a_reason(client, settings, people):
    _, ids = _book_with_tickets(settings, people["alice"])
    alice = people["alice"]["headers"]
    empty = client.post(f"/api/tickets/{ids[0]}/reject", json={"reason": ""}, headers=alice)
    assert empty.status_code == 422
    done = client.post(
        f"/api/tickets/{ids[0]}/reject", json={"reason": "too big today"}, headers=alice
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "rejected"
    assert done.json()["decision_reason"] == "too big today"


def test_a_bad_ticket_id_is_refused(app, client, people):
    allow_step_up(app)
    bad = client.post(
        "/api/tickets/approve",
        json={"ticket_ids": ["drop table"], "reason": "checked"},
        headers=people["alice"]["headers"],
    )
    assert bad.status_code == 422


def test_submit_is_an_operator_action(client, settings, people):
    _book_with_tickets(settings, people["alice"], n=1, hold=None)
    trader = client.post(
        "/api/tickets/submit", json={"reason": "open is near"}, headers=people["alice"]["headers"]
    )
    assert trader.status_code == 403
    admin = client.post(
        "/api/tickets/submit", json={"reason": "open is near"}, headers=people["ada"]["headers"]
    )
    assert admin.status_code == 200, admin.text
    [pf] = admin.json()["portfolios"]
    # the broker portfolio has no connection linked: reported, the ticket kept
    assert pf["status"] == "error" and admin.json()["sent"] == 0


def test_an_admin_cannot_decide_a_traders_tickets(app, client, settings, people):
    # REQ-EXEC-TKT-18: an admin sees totals, never another trader's tickets,
    # and cannot approve or reject them. A viewer may read but not decide.
    _, ids = _book_with_tickets(settings, people["alice"])
    allow_step_up(app)
    ada = people["ada"]["headers"]
    assert client.get(f"/api/tickets/{ids[0]}", headers=ada).status_code == 404
    approve = client.post(
        "/api/tickets/approve", json={"ticket_ids": ids, "reason": "checked"}, headers=ada
    )
    assert approve.status_code == 404
    reject = client.post(f"/api/tickets/{ids[0]}/reject", json={"reason": "not mine"}, headers=ada)
    assert reject.status_code == 404

    vic = people["vic"]["headers"]
    assert client.get("/api/tickets", headers=vic).status_code == 200
    refused = client.post(f"/api/tickets/{ids[0]}/reject", json={"reason": "no"}, headers=vic)
    assert refused.status_code == 403
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT status FROM order_tickets")
    assert {r["status"] for r in rows} == {"awaiting_approval"}


def test_a_decision_says_how_it_was_confirmed_and_why(app, client, settings, people):
    """REQ-UX-AUDIT-3: an approval from a signed-in browser needed a fresh
    code, one from the server's shell the typed phrase. The time and the
    reason stay on the ticket."""
    pf, ids = _book_with_tickets(settings, people["alice"], n=3)
    actor = f"user:{people['alice']['id']}"
    with SqliteState(settings.state.path) as state:
        for ticket, way in zip(ids[:2], ("session", "cli"), strict=True):
            with acting_through(way):
                decide_tickets(
                    state, [ticket], approve=True, actor=actor, now=datetime.now(UTC), reason="ok"
                )
        with acting_through("session"):
            decide_tickets(
                state, [ids[2]], approve=False, actor=actor, now=datetime.now(UTC), reason="no"
            )
    alice = people["alice"]["headers"]
    listed = {t["id"]: t for t in client.get("/api/tickets", headers=alice).json()["items"]}
    assert [listed[i]["decided_with"] for i in ids] == ["code", "typed", None]
    assert [listed[i]["decision_reason"] for i in ids] == ["ok", "ok", "no"]
    assert all(listed[i]["decided_at"] for i in ids)
    one = client.get(f"/api/tickets/{ids[0]}", headers=alice).json()
    assert one["decided_with"] == "code"


def test_a_decision_names_where_it_was_made(app, client, settings, people):
    """REQ-UX-XAREA-3: a ticket approved in Telegram or on the server says
    so in the console ("Approved in Telegram"), from the decision's own
    audit row. A rejection keeps its source too."""
    _, ids = _book_with_tickets(settings, people["alice"], n=4)
    actor = f"user:{people['alice']['id']}"
    with SqliteState(settings.state.path) as state:
        for ticket, way in zip(ids[:3], ("telegram", "cli", "session"), strict=True):
            with acting_through(way):
                decide_tickets(
                    state, [ticket], approve=True, actor=actor, now=datetime.now(UTC), reason="ok"
                )
        with acting_through("token"):
            decide_tickets(
                state, [ids[3]], approve=False, actor=actor, now=datetime.now(UTC), reason="no"
            )
    alice = people["alice"]["headers"]
    listed = {t["id"]: t for t in client.get("/api/tickets", headers=alice).json()["items"]}
    assert [listed[i]["decided_source"] for i in ids] == ["telegram", "cli", "console", "api"]
    one = client.get(f"/api/tickets/{ids[0]}", headers=alice).json()
    assert one["decided_source"] == "telegram"


def test_a_ticket_says_where_it_goes(client, settings, people):
    """REQ-EXEC-TKT-20: "your broker" is only said when a broker gets it."""
    alice = people["alice"]["headers"]
    pf, ids = _book_with_tickets(settings, people["alice"], n=1)

    def sends_to() -> str:
        return client.get(f"/api/tickets/{ids[0]}", headers=alice).json()["sends_to"]

    assert sends_to() == "broker_paper"  # at a broker, not on real money yet
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'simulated' WHERE id = ?", [pf])
    assert sends_to() == "none"


def test_a_market_ticket_names_the_price_bands_limit_apart(client, settings, people):
    """REQ-EXEC-ORD-16."""
    alice = people["alice"]["headers"]
    _, ids = _book_with_tickets(settings, people["alice"], n=1)
    with SqliteState(settings.state.path) as state:
        # a run's ticket whose market order the band sent as a limit
        state.execute(
            "UPDATE order_tickets SET tick_id = 'tick_1', limit_price = 20.4,"
            " order_json = json_set(order_json, '$.order_type', 'limit', '$.limit_price', 20.4)"
            " WHERE id = ?",
            [ids[0]],
        )
    one = client.get(f"/api/tickets/{ids[0]}", headers=alice).json()
    assert one["asked_order_type"] == "market" and one["asked_limit_price"] is None
    assert one["price_limit"] == 20.4 and one["limit_price"] == 20.4
