"""Every write leaves an audit row that names the person, the credential
and, for status, risk and order changes, the reason (REQ-API-AUTH-15,
REQ-API-WRITE-4, REQ-QUAL-LIFT-2, REQ-OPS-XC-8, REQ-QUAL-SEC-19)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from stonks.api.audit_trail import NOT_WRITES, WRITE_ACTION
from stonks.auth import Permission
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up


def _rows(settings, where: str = "1 = 1") -> list[dict[str, Any]]:
    with SqliteState(settings.state.path) as state:
        rows = [dict(r) for r in state.sql(f"SELECT * FROM audit_log WHERE {where} ORDER BY id")]
    return [{**r, "details": json.loads(r["details_json"] or "{}")} for r in rows]


def _token_id(person: dict) -> str:
    from stonks.auth.credentials import parse_api_token

    token_id = parse_api_token(person["headers"]["Authorization"].removeprefix("Bearer "))
    assert token_id is not None
    return token_id


def test_a_token_write_names_the_person_and_the_token(client, settings, people):
    """A service's own row is stamped, and no second row is added."""
    alice = people["alice"]
    made = client.post("/api/portfolios", json={"name": "Second"}, headers=alice["headers"])
    assert made.status_code in (200, 201), made.text
    rows = _rows(settings, "credential_kind = 'token' AND action != 'auth.token.use'")
    assert [r["action"] for r in rows] == ["portfolio.create"]
    assert rows[0]["actor"] == f"user:{alice['id']}"
    assert rows[0]["credential_id"] == _token_id(alice)


def test_a_write_without_its_own_row_gets_one(client, settings, people):
    alice = people["alice"]
    made = client.post(
        "/api/watchlists", json={"name": "Chips", "tickers": ["UP.US"]}, headers=alice["headers"]
    )
    assert made.status_code in (200, 201), made.text
    wid = made.json()["id"]
    assert client.delete(f"/api/watchlists/{wid}", headers=alice["headers"]).status_code == 204
    first, second = _rows(settings, f"action = '{WRITE_ACTION}'")
    assert first["target_id"] == "POST /api/watchlists"
    assert second["target_id"] == "DELETE /api/watchlists/{watchlist_id}"
    assert second["details"] == {"watchlist_id": wid}
    for row in (first, second):
        assert (row["actor"], row["credential_kind"]) == (f"user:{alice['id']}", "token")
        assert row["credential_id"] == _token_id(alice)


def test_reads_refusals_and_calculations_get_no_row(client, settings, people):
    alice = people["alice"]["headers"]
    assert client.get("/api/watchlists", headers=alice).status_code == 200
    assert client.post("/api/watchlists", json={}, headers=alice).status_code == 422
    assert client.post("/api/screener/run", json={"spec": {}}, headers=alice).status_code < 500
    assert _rows(settings, f"action = '{WRITE_ACTION}'") == []


def test_a_retried_write_is_one_row(client, settings, people):
    headers = {**people["alice"]["headers"], "Idempotency-Key": "one-key-for-both"}
    body = {"name": "Chips", "tickers": ["UP.US"]}
    assert client.post("/api/watchlists", json=body, headers=headers).status_code in (200, 201)
    assert client.post("/api/watchlists", json=body, headers=headers).status_code in (200, 201)
    assert len(_rows(settings, f"action = '{WRITE_ACTION}'")) == 1


def test_a_token_in_use_leaves_one_row_a_day(client, settings, people):
    for _ in range(3):
        assert client.get("/api/watchlists", headers=people["bob"]["headers"]).status_code == 200
    [row] = _rows(settings, "action = 'auth.token.use'")
    assert row["actor"] == f"user:{people['bob']['id']}"
    assert row["target_id"] == row["credential_id"] == _token_id(people["bob"])


def test_the_admin_page_and_export_show_the_credential(client, people):
    ada = people["ada"]
    client.post("/api/watchlists", json={"name": "W", "tickers": []}, headers=ada["headers"])
    page = client.get(f"/api/audit?action={WRITE_ACTION}", headers=ada["headers"]).json()
    assert page["items"][0]["credential_kind"] == "token"
    assert page["items"][0]["credential_id"] == _token_id(ada)
    text = client.get("/api/audit/export", headers=ada["headers"]).text
    assert "credential_kind,credential_id" in text.splitlines()[0]


# ---- session writes ---------------------------------------------------------------


