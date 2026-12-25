"""A trader's controls over their own portfolio, over the API.

REQ-ACCT-PF-5: pause, resume and archive one of your portfolios, with a
reason in the audit log. A paused book trades nothing, an archived one is
read-only. REQ-ACCT-PF-6: a portfolio's own risk limits, which only
tighten the system and owner limits, with a reason recorded.
"""

from __future__ import annotations

import json

from stonks.accounts import PortfolioRepository, Scope
from stonks.store.state import SqliteState


def _portfolio(settings, person: dict, name: str = "Book", kind: str = "simulated") -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name, kind=kind).id


def _strategy(settings, strategy_id: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at,"
            " updated_at) VALUES (?, 'm:C', '{}', 'shadow', '2026-01-02', '2026-01-02')",
            [strategy_id],
        )


def _status(client, person: dict, pid: str, status: str, reason: str | None = "why not"):
    body: dict = {"status": status}
    if reason is not None:
        body["reason"] = reason
    return client.put(f"/api/portfolios/{pid}/status", json=body, headers=person["headers"])


def _audit(settings, action: str) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = ? ORDER BY id", [action])
    return [{**dict(r), "details": json.loads(r["details_json"] or "{}")} for r in rows]


# ---- REQ-ACCT-PF-5: pause, resume and archive ------------------------------------------


def test_pf5_pause_resume_and_archive_your_own_portfolio_with_a_reason(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice)
    paused = _status(client, alice, pid, "paused", "away for a week")
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    resumed = _status(client, alice, pid, "active", "back")
    assert resumed.json()["status"] == "active"
    archived = _status(client, alice, pid, "archived", "done with it")
    assert archived.json()["status"] == "archived"
    # still listed, read-only
    listed = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    assert [p["status"] for p in listed if p["id"] == pid] == ["archived"]

    rows = _audit(settings, "portfolio.status")
    assert [(r["details"]["from"], r["details"]["to"]) for r in rows] == [
        ("active", "paused"),
        ("paused", "active"),
        ("active", "archived"),
    ]
    assert [r["details"]["reason"] for r in rows] == ["away for a week", "back", "done with it"]
    assert {r["actor"] for r in rows} == {f"user:{alice['id']}"}


def test_pf5_a_status_change_needs_a_reason_and_your_own_portfolio(client, settings, people):
    pid = _portfolio(settings, people["alice"])
    assert _status(client, people["alice"], pid, "paused", reason=None).status_code == 422
    assert _status(client, people["alice"], pid, "paused", reason="  ").status_code == 422
    assert _status(client, people["alice"], pid, "sleeping").status_code == 422
    # Bob and the admin cannot touch Alice's book: it reads as missing
    assert _status(client, people["bob"], pid, "paused").status_code == 404
    assert _status(client, people["ada"], pid, "paused").status_code == 404
    assert _audit(settings, "portfolio.status") == []


def test_pf5_an_archived_portfolio_is_read_only(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice)
    assert _status(client, alice, pid, "archived").status_code == 200
    headers = alice["headers"]
    renamed = client.patch(f"/api/portfolios/{pid}", json={"name": "New"}, headers=headers)
    assert renamed.status_code == 409, renamed.text
    limits = client.put(
        f"/api/portfolios/{pid}/risk-limits",
        json={"limits": {"max_open_positions": 3}, "reason": "fewer"},
        headers=headers,
    )
    assert limits.status_code == 409, limits.text
    scope = client.put(
        f"/api/portfolios/{pid}/trading-scope",
        json={"markets": ["US"], "reason": "US only"},
        headers=headers,
    )
    assert scope.status_code == 409, scope.text
    _strategy(settings, "s_archived")
    follow = client.post(
        "/api/subscriptions",
        json={"strategy_id": "s_archived", "mode": "paper", "portfolio_id": pid},
        headers=headers,
    )
    assert follow.status_code == 422, follow.text
    assert "archived" in follow.json()["detail"]
    # it opens again with a reason, and then it can change
    assert _status(client, alice, pid, "active", "need it again").status_code == 200
    renamed = client.patch(f"/api/portfolios/{pid}", json={"name": "New"}, headers=headers)
    assert renamed.status_code == 200, renamed.text


def test_pf5_an_archived_portfolio_takes_no_deposit_and_no_correction(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice)
    url = f"/api/portfolios/{pid}/cash-flows"
    deposit = {"kind": "deposit", "amount": 100, "flow_date": "2026-03-02"}
    made = client.post(url, json=deposit, headers=alice["headers"])
    assert made.status_code == 201, made.text
    assert _status(client, alice, pid, "archived").status_code == 200
    refused = client.post(url, json=deposit, headers=alice["headers"])
    assert refused.status_code == 409, refused.text
    assert "archived" in refused.json()["detail"]
    undo = client.post(f"{url}/{made.json()['id']}/reverse", json={}, headers=alice["headers"])
    assert undo.status_code == 409, undo.text
    # its history still reads
    assert client.get(url, headers=alice["headers"]).json()["total"] == 1


