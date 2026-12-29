"""One rule carries a price, a fill or an order over the splits since its day."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.types import Order
from stonks.production.share_basis import order_in_new_shares, share_basis
from stonks.store.state import SqliteState

PF = "pf_default"
BOUGHT, EX, LATER = date(2026, 3, 2), date(2026, 3, 5), date(2026, 3, 9)
FOUR = CorporateActions.from_events([Split("A.US", EX, 4.0)])


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


def handled(state, *, ratio=4.0, at="2026-03-05T21:00:00+00:00", portfolio_id=PF):
    state.execute(
        "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
        " quantity_before, quantity_after, cash_delta, applied_at)"
        " VALUES (?, 'A.US', ?, 'split', ?, 0, 0, 0, ?)",
        [portfolio_id, EX.isoformat(), ratio, at],
    )


def test_a_split_counts_from_its_ex_date_to_the_day_asked_for(state):
    basis = share_basis(state, PF, FOUR, on=LATER)
    assert basis.factor("A.US", BOUGHT) == 4.0
    assert basis.factor("A.US", EX) == 1.0  # already in new shares
    assert basis.factor("B.US", BOUGHT) == 1.0
    # one that is only announced has not changed a share yet
    assert share_basis(state, PF, FOUR, on=date(2026, 3, 4)).factor("A.US", BOUGHT) == 1.0


def test_splits_multiply(state):
    twice = CorporateActions.from_events(
        [Split("A.US", EX, 4.0), Split("A.US", date(2026, 3, 6), 0.1)]
    )
    assert share_basis(state, PF, twice, on=LATER).factor("A.US", BOUGHT) == pytest.approx(0.4)


@pytest.mark.parametrize(
    ("status", "updated_at", "factor"),
    [
        ("filled", "2026-03-02T15:00:00+00:00", 4.0),  # done before the run: never rewritten
        ("filled", "2026-03-06T15:00:00+00:00", 1.0),  # was working then, and filled since
        ("pending", "2026-03-05T21:00:00+00:00", 1.0),  # still working: rewritten
        ("partially_filled", "2026-03-02T15:00:00+00:00", 1.0),
    ],
)
def test_an_order_the_daily_run_rewrote_is_not_carried_twice(state, status, updated_at, factor):
    handled(state)
    basis = share_basis(state, PF, FOUR, on=LATER)
    assert basis.order_factor("A.US", BOUGHT, status=status, updated_at=updated_at) == factor


def test_before_the_daily_run_every_order_is_in_old_shares(state):
    basis = share_basis(state, PF, FOUR, on=LATER)
    for status in ("pending", "filled"):
        assert basis.order_factor("A.US", BOUGHT, status=status, updated_at="") == 4.0


def test_without_the_lake_the_splits_the_daily_run_recorded_count(state):
    assert share_basis(state, PF, None, on=LATER).factor("A.US", BOUGHT) == 1.0
    handled(state, portfolio_id="pf_other")
    assert share_basis(state, PF, None, on=LATER).factor("A.US", BOUGHT) == 1.0
    handled(state)
    assert share_basis(state, PF, None, on=LATER).factor("A.US", BOUGHT) == 4.0
    # and one both know counts once
    assert share_basis(state, PF, FOUR, on=LATER).factor("A.US", BOUGHT) == 4.0


def test_a_fill_is_carried_on_from_the_splits_it_was_already_moved_over(state):
    twice = CorporateActions.from_events([*FOUR.for_ticker("A.US"), Split("A.US", LATER, 2.0)])
    basis = share_basis(state, PF, twice, on=LATER)
    assert basis.fill_factor("A.US", BOUGHT, moved=1.0) == 8.0
    assert basis.fill_factor("A.US", BOUGHT, moved=4.0) == 2.0
    # and back, for a day before the split
    before = share_basis(state, PF, FOUR, on=BOUGHT)
    assert before.fill_factor("A.US", BOUGHT, moved=4.0) == 0.25


def test_a_moved_fill_stays_as_it_is_when_nobody_can_say_what_moved_it(state):
    basis = share_basis(state, PF, None, on=LATER)
    assert basis.fill_factor("A.US", BOUGHT, moved=4.0) == 1.0


def test_a_split_two_vendors_date_differently_counts_once(state):
    """The book handled it on the 5th, and the lake now has it on the 6th."""
    handled(state)
    moved = CorporateActions.from_events([Split("A.US", date(2026, 3, 6), 4.0)])
    basis = share_basis(state, PF, moved, on=LATER)
    assert basis.factor("A.US", BOUGHT) == 4.0
    rewritten = "2026-03-05T21:00:00+00:00"
    assert basis.order_factor("A.US", BOUGHT, status="pending", updated_at=rewritten) == 1.0


def test_another_split_of_the_ticker_does_not_hide_the_recorded_one(state):
    handled(state)
    later = CorporateActions.from_events([Split("A.US", LATER, 2.0)])
    assert share_basis(state, PF, later, on=LATER).factor("A.US", BOUGHT) == 8.0


def test_an_order_in_new_shares_is_worth_the_same():
    stop = Order(client_id="s", ticker="A.US", side="sell", quantity=100.0, order_type="stop",
                 stop_price=180.0)  # fmt: skip
    after = order_in_new_shares(stop, 4.0)
    assert (after.quantity, after.stop_price, after.limit_price) == (400.0, 45.0, None)
    assert order_in_new_shares(stop, 1.0) is stop


def test_events_can_be_left_out():
    [split] = FOUR.for_ticker("A.US")
    assert FOUR.without([]) is FOUR
    assert not FOUR.without([split])
