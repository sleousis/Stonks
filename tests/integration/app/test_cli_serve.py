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

    # `serve` without --reload runs a DrainingServer so a stop signal or a
    # drained exit can stop it; with --reload it calls uvicorn.run. Both are
    # recorded here and neither binds a port.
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
                    "timeout_graceful_shutdown": cfg.timeout_graceful_shutdown,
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


def test_serve_exits_75_after_a_drained_exit(captured, monkeypatch):
    """Prepare for restart: the drain's exit hook stops the server and serve
    returns the restart code, so the launcher starts the app again."""
    from stonks.api.draining_server import DrainingServer
    from stonks.app import drain
    from stonks.autodeploy.contract import RESTART_EXIT_CODE

    def run_then_exit(self, sockets=None):
        self.started = True
        drain._EXIT_HOOK()
        assert self.should_exit is True

    monkeypatch.setattr(DrainingServer, "run", run_then_exit)
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == RESTART_EXIT_CODE
    assert drain._EXIT_HOOK is None


def test_serve_leaves_as_a_stop_after_a_signal_drain(captured, monkeypatch):
    """A drain a stop signal began exits through the same hook, but the
    process leaves as stopped (docker stop), never as a restart."""
    from stonks.api.draining_server import DrainingServer
    from stonks.app import drain

    def run_signal_drain(self, sockets=None):
        self.started = True
        self._drain = object()  # a stop signal began a drain
        drain._EXIT_HOOK()

    monkeypatch.setattr(DrainingServer, "run", run_signal_drain)
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.20", "::"])
def test_serve_refuses_open_reads_off_loopback(captured, monkeypatch, host):
    """Open loopback reads on a server that strangers can reach would let a
    local proxy read everything (REQ-ACCT-SEC-6, REQ-QUAL-SEC-20)."""
    monkeypatch.setenv("STONKS_PROFILE", "dev")
    result = CliRunner().invoke(app, ["serve", "--host", host])
    assert result.exit_code == 2
    assert captured == []
    assert "[api].open_reads_on_loopback" in result.output
    assert "STONKS_PROFILE" in result.output


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2"])
def test_serve_allows_open_reads_on_loopback(captured, monkeypatch, host):
    monkeypatch.setenv("STONKS_PROFILE", "dev")
    result = CliRunner().invoke(app, ["serve", "--host", host])
    assert result.exit_code == 0, result.output
    assert captured[0][1]["host"] == host


def test_serve_binds_anywhere_without_open_reads(captured):
    result = CliRunner().invoke(app, ["serve", "--host", "0.0.0.0"])
    assert result.exit_code == 0, result.output
    assert captured[0][1]["host"] == "0.0.0.0"


def test_serve_forgets_its_port_when_it_stops(captured):
    """The availability probe asks the port of the server that runs, never
    the one of a server that ended in this process."""
    from stonks.config import Settings
    from stonks.slo.probe import api_url

    settings = Settings()
    settings.api.port = 8123
    result = CliRunner().invoke(app, ["serve", "--port", "9124"])
    assert result.exit_code == 0, result.output
    assert api_url(settings, {}) == "http://127.0.0.1:8123"
