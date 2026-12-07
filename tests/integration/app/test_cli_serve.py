"""``stonks serve`` wires uvicorn to the app factory."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks.cli import app


@pytest.fixture
def captured(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls: list[tuple[tuple, dict]] = []

    import uvicorn

    # `serve` without --reload builds a uvicorn.Server so a drained exit can
    # stop it; with --reload it calls uvicorn.run. Both are recorded here and
    # neither binds a port (a real Server.run would block the test forever).
    class FakeServer:
        def __init__(self, config):
            self.config = config
            self.should_exit = False

        def run(self):
            args, kwargs = self.config
            calls.append((args, {**kwargs, "reload": False}))

    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(uvicorn, "Config", lambda *a, **kw: (a, kw))
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    return calls


def test_serve_defaults_to_loopback(captured):
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 0, result.output
    (args, kwargs) = captured[0]
    assert args[0] == "stonks.api.server:app_factory"
    assert kwargs["factory"] is True
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 8000
    assert kwargs["reload"] is False
    # Open streams get a bounded time to close after a drained exit.
    assert kwargs["timeout_graceful_shutdown"] == 30


def test_serve_trusts_forwarded_headers_only_from_configured_proxies(captured, monkeypatch):
    monkeypatch.setenv("STONKS_API_TRUSTED_PROXIES", "172.31.250.0/24")
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 0, result.output
    _, kwargs = captured[0]
    assert kwargs["proxy_headers"] is True
    assert kwargs["forwarded_allow_ips"] == "172.31.250.0/24"


def test_serve_options_override(captured):
    result = CliRunner().invoke(app, ["serve", "--host", "::1", "--port", "9123", "--reload"])
    assert result.exit_code == 0, result.output
    _, kwargs = captured[0]
    assert kwargs["host"] == "::1"
    assert kwargs["port"] == 9123
    assert kwargs["reload"] is True


def test_app_factory_builds_app(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    from stonks.api.server import app_factory

    fastapi_app = app_factory()
    assert fastapi_app.title == "Stonks API"


def test_app_factory_silences_uvicorn_access_log(monkeypatch, tmp_path):
    """uvicorn's access log prints query strings, which can carry a stream
    token; the app's own request log records the path only."""
    import logging

    from stonks.api import server

    monkeypatch.chdir(tmp_path)
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "disabled", False)
    server.app_factory()
    assert access.disabled is True
