"""Option halts and option drift, proven before the first live option
order (owner decision ADV9; REQ-ADV-OPTLIVE-15, REQ-ADV-OPTLIVE-16).

- A global, owner or portfolio halt blocks every option open and the kill
  switch cancels working option orders, while closes still go out.
- Option positions at IBKR are compared with the ledger by the start and
  end of day checks, and a difference opens the broker drift halt like
  stock drift does.

A fake IB Gateway and a real state DB. No network."""

# ruff: noqa: F811 - the fixtures are shared with test_options_live_flow

from __future__ import annotations

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.cancel import cancel_working_orders
from stonks.execution.order_state import current_state
from stonks.production.halts import active_halts, trip_halt
from stonks.production.live.checks import run_check
from stonks.production.live.settings import LiveSettings
from stonks.production.tickets import decide_tickets, list_tickets
from tests.integration.test_options_live_flow import (  # noqa: F401 - fixtures
    AS_OF,
    IN_WINDOW,
    P190,
    PID,
    PUT_190,
    ROLL,
    broker_for,
    gw,
    live_book,
    run,
    submit,
)


def stop_trading(state, *, scope="portfolio", halt="all", kind="kill"):
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [PID])[0][0]
    trip_halt(
        state,
        kind,
        reason="test",
        actor="user:usr_owner",
        scope=scope,
        portfolio_id=PID if scope == "portfolio" else None,
        user_id=owner if scope == "user" else None,
        halt=halt,
        on=AS_OF,
    )


# ---- halts (OPTLIVE-15) -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "kind", "halt"),
    [
        ("portfolio", "kill", "all"),
        ("user", "kill", "all"),
        ("global", "kill", "buys"),
        ("portfolio", "day_loss", "buys"),  # a circuit breaker
        ("portfolio", "operational", "buys"),
    ],
)
def test_a_halt_blocks_an_option_open_but_plans_the_close(live_book, gw, scope, kind, halt):
    gw.set_position(P190, -1)
    stop_trading(live_book, scope=scope, kind=kind, halt=halt)
    [pf] = run(live_book, gw, settings=ROLL).portfolios
    # the roll opens a new short: dropped with the halt as the reason
    assert pf.tickets == 0
    assert "trading is stopped" in next(iter(pf.dropped.values()))
    assert any("cannot roll" in w for w in pf.warnings)


def test_the_expiry_close_is_still_planned_under_a_halt(live_book, gw):
    gw.set_position(P190, -2)
    stop_trading(live_book)
    [pf] = run(live_book, gw).portfolios
    assert pf.tickets == 1
    [ticket] = list_tickets(live_book)
    assert ticket.ticker == PUT_190 and ticket.order.position_effect == "close"


def test_an_approved_option_close_goes_out_under_stop_trading(live_book, gw):
    gw.set_position(P190, -2)
    run(live_book, gw)
    [ticket] = list_tickets(live_book)
    decide_tickets(live_book, [ticket.id], approve=True, actor="user:usr_owner", now=IN_WINDOW)
    stop_trading(live_book)
    result = submit(live_book, gw)
    assert result.sent == 1, result
    contract, request = gw.sent[-1]
    assert contract.con_id == 1003 and request.action == "BUY"


def test_an_approved_roll_is_held_under_stop_trading(live_book, gw):
    gw.set_position(P190, -1)
    run(live_book, gw, settings=ROLL)
    tickets = list_tickets(live_book)
    decide_tickets(
        live_book, [t.id for t in tickets], approve=True, actor="user:usr_owner", now=IN_WINDOW
    )
    stop_trading(live_book)
    result = submit(live_book, gw)
    assert result.sent == 0 and not gw.sent


def test_the_kill_switch_cancels_a_working_option_order(live_book, gw):
    gw.set_position(P190, -2)
    run(live_book, gw)
    [ticket] = list_tickets(live_book)
    decide_tickets(live_book, [ticket.id], approve=True, actor="user:usr_owner", now=IN_WINDOW)
    assert submit(live_book, gw).sent == 1
    assert current_state(live_book, ticket.client_id) in ("submitted", "accepted")
    summary = cancel_working_orders(
        broker_for(live_book, gw), live_book, portfolio_id=PID, now=IN_WINDOW
    )
    assert summary.cancelled == (ticket.client_id,)
    assert current_state(live_book, ticket.client_id) == "cancelled"


# ---- drift (OPTLIVE-16) -------------------------------------------------------------------


def sold_puts(state, qty=2.0):
    """The ledger says Stonks sold ``qty`` October 190 puts."""
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, position_effect) VALUES ('opt1', ?, 'sell', ?, 'limit',"
        " 'filled', '2026-10-01T15:00:00', '2026-10-01T15:00:00', ?, 'open')",
        [PUT_190, qty, PID],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES ('opt1', ?, ?, 2.0, 1.0, '2026-10-01T15:00:00', ?)",
        [PUT_190, qty, PID],
    )


def check(state, gw, kind):
    return run_check(
        state,
        broker_for(state, gw),
        PID,
        kind,
        settings=LiveSettings(),
        clock=FakeClock(IN_WINDOW),
        publish=lambda e: None,
    )


@pytest.mark.parametrize("kind", ["sod", "eod"])
def test_matching_option_positions_are_clean(live_book, gw, kind):
    sold_puts(live_book)
    gw.set_position(P190, -2)
    result = check(live_book, gw, kind)
    assert not [i for i in result.report.items if i.key == PUT_190]


@pytest.mark.parametrize("kind", ["sod", "eod"])
def test_option_drift_opens_the_broker_drift_halt(live_book, gw, kind):
    sold_puts(live_book)
    gw.set_position(P190, -1)  # one short put gone at the broker
    result = check(live_book, gw, kind)
    items = [i for i in result.report.items if i.key == PUT_190]
    assert [(i.kind, i.ours, i.broker, i.material) for i in items] == [
        ("position_qty", -2.0, -1.0, True)
    ]
    assert result.status == "drift" and not result.may_submit
    halts = active_halts(live_book, IN_WINDOW.date(), portfolio_id=PID)
    [halt] = [h for h in halts if h.kind == "broker_drift"]
    assert halt.id == result.report.halt_id
