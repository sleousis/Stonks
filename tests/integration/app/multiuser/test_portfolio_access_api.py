"""What a portfolio may trade (REQ-EXEC-MAN-16) and who else may read its
order tickets (REQ-EXEC-TKT-18), over the API."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from stonks.accounts import Role
from stonks.accounts.credential import acting_through
from stonks.accounts.hooks.base import EraseContext, account_hooks
from stonks.accounts.shares import move_shares
from stonks.production.tickets import decide_tickets
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_manual_orders_api import _body
from tests.integration.app.multiuser.test_manual_orders_api import _book as _paper_book
from tests.integration.app.multiuser.test_tickets_api import _book_with_tickets
from tests.integration.app.stepup import allow_step_up
from tests.integration.auth.helpers import add_user

# ---- what it may trade ------------------------------------------------------------------


def test_the_scope_is_kept_audited_and_refuses_an_order_outside_it(client, people, settings):
    alice = people["alice"]["headers"]
    pid = _paper_book(settings, people["alice"]["id"])
    url = f"/api/portfolios/{pid}/trading-scope"
    assert client.get(url, headers=alice).json() == {
        "portfolio_id": pid,
        "asset_classes": None,
        "markets": None,
    }
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE portfolios SET risk_policy_json = ? WHERE id = ?",
            ['{"max_weight_per_ticker": 0.5}', pid],
        )
    saved = client.put(
        url,
        json={"asset_classes": ["equity"], "markets": ["lse"], "reason": "London shares only"},
        headers=alice,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["markets"] == ["LSE"] and saved.json()["asset_classes"] == ["equity"]

    refused = client.post("/api/orders/manual/preview", json=_body(pid), headers=alice)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "order_refused" and refused.json()["field"] == "ticker"
    assert "market US" in refused.json()["detail"]

    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT risk_policy_json FROM portfolios WHERE id = ?", [pid])
        [audit] = state.sql("SELECT * FROM audit_log WHERE action = 'portfolio.risk_policy'")
    assert json.loads(row["risk_policy_json"])["max_weight_per_ticker"] == 0.5
    assert "London shares only" in str(dict(audit))

    cleared = client.put(url, json={"reason": "everything again"}, headers=alice)
    assert cleared.json()["markets"] is None and cleared.json()["asset_classes"] is None
    ok = client.post("/api/orders/manual/preview", json=_body(pid), headers=alice)
    # past the scope, the seeded lake's old price is what stops it now
    assert "market US" not in ok.text and "UP.US" in ok.json().get("detail", "UP.US")


@pytest.mark.parametrize(
    "body",
    [
        {"asset_classes": [], "reason": "x"},
        {"markets": ["no market"], "reason": "x"},
        {"asset_classes": ["stamps"], "reason": "x"},
        {"markets": ["US"]},
    ],
)
def test_a_bad_scope_is_refused(client, people, settings, body):
    pid = _paper_book(settings, people["alice"]["id"])
    r = client.put(
        f"/api/portfolios/{pid}/trading-scope", json=body, headers=people["alice"]["headers"]
    )
    assert r.status_code == 422


def test_another_persons_scope_and_shares_read_as_missing(client, people, settings):
    pid = _paper_book(settings, people["alice"]["id"])
    for who in ("bob", "ada"):
        headers = people[who]["headers"]
        base = f"/api/portfolios/{pid}"
        assert client.get(f"{base}/trading-scope", headers=headers).status_code == 404
        assert client.get(f"{base}/shares", headers=headers).status_code == 404
        change = client.put(f"{base}/trading-scope", json={"reason": "x"}, headers=headers)
        assert change.status_code == 404
        add = client.post(f"{base}/shares", json={"email": "bob@example.com"}, headers=headers)
        assert add.status_code == 404


# ---- shared tickets ---------------------------------------------------------------------


def _share(client, people, pf, email="vic@example.com"):
    return client.post(
        f"/api/portfolios/{pf}/shares", json={"email": email}, headers=people["alice"]["headers"]
    )


def test_a_viewer_reads_the_tickets_of_a_shared_portfolio_and_decides_none(
    app, client, settings, people
):
    pf, ids = _book_with_tickets(settings, people["alice"])
    vic = people["vic"]["headers"]
    assert client.get(f"/api/tickets/{ids[0]}", headers=vic).status_code == 404
    made = _share(client, people, pf, " Vic@Example.com ")
    assert made.status_code == 201, made.text
    assert made.json()["email"] == "vic@example.com"

    # asked for, so a page that counts what waits for you never counts them
    assert client.get("/api/tickets", headers=vic).json()["total"] == 0
    assert client.get("/api/tickets/summary", headers=vic).json()["awaiting_approval"] == 0
    shared = client.get("/api/tickets", params={"shared": True}, headers=vic).json()
    assert {t["id"] for t in shared["items"]} == set(ids)
    assert all(t["shared_by"] and t["portfolio_name"] == "Growth" for t in shared["items"])
    assert all(t["what_if"] is None for t in shared["items"])
    assert all(t["shared_currency"] == "USD" for t in shared["items"])
    assert client.get(f"/api/tickets/{ids[0]}", headers=vic).json()["shared_by"]

    # nothing else of the portfolio opens
    for path in (f"/api/portfolios/{pf}/shares", f"/api/portfolio?portfolio_id={pf}"):
        assert client.get(path, headers=vic).status_code == 404
    assert (
        client.post(f"/api/tickets/{ids[0]}/reject", json={"reason": "no"}, headers=vic).status_code
        == 403
    )

    # the owner's own list never calls them shared
    mine = client.get(
        "/api/tickets", params={"shared": True}, headers=people["alice"]["headers"]
    ).json()
    assert mine["total"] == 2 and all(t["shared_by"] is None for t in mine["items"])


def test_a_reader_is_not_told_how_the_owner_confirmed(client, settings, people):
    pf, ids = _book_with_tickets(settings, people["alice"])
    actor = f"user:{people['alice']['id']}"
    with SqliteState(settings.state.path) as state, acting_through("session"):
        decide_tickets(
            state, ids[:1], approve=True, actor=actor, now=datetime.now(UTC), reason="ok"
        )
    assert _share(client, people, pf).status_code == 201
    url = f"/api/tickets/{ids[0]}"
    mine = client.get(url, headers=people["alice"]["headers"]).json()
    seen = client.get(url, headers=people["vic"]["headers"]).json()
    assert mine["decided_with"] == "code"
    assert seen["status"] == "approved" and seen["decided_with"] is None


def test_an_admin_or_trader_it_is_shared_with_still_decides_nothing(app, client, settings, people):
    pf, ids = _book_with_tickets(settings, people["alice"])
    allow_step_up(app)
    for name in ("ada", "bob"):
        assert _share(client, people, pf, f"{name}@example.com").status_code == 201
        headers = people[name]["headers"]
        assert client.get(f"/api/tickets/{ids[0]}", headers=headers).status_code == 200
        approve = client.post(
            "/api/tickets/approve", json={"ticket_ids": ids, "reason": "checked"}, headers=headers
        )
        assert approve.status_code == 404, approve.text
        reject = client.post(
            f"/api/tickets/{ids[0]}/reject", json={"reason": "not mine"}, headers=headers
        )
        assert reject.status_code == 404
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT status FROM order_tickets")
    assert {r["status"] for r in rows} == {"awaiting_approval"}


def test_sharing_never_says_whether_an_email_has_an_account(client, settings, people):
    pf, _ = _book_with_tickets(settings, people["alice"])
    known, unknown = _share(client, people, pf), _share(client, people, pf, "nobody@example.com")
    assert known.status_code == unknown.status_code == 201
    assert set(known.json()) == set(unknown.json()) == {"id", "email", "created_at"}
    # the same address again is the same share, and your own is refused
    assert _share(client, people, pf).json()["id"] == known.json()["id"]
    assert _share(client, people, pf, "alice@example.com").status_code == 409
    assert _share(client, people, pf, "not an email").status_code == 422
    with SqliteState(settings.state.path) as state:
        audit = state.sql("SELECT * FROM audit_log WHERE action LIKE 'portfolio.%share'")
    assert len(audit) == 2 and "example.com" not in str([dict(a) for a in audit])


def test_an_unshared_viewer_reads_nothing_at_the_next_request(client, settings, people):
    pf, ids = _book_with_tickets(settings, people["alice"])
    share = _share(client, people, pf).json()["id"]
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    assert client.get(f"/api/tickets/{ids[0]}", headers=vic).status_code == 200
    url = f"/api/portfolios/{pf}/shares/{share}"
    assert client.delete(url, headers=people["bob"]["headers"]).status_code == 404
    assert client.delete(url, headers=alice).status_code == 204
    assert client.delete(url, headers=alice).status_code == 404
    assert client.get(f"/api/portfolios/{pf}/shares", headers=alice).json()["items"] == []
    assert client.get(f"/api/tickets/{ids[0]}", headers=vic).status_code == 404


def test_an_email_nobody_confirmed_opens_nothing(client, settings, people):
    pf, ids = _book_with_tickets(settings, people["alice"])
    _share(client, people, pf)
    vic = people["vic"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE users SET origin = 'self', email_verified_at = NULL WHERE id = ?", [vic["id"]]
        )
    seen = client.get("/api/tickets", params={"shared": True}, headers=vic["headers"])
    assert seen.status_code != 200 or seen.json()["total"] == 0


def test_shares_follow_a_changed_email_and_go_with_a_deleted_account(client, settings, people):
    pf, _ = _book_with_tickets(settings, people["alice"])
    _share(client, people, pf)
    _share(client, people, pf, "bob@example.com")
    hook = next(h for h in account_hooks() if h.area == "portfolio_shares")
    with SqliteState(settings.state.path) as state:
        emails = lambda: {r["email"] for r in state.sql("SELECT email FROM portfolio_shares")}  # noqa: E731
        move_shares(state, "vic@example.com", "victor@example.com")
        assert emails() == {"victor@example.com", "bob@example.com"}

        def erase(user_id: str) -> None:
            hook.erase(EraseContext(state, user_id, "2026-01-01T00:00:00+00:00", "t"))

        erase(people["bob"]["id"])
        assert emails() == {"victor@example.com"}
        erase(people["alice"]["id"])
        assert emails() == set()


def test_a_person_with_no_share_sees_no_shared_ticket(client, settings, people):
    _book_with_tickets(settings, people["alice"])
    add_user(settings.state.path, "eve@example.com", Role.VIEWER)
    vic = people["vic"]["headers"]
    assert client.get("/api/tickets", params={"shared": True}, headers=vic).json()["total"] == 0
