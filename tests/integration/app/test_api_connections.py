"""Broker-connection routes: providers, connect with keys, hosted portal,
link, sync, disconnect. Scoped to the bootstrap admin until S2; other users'
connections read as 404; credentials never come back in a response or a log."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, Role, Scope, UserRepository
from stonks.api import create_app
from stonks.app.connections import ConnectionsAppService
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.connections.base import ProviderError
from stonks.connections.providers import fake
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.connections.words import ACCOUNT_GONE, UNREADABLE
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.fixtures.paper import accept_documents
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import AUTH, LOOPBACK, REMOTE

TOKEN = "demo-secret-token-9f8e7d"
CONFIG = ConnectionsConfig(enabled_providers=("fake", "fake_portal"))


@pytest.fixture(autouse=True)
def _clean_fakes():
    fake.FAKE_BOOKS.clear()
    reset_limiters()
    yield
    fake.FAKE_BOOKS.clear()
    reset_limiters()


@pytest.fixture
def box() -> SecretBox:
    return SecretBox(KeyRing.parse(f"k1:{generate_key()}"))


@pytest.fixture
def services(settings, seeded, fake_source, box):
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.connections = ConnectionsAppService(ctx, config=CONFIG, box=box)
    # A new connection needs the risk notice, for the owner too (Owner S10).
    with ctx.state() as state:
        accept_documents(state, DEFAULT_OWNER_ID)
    return svc


@pytest.fixture
def client(settings, services):
    # Connecting and deleting need a fresh second factor (step-up).
    app = allow_step_up(create_app(settings, services=services))
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def _connect(client: TestClient, token: str = TOKEN) -> dict:
    resp = client.post(
        "/api/connections/keys",
        json={"provider": "fake", "fields": {"token": token}, "label": "Demo"},
        headers=AUTH,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_scoped_routes_need_the_token_even_for_loopback_reads(client):
    # Personal data: no open-on-loopback exemption (there is no principal).
    assert client.get("/api/connections").status_code == 401
    assert client.get("/api/connections/providers").status_code == 401
    assert client.get("/api/connections", headers=AUTH).status_code == 200


def test_providers_lists_real_providers_and_marks_the_enabled_ones(client):
    resp = client.get("/api/connections/providers", headers=AUTH)
    assert resp.status_code == 200
    by_name = {p["name"]: p for p in resp.json()}
    # An admin sees the turned-off real providers, never a turned-off test one.
    assert set(by_name) == {
        "alpaca", "etoro", "fake", "fake_portal", "ibkr", "kraken", "snaptrade",
    }  # fmt: skip
    assert {n for n, p in by_name.items() if p["enabled"]} == {"fake", "fake_portal"}
    assert by_name["fake"]["auth_flow"] == "api_key"
    assert by_name["fake"]["credential_fields"] == ["token"]
    assert by_name["alpaca"]["has_paper"] is True
    assert by_name["snaptrade"]["has_paper"] is False
    assert by_name["ibkr"]["can_trade"] is True
    assert by_name["ibkr"]["credential_fields"] == ["gateway"]
    assert by_name["ibkr"]["needs_gateway"] is True
    # eToro: keys and a demo flag, no gateway, and no trading until an admin turns it on
    assert by_name["etoro"]["credential_fields"] == ["api_key", "user_key"]
    assert by_name["etoro"]["has_paper"] is True and by_name["etoro"]["needs_gateway"] is False
    assert by_name["etoro"]["can_trade"] is False and by_name["etoro"]["enabled"] is False


def test_a_disabled_provider_cannot_be_connected(client):
    resp = client.post(
        "/api/connections/keys",
        json={"provider": "alpaca", "fields": {"api_key": "a", "secret_key": "b"}},
        headers=AUTH,
    )
    assert resp.status_code in (403, 409, 422), resp.text


def test_connections_count_their_accounts(client):
    body = _connect(client)
    assert body["accounts_count"] == 1
    [listed] = client.get("/api/connections", headers=AUTH).json()["items"]
    assert listed["accounts_count"] == 1
    got = client.get(f"/api/connections/{body['id']}", headers=AUTH).json()
    assert got["accounts_count"] == 1


def test_connect_with_keys_never_echoes_or_logs_the_secret(client, settings, caplog):
    caplog.set_level(logging.DEBUG)
    body = _connect(client)
    assert body["provider"] == "fake"
    assert body["status"] == "active"
    assert TOKEN not in str(body)
    # Nothing that leaves the API holds the secret: not the list, not the
    # accounts, not the audit rows, not the logs.
    listed = client.get("/api/connections", headers=AUTH)
    assert TOKEN not in listed.text
    accounts = client.get(f"/api/connections/{body['id']}/accounts", headers=AUTH)
    assert accounts.status_code == 200
    assert TOKEN not in accounts.text
    [acc] = accounts.json()["items"]
    assert acc["portfolio_id"]  # a broker portfolio was created and linked
    audit = _audit(settings, body["id"])
    assert any(a == "connection.connect" for _, a, _ in audit)
    assert all(actor == f"user:{DEFAULT_OWNER_ID}" for actor, _, _ in audit)
    assert TOKEN not in str(audit)
    assert TOKEN not in caplog.text


def _audit(settings, target_id: str) -> list[tuple[str, str, str]]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, action, details_json FROM audit_log WHERE target_id = ? ORDER BY id",
            [target_id],
        )
    return [(r["actor"], r["action"], r["details_json"]) for r in rows]


def test_refused_keys_are_422_without_the_secret(client):
    bad = "bad-secret-value-123"
    resp = client.post(
        "/api/connections/keys",
        json={"provider": "fake", "fields": {"token": bad}},
        headers=AUTH,
    )
    assert resp.status_code == 422
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert bad not in resp.text
    assert client.get("/api/connections", headers=AUTH).json()["items"] == []


def test_validation_errors_do_not_echo_credentials(client):
    secret = "x" * 5000
    resp = client.post(
        "/api/connections/keys",
        json={"provider": "fake", "fields": {"token": secret}, "extra": 1},
        headers=AUTH,
    )
    assert resp.status_code == 422
    assert secret not in resp.text


def test_disabled_provider_is_refused(client):
    resp = client.post(
        "/api/connections/keys",
        json={"provider": "alpaca", "fields": {"api_key": "a", "secret_key": "b"}},
        headers=AUTH,
    )
    assert resp.status_code == 422


def test_get_sync_and_delete_a_connection(client):
    conn = _connect(client)
    cid = conn["id"]
    got = client.get(f"/api/connections/{cid}", headers=AUTH)
    assert got.status_code == 200
    assert got.json()["id"] == cid

    synced = client.post(f"/api/connections/{cid}/sync", headers=AUTH)
    assert synced.status_code == 200, synced.text
    result = synced.json()
    assert result["status"] == "ok"
    [pf] = result["portfolios"]
    assert pf["positions"] == 3
    assert pf["unmapped"] == ["XYZ123"]

    deleted = client.delete(f"/api/connections/{cid}", headers=AUTH)
    assert deleted.status_code == 200
    assert deleted.json()["archived_portfolios"] == [pf["portfolio_id"]]
    assert client.get(f"/api/connections/{cid}", headers=AUTH).status_code == 404


def test_one_failed_account_answers_200_with_what_worked_and_what_failed(client):
    """REQ-API-ERR-8: a broker failure on one account never fails the whole
    sync. The answer is ``partial`` and names the account that failed."""
    cid = _connect(client)["id"]
    fake.book_for(TOKEN).accounts = []  # the linked account is gone at the broker
    synced = client.post(f"/api/connections/{cid}/sync", headers=AUTH)
    assert synced.status_code == 200, synced.text
    result = synced.json()
    assert result["status"] == "partial"
    [pf] = result["portfolios"]
    assert pf["external_account_id"] == "fake-acc-1"
    assert pf["error"] == ACCOUNT_GONE


def test_sync_all_answers_what_worked_and_what_failed(client):
    """REQ-API-ERR-10: a route that acts on many items answers ``ok`` items
    and ``failed`` items, each failure with a plain reason, never a 500."""
    good = _connect(client)["id"]
    bad = _connect(client, token="other-demo-token-1a2b3c")["id"]
    fake.book_for("other-demo-token-1a2b3c").fail = ProviderError("the broker is down")

    resp = client.post("/api/connections/sync", headers=AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"ok", "failed"}
    assert [r["connection_id"] for r in body["ok"]] == [good]
    assert body["ok"][0]["status"] == "ok"
    [failed] = body["failed"]
    assert failed["id"] == bad
    # REQ-LEAD-BRK-9: a plain sentence, the broker's own text only in the log
    assert failed["reason"] == UNREADABLE
    assert "the broker is down" not in resp.text


def test_sync_all_answers_for_the_others_when_one_breaks_in_an_unknown_way(client, monkeypatch):
    """A bug or a held lock in one sync never hides the ones that worked, and
    its words (which may hold internals) stay out of the answer."""
    from stonks.app.connections import ConnectionsAppService

    good = _connect(client)["id"]
    bad = _connect(client, token="other-demo-token-1a2b3c")["id"]
    real = ConnectionsAppService.sync

    def sync(self, scope, connection_id):
        if connection_id == bad:
            raise RuntimeError("no such column: C:/secret/path")
        return real(self, scope, connection_id)

    monkeypatch.setattr(ConnectionsAppService, "sync", sync)
    resp = client.post("/api/connections/sync", headers=AUTH)
    assert resp.status_code == 200, resp.text
    assert [r["connection_id"] for r in resp.json()["ok"]] == [good]
    [failed] = resp.json()["failed"]
    assert failed["id"] == bad and "try again" in failed["reason"]
    assert "secret" not in resp.text


def test_sync_all_with_no_connections_is_empty(client):
    resp = client.post("/api/connections/sync", headers=AUTH)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": [], "failed": []}


def test_sync_all_names_a_pending_connection_as_failed(client):
    start = client.post(
        "/api/connections/portal",
        json={"provider": "fake_portal", "redirect_uri": "http://localhost:4200/connections/done"},
        headers=AUTH,
    )
    cid = start.json()["connection_id"]
    body = client.post("/api/connections/sync", headers=AUTH).json()
    assert body["ok"] == []
    assert body["failed"] == [{"id": cid, "reason": "finish connecting before syncing"}]


def test_link_account_to_an_existing_broker_portfolio(client, settings):
    conn = _connect(client)
    cid = conn["id"]
    [acc] = client.get(f"/api/connections/{cid}/accounts", headers=AUTH).json()["items"]
    # Already linked to the auto-created portfolio: linking again elsewhere is refused.
    again = client.post(
        f"/api/connections/{cid}/link",
        json={"external_account_id": acc["external_account_id"]},
        headers=AUTH,
    )
    assert again.status_code == 422
    missing = client.post(
        f"/api/connections/{cid}/link",
        json={"external_account_id": "nope"},
        headers=AUTH,
    )
    assert missing.status_code == 404
    same = client.post(
        f"/api/connections/{cid}/link",
        json={
            "external_account_id": acc["external_account_id"],
            "portfolio_id": acc["portfolio_id"],
        },
        headers=AUTH,
    )
    assert same.status_code == 200, same.text
    assert same.json()["portfolio_id"] == acc["portfolio_id"]


def test_portal_flow_start_and_callback(client):
    start = client.post(
        "/api/connections/portal",
        json={"provider": "fake_portal", "redirect_uri": "http://localhost:4200/connections/done"},
        headers=AUTH,
    )
    assert start.status_code == 201, start.text
    link = start.json()
    assert link["url"].startswith("https://")
    cid = link["connection_id"]
    assert client.get(f"/api/connections/{cid}", headers=AUTH).json()["status"] == "pending"

    # The provider sends the browser back to the redirect with connection_id
    # and state; the console forwards both here.
    callback = parse_qs(urlsplit(fake_redirect(link["url"])).query)
    state = callback["state"][0]
    bad = client.get(
        "/api/connections/callback",
        params={"connection_id": cid, "state": "wrong"},
        headers=AUTH,
    )
    assert bad.status_code == 422
    done = client.get(
        "/api/connections/callback",
        params={"connection_id": cid, "state": state},
        headers=AUTH,
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "active"


def fake_redirect(portal_url: str) -> str:
    """The fake portal URL carries the callback URL in its ``redirect`` query."""
    return parse_qs(urlsplit(portal_url).query)["redirect"][0]


def test_other_users_connections_are_404(client, settings, box):
    with SqliteState(settings.state.path) as state:
        bob = Scope.for_user(
            UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t")
        )
        rec = ConnectionService(state, CONFIG, box=box).connect_with_keys(
            bob, "fake", {"token": "bob-token-12345"}
        )
    cid = rec.id
    assert client.get("/api/connections", headers=AUTH).json()["items"] == []
    for method, path, body in [
        ("GET", f"/api/connections/{cid}", None),
        ("GET", f"/api/connections/{cid}/accounts", None),
        ("POST", f"/api/connections/{cid}/sync", None),
        ("POST", f"/api/connections/{cid}/link", {"external_account_id": "fake-acc-1"}),
        ("DELETE", f"/api/connections/{cid}", None),
    ]:
        resp = client.request(method, path, json=body, headers=AUTH)
        assert resp.status_code == 404, (method, path, resp.text)
    resp = client.get(
        "/api/connections/callback", params={"connection_id": cid, "state": "x"}, headers=AUTH
    )
    assert resp.status_code == 404


def test_writes_need_the_token(settings, services):
    with TestClient(create_app(settings, services=services), client=REMOTE) as remote:
        resp = remote.post(
            "/api/connections/keys", json={"provider": "fake", "fields": {"token": TOKEN}}
        )
        assert resp.status_code == 401
        assert remote.post("/api/connections/c/sync").status_code == 401
        assert remote.delete("/api/connections/c").status_code == 401


def test_connect_and_delete_need_a_step_up(settings, services):
    # Without a fresh second factor (any API token) connecting is refused.
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        resp = c.post(
            "/api/connections/keys",
            json={"provider": "fake", "fields": {"token": TOKEN}},
            headers=AUTH,
        )
        assert resp.status_code == 403 and "step_up_required" in resp.json()["detail"]
        assert c.delete("/api/connections/c", headers=AUTH).status_code == 403


def test_delete_is_409_while_a_linked_portfolio_is_above_sim_paper(client, settings):
    """REQ-EXEC-CONN-11: the refusal names the portfolio and the step."""
    from stonks.production.live.stages import change_stage

    conn = _connect(client)
    [acc] = client.get(f"/api/connections/{conn['id']}/accounts", headers=AUTH).json()["items"]
    pid = acc["portfolio_id"]
    with SqliteState(settings.state.path) as state:
        change_stage(
            state, pid, "gateway_readonly", actor="t", reason="test",
            gate_report={"target": "gateway_readonly", "passed": True},
        )  # fmt: skip
        name = state.sql("SELECT name FROM portfolios WHERE id = ?", [pid])[0]["name"]
    resp = client.delete(f"/api/connections/{conn['id']}", headers=AUTH)
    assert resp.status_code == 409, resp.text
    assert name in resp.text and "demote it to sim_paper" in resp.text
    assert client.get(f"/api/connections/{conn['id']}", headers=AUTH).status_code == 200


def test_a_failed_sync_shows_on_the_connection_and_its_portfolio(client, services):
    """REQ-EXEC-CONN-12: the same verdict in both places, with the reason
    and the next try."""
    body = _connect(client)
    assert body["sync_state"] == "never_synced"
    with services.context.state() as state:
        state.execute(
            "UPDATE broker_connections SET last_sync_status = 'error', last_error = 'busy',"
            " next_sync_at = '2026-01-02T00:00:00+00:00' WHERE id = ?",
            [body["id"]],
        )
    shown = client.get(f"/api/connections/{body['id']}", headers=AUTH).json()
    assert (shown["sync_state"], shown["last_error"]) == ("error", "busy")
    books = client.get("/api/portfolios", headers=AUTH).json()["items"]
    [linked] = [p for p in books if p["broker_connection_id"] == body["id"]]
    sync = linked["broker_sync"]
    assert (sync["state"], sync["reason"]) == ("error", "busy")
    assert sync["next_sync_at"] == shown["next_sync_at"]
    assert all(p["broker_sync"] is None for p in books if not p["broker_connection_id"])
