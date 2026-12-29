"""Protective stops that fill while Stonks is off (REQ-EXEC-DOWN-5): the
next start books the fill to the strategy that held the position before it
decides anything, however long the PC was off. A stop whose outcome nobody
can see holds the book until the broker's record or a person says it."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

import tests.integration.test_protective_stops_ibkr as ib
import tests.integration.test_tick_protective_stops as ticks
from stonks.core.clock import FakeClock
from stonks.execution.drift import BrokerStatement, StatementExecution
from stonks.execution.order_state import current_state
from stonks.execution.reconcile import startup_reconcile
from stonks.production.live.lost_stops import SettleError, lost_stops, settle_stop
from stonks.production.live.trades import closed_trades
from stonks.production.ownership import owned_positions

PF, ENTRY = ib.PF, ib.ENTRY
STOP = f"{ENTRY}:stop"
LATER = ib.NOW + timedelta(days=4)
world = ib.world
tick_world = ticks.world
_clean_fakes = ticks._clean_fakes


def _statement(ref, *, quantity=-10.0, cash=1795.0, account="", day=None) -> BrokerStatement:
    trade = StatementExecution(
        exec_id="flex-1", quantity=quantity, symbol="AAPL", order_ref=ref,
        trade_date=day or (ib.NOW + timedelta(days=1)).date(), cash=cash, commission=1.0,
        commission_currency="USD", currency="USD",
    )  # fmt: skip
    return BrokerStatement(account, None, None, executions=(trade,))


def _off_for_days(world):
    """The stop fills on a day Stonks is off and IBKR forgets the session."""
    state, gw, broker = world
    ib.enter(state, gw, broker)
    ib.sync(state, broker, {"AAPL.US": 10.0})
    gw.trigger_stop(broker.broker_ref(STOP), 179.5)
    gw.new_day()
    return state, broker


def _start(state, broker):
    return startup_reconcile(broker, state, portfolio_id=PF, clock=FakeClock(LATER))


def test_the_statement_books_a_stop_fill_the_session_forgot(world):
    state, broker = _off_for_days(world)
    broker.statement_reader = lambda: [_statement(broker.broker_ref(STOP))]
    assert _start(state, broker).ok
    assert current_state(state, STOP) == "filled"
    [fill] = state.sql("SELECT * FROM fills WHERE order_client_id = ?", [STOP])
    assert (fill["ticker"], fill["quantity"], fill["fee"]) == ("AAPL.US", 10.0, 1.0)
    assert fill["price"] == pytest.approx(179.5)
    [trade] = closed_trades(state, PF, (ib.NOW + timedelta(days=1)).date())
    assert (trade.strategy_id, trade.stop) == ("s1", True)
    assert owned_positions(state, PF, None, on=ib.AS_OF) == {}
    # the next start books nothing twice
    assert _start(state, broker).ok
    assert len(state.sql("SELECT 1 FROM fills WHERE order_client_id = ?", [STOP])) == 1


def test_another_accounts_statement_is_not_ours(world):
    state, broker = _off_for_days(world)
    broker.statement_reader = lambda: [_statement(broker.broker_ref(STOP), account="DU999")]
    assert _start(state, broker).unresolved == (STOP,)


@pytest.mark.parametrize("broken", [False, True])
def test_a_stop_nobody_can_account_for_holds_the_book(world, broken):
    state, broker = _off_for_days(world)

    def fail():
        raise RuntimeError("Flex is busy")

    broker.statement_reader = fail if broken else None
    start = _start(state, broker)
    assert not start.ok and start.unresolved == (STOP,)
    assert owned_positions(state, PF, None, on=ib.AS_OF) == {"AAPL.US": 10.0}


def test_a_lost_stop_of_a_closed_position_holds_nothing(world):
    state, gw, broker = world
    _off_for_days(world)
    ib.enter(state, gw, broker, client_id="x1", side="sell", price=181.0, effect="close")
    assert owned_positions(state, PF, None, on=ib.AS_OF) == {}
    assert lost_stops(state, PF, [STOP]) == ()


def test_a_stop_attached_by_hand_never_holds_the_book(world):
    state, broker = _off_for_days(world)
    state.execute("UPDATE orders SET origin = 'manual' WHERE client_id = ?", [STOP])
    assert lost_stops(state, PF, [STOP]) == ()


def test_a_person_books_what_the_broker_app_shows(world):
    state, broker = _off_for_days(world)
    done = settle_stop(state, STOP, actor="cli", reason="seen in the app", price=179.0,
                       filled_at=LATER - timedelta(days=2), clock=FakeClock(LATER))  # fmt: skip
    assert done["outcome"] == "filled" and done["quantity"] == 10.0
    assert current_state(state, STOP) == "filled"
    assert _start(state, broker).ok and owned_positions(state, PF, None, on=ib.AS_OF) == {}
    [audit] = state.sql("SELECT * FROM audit_log WHERE action = 'live.stop_settled'")
    assert (audit["portfolio_id"], audit["target_id"]) == (PF, STOP)


def test_a_person_says_it_ended_without_a_fill(world):
    state, broker = _off_for_days(world)
    settle_stop(state, STOP, actor="cli", reason="cancelled there")
    assert current_state(state, STOP) == "cancelled"
    assert _start(state, broker).ok
    assert owned_positions(state, PF, None, on=ib.AS_OF) == {"AAPL.US": 10.0}


def test_settling_refuses_what_makes_no_sense(world):
    state, _ = _off_for_days(world)
    at = LATER - timedelta(days=1)
    clock = FakeClock(LATER)
    for client_id, kw in [
        ("nope", {}),
        (ENTRY, {}),  # not a stop
        (STOP, {"price": -1.0, "filled_at": at}),
        (STOP, {"price": 1.0}),  # no day
        (STOP, {"price": 1.0, "filled_at": LATER + timedelta(days=1)}),
        (STOP, {"reason": " "}),
    ]:
        with pytest.raises(SettleError):
            settle_stop(state, client_id, actor="cli", clock=clock, **{"reason": "r", **kw})
    settle_stop(state, STOP, actor="cli", reason="r", clock=clock)
    with pytest.raises(SettleError, match="already ended"):
        settle_stop(state, STOP, actor="cli", reason="r", clock=clock)


def test_a_stop_filled_with_no_execution_needs_its_price(world):
    state, _ = _off_for_days(world)
    state.execute("UPDATE orders SET state = 'filled', status = 'filled' WHERE client_id = ?",
                  [STOP])  # fmt: skip
    assert lost_stops(state, PF) == (STOP,)
    with pytest.raises(SettleError, match="filled"):
        settle_stop(state, STOP, actor="cli", reason="r")
    settle_stop(state, STOP, actor="cli", reason="r", price=179.0, filled_at=ib.NOW,
                clock=FakeClock(LATER))  # fmt: skip
    assert lost_stops(state, PF) == ()


def test_the_daily_run_sends_nothing_while_a_stop_is_lost(tick_world, monkeypatch):
    w = tick_world
    ticks.tick(w, ticks.DAY1)
    [stop] = ticks.stops(w, w.live)
    from stonks.execution import reconcile

    found = reconcile.reconcile_orders

    def forgets(broker, state, **kw):
        out = found(broker, state, **kw)
        if kw["portfolio_id"] != w.live:
            return out
        return replace(out, unknown_orders=(*out.unknown_orders, stop["client_id"]))

    monkeypatch.setattr(reconcile, "reconcile_orders", forgets)
    before = len(w.orders(w.live))
    ticks.tick(w, ticks.DAY2)
    assert len(w.orders(w.live)) == before
    assert current_state(w.state, stop["client_id"]) == "accepted"


def test_the_engine_router_stays_closed_while_a_stop_is_lost(world):
    from stonks.engine.router import IntradayRouter
    from stonks.execution.order_state import ReconciliationPendingError

    state, broker = _off_for_days(world)
    router = IntradayRouter.__new__(IntradayRouter)
    router.broker, router.state, router.portfolio_id = broker, state, PF
    router.clock = FakeClock(LATER)
    router.ready = False
    with pytest.raises(ReconciliationPendingError):
        router.start()
    assert router.ready is False
