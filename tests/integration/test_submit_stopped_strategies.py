"""The submit window and a strategy that stopped after the tick decided
(REQ-EXEC-TKT-6, P28): its opening tickets are held, its exits still go
out. A retired, paused or stopped strategy must never leave a real-money
position that no ticket can close."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.retirement import ask_retirement_choices
from stonks.core.clock import FakeClock
from stonks.plans.store import create_plan, set_status
from stonks.production.halts import trip_halt
from stonks.production.strategy_stops import stop_strategy
from stonks.production.submit import submit_tickets
from stonks.production.tickets import list_tickets
from tests.integration.test_submit_gate import NO_BAND, WINDOWED
from tests.integration.test_tick_tickets import DAY1, IN_WINDOW, _tick
from tests.unit.plan_helpers import plan_terms

DAY2 = modes.DAY2
#: The window before the open after DAY2 (New York summer time).
IN_WINDOW_2 = datetime(2026, 3, 19, 13, 15, tzinfo=UTC)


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


def _submit(world, at):
    def open_broker(portfolio_id: str):
        account = PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id)
        return world.traders(account)

    return submit_tickets(world.state, open_broker, clock=FakeClock(at), risk=NO_BAND)


def _sell_ticket(world):
    """An approved sell ticket of bh_up: bought on DAY1, retired, the DAY2
    tick decides the exit and writes it as a ticket for the next open."""
    _tick(world, DAY1)  # auto, sent at once: UP.US bought
    assert world.book.orders
    world.registry.set_status("bh_up", "retired", actor="t", reason="gone")
    world.state.execute("UPDATE subscriptions SET paused_reason = NULL WHERE id = ?",
                        [world.bob_auto])  # fmt: skip
    _tick(world, DAY2, WINDOWED)
    [sell] = [t for t in list_tickets(world.state, portfolio_ids=[world.live]) if t.side == "sell"]
    assert (sell.ticker, sell.strategy_id, sell.status) == ("UP.US", "bh_up", "approved")
    return sell


def test_the_exit_of_a_retired_strategy_goes_out(world):
    sell = _sell_ticket(world)
    result = _submit(world, IN_WINDOW_2)
    [pf] = result.portfolios
    assert (pf.sent, pf.held) == (1, 0)
    [after] = [t for t in list_tickets(world.state, portfolio_ids=[world.live]) if t.id == sell.id]
    assert after.status in ("submitted", "filled")
    assert sell.client_id in world.book.orders


def test_the_exit_of_a_paused_follow_goes_out(world):
    _sell_ticket(world)
    world.state.execute("UPDATE subscriptions SET paused_reason = 'owner paused' WHERE id = ?",
                        [world.bob_auto])  # fmt: skip
    assert _submit(world, IN_WINDOW_2).sent == 1


@pytest.mark.parametrize(("choice", "sent"), [(None, 1), ("exit", 1), ("keep", 0)])
def test_xa2_the_owners_keep_holds_an_approved_exit(world, choice, sent):
    """The sale was approved before the strategy stopped, so it goes out
    while the question is open. The owner's "keep" is the later word."""
    _sell_ticket(world)
    world.state.execute(
        "UPDATE subscriptions SET paused_reason = 'strategy_not_active: retired' WHERE id = ?",
        [world.bob_auto],
    )
    assert world.live in {c.portfolio_id for c in ask_retirement_choices(world.state, "bh_up")}
    if choice:
        modes._answer(world, world.bob, choice)
    [pf] = _submit(world, IN_WINDOW_2).portfolios
    assert (pf.sent, pf.held) == (sent, 1 - sent)


def test_a_halt_of_new_orders_still_holds_the_exit(world):
    sell = _sell_ticket(world)
    trip_halt(world.state, "kill", reason="drill", actor="t", portfolio_id=world.live,
              halt="all", on=DAY2)  # fmt: skip
    [pf] = _submit(world, IN_WINDOW_2).portfolios
    assert (pf.sent, pf.held) == (0, 1)
    assert sell.client_id not in world.book.orders


def test_the_opening_ticket_of_a_retired_strategy_is_held(world):
    _tick(world, DAY1, WINDOWED)  # one approved buy ticket of bh_up
    world.registry.set_status("bh_up", "retired", actor="t", reason="gone")
    [pf] = _submit(world, IN_WINDOW).portfolios
    assert (pf.sent, pf.held) == (0, 1)
    assert world.book.orders == {}


def test_the_opening_ticket_of_a_strategy_stopped_in_the_portfolio_is_held(world):
    _tick(world, DAY1, WINDOWED)
    stop_strategy(world.state, portfolio_id=world.live, strategy_id="bh_up",
                  user_id=world.bob.user_id, actor="user:bob", reason="enough")  # fmt: skip
    [pf] = _submit(world, IN_WINDOW).portfolios
    assert (pf.sent, pf.held) == (0, 1)
    assert world.book.orders == {}


def test_the_exit_of_a_strategy_stopped_in_the_portfolio_goes_out(world):
    _sell_ticket(world)
    stop_strategy(world.state, portfolio_id=world.live, strategy_id="bh_up",
                  user_id=world.bob.user_id, actor="user:bob", reason="enough")  # fmt: skip
    assert _submit(world, IN_WINDOW_2).sent == 1


@pytest.mark.parametrize(("action", "sent"), [(None, 1), ("pause", 0), ("end", 0)])
def test_the_ticket_of_a_plan_its_owner_paused_or_ended_is_held(world, action, sent):
    """REQ-LEAD-PLAN-7: the order was written while the plan was active, and
    the pause came before the submit window."""
    today = date(2026, 3, 1)
    plan = create_plan(
        world.state,
        owner_id=world.bob.user_id,
        portfolio_id=world.live,
        terms=plan_terms(target={"kind": "strategy", "strategy_id": "bh_up"}),
        actor="user:bob",
        today=today,
    )
    _tick(world, DAY1, WINDOWED)
    [ticket] = list_tickets(world.state, portfolio_ids=[world.live])
    order = json.loads(world.state.sql("SELECT order_json FROM order_tickets")[0]["order_json"])
    order["decision_context"] = {"source": "plan", "plan_id": plan.id}
    order["strategy_id"] = None
    world.state.execute(
        "UPDATE order_tickets SET order_json = ?, strategy_id = NULL WHERE id = ?",
        [json.dumps(order), ticket.id],
    )
    if action:
        set_status(world.state, plan.id, action, actor="user:bob", today=today)
    [pf] = _submit(world, IN_WINDOW).portfolios
    assert (pf.sent, pf.held) == (sent, 1 - sent)
    assert len(world.book.orders) == sent
