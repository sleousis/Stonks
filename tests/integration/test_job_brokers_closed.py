"""The ``live_submit``, ``algo_slices`` and ``live_stops`` jobs close every
broker they open, on every path. A broker left open keeps its gateway
session (an IBKR client id, a socket and a reader thread), so the next run
of the same job could be refused or leak one more connection."""

from __future__ import annotations

from datetime import timedelta

import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import PortfolioRepository, Scope
from stonks.core.clock import FakeClock
from stonks.production.algo_slices import work_parents
from stonks.production.halts import trip_halt
from stonks.production.live.stops import live_books_of, sync_live_books
from stonks.production.submit import submit_tickets
from stonks.production.tick import load_tick_plan
from tests.integration.test_algo_slices import _ticket_with
from tests.integration.test_live_stops_job import SETTINGS_ON, _tick_without_stops
from tests.integration.test_submit_edges import NoLookup
from tests.integration.test_submit_gate import NO_BAND, WINDOWED
from tests.integration.test_tick_tickets import DAY1, DAY2, IN_WINDOW, OPEN, _submit, _tick


@pytest.fixture(autouse=True)
def _clean_fakes():
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    yield
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


@pytest.fixture
def world(tmp_path, lake_trending):
    w = modes.World(tmp_path, lake_trending)
    yield w
    w.state.close()


class Opener:
    """Opens the world's trader for a portfolio and counts the closes."""

    def __init__(self, world, wrap=lambda t: t) -> None:
        self.world, self.wrap = world, wrap
        self.opened = 0
        self.closed = 0

    def __call__(self, portfolio_id: str):
        account = PortfolioRepository(self.world.state).get(Scope.service("t"), portfolio_id)
        broker = self.wrap(self.world.traders(account))
        self.opened += 1

        def close() -> None:
            self.closed += 1

        broker.close = close
        return broker


def test_live_submit_closes_the_broker_after_sending(world):
    _tick(world, DAY1, WINDOWED)
    opener = Opener(world)
    result = submit_tickets(world.state, opener, clock=FakeClock(IN_WINDOW), risk=NO_BAND)
    assert result.sent == 1
    assert (opener.opened, opener.closed) == (1, 1)


def test_live_submit_closes_a_broker_it_cannot_use(world):
    _tick(world, DAY1, WINDOWED)
    opener = Opener(world, NoLookup)
    result = submit_tickets(world.state, opener, clock=FakeClock(IN_WINDOW), risk=NO_BAND)
    assert result.portfolios[0].status == "error"
    assert (opener.opened, opener.closed) == (1, 1)


def test_live_submit_closes_the_broker_when_a_pass_fails(world, monkeypatch):
    _tick(world, DAY1, WINDOWED)

    def broken(*_a, **_k):
        raise RuntimeError("ledger unreadable")

    monkeypatch.setattr("stonks.production.submit.active_halts", broken)
    opener = Opener(world)
    with pytest.raises(RuntimeError):
        submit_tickets(world.state, opener, clock=FakeClock(IN_WINDOW), risk=NO_BAND)
    assert (opener.opened, opener.closed) == (1, 1)


def test_algo_slices_closes_the_broker_after_each_pass(world):
    _ticket_with(world, "twap", {"end_minutes": 60, "slices": 3})
    _submit(world, IN_WINDOW)
    opener = Opener(world)
    first = work_parents(world.state, opener, clock=FakeClock(OPEN + timedelta(minutes=1)))
    assert first.sent == 1
    work_parents(world.state, opener, clock=FakeClock(OPEN + timedelta(minutes=21)))
    assert (opener.opened, opener.closed) == (2, 2)


def test_algo_slices_closes_the_broker_when_a_pass_fails(world, monkeypatch):
    _ticket_with(world, "twap", {"end_minutes": 60, "slices": 3})
    _submit(world, IN_WINDOW)

    def broken(*_a, **_k):
        raise RuntimeError("ledger unreadable")

    monkeypatch.setattr("stonks.production.algo_slices._halted", broken)
    opener = Opener(world)
    with pytest.raises(RuntimeError):
        work_parents(world.state, opener, clock=FakeClock(OPEN + timedelta(minutes=1)))
    assert (opener.opened, opener.closed) == (1, 1)


def _sync(world, opener):
    plan = load_tick_plan(world.state, SETTINGS_ON, traders=world.traders, dry_run=True)
    books = live_books_of(plan, SETTINGS_ON)
    return sync_live_books(world.state, world.lake, books, opener, as_of=DAY2)


def test_live_stops_closes_the_broker_after_the_sync(world):
    _tick_without_stops(world)
    opener = Opener(world)
    assert _sync(world, opener)[world.live]["placed"] == 1
    assert (opener.opened, opener.closed) == (1, 1)


def test_live_stops_closes_the_broker_when_a_halt_pauses_it(world):
    _tick_without_stops(world)
    trip_halt(world.state, "kill", reason="drill", actor="t", portfolio_id=world.live,
              halt="all", on=DAY1)  # fmt: skip
    opener = Opener(world)
    assert _sync(world, opener)[world.live] == {"paused": "a halt holds new orders"}
    assert (opener.opened, opener.closed) == (1, 1)


def test_live_stops_closes_a_broker_that_cannot_look_orders_up(world):
    _tick_without_stops(world)
    opener = Opener(world, NoLookup)
    assert "error" in _sync(world, opener)[world.live]
    assert (opener.opened, opener.closed) == (1, 1)
