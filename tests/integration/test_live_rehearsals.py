"""Rehearsals before real money (REQ-EXEC-STAGE-7) and the time-off drill
(REQ-EXEC-DOWN-8): Stonks checks the outcome, records it, and the gate to
live_small reads it."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.core.corporate_actions import CorporateActions, Split
from stonks.execution.brokers.base import BrokerOrderState
from stonks.production.live.gates import GateFacts, gate_report
from stonks.production.live.rehearsals import (
    GATE_REHEARSALS,
    latest_rehearsal,
    record_rehearsal,
    rehearsals,
    verify_rehearsal,
)
from stonks.production.live.stages import change_stage

PF = "pf_default"
TODAY = date(2026, 12, 15)


def no_splits(tickers):
    return CorporateActions()


@dataclass
class _Login:
    connected: bool
    detail: str
    fault: str | None = None


@dataclass
class FakeGateway:
    """A paper gateway: logged in or not, and the stops it keeps working."""

    connected: bool = True
    working: dict[str, BrokerOrderState] = field(default_factory=dict)

    def login_check(self) -> _Login:
        return _Login(self.connected, "logged in on DU123" if self.connected else "not connected")

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        return self.working.get(client_id)

    def keep_stop(self, client_id: str, ticker: str, quantity: float) -> None:
        self.working[client_id] = BrokerOrderState(
            client_id=client_id,
            broker_order_id=f"b-{client_id}",
            ticker=ticker,
            side="sell",
            status="pending",
            quantity=quantity,
            filled_quantity=0.0,
            avg_fill_price=None,
            state="accepted",
        )


def _stage(state, stage, pid=PF):
    ladder = ("gateway_readonly", "broker_paper", "live_small", "live_scale")
    for step in ladder[: ladder.index(stage) + 1]:
        change_stage(
            state, pid, step, actor="u", reason="r", gate_report={"target": step, "passed": True},
            clock=FixedClock(datetime(2026, 8, 3, 12, tzinfo=UTC)),
        )  # fmt: skip


def _position(state, ticker="AAPL.US", qty=10.0):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " portfolio_id, created_at, updated_at) VALUES (?, ?, 'buy', ?, 'market', 'filled',"
        " 'filled', ?, '2026-12-01T14:00:00+00:00', '2026-12-01T14:00:00+00:00')",
        [f"buy-{ticker}", ticker, qty, PF],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, 100, 1, '2026-12-01T14:00:00+00:00', ?)",
        [f"buy-{ticker}", ticker, qty, PF],
    )


def _stop(state, ticker="AAPL.US", qty=10.0):
    cid = f"stop-{ticker}"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " portfolio_id, protective, created_at, updated_at) VALUES (?, ?, 'sell', ?, 'stop',"
        " 'pending', 'accepted', ?, 1, '2026-12-01T14:01:00+00:00', '2026-12-01T14:01:00+00:00')",
        [cid, ticker, qty, PF],
    )
    return cid


def _checks(found):
    return {c.name: c.ok for c in found}


def test_a_rehearsal_recovered_without_drift_passes(state):
    _stage(state, "broker_paper")
    found = verify_rehearsal(
        state, PF, "gateway_restart", FakeGateway(), today=TODAY, actions_for=no_splits
    )
    assert _checks(found) == {"stage": True, "gateway": True, "reconcile": True}
    rec = record_rehearsal(state, PF, "gateway_restart", found, ran_by="cli:ops")
    assert rec.passed and rec.stage == "broker_paper"
    assert latest_rehearsal(state, [PF], "gateway_restart") == rec


def test_a_gateway_still_down_fails_the_rehearsal(state):
    _stage(state, "broker_paper")
    found = verify_rehearsal(
        state, PF, "reauth", FakeGateway(connected=False), today=TODAY, actions_for=no_splits
    )
    assert _checks(found)["gateway"] is False
    assert not record_rehearsal(state, PF, "reauth", found, ran_by="cli:ops").passed


def test_a_rehearsal_needs_the_broker_paper_stage(state):
    found = verify_rehearsal(
        state, PF, "forced_disconnect", FakeGateway(), today=TODAY, actions_for=no_splits
    )
    assert _checks(found)["stage"] is False


def test_an_order_the_broker_lost_is_drift(state):
    _stage(state, "broker_paper")
    _position(state)
    _stop(state)  # working in the ledger, unknown at the gateway
    found = verify_rehearsal(
        state, PF, "forced_disconnect", FakeGateway(), today=TODAY, actions_for=no_splits
    )
    assert _checks(found)["reconcile"] is False


def test_the_time_off_drill_checks_the_stops_stayed_at_the_broker(state):
    _stage(state, "broker_paper")
    gateway = FakeGateway()
    empty = verify_rehearsal(state, PF, "downtime", gateway, today=TODAY, actions_for=no_splits)
    assert _checks(empty)["positions"] is False
    _position(state)
    gateway.keep_stop(_stop(state), "AAPL.US", 10.0)
    _position(state, "MSFT.US", 5.0)  # no stop at all
    missing = verify_rehearsal(state, PF, "downtime", gateway, today=TODAY, actions_for=no_splits)
    stops = next(c for c in missing if c.name == "stops")
    assert stops.ok is False and "MSFT.US" in stops.detail and "AAPL.US" not in stops.detail
    gateway.keep_stop(_stop(state, "MSFT.US", 5.0), "MSFT.US", 5.0)
    kept = verify_rehearsal(state, PF, "downtime", gateway, today=TODAY, actions_for=no_splits)
    assert all(c.ok for c in kept), kept


def test_the_time_off_drill_sees_a_stop_left_in_the_shares_from_before_a_split(state):
    _stage(state, "broker_paper")
    _position(state)
    gateway = FakeGateway()
    gateway.keep_stop(_stop(state), "AAPL.US", 10.0)
    split = CorporateActions.from_events([Split("AAPL.US", date(2026, 12, 8), 4.0)])

    def stops(splits):
        checks = verify_rehearsal(
            state, PF, "downtime", gateway, today=TODAY, actions_for=lambda tickers: splits
        )
        return next(c for c in checks if c.name == "stops")

    assert stops(CorporateActions()).ok
    unread = stops(None)
    assert unread.ok is False and "could not be read" in unread.detail
    # placed for 10 after the split made 40 of them
    state.execute(
        "UPDATE orders SET decided_at = '2026-12-09T14:00:00+00:00'"
        " WHERE client_id = 'stop-AAPL.US'"
    )
    short = stops(split)
    assert short.ok is False and "AAPL.US" in short.detail


def test_the_time_off_drill_runs_on_paper_positions_only(state):
    _stage(state, "live_small")
    found = verify_rehearsal(
        state, PF, "downtime", FakeGateway(), today=TODAY, actions_for=no_splits
    )
    assert _checks(found)["stage"] is False


def test_rehearsals_are_never_changed_or_deleted(state):
    _stage(state, "broker_paper")
    record_rehearsal(state, PF, "reauth", [], ran_by="cli:ops")
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("UPDATE live_rehearsals SET passed = 1")
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("DELETE FROM live_rehearsals")
    [rec] = rehearsals(state, PF)
    assert rec.passed is False  # no check, no pass


def test_an_unknown_rehearsal_is_refused(state):
    with pytest.raises(ValueError):
        record_rehearsal(state, PF, "fire_drill", [], ran_by="cli:ops")


def _passing(state, kind, when, pid=PF):
    from stonks.production.live.rehearsals import RehearsalCheck

    record_rehearsal(
        state, pid, kind, [RehearsalCheck("stage", True, "ok")], ran_by="cli:ops",
        clock=FixedClock(when),
    )  # fmt: skip


def _gate(state, today=TODAY):
    clock = FixedClock(datetime.combine(today, datetime.min.time(), tzinfo=UTC))
    report = gate_report(state, PF, facts=GateFacts(stops_on=True), clock=clock)
    return {c.name: c for c in report.checks}


def test_the_gate_to_real_money_asks_for_every_rehearsal(state):
    """REQ-EXEC-STAGE-7 and REQ-EXEC-DOWN-8: gate 1 of design section 1."""
    _stage(state, "broker_paper")
    names = [f"rehearsal_{k}" for k in (*GATE_REHEARSALS, "downtime")]
    before = _gate(state)
    assert all(before[n].passed is False and "stonks live rehearsal record" in before[n].detail
               for n in names)  # fmt: skip
    when = datetime(2026, 12, 10, 12, tzinfo=UTC)
    for kind in (*GATE_REHEARSALS, "downtime"):
        _passing(state, kind, when)
    after = _gate(state)
    assert all(after[n].passed for n in names)
    # 90 days on the rehearsals go stale; the time-off drill holds a year
    later = _gate(state, TODAY + timedelta(days=100))
    assert later["rehearsal_reauth"].passed is False
    assert later["rehearsal_downtime"].passed is True
    assert _gate(state, TODAY + timedelta(days=370))["rehearsal_downtime"].passed is False


def test_a_failed_rehearsal_after_a_pass_blocks_again(state):
    _stage(state, "broker_paper")
    _passing(state, "reauth", datetime(2026, 12, 10, tzinfo=UTC))
    record_rehearsal(state, PF, "reauth", verify_rehearsal(
        state, PF, "reauth", FakeGateway(connected=False), today=TODAY, actions_for=no_splits),
        ran_by="cli:ops", clock=FixedClock(datetime(2026, 12, 11, tzinfo=UTC)))  # fmt: skip
    check = _gate(state)["rehearsal_reauth"]
    assert check.passed is False and "gateway" in check.detail


def test_the_yearly_time_off_drill_counts_on_any_of_the_owners_books(state):
    """The drill runs on paper positions, so a live book's yearly one is on
    another paper portfolio of the same owner. Another person's does not
    count."""
    from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository

    def person(name):
        user = UserRepository(state).create(display_name=name, role=Role.TRADER, actor="t")
        return Scope.for_user(user)

    alice, bob = person("Alice"), person("Bob")
    repo = PortfolioRepository(state)
    live = repo.create(alice, name="Live", kind="broker").id
    twin = repo.create(alice, name="Paper twin", kind="broker").id
    other = repo.create(bob, name="Bob's", kind="broker").id
    _stage(state, "live_small", pid=live)

    def check():
        clock = FixedClock(datetime.combine(TODAY, datetime.min.time(), tzinfo=UTC))
        report = gate_report(state, live, facts=GateFacts(stops_on=True), clock=clock)
        return next(c for c in report.checks if c.name == "rehearsal_downtime")

    _passing(state, "downtime", datetime(2026, 12, 1, tzinfo=UTC), pid=other)
    assert check().passed is False
    _passing(state, "downtime", datetime(2026, 12, 1, tzinfo=UTC), pid=twin)
    assert check().passed is True


def test_the_time_off_drill_counts_at_the_practice_stage(state):
    """REQ-LEAD-COIN-18: its positions are practice ones, not real money."""
    from stonks.production.live.stages import change_stage

    for t in ("gateway_readonly", "exchange_practice"):
        change_stage(state, PF, t, actor="u", reason="r", test_account=False,
                     gate_report={"target": t, "passed": True})  # fmt: skip
    found = verify_rehearsal(
        state, PF, "downtime", FakeGateway(), today=TODAY, actions_for=no_splits
    )
    assert _checks(found)["stage"] is True
