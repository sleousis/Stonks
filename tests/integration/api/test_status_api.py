"""``GET /api/status/components`` for the public status page outside the
app: a ``status_probe`` token reads it and nothing else, it always needs a
credential (``tailscale serve`` delivers tailnet requests from loopback),
and the answer carries no figures, names or error text."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.security import KeyRing, SecretBox, generate_key
from tests.integration.auth.helpers import add_user, make_service, session_principal

LOOPBACK = ("127.0.0.1", 50000)


@pytest.fixture
def auth(settings, seeded):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def app(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    settings.api.open_reads_on_loopback = True  # the open dev reads must not reach it
    settings.status_board.page_url = "https://status.example.net:8443/"
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


@pytest.fixture
def http(app):
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def _token(auth, settings, email: str, role: Role, scopes: list[str]) -> str:
    uid = add_user(settings.state.path, email, role)
    _, token = auth.create_token(session_principal(uid, role), name="t", scopes=scopes)
    return token


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def probe_token(auth, settings) -> str:
    return _token(auth, settings, "status@example.com", Role.ADMIN, ["status_probe"])


def test_the_status_token_reads_the_components_quickly(app, http, probe_token):
    # The app's own first-request costs (imports, middleware) are not the
    # board's: pay them on another route first. FastAPI builds an included
    # router's routes on the first request that matches into it (about 2 s
    # on a busy CI runner), so a refused call to this route pays that too
    # without reading the board.
    assert http.get("/api/health").status_code == 200
    assert http.get("/api/status/components").status_code == 401
    budget = app.state.services.context.base_settings.status_board.response_budget_seconds
    started = time.monotonic()
    resp = http.get("/api/status/components", headers=_h(probe_token))
    assert time.monotonic() - started < budget + 2.0
    assert resp.status_code == 200
    body = resp.json()
    assert body["overall"] in ("up", "degraded", "down")
    assert set(body["components"]) >= {"backfill", "lake", "tick", "halts", "state_db"}
    for key, comp in body["components"].items():
        assert set(comp) == {
            "name",
            "group",
            "state",
            "message",
            "measured_at",
            "age_seconds",
            "refreshing",
        }, key
        assert comp["state"] in ("up", "degraded", "down", "off", "unknown")
        assert not re.search(r"\d", comp["message"]), (key, comp["message"])


def test_the_readings_land_and_stay_public_safe(app, http, probe_token):
    http.get("/api/status/components", headers=_h(probe_token))
    assert app.state.services.status_board.wait_idle(30)
    body = http.get("/api/status/components", headers=_h(probe_token)).json()
    # landed: a reading, not "Checking." (slow under a busy test run is fine)
    assert body["components"]["state_db"]["state"] in ("up", "degraded")
    assert body["components"]["lake"]["state"] in ("up", "degraded")
    text = str(body)
    for banned in ("@example.com", "AAPL", "127.0.0.1", "Traceback", "stk_"):
        assert banned not in text


def test_the_status_token_reaches_nothing_else(app, probe_token):
    # a remote peer: on loopback the open dev reads let any GET through anyway
    with TestClient(app, client=("203.0.113.7", 50000)) as http:
        _reaches_nothing_else(http, probe_token)


def _reaches_nothing_else(http, probe_token):
    assert http.get("/api/status/components", headers=_h(probe_token)).status_code == 200
    for path in ("/api/portfolio", "/api/strategies", "/api/health/report", "/api/auth/me"):
        assert http.get(path, headers=_h(probe_token)).status_code == 403, path
    assert http.post("/api/halts/kill", json={}, headers=_h(probe_token)).status_code in (
        403,
        422,
    )


def test_no_credential_is_refused_even_on_loopback(http):
    assert http.get("/api/status/components").status_code == 401


@pytest.mark.parametrize(
    ("role", "scopes"), [(Role.VIEWER, ["read"]), (Role.TRADER, ["read", "lab"])]
)
def test_people_other_than_admins_cannot_read_it(http, auth, settings, role, scopes):
    token = _token(auth, settings, f"{role.value}@example.com", role, scopes)
    assert http.get("/api/status/components", headers=_h(token)).status_code == 403


def test_an_admin_token_reads_it(http, auth, settings):
    token = _token(auth, settings, "admin@example.com", Role.ADMIN, ["read", "admin"])
    assert http.get("/api/status/components", headers=_h(token)).status_code == 200


def test_the_console_reads_the_page_link(http, auth, settings):
    token = _token(auth, settings, "viewer@example.com", Role.VIEWER, ["read"])
    resp = http.get("/api/status/page", headers=_h(token))
    assert resp.status_code == 200
    assert resp.json() == {"url": "https://status.example.net:8443/"}


def test_a_signed_in_person_reads_what_is_down(app, http, auth, settings):
    """REQ-UX-RESIL-8: one plain line per part that is down, and since when."""
    token = _token(auth, settings, "viewer@example.com", Role.VIEWER, ["read"])
    board = app.state.services.status_board
    http.get("/api/status/outages", headers=_h(token))
    assert board.wait_idle(30)
    resp = http.get("/api/status/outages", headers=_h(token))
    assert resp.status_code == 200
    body = resp.json()
    # No scheduler runs in this app; the simulated broker is never an outage.
    down = {o["key"]: o for o in body["outages"]}
    assert "scheduler" in down
    assert "broker" not in down
    assert down["scheduler"]["message"] == "The scheduler has not checked in lately."
    assert datetime.fromisoformat(down["scheduler"]["since"]) <= datetime.fromisoformat(
        body["checked_at"]
    )


def test_the_status_token_does_not_read_the_outages(app, probe_token):
    with TestClient(app, client=("203.0.113.7", 50000)) as http:
        assert http.get("/api/status/outages", headers=_h(probe_token)).status_code == 403


# ---- the service levels (REQ-OPS-OBS-9) -------------------------------------------------


def test_an_admin_reads_the_service_levels(http, auth, settings):
    token = _token(auth, settings, "admin@example.com", Role.ADMIN, ["read", "admin"])
    resp = http.get("/api/status/service-levels", headers=_h(token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["window_days"] == 28
    levels = {v["key"]: v for v in body["levels"]}
    assert {k: v["objective"] for k, v in levels.items()} == {
        "tick_on_time": 0.99,
        "ingest_on_time": 0.99,
        "api_availability": 0.995,
        "alert_delivery": 0.99,
    }


@pytest.mark.parametrize(
    ("role", "scopes"), [(Role.VIEWER, ["read"]), (Role.TRADER, ["read", "lab"])]
)
def test_only_admins_read_the_service_levels(http, auth, settings, role, scopes):
    token = _token(auth, settings, f"{role.value}@example.com", role, scopes)
    assert http.get("/api/status/service-levels", headers=_h(token)).status_code == 403


def test_the_status_token_cannot_read_the_service_levels(http, probe_token):
    assert http.get("/api/status/service-levels", headers=_h(probe_token)).status_code == 403
