"""Stage change and cost gap alerts of live books (REQ-EXEC-OPS-5), and the
admins' copy of a runaway halt."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.core.clock import FixedClock
from stonks.production.halts import notify_trip, trip_halt
from stonks.production.hooks import registered_hooks
from stonks.production.live.alerts import check_tca_gap, notify_stage_change
from stonks.production.live.settings import TcaAlertSettings
from stonks.production.live.stages import change_stage

PROMOTED = FixedClock(datetime(2026, 8, 3, 12, 0, tzinfo=UTC))
DAY = date(2026, 9, 28)


@pytest.fixture
def book(state):
    repo = UserRepository(state)
    bob = repo.create(display_name="Bob", role=Role.TRADER, actor="service:system")
    ada = repo.create(display_name="Ada", role=Role.ADMIN, actor="service:system")
    pf = PortfolioRepository(state).create(
        Scope(user_id=bob.id, role=Role.TRADER), name="Growth", kind="broker"
    )
    return bob.id, ada.id, pf.id


def _move(state, pid, *stages, direction="promote"):
    change = None
    for stage in stages:
        report = {"target": stage, "passed": True} if direction == "promote" else None
        change = change_stage(
            state, pid, stage, actor="u", reason="r", gate_report=report, clock=PROMOTED
        )
    assert change is not None
    return change


def _live(state, pid):
    return _move(state, pid, "gateway_readonly", "broker_paper", "live_small")


def _outbox(state, user_id):
    return [
        dict(r) for r in state.sql("SELECT * FROM notification_outbox WHERE user_id = ?", [user_id])
    ]


def test_leaving_real_money_is_high_urgency_for_the_owner_and_the_admins(state, book):
    bob, ada, pid = book
    _live(state, pid)
    notify_stage_change(state, _move(state, pid, "broker_paper", direction="demote"))
    [owner] = _outbox(state, bob)
    assert owner["title"] == "LIVE · Live stage moved down" and owner["urgency"] == "high"
    assert owner["body"] == "Growth moved from small live to broker paper."
    [admin] = _outbox(state, ada)
    assert admin["urgency"] == "high"
    assert "Growth" not in admin["body"] and pid not in str(admin)


def test_a_paper_move_is_normal_and_stays_with_the_owner(state, book):
    bob, ada, pid = book
    notify_stage_change(state, _move(state, pid, "gateway_readonly"))
    [owner] = _outbox(state, bob)
    assert owner["title"] == "PAPER · Live stage moved up" and owner["urgency"] == "normal"
    assert _outbox(state, ada) == []


def test_a_runaway_halt_reaches_the_admins_without_the_book(state, book):
    bob, ada, pid = book
    _live(state, pid)
    halt, _ = trip_halt(
        state, "runaway", reason="31 closing orders", actor="t", portfolio_id=pid, on=DAY
    )
    notify_trip(state, halt)
    [owner] = _outbox(state, bob)
    [admin] = _outbox(state, ada)
    assert owner["urgency"] == admin["urgency"] == "high"
    assert "Growth" in owner["body"]
    assert "Growth" not in admin["body"] and admin["portfolio_id"] is None


# ---- the cost gap -------------------------------------------------------------------


def _orders(state, pid, n, *, price, start=0):
    for i in range(start, start + n):
        day = DAY - timedelta(days=1)
        at = f"{day.isoformat()}T{i // 60:02d}:{i % 60:02d}:00+00:00"
        paid = price + (0.01 if i % 2 else -0.01)
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " portfolio_id, created_at, updated_at, decision_price, decided_at,"
            " expected_cost_bps) VALUES (?, 'A.US', 'buy', 10, 'limit', 'filled', ?, ?, ?,"
            " 100, ?, 2)",
            [f"o{i}", pid, at, at, at],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, 'A.US', 10, ?, 0, ?, ?)",
            [f"o{i}", paid, at, pid],
        )


SETTINGS = TcaAlertSettings()


def test_twenty_costly_fills_tell_the_owner_and_the_admins_once(state, book):
    bob, ada, pid = book
    _live(state, pid)
    _orders(state, pid, 19, price=100.2)
    assert check_tca_gap(state, pid, DAY, SETTINGS) is None
    _orders(state, pid, 1, price=100.2, start=19)
    found = check_tca_gap(state, pid, DAY, SETTINGS)
    assert found is not None and found.mean_bps == pytest.approx(18, abs=0.5)
    check_tca_gap(state, pid, DAY, SETTINGS)  # the next run says nothing new
    [owner] = _outbox(state, bob)
    [admin] = _outbox(state, ada)
    assert owner["urgency"] == admin["urgency"] == "normal"
    assert "Growth" in owner["body"] and "Growth" not in admin["body"]
    assert "A.US" not in owner["body"] + admin["body"]
    _orders(state, pid, 20, price=100.2, start=20)  # twenty more: say it again
    check_tca_gap(state, pid, DAY, SETTINGS)
    assert len(_outbox(state, bob)) == 2


def test_costs_inside_the_band_or_on_paper_say_nothing(state, book):
    bob, _, pid = book
    _orders(state, pid, 20, price=100.2)
    assert check_tca_gap(state, pid, DAY, SETTINGS) is None  # paper
    _live(state, pid)
    assert check_tca_gap(state, pid, DAY, TcaAlertSettings(band_bps=25)) is None
    assert check_tca_gap(state, pid, DAY, TcaAlertSettings(enabled=False)) is None
    assert _outbox(state, bob) == []


def test_the_hook_checks_every_book_of_a_real_tick(state, book, lake):
    _, _, pid = book
    _live(state, pid)
    _orders(state, pid, 20, price=100.2)
    hook = next(h for h in registered_hooks("tick") if h.name == "live_tca_gap")

    def ctx(**kw):
        return SimpleNamespace(
            state=state, lake=lake, as_of=DAY, portfolios={pid: None}, settings=None, **kw
        )

    assert hook.run(ctx(dry_run=True)) is None
    assert hook.run(ctx(dry_run=False)) == {"tca_gap_alerts": [pid]}