def test_pf5_an_archived_portfolio_takes_no_statement(client, settings, people):
    alice = people["alice"]
    body = {
        "content": "Date,Action,Amount,Currency\n2026-01-02,DEPOSIT,10000,USD\n",
        "mapping": {
            "date": "Date",
            "type": "Action",
            "amount": "Amount",
            "currency": "Currency",
            "types": {"DEPOSIT": "deposit"},
        },
        "filename": "jan.csv",
    }
    url = "/api/statement-imports"
    made = client.post(url, json={**body, "new_portfolio": "Old"}, headers=alice["headers"])
    assert made.status_code == 201, made.text
    pid = made.json()["portfolio_id"]
    assert _status(client, alice, pid, "archived").status_code == 200
    later = body | {"content": body["content"].replace("2026-01-02", "2026-02-02")}
    for path in (f"{url}/preview", url):
        refused = client.post(path, json={**later, "portfolio_id": pid}, headers=alice["headers"])
        assert refused.status_code == 409, refused.text
        assert "archived" in refused.json()["detail"]
    undo = client.post(f"{url}/{made.json()['id']}/undo", headers=alice["headers"])
    assert undo.status_code == 409, undo.text


def test_pf5_pausing_a_broker_portfolio_pauses_its_live_follows(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice, kind="broker")
    _strategy(settings, "s_pf5")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
            " risk_overrides_json, enabled, paper_days_completed, created_at, updated_at)"
            " VALUES ('sub_pf5', ?, 's_pf5', ?, 'auto', 1.0, '{}', 1, 0, '2026-01-02',"
            " '2026-01-02')",
            [alice["id"], pid],
        )
    assert _status(client, alice, pid, "paused", "broker trouble").status_code == 200
    with SqliteState(settings.state.path) as state:
        [sub] = state.sql("SELECT paused_reason FROM subscriptions WHERE id = 'sub_pf5'")
    # resuming the portfolio never restarts real orders on its own: each
    # follow comes back through its checklist
    assert sub["paused_reason"].startswith("portfolio_paused")
    assert _status(client, alice, pid, "active", "fixed").status_code == 200
    with SqliteState(settings.state.path) as state:
        [sub] = state.sql("SELECT paused_reason FROM subscriptions WHERE id = 'sub_pf5'")
    assert sub["paused_reason"].startswith("portfolio_paused")


def test_pf5_a_viewer_cannot_pause_a_broker_portfolio(client, settings, people):
    pid = _portfolio(settings, people["vic"], kind="broker")
    assert _status(client, people["vic"], pid, "paused").status_code == 403


# ---- REQ-ACCT-PF-6: a portfolio's own limits ------------------------------------------


def test_pf6_a_portfolio_limit_tightens_and_keeps_its_reason(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice)
    url = f"/api/portfolios/{pid}/risk-limits"
    headers = alice["headers"]
    first = client.get(url, headers=headers)
    assert first.status_code == 200, first.text
    view = first.json()
    assert view["mine"] == {} and view["owner"] == {} and view["ignored"] == []
    assert view["effective"] == view["system"]

    # the owner's own limit applies to every book of theirs
    client.put(
        "/api/risk/limits",
        json={"limits": {"max_open_positions": 10}, "reason": "keep it small"},
        headers=headers,
    )
    # a trading scope set on the book stays when its limits change
    client.put(
        f"/api/portfolios/{pid}/trading-scope",
        json={"markets": ["US"], "reason": "US only"},
        headers=headers,
    )
    saved = client.put(
        url,
        json={
            "limits": {"max_weight_per_ticker": 0.1, "max_open_positions": 50},
            "reason": "this one is for small bets",
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["mine"] == {"max_open_positions": 50, "max_weight_per_ticker": 0.1}
    assert body["owner"] == {"max_open_positions": 10}
    assert body["effective"]["max_weight_per_ticker"] == 0.1
    # a looser limit never loosens: the owner's 10 holds, and the 50 is named
    assert body["effective"]["max_open_positions"] == 10
    assert body["ignored"] == ["max_open_positions"]
    scope = client.get(f"/api/portfolios/{pid}/trading-scope", headers=headers).json()
    assert scope["markets"] == ["US"]

    [audit] = [
        r
        for r in _audit(settings, "portfolio.risk_policy")
        if r["details"]["reason"] == "this one is for small bets"
    ]
    assert audit["details"]["to"]["max_weight_per_ticker"] == 0.1
    assert audit["actor"] == f"user:{alice['id']}"

    cleared = client.put(url, json={"limits": {}, "reason": "back to normal"}, headers=headers)
    assert cleared.json()["mine"] == {}
    assert client.get(f"/api/portfolios/{pid}/trading-scope", headers=headers).json()[
        "markets"
    ] == ["US"]


def test_pf6_bad_limits_and_other_peoples_books_are_refused(client, settings, people):
    pid = _portfolio(settings, people["alice"])
    url = f"/api/portfolios/{pid}/risk-limits"
    alice = people["alice"]["headers"]
    for body in (
        {"limits": {"max_weight_per_ticker": 2}, "reason": "x"},
        {"limits": {"nope": 1}, "reason": "x"},
        {"limits": {"rules": {}}, "reason": "x"},
        {"limits": {"max_open_positions": 3}},
    ):
        assert client.put(url, json=body, headers=alice).status_code == 422, body
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404
    other = client.put(
        url,
        json={"limits": {"max_open_positions": 3}, "reason": "x"},
        headers=people["bob"]["headers"],
    )
    assert other.status_code == 404
