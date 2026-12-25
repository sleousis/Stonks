"""A restart keeps clear of trading, and only of trading (REQ-OPS-CD-50).

These run on the jobs Stonks ships and on a portfolio at a broker, so the
guard meets the same schedule as a real install. ``algo_slices`` fires every
5 minutes day and night. It trades only while a parent order is being
worked."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.context import AppContext
from stonks.app.drain_participants.blockers import BlockersParticipant
from stonks.app.schedule import ScheduleService
from stonks.app.services import Services
from stonks.scheduling.config import SchedulerConfig
from stonks.store.state import SqliteState

#: A Friday after the last trading job of the day, before a weekend.
FRIDAY_NIGHT = datetime(2026, 12, 11, 23, 30, tzinfo=UTC)
MONDAY = datetime(2026, 12, 14, tzinfo=UTC)


@pytest.fixture
def at_a_broker(settings, seeded, fake_source):
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = 'pf_default'")
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.schedule = ScheduleService(ctx, config=SchedulerConfig())
    svc.schedule.bind(svc)
    return svc


def _blocked(svc: Services, at: datetime) -> list[str]:
    return [b.label for b in BlockersParticipant(svc, clock=lambda: at).blockers()]


def _parent(svc: Services, state_name: str) -> None:
    now = FRIDAY_NIGHT.isoformat()
    with svc.context.state() as state:
        state.execute(
            "INSERT INTO algo_parents (client_id, portfolio_id, ticker, side, quantity, algo,"
            " order_json, window_start, window_end, state, created_at, updated_at)"
            " VALUES ('c1', 'pf_default', 'AAA.US', 'buy', 10, 'twap', '{}', ?, ?, ?, ?, ?)",
            [now, now, state_name, now, now],
        )


def test_a_broker_portfolio_leaves_the_weekend_free_for_a_restart(at_a_broker):
    moments = [FRIDAY_NIGHT + timedelta(hours=h) for h in range(0, 60, 4)]
    assert all(m < MONDAY + timedelta(hours=9) for m in moments)
    assert [(m, b) for m in moments for b in _blocked(at_a_broker, m)] == []


def test_the_next_trading_job_is_a_real_one(at_a_broker):
    job, due = at_a_broker.schedule.next_trading_fire(FRIDAY_NIGHT)
    assert job != "algo_slices"
    assert due > MONDAY  # the deployer sees a whole weekend ahead


def test_a_restart_still_keeps_clear_of_the_jobs_of_a_session(at_a_broker):
    _, due = at_a_broker.schedule.next_trading_fire(FRIDAY_NIGHT)
    [label] = _blocked(at_a_broker, due - timedelta(minutes=5))
    assert "is due at" in label


@pytest.mark.parametrize("state_name", ["accepted", "partially_filled"])
def test_a_parent_order_being_worked_holds_the_restart(at_a_broker, state_name):
    _parent(at_a_broker, state_name)
    [label] = _blocked(at_a_broker, FRIDAY_NIGHT)
    assert "algo_slices" in label


def test_a_parent_that_ended_holds_nothing(at_a_broker):
    _parent(at_a_broker, "filled")
    assert _blocked(at_a_broker, FRIDAY_NIGHT) == []


def test_parents_that_cannot_be_read_hold_the_restart(at_a_broker, monkeypatch):
    """A failed read is not "nothing to do": the slices may be under way."""

    def unreadable(state):
        raise RuntimeError("locked")

    monkeypatch.setattr("stonks.production.algo_slices.open_parent_count", unreadable)
    [label] = _blocked(at_a_broker, FRIDAY_NIGHT)
    assert "algo_slices" in label