def test_a_session_write_is_recorded_but_not_housekeeping(app, client, settings, people):
    """What the middleware adds for a browser session."""
    from stonks.api.audit_trail import _personal

    routes = {(m, r.path): r for r in _api_routes(app) for m in r.methods}
    assert not _personal(routes["POST", "/api/watchlists"])
    assert not _personal(routes["POST", "/api/ingest/backfill/pause"])
    assert _personal(routes["POST", "/api/notifications/read"])


# ---- a reason is required -------------------------------------------------------------

#: Permissions whose routes change a status, a risk limit or an order, or
#: run an admin action that changes state.
_NEEDS_REASON = {
    Permission.STRATEGY_PROMOTE,
    Permission.STRATEGY_GO_LIVE,
    Permission.KILLSWITCH_USER,
    Permission.KILLSWITCH_RESUME,
    Permission.RISK_RESET,
    Permission.RISK_OVERRIDE,
    Permission.PORTFOLIO_TRADE,
    Permission.ORDER_APPROVE,
    Permission.LIVE_MANAGE,
    Permission.BACKUP_RESTORE,
    Permission.DEPLOY_MANAGE,
    Permission.DEPLOY_ROLLBACK,
}
#: Routes under a broader permission that need one too.
_ALSO = {
    ("PUT", "/api/risk/limits"),
    ("POST", "/api/tickets/submit"),
    ("POST", "/api/schedule/{job}/run-now"),
    ("PUT", "/api/settings/system/{key}"),
    ("POST", "/api/settings/system/{key}/reset"),
    ("POST", "/api/data/quarantine/{bar_id}/release"),
}
#: Routes under those permissions that ask for none, with why.
_NO_REASON = {
    ("POST", "/api/strategies/{strategy_id}/review"): "a note about a review, no status changes",
    ("POST", "/api/orders/manual/plan"): "computes, places nothing",
    ("POST", "/api/portfolios/{portfolio_id}/live/preview"): "computes, places nothing",
    ("POST", "/api/orders/drafts/{draft_id}/approve"): "the draft carries its required reason,"
    " and the order it places records it",
    ("POST", "/api/orders/drafts/{draft_id}/reject"): "a draft is not an order yet",
    ("POST", "/api/orders/drafts/{draft_id}/recheck"): "drafts again with the old draft's"
    " reason, places nothing, and the new draft needs its own review",
    ("POST", "/api/retirement-choices/{choice_id}/answer"): "the answer to a question the"
    " system asked is the record: exit or keep",
    ("PUT", "/api/portfolios/{portfolio_id}/live/account-profile"): "describes the broker"
    " account, and is locked while it trades real money",
    ("PUT", "/api/portfolios/{portfolio_id}/live/stops"): "the choice is the record: stops on,"
    " or the statement the owner accepted by typing it, kept on the audit row",
    ("PUT", "/api/portfolios/{portfolio_id}/live/path/steps/{step}"): "the owner's own note"
    " that a step outside Stonks is done, kept with its date, and it opens no gate",
    ("POST", "/api/portfolios/{portfolio_id}/live/downtime/{hold_id}/confirm"): "the owner's yes"
    " to what changed while Stonks was off is the record, kept with who and when",
    ("POST", "/api/portfolios/{portfolio_id}/live/order-checks"): "the exchange reads the orders"
    " and places none, and only its answers are kept",
    ("POST", "/api/portfolios/{portfolio_id}/live/options/documents"): "its required note says"
    " where the document is or why there is none, kept with who and when",
    ("POST", "/api/portfolios/{portfolio_id}/live/rehearsals"): "Stonks checks the outcome itself"
    " and records it with the person, reads the broker and places nothing",
    ("PUT", "/api/records/{record_id}/timestamps"): "the switch is the record, kept on the audit"
    " row, and only a hash ever leaves",
    ("POST", "/api/records/{record_id}/withdraw"): "taking your own page down needs no excuse, and"
    " the audit row keeps who and when",
    ("POST", "/api/records/{record_id}/broker-months/not-mine"): "the owner's answer about one"
    " deposit on the statement is the record, kept for good with who, when and which item",
}


def _api_routes(app) -> list[Any]:
    from fastapi.routing import APIRoute

    out: list[Any] = []

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                out.append(r)
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes)

    walk(app.routes)
    return out


def _asks_for_reason(spec: dict, op: dict) -> bool:
    if any(p["name"] == "reason" and p.get("required") for p in op.get("parameters", [])):
        return True
    body = op.get("requestBody", {})
    content = next(iter(body.get("content", {}).values()), {})
    ref = content.get("schema", {}).get("$ref", "")
    model = spec["components"]["schemas"].get(ref.rsplit("/", 1)[-1], {})
    return bool(body.get("required")) and "reason" in model.get("required", [])


