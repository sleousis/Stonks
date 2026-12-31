"""A paused market at send time (REQ-LEAD-COIN-10): the ticket waits with
the reason on it, goes out in the same window once the market opens, and
expires with that reason otherwise."""

from __future__ import annotations

from datetime import timedelta

import pytest

import tests.integration.test_tick_modes as modes
from stonks.core.clock import FakeClock
from stonks.execution.brokers.base import MarketPausedError, MarketState
from stonks.execution.refusals import SENTENCES
from stonks.production.submit import submit_tickets
from tests.integration.test_job_brokers_closed import Opener
from tests.integration.test_submit_gate import NO_BAND, WINDOWED
from tests.integration.test_tick_tickets import DAY1, IN_WINDOW, OPEN, _tick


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


def submit(world, status, *, at=IN_WINDOW, sent=None, wrap=None):
    def paused(broker):
        broker.market_states = lambda tickers: {t: MarketState(t, status) for t in tickers}
        return wrap(broker) if wrap else broker

    return submit_tickets(
        world.state, Opener(world, paused), clock=FakeClock(at), risk=NO_BAND,
        publish=(sent if sent is not None else []).append,
    )  # fmt: skip


def ticket(world):
    (row,) = world.state.sql("SELECT status, status_reason FROM order_tickets")
    return row["status"], row["status_reason"]


def test_a_held_ticket_says_why_and_goes_out_when_the_market_opens(world):
    _tick(world, DAY1, WINDOWED)
    alerts: list = []
    held = submit(world, "cancel_only", sent=alerts)
    assert (held.sent, held.failed, held.portfolios[0].held) == (0, 0, 1)
    assert ticket(world) == ("approved", SENTENCES["market_paused"])
    assert [e.title for e in alerts] == ["Coin orders held"]
    done = submit(world, "open", at=IN_WINDOW + timedelta(minutes=2))
    assert done.sent == 1
    assert ticket(world) == ("submitted", None)


def test_a_market_that_stays_shut_lets_the_ticket_expire_with_the_reason(world):
    _tick(world, DAY1, WINDOWED)
    submit(world, "maintenance")
    late = submit(world, "maintenance", at=OPEN + timedelta(minutes=1))
    assert late.sent == 0
    assert ticket(world) == ("expired", SENTENCES["market_maintenance"])


def test_a_market_that_closes_between_the_question_and_the_order(world):
    _tick(world, DAY1, WINDOWED)

    def racing(broker):
        def place_order(_order):
            raise MarketPausedError(SENTENCES["market_paused"])

        broker.place_order = place_order
        return broker

    held = submit(world, "open", wrap=racing)
    assert (held.sent, held.failed, held.portfolios[0].held) == (0, 0, 1)
    assert ticket(world) == ("approved", SENTENCES["market_paused"])
    assert submit(world, "open", at=IN_WINDOW + timedelta(minutes=2)).sent == 1
    assert ticket(world)[0] == "submitted"
