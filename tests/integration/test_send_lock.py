"""The per-portfolio send lock and what reconciliation does around a send
in flight: the grace before "never arrived", a row the broker lists after
all, and the downtime recovery that asks the official record first."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from stonks.execution.brokers.base import Execution
from stonks.execution.reconcile import (
    NEVER_ARRIVED_GRACE,
    NOT_FOUND_REASON,
    reconcile_order,
    reconcile_orders,
)
from stonks.production import send_lock as locks
from stonks.store.state import SqliteState
from tests.integration.test_reconcile import FakeStateBroker, insert_order, order_row

PF = "pf_default"
LONG_AGO = "2020-01-01T00:00:00+00:00"


def _pending(state, client_id, *, updated_at=LONG_AGO):
    insert_order(state, client_id)
    state.execute(
        "UPDATE orders SET portfolio_id = ?, updated_at = ?, created_at = ? WHERE client_id = ?",
        [PF, updated_at, updated_at, client_id],
    )


@contextmanager
def held_elsewhere(path, portfolio_id: str = PF) -> Iterator[None]:
    """Another thread (another pass, or the kill switch) holds the lock."""
    taken, done = threading.Event(), threading.Event()

    def hold() -> None:
        db = SqliteState(path)
        try:
            with locks.send_lock(db, portfolio_id) as ok:
                assert ok
                taken.set()
                done.wait(10)
        finally:
            db.close()

    t = threading.Thread(target=hold)
    t.start()
    assert taken.wait(5)
    try:
        yield
    finally:
        done.set()
        t.join()


# ---- the lock ----------------------------------------------------------------------


def test_a_second_taker_waits_then_gives_up(state, tmp_path):
    with held_elsewhere(tmp_path / "state.sqlite"):
        with locks.send_lock(state, PF, wait=0.2) as second:
            assert not second
        assert locks.sending_elsewhere(state, PF)
    assert not locks.sending_elsewhere(state, PF)
    with locks.send_lock(state, PF) as mine:
        assert mine
        assert not locks.sending_elsewhere(state, PF)  # our own lease


def test_the_lock_is_reentrant_and_per_portfolio(state):
    with locks.send_lock(state, PF) as a, locks.send_lock(state, PF) as again:
        assert a and again
        with locks.send_lock(state, "other") as b:
            assert b
    assert state.sql("SELECT COUNT(*) FROM send_locks")[0][0] == 0


def test_a_stale_lease_is_taken_over(state):
    state.execute("INSERT INTO send_locks VALUES (?, 'dead', ?, ?)", [PF, LONG_AGO, LONG_AGO])
    assert not locks.sending_elsewhere(state, PF)
    with locks.send_lock(state, PF) as taken:
        assert taken


def test_a_waiter_gets_the_lock_once_the_holder_ends(state, tmp_path):
    held = threading.Event()

    def hold():
        db = SqliteState(tmp_path / "state.sqlite")
        try:
            with locks.send_lock(db, PF):
                held.set()
                threading.Event().wait(0.3)
        finally:
            db.close()

    t = threading.Thread(target=hold)
    t.start()
    assert held.wait(5)
    with locks.send_lock(state, PF, wait=5) as taken:
        assert taken
    t.join()


# ---- the never-arrived rule (finding 171) ------------------------------------------


def test_an_order_sent_a_moment_ago_is_not_rejected_within_the_grace(state):
    now = datetime(2026, 3, 18, 14, 0, tzinfo=UTC)
    _pending(state, "fresh", updated_at=(now - timedelta(seconds=5)).isoformat())
    _pending(state, "old", updated_at=(now - NEVER_ARRIVED_GRACE * 2).isoformat())
    state.execute("UPDATE orders SET state = 'submitted'")
    summary = reconcile_orders(FakeStateBroker(), state, now=now)
    assert set(summary.unknown_orders) == {"fresh", "old"}
    assert order_row(state, "fresh")["status"] == "pending"
    assert order_row(state, "old")["status"] == "rejected"


def test_a_row_written_before_a_send_that_crashed_is_rejected_at_once(state):
    # no send holds the lock: a pass that died before its send left the
    # row, and a rerun may send it again (the tick's crash recovery)
    now = datetime(2026, 3, 18, 14, 0, tzinfo=UTC)
    _pending(state, "crashed", updated_at=(now - timedelta(seconds=5)).isoformat())
    reconcile_orders(FakeStateBroker(), state, now=now)
    assert order_row(state, "crashed")["status"] == "rejected"


def test_a_pending_row_is_not_rejected_while_another_holder_sends(state, tmp_path):
    _pending(state, "inflight")
    with held_elsewhere(tmp_path / "state.sqlite"):
        reconcile_orders(FakeStateBroker(), state)
        assert order_row(state, "inflight")["status"] == "pending"
    reconcile_orders(FakeStateBroker(), state)
    assert order_row(state, "inflight")["status"] == "rejected"


def test_a_row_rejected_as_never_arrived_follows_the_broker_once_it_lists_it(state):
    _pending(state, "late")
    broker = FakeStateBroker()
    reconcile_orders(broker, state)
    assert order_row(state, "late")["status_reason"] == NOT_FOUND_REASON
    broker.set("late", "pending", 0.0, None)
    reconcile_order(broker, state, "late", reject_unknown=False)
    row = order_row(state, "late")
    assert (row["status"], row["state"], row["status_reason"]) == ("pending", "accepted", None)
    assert row["broker_order_id"] == "b-1"


def test_a_real_rejection_never_comes_back(state):
    _pending(state, "refused")
    state.execute(
        "UPDATE orders SET status = 'rejected', state = 'rejected', status_reason = 'no margin'"
    )
    broker = FakeStateBroker()
    broker.set("refused", "pending", 0.0, None)
    reconcile_order(broker, state, "refused", reject_unknown=False)
    row = order_row(state, "refused")
    assert (row["status"], row["status_reason"]) == ("rejected", "no margin")


# ---- downtime recovery asks the official record first (finding 172) ----------------


class _Flex(FakeStateBroker):
    """An execution broker whose live session forgot yesterday, with an
    official record (``PastExecutionSource``) that still has it."""

    def __init__(self, past: list[Execution]) -> None:
        super().__init__()
        self.past = past

    def executions(self, since):
        return []

    def past_executions(self, client_ids):
        return [e for e in self.past if e.client_id in client_ids]


def test_a_timed_out_submit_that_filled_while_down_is_booked_not_rejected(state):
    insert_order(state, "timedout")
    state.execute(
        "UPDATE orders SET portfolio_id = ?, state = 'unknown', updated_at = ?, created_at = ?",
        [PF, LONG_AGO, LONG_AGO],
    )
    insert_order(state, "never")
    state.execute(
        "UPDATE orders SET portfolio_id = ?, updated_at = ?, created_at = ?"
        " WHERE client_id = 'never'",
        [PF, LONG_AGO, LONG_AGO],
    )
    at = datetime(2026, 3, 17, 14, 0, tzinfo=UTC)
    fill = Execution("ex-1", "timedout", "AAPL.US", "buy", 10.0, 100.0, at)
    summary = reconcile_orders(_Flex([fill]), state, now=at + timedelta(days=1))
    row = order_row(state, "timedout")
    assert row["status"] == "filled"
    assert state.sql("SELECT broker_exec_id FROM fills")[0][0] == "ex-1"
    # an order the record does not have either is still rejected after
    assert order_row(state, "never")["status"] == "rejected"
    assert summary.unknown_orders == ("never",)
