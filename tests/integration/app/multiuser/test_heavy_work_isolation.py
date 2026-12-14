"""One person's heavy work never delays another person's kill switch,
ticket approval or tick by more than a second (REQ-QUAL-RES-14,
REQ-LAB-PAR-6, REQ-OPS-SCHED-20).

Heavy jobs fill every worker of the general pool and hold the lake write
lane; the safety actions still answer at once."""

from __future__ import annotations

import threading
import time

import pytest

from tests.integration.app.multiuser.test_tickets_api import _book_with_tickets
from tests.integration.app.stepup import allow_step_up

LIMIT_SECONDS = 1.0


@pytest.fixture
def warm(client, people):
    """Ada uses both routes while nothing runs. The first call of a route
    pays its one-time setup, which is the same with and without heavy work."""
    ada = people["ada"]["headers"]
    r = client.post("/api/halts/kill", json={"scope": "user", "reason": "warm"}, headers=ada)
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/tickets/approve", json={"ticket_ids": ["none"], "reason": "checked"}, headers=ada
    )
    assert r.status_code < 500, r.text


@pytest.fixture
def busy(app, people, warm):
    """Bob's lab jobs fill the general pool and a lake writer holds its lane."""
    runner = app.state.services.runner
    hold = threading.Event()
    runner.register("heavy_lab", lambda p, c: hold.wait(30), cancellable=True, restart="wait")
    runner.register("heavy_write", lambda p, c: hold.wait(30), lock="lake_write", restart="wait")
    bob = people["bob"]["id"]
    jobs = [runner.submit("heavy_lab", {}, owner_id=bob) for _ in range(4)]
    jobs.append(runner.submit("heavy_write", {}, owner_id=bob))
    end = time.monotonic() + 5
    while time.monotonic() < end:
        running = [runner.store.get(j.id).status for j in jobs].count("running")
        if running >= 2:
            break
        time.sleep(0.01)
    yield runner
    hold.set()


def _timed(fn):
    began = time.monotonic()
    out = fn()
    return out, time.monotonic() - began


def test_the_kill_switch_answers_at_once_while_heavy_work_runs(client, people, busy):
    alice = people["alice"]["headers"]
    r, took = _timed(
        lambda: client.post(
            "/api/halts/kill", json={"scope": "user", "reason": "stop"}, headers=alice
        )
    )
    assert r.status_code == 201, r.text
    assert took < LIMIT_SECONDS


def test_a_ticket_approval_answers_at_once_while_heavy_work_runs(
    app, client, settings, people, busy
):
    _, ids = _book_with_tickets(settings, people["alice"])
    allow_step_up(app)
    r, took = _timed(
        lambda: client.post(
            "/api/tickets/approve",
            json={"ticket_ids": ids, "reason": "checked"},
            headers=people["alice"]["headers"],
        )
    )
    assert r.status_code == 200, r.text
    assert took < LIMIT_SECONDS


def test_a_tick_starts_at_once_while_heavy_work_runs(busy, people):
    started = threading.Event()
    busy.register("tick_probe", lambda p, c: started.set(), lock="tick", restart="wait")
    began = time.monotonic()
    busy.submit("tick_probe", {}, owner_id=people["alice"]["id"])
    assert started.wait(LIMIT_SECONDS)
    assert time.monotonic() - began < LIMIT_SECONDS