def test_every_status_risk_and_order_route_requires_a_reason(app):
    spec = app.openapi()
    wanted = {p.value for p in _NEEDS_REASON}
    missing, seen = [], set()
    for path, item in spec["paths"].items():
        for method, op in item.items():
            key = (method.upper(), path)
            if key[0] == "GET" or (op.get("x-permission") not in wanted and key not in _ALSO):
                continue
            seen.add(key)
            if key not in _NO_REASON and not _asks_for_reason(spec, op):
                missing.append(key)
    assert missing == [], "add a required reason, or list the route in _NO_REASON with why"
    assert seen >= _ALSO and set(_NO_REASON) <= seen


def test_the_routes_that_get_no_row_exist(app):
    known = {(m, r.path) for r in _api_routes(app) for m in r.methods}
    assert set(NOT_WRITES) <= known


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/strategies/nope/promote", {}),
        ("POST", "/api/strategies/nope/retire", {"reason": "   "}),
        ("POST", "/api/strategies/nope/shadow", {}),
        ("POST", "/api/strategies/nope/versions/2/swap", {}),
        ("PUT", "/api/risk/limits", {"limits": {}}),
        ("POST", "/api/tickets/approve", {"ticket_ids": ["tkt_1"]}),
        ("POST", "/api/tickets/submit", {}),
        ("POST", "/api/schedule/health/run-now", {}),
        ("POST", "/api/backups/b1/restore", {"confirmation": "RESTORE b1"}),
        ("POST", "/api/ticks", {"tickers": ["UP.US"]}),
        ("DELETE", "/api/assistant/freeze", None),
    ],
)
def test_a_missing_reason_is_a_422(app, client, people, method, path, body):
    allow_step_up(app)
    resp = client.request(method, path, json=body, headers=people["ada"]["headers"])
    assert resp.status_code == 422, resp.text
    assert "reason" in resp.text


def test_a_trading_run_by_hand_is_audited_with_its_reason(client, settings, people):
    ada = people["ada"]
    body = {"tickers": ["UP.US"], "as_of": "2026-03-25", "reason": "missed the close"}
    started = client.post("/api/ticks", json=body, headers=ada["headers"])
    assert started.status_code == 202, started.text
    [row] = _rows(settings, "action = 'tick.start'")
    assert row["actor"] == f"user:{ada['id']}" and row["target_id"] == started.json()["id"]
    assert row["details"]["reason"] == "missed the close" and row["details"]["dry_run"] is False
    dry = client.post(
        "/api/ticks", json={"tickers": ["UP.US"], "dry_run": True}, headers=ada["headers"]
    )
    assert dry.status_code == 202, dry.text


def test_a_status_change_is_in_the_audit_log_with_old_new_and_reason(client, settings, people):
    ada = people["ada"]
    listed = client.get("/api/strategies?status=active", headers=ada["headers"]).json()["items"]
    sid = listed[0]["id"]
    done = client.post(
        f"/api/strategies/{sid}/shadow", json={"reason": "drawdown"}, headers=ada["headers"]
    )
    assert done.status_code == 200, done.text
    [row] = _rows(settings, "action = 'strategy.status'")
    assert row["target_id"] == sid and row["credential_kind"] == "token"
    assert row["details"] == {
        "old": "active",
        "new": "shadow",
        "reason": "drawdown",
        "override": False,
    }


@pytest.mark.parametrize(
    ("path", "body", "action"),
    [
        ("/api/ingest/runs", {"kind": "prices", "tickers": ["UP.US"]}, "ingest.start"),
        ("/api/ops/retention", {}, "data.retention_run"),
    ],
)
def test_a_person_says_why_they_change_data(client, settings, people, path, body, action):
    """REQ-QUAL-LIFT-2: no reason, no change. The reason is on the row."""
    ada = people["ada"]
    refused = client.post(path, json=body, headers=ada["headers"])
    assert refused.status_code == 422 and "reason" in refused.text
    assert _rows(settings, f"action = '{action}'") == []
    done = client.post(path, json={**body, "reason": "a gap in May"}, headers=ada["headers"])
    assert done.status_code in (200, 202), done.text
    [row] = _rows(settings, f"action = '{action}'")
    assert row["actor"] == f"user:{ada['id']}"
    assert row["details"]["reason"] == "a gap in May"


def test_counting_what_retention_would_remove_needs_no_reason(client, settings, people):
    ada = people["ada"]["headers"]
    assert client.post("/api/ops/retention", json={"dry_run": True}, headers=ada).status_code == 200
    assert _rows(settings, "action = 'data.retention_run'") == []
