"""``stonks serve`` wires uvicorn to the app factory."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks.cli import app


@pytest.fixture
def captured(monkeypatch, tmp_path):
    """Records each server ``stonks serve`` would start, and starts none."""
    monkeypatch.chdir(tmp_path)
    calls: list[tuple[tuple, dict]] = []

    import uvicorn

    from stonks.api.draining_server import DrainingServer

    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))

    def fake_run(self, sockets=None):
        self.started = True
        cfg = self.config
        calls.append(
            (
                (cfg.app,),
                {
                    "factory": cfg.factory,
                    "host": cfg.host,
                    "port": cfg.port,
                    "reload": cfg.reload,
                    "proxy_headers": cfg.proxy_headers,
                    "forwarded_allow_ips": cfg.forwarded_allow_ips,
                    "drain_seconds": self.drain_seconds,
                },
            )
        )

    monkeypatch.setattr(DrainingServer, "run", fake_run)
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


def test_serve_drains_on_a_stop_signal(captured, monkeypatch):
    """Without --reload, serve runs the server that drains on SIGTERM, with
    the deadline from [api].signal_drain_seconds (plan fix 6)."""
    monkeypatch.setenv("STONKS_SIGNAL_DRAIN_SECONDS", "120")
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 0, result.output
    _, kwargs = captured[0]
    assert kwargs["drain_seconds"] == 120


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


def test_serve_reports_a_failed_start(captured, monkeypatch):
    """uvicorn.run exits 3 when the server never started; serve keeps that."""
    from stonks.api.draining_server import DrainingServer

    monkeypatch.setattr(DrainingServer, "run", lambda self, sockets=None: None)
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 3
