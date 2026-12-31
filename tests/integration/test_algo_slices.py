"""Execution algos through the live ticket path (roadmap 23.16).

A portfolio's algo setting rides on its tickets. At a broker without the
algo (the fake trading provider), a TWAP ticket becomes a parent whose
child slices the ``algo_slices`` job sends inside the window, through
halts, reconciliation and the ticket's outcome."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

import tests.integration.test_tick_modes as modes
from stonks.core.clock import FakeClock
from stonks.execution.algos.settings import set_setting
from stonks.production.algo_slices import get_parent, open_parent_count, work_parents
from stonks.production.halts import trip_halt
from stonks.production.tca import load_order_tca, summarize
from stonks.production.tickets import decide_tickets, list_tickets, sync_submitted
from tests.integration.test_tick_tickets import DAY1, IN_WINDOW, OPEN, _approve, _submit, _tick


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


def _open_broker(world):
    from stonks.accounts import PortfolioRepository, Scope

    def open_broker(portfolio_id: str):
        return world.traders(PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id))

    return open_broker


def _ticket_with(world, algo: str, params: dict) -> object:
    set_setting(world.state, world.live, algo, params, actor="user:bob", now=IN_WINDOW)
    _approve(world)
    _tick(world, DAY1)
    [ticket] = list_tickets(world.state, portfolio_ids=[world.live])
    decide_tickets(world.state, [ticket.id], approve=True, actor="user:bob", now=IN_WINDOW)
    return ticket


def _work(world, when: datetime):
    return work_parents(world.state, _open_broker(world), clock=FakeClock(when))


def test_a_twap_ticket_is_sent_as_child_slices_in_its_window(world):
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 3})
    assert ticket.order.algo == {
        "name": "twap",
        "params": {"start_minutes": 0, "end_minutes": 60, "slices": 3},
    }
    assert ticket.preview["algo"]["name"] == "twap"

    done = _submit(world, IN_WINDOW)
    assert done.sent == 1
    assert world.book.orders == {}  # the parent never reaches the broker
    parent = get_parent(world.state, ticket.client_id)
    assert (parent.algo, parent.state, len(parent.slices)) == ("twap", "accepted", 3)
    assert parent.window_start == OPEN
    assert open_parent_count(world.state) == 1

    assert _work(world, OPEN - timedelta(minutes=5)).sent == 0  # not yet due
    first = _work(world, OPEN + timedelta(minutes=1))
    assert first.sent == 1
    assert list(world.book.orders) == [f"{ticket.client_id}.s01"]
    assert get_parent(world.state, ticket.client_id).state == "partially_filled"

    _work(world, OPEN + timedelta(minutes=21))
    _work(world, OPEN + timedelta(minutes=41))
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "filled"
    assert parent.filled == pytest.approx(parent.quantity)
    assert [s["status"] for s in parent.slices] == ["sent", "sent", "sent"]

    child = world.state.sql(
        "SELECT exec_algo, parent_client_id, time_in_force FROM orders WHERE client_id = ?",
        [f"{ticket.client_id}.s02"],
    )[0]
    assert tuple(child) == ("twap", ticket.client_id, "day")

    assert sync_submitted(world.state, now=OPEN + timedelta(minutes=42)) == 1
    [after] = list_tickets(world.state, portfolio_ids=[world.live])
    assert after.status == "filled"
    assert open_parent_count(world.state) == 0

    # TCA measures each algo
    rows = load_order_tca(world.state, world.live)
    [group] = [g for g in summarize(rows, "algo") if g.key == "twap"]
    assert group.orders == 3


def test_a_rerun_of_the_submit_does_not_start_the_parent_twice(world):
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    again = _submit(world, IN_WINDOW + timedelta(minutes=1))
    assert again.sent == 0
    rows = world.state.sql(
        "SELECT COUNT(*) FROM algo_parents WHERE client_id = ?", [ticket.client_id]
    )
    assert rows[0][0] == 1


def test_a_breaker_halt_stops_the_parent_and_holds_its_slices(world):
    """REQ-EXEC-ALGO-3 and REQ-EXEC-ALGO-10: a halt of new orders sends no
    slice, and stops the parent with what it filled and what it did not."""
    ticket = _ticket_with(world, "vwap", {"end_minutes": 30, "slices": 2})
    _submit(world, IN_WINDOW)
    trip_halt(world.state, "drawdown", reason="drill", actor="t", portfolio_id=world.live,
              halt="all", on=OPEN.date())  # fmt: skip
    held = _work(world, OPEN + timedelta(minutes=20))
    assert (held.sent, held.portfolios[0].held) == (0, 2)
    assert world.book.orders == {}

    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "cancelled"
    assert parent.state_reason is not None and parent.state_reason.startswith("stopped by halt")
    assert (parent.filled, parent.unfilled) == (0.0, parent.quantity)
    assert [s["status"] for s in parent.slices] == ["skipped", "skipped"]
    assert open_parent_count(world.state) == 0
    # the window end finds nothing left to skip
    assert _work(world, OPEN + timedelta(minutes=31)).portfolios == ()
    sync_submitted(world.state, now=OPEN + timedelta(minutes=32))
    [after] = list_tickets(world.state, portfolio_ids=[world.live])
    assert after.status == "cancelled"


def test_a_kill_switch_mid_parent_stops_the_rest_and_keeps_the_fills(world):
    """REQ-EXEC-ALGO-10: one slice filled before the kill switch, the rest
    is stopped and the parent shows filled and unfilled."""
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 3})
    _submit(world, IN_WINDOW)
    assert _work(world, OPEN + timedelta(minutes=1)).sent == 1
    trip_halt(world.state, "kill", reason="stop", actor="t", portfolio_id=world.live,
              halt="all", on=OPEN.date())  # fmt: skip
    run = _work(world, OPEN + timedelta(minutes=2))
    assert (run.sent, run.portfolios[0].held) == (0, 2)
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "cancelled"
    assert parent.state_reason is not None and parent.state_reason.startswith("stopped by halt")
    first = parent.slices[0]["quantity"]
    assert parent.filled == pytest.approx(first)
    assert parent.unfilled == pytest.approx(parent.quantity - first)
    assert [s["status"] for s in parent.slices] == ["sent", "skipped", "skipped"]
    assert list(world.book.orders) == [f"{ticket.client_id}.s01"]


def test_a_kill_switch_cancels_a_working_child(world, monkeypatch):
    """REQ-EXEC-ALGO-10: a child still working at the broker is cancelled."""
    from stonks.execution.brokers.base import BrokerOrderState

    def rest(self, order):  # every child rests at the broker, unfilled
        self._book.resting[order.client_id] = (self._account_id, order)
        self._book.orders[order.client_id] = BrokerOrderState(
            client_id=order.client_id, broker_order_id="r1", ticker=order.ticker,
            side=order.side, status="pending", quantity=order.quantity,
            filled_quantity=0.0, avg_fill_price=None, state="accepted",
        )  # fmt: skip

    monkeypatch.setattr(modes.fake.FakeTrader, "place_order", rest)
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    assert _work(world, OPEN + timedelta(minutes=1)).sent == 1
    child = f"{ticket.client_id}.s01"
    assert world.book.orders[child].status == "pending"
    trip_halt(world.state, "kill", reason="stop", actor="t", portfolio_id=world.live,
              halt="all", on=OPEN.date())  # fmt: skip
    _work(world, OPEN + timedelta(minutes=2))
    assert world.book.orders[child].status == "cancelled"
    assert child not in world.book.resting
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "cancelled" and parent.filled == 0.0
    assert parent.slices[0]["order_state"] == "cancelled"


def test_the_next_slice_waits_while_an_earlier_one_has_no_answer(world):
    """REQ-LEAD-BRK-4: a slice with no answer may or may not be at the
    broker, so no other slice of that share goes out until it is settled."""
    from stonks.execution.order_state import current_state

    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 3})
    _submit(world, IN_WINDOW)
    world.book.fail_orders = TimeoutError("read timeout")
    # the job was down: the first two slices are due in the same pass
    run = _work(world, OPEN + timedelta(minutes=21))
    children = [f"{ticket.client_id}.s0{n}" for n in (1, 2, 3)]
    assert current_state(world.state, children[0]) == "unknown"
    assert current_state(world.state, children[1]) is None
    assert run.portfolios[0].held == 1
    world.book.fail_orders = None

    # the broker never had the first one: the next pass proves it and goes on
    run = _work(world, OPEN + timedelta(minutes=22))
    assert current_state(world.state, children[0]) == "rejected"
    assert run.sent == 1 and list(world.book.orders) == [children[1]]


def test_a_buys_halt_stops_a_buying_parent(world):
    """REQ-EXEC-ALGO-3: a halt of buys stops parents that open or grow."""
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    trip_halt(world.state, "kill", reason="exit", actor="t", portfolio_id=world.live,
              halt="buys", on=OPEN.date())  # fmt: skip
    _work(world, OPEN + timedelta(minutes=1))
    parent = get_parent(world.state, ticket.client_id)
    assert parent.side == "buy" and parent.state == "cancelled"


def test_an_adaptive_ticket_goes_out_plain_at_a_broker_without_it(world):
    ticket = _ticket_with(world, "adaptive", {"priority": "patient"})
    done = _submit(world, IN_WINDOW)
    assert done.sent == 1
    assert list(world.book.orders) == [ticket.client_id]
    row = world.state.sql("SELECT exec_algo FROM orders WHERE client_id = ?", [ticket.client_id])
    assert row[0]["exec_algo"] is None


def test_a_strategy_setting_wins_over_the_portfolio_setting(world):
    set_setting(world.state, world.live, "adaptive", {}, actor="t", now=IN_WINDOW)
    set_setting(world.state, world.live, "twap", {"slices": 2}, strategy_id="bh_up", actor="t",
                now=IN_WINDOW)  # fmt: skip
    _approve(world)
    _tick(world, DAY1)
    [ticket] = list_tickets(world.state, portfolio_ids=[world.live])
    assert ticket.order.algo["name"] == "twap"  # type: ignore[index]


def test_no_setting_keeps_plain_orders(world):
    _approve(world)
    _tick(world, DAY1)
    [ticket] = list_tickets(world.state, portfolio_ids=[world.live])
    assert ticket.order.algo is None
    assert "algo" not in ticket.preview


def test_an_empty_window_fails_the_ticket(world):
    _ticket_with(world, "twap", {"start_minutes": 1000})
    done = _submit(world, IN_WINDOW)
    assert done.failed == 1
    [after] = list_tickets(world.state, portfolio_ids=[world.live])
    assert after.status == "failed" and "empty" in (after.status_reason or "")


def test_work_parents_reports_a_broker_it_cannot_open(world):
    _ticket_with(world, "twap", {"slices": 2})
    _submit(world, IN_WINDOW)

    def broken(_pid):
        raise RuntimeError("gateway down")

    result = work_parents(world.state, broken, clock=FakeClock(OPEN + timedelta(minutes=5)))
    assert result.errors == 1 and result.detail()["errors"] == [
        f"{world.live}: RuntimeError: gateway down"
    ]


def test_nothing_to_work_is_a_no_op(world):
    assert work_parents(world.state, _open_broker(world),
                        clock=FakeClock(datetime(2026, 3, 18, tzinfo=UTC))).portfolios == ()  # fmt: skip


# ---- a strategy stop or a paused follow (PORT5) ------------------------------------


def _stop_bh_up(world, strategy_id: str = "bh_up"):
    from stonks.production.strategy_stops import stop_strategy

    stop_strategy(world.state, portfolio_id=world.live, strategy_id=strategy_id,
                  user_id=world.bob.user_id, actor="user:bob", reason="done")  # fmt: skip


def test_a_strategy_stop_stops_its_opening_parent(world):
    """REQ-PORT-HALT-23: a strategy stopped in the portfolio sends no more
    opening slices, and its parent ends with what it filled."""
    ticket = _ticket_with(world, "vwap", {"end_minutes": 60, "slices": 3})
    _submit(world, IN_WINDOW)
    assert _work(world, OPEN + timedelta(minutes=1)).sent == 1
    _stop_bh_up(world)
    run = _work(world, OPEN + timedelta(minutes=30))
    assert (run.sent, run.portfolios[0].held) == (0, 2)
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "cancelled"
    assert parent.state_reason is not None
    assert parent.state_reason.startswith("stopped by strategy stop")
    assert [s["status"] for s in parent.slices] == ["sent", "skipped", "skipped"]
    assert list(world.book.orders) == [f"{ticket.client_id}.s01"]


def test_a_stop_of_another_strategy_leaves_the_parent(world):
    _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    _stop_bh_up(world, "bh_down")
    assert _work(world, OPEN + timedelta(minutes=1)).sent == 1


def _exiting_parent(world):
    """A parent of ``bh_up`` that closes, started by the submit job."""
    from dataclasses import replace

    from stonks.production.algo_slices import parent_order
    from stonks.production.tickets import order_to_json

    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    exit_ = replace(parent_order(world.state, ticket.client_id), side="sell",
                    position_effect="close")  # fmt: skip
    world.state.execute(
        "UPDATE algo_parents SET side = 'sell', order_json = ? WHERE client_id = ?",
        [order_to_json(exit_), ticket.client_id],
    )
    return ticket


def test_a_strategy_stop_keeps_an_exiting_parent(world):
    """A strategy stop keeps its exits: a parent that closes goes on."""
    ticket = _exiting_parent(world)
    _stop_bh_up(world)
    _work(world, OPEN + timedelta(minutes=1))
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state_reason is None
    assert parent.slices[0]["status"] == "sent"


#: What stops a follow from trading after the submit: the submit job reads
#: the same states (REQ-EXEC-TKT-6).
FOLLOW_ENDS = {
    "paused": "UPDATE subscriptions SET paused_reason = 'broker_error' WHERE id = ?",
    "turned off": "UPDATE subscriptions SET enabled = 0 WHERE id = ?",
    "back on paper": "UPDATE subscriptions SET mode = 'paper' WHERE id = ?",
}


@pytest.mark.parametrize("change", FOLLOW_ENDS.values(), ids=FOLLOW_ENDS.keys())
def test_a_follow_that_stopped_trading_stops_its_opening_parent(world, change):
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    world.state.execute(change, [world.bob_auto])
    run = _work(world, OPEN + timedelta(minutes=1))
    assert (run.sent, run.portfolios[0].held) == (0, 2)
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state == "cancelled"
    assert parent.state_reason is not None
    assert parent.state_reason.startswith("stopped: strategy not trading here")
    assert world.book.orders == {}


@pytest.mark.parametrize("change", FOLLOW_ENDS.values(), ids=FOLLOW_ENDS.keys())
def test_a_follow_that_stopped_trading_keeps_its_exiting_parent(world, change):
    """As at submit, the exits of a paused or retired strategy go on (P28):
    retiring one mid-window never leaves its position half sold."""
    ticket = _exiting_parent(world)
    world.state.execute(change, [world.bob_auto])
    _work(world, OPEN + timedelta(minutes=1))
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state_reason is None
    assert [s["status"] for s in parent.slices] == ["sent", "planned"]


def _pause_the_book(world) -> None:
    from stonks.accounts import PortfolioRepository, Scope

    PortfolioRepository(world.state).set_status(
        Scope.service("t"), world.live, "paused", reason="away for a week"
    )


def test_a_paused_portfolio_cancels_its_opening_parent(world):
    """REQ-ACCT-PF-5: the pause also pauses the follow, so a buy in parts ends."""
    ticket = _ticket_with(world, "twap", {"end_minutes": 60, "slices": 2})
    _submit(world, IN_WINDOW)
    _pause_the_book(world)
    assert _work(world, OPEN + timedelta(minutes=1)).sent == 0
    assert get_parent(world.state, ticket.client_id).state == "cancelled"
    assert world.book.orders == {}


def test_a_paused_portfolio_holds_its_exiting_parent(world):
    """REQ-ACCT-PF-5: an exit in parts waits, and goes on after a resume."""
    ticket = _exiting_parent(world)
    _pause_the_book(world)
    run = _work(world, OPEN + timedelta(minutes=1))
    assert (run.sent, run.portfolios[0].held) == (0, 1)
    parent = get_parent(world.state, ticket.client_id)
    assert parent.state_reason is None
    assert [s["status"] for s in parent.slices] == ["planned", "planned"]
