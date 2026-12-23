"""A stop signal drains the real app (REQ-OPS-DEP-32, plan fix 6): the app
registers its drain port at start, and a signal drain runs Prepare for
restart with origin ``signal`` and leaves through the drain's exit."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.api.app import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.app.signal_drain import SignalDrain, app_drain_port, get_drain_port, set_drain_port
from stonks.store.state import SqliteState
from tests.integration.app.conftest import FakeDataSource

WAIT = 30.0

pytestmark = pytest.mark.usefixtures("no_trading_due")


def _fresh(settings) -> Services:
    source = FakeDataSource()
    svc = Services.create(AppContext(settings, source_factory=lambda: source))
    svc.start()
    return svc


def test_a_stop_signal_drains_the_app_and_leaves_through_the_drain_exit(settings, seeded):
    svc = _fresh(settings)
    exits: list[str] = []
    svc.drain.exit_hook = lambda: exits.append("hook")
    try:
        port = app_drain_port(svc)
        SignalDrain(lambda: port, deadline_s=WAIT, poll_s=0.05).run(
            lambda: exits.append("request_exit")
        )
        status = svc.drain.status()
        assert status is not None
        assert status.origin == "signal"
        # Exiting, with the manifest saved: the next start resumes the rest.
        assert status.state == "exiting"
        assert exits == ["hook", "request_exit"]
    finally:
        svc.shutdown()


def test_a_stop_signal_waits_while_a_tick_runs(settings, seeded):
    svc = _fresh(settings)
    try:
        with SqliteState(settings.state.path) as state:
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, created_at,"
                " started_at, executor) VALUES ('job_tick1', 'tick', '{}', 'running',"
                " '2026-12-06T10:00:00+00:00', '2026-12-06T10:00:00+00:00', 'worker')"
            )
        port = app_drain_port(svc)
        assert port.begin(deadline_s=60) == "refused"
        with SqliteState(settings.state.path) as state:
            state.execute("UPDATE jobs SET status='succeeded' WHERE id='job_tick1'")
        assert port.begin(deadline_s=60) == "draining"
        status = svc.drain.status()
        assert status is not None and status.origin == "signal"
    finally:
        svc.shutdown()


@pytest.fixture
def no_port():
    set_drain_port(None)
    yield
    set_drain_port(None)


def test_the_app_registers_its_drain_port_while_it_serves(settings, seeded, no_port):
    source = FakeDataSource()
    svc = Services.create(AppContext(settings, source_factory=lambda: source))
    app = create_app(settings, services=svc)
    assert get_drain_port() is None
    with TestClient(app):
        port = get_drain_port()
        assert port is not None
        assert port.state() == "lifted"  # no drain holds work
    assert get_drain_port() is None
