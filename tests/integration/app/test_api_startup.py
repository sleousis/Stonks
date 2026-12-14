"""The API answers its liveness probe before startup work finishes
(REQ-QUAL-RES-1), and a first-time install says how to finish setup
(REQ-API-CORE-19)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from tests.integration.app.conftest import AUTH, LOOPBACK, make_settings

# These tests watch the app while it starts.
pytestmark = pytest.mark.startup_unwaited


def _blocked_app(settings, fake_source, *, fail: bool = False):
    """An app whose startup work waits until ``release`` is set."""
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    release = threading.Event()
    original = svc.start

    def slow_start(**kwargs: object) -> None:
        assert release.wait(30)
        if fail:
            raise RuntimeError("migration failed")
        original(**kwargs)

    svc.start = slow_start  # type: ignore[method-assign]
    settings.api.allowed_hosts = ["testserver"]
    return create_app(settings, services=svc), release


def test_live_answers_before_startup_finishes(settings, seeded, fake_source):
    app, release = _blocked_app(settings, fake_source)
    try:
        started = time.perf_counter()
        with TestClient(app, client=LOOPBACK) as c:
            live = c.get("/api/health/live")
            assert live.status_code == 200
            assert time.perf_counter() - started < 2.0
            ready = c.get("/api/health/ready")
            assert ready.status_code == 503
            assert "starting" in ready.json()["detail"]

            answers: list[int] = []
            waiting = threading.Thread(
                target=lambda: answers.append(c.get("/api/strategies", headers=AUTH).status_code)
            )
            waiting.start()
            time.sleep(0.3)
            assert answers == []  # held until startup ends, not refused
            release.set()
            waiting.join(30)
            assert answers == [200]
            assert c.get("/api/health/ready").status_code == 200
    finally:
        release.set()


def test_a_request_waits_only_so_long(settings, seeded, fake_source):
    settings.api.startup_wait_seconds = 0.2
    app, release = _blocked_app(settings, fake_source)
    try:
        with TestClient(app, client=LOOPBACK) as c:
            resp = c.get("/api/strategies", headers=AUTH)
            assert resp.status_code == 503
            assert resp.json()["code"] == "starting"
            assert resp.headers["retry-after"]
            release.set()
    finally:
        release.set()


def test_a_failed_start_fails_the_probe(settings, seeded, fake_source):
    app, release = _blocked_app(settings, fake_source, fail=True)
    release.set()
    with TestClient(app, client=LOOPBACK) as c:
        deadline = time.monotonic() + 10
        while c.get("/api/health/live").status_code == 200 and time.monotonic() < deadline:
            time.sleep(0.05)
        live = c.get("/api/health/live")
        assert live.status_code == 503
        assert "startup failed" in live.json()["detail"]
        other = c.get("/api/strategies", headers=AUTH)
        assert other.status_code == 503
        assert other.json()["code"] == "start_failed"


@pytest.fixture
def fresh(tmp_path, monkeypatch, fake_source):
    """A first-time install: migrated stores, nobody bootstrapped, no
    shared token, no dev profile."""
    monkeypatch.delenv("STONKS_API_TOKEN", raising=False)
    settings = make_settings(tmp_path)
    settings.api.open_reads_on_loopback = False
    settings.api.token = None
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    return create_app(settings, services=svc), svc


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/strategies"),
        ("GET", "/api/portfolio"),
        ("POST", "/api/auth/login"),
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/signup"),
    ],
)
def test_before_bootstrap_every_route_says_not_configured(fresh, method, path):
    app, _ = fresh
    with TestClient(app, client=LOOPBACK) as c:
        resp = c.request(method, path, json={})
        assert resp.status_code == 503, resp.text
        body = resp.json()
        assert body["code"] == "not_configured"
        assert "stonks users bootstrap" in body["detail"]


def test_before_bootstrap_the_probes_still_answer(fresh):
    app, _ = fresh
    with TestClient(app, client=LOOPBACK) as c:
        assert c.get("/api/health/live").status_code == 200
        deadline = time.monotonic() + 30
        while app.state.startup.starting and time.monotonic() < deadline:
            time.sleep(0.05)
        assert c.get("/api/health/ready").status_code == 200


def test_after_bootstrap_the_routes_answer(fresh):
    app, svc = fresh
    with TestClient(app, client=LOOPBACK) as c:
        assert c.get("/api/strategies").status_code == 503
        svc.auth.bootstrap_admin("owner@example.com", "a long enough passphrase 1")
        assert c.get("/api/strategies").status_code == 401


def test_an_empty_install_never_answers_500(tmp_path, monkeypatch, fake_source):
    """A fresh account on an empty lake gets empty states, never a 500
    (REQ-API-CORE-19): every GET route without a path parameter."""
    monkeypatch.setenv("STONKS_API_TOKEN", "fresh-token")
    settings = make_settings(tmp_path)
    settings.api.open_reads_on_loopback = False
    settings.api.allowed_hosts = ["testserver"]
    app = create_app(settings, source_factory=lambda: fake_source)
    paths = sorted(
        path
        for path, item in app.openapi()["paths"].items()
        if "get" in item
        and "{" not in path
        and path.startswith("/api/")
        # streams never end by themselves
        and "text/event-stream" not in str(item["get"].get("responses", {}))
    )
    assert len(paths) > 50
    failures = []
    with TestClient(app, client=LOOPBACK, raise_server_exceptions=False) as c:
        for path in paths:
            resp = c.get(path, headers={"Authorization": "Bearer fresh-token"})
            if resp.status_code >= 500 and resp.json().get("code") not in (
                "not_configured",
                "upstream_unavailable",
            ):
                failures.append((path, resp.status_code, resp.text[:200]))
    assert failures == []
