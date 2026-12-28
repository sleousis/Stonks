"""Time off: a real-money book sends closes but holds new entries until its
owner confirms (REQ-EXEC-DOWN-6)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.core.clock import FixedClock
from stonks.production.hooks import GateContext
from stonks.production.live.downtime import (
    CONFIRMED_ACTION,
    DowntimeError,
    confirm_hold,
    describe_changes,
    hold_in_force,
    holds,
    last_time_off,
)
from stonks.production.live.stages import change_stage

PF = "pf_default"
#: Friday 2026-12-11 evening the PC goes off, it comes back Tuesday morning:
#: Monday 2026-12-14 was one full NYSE session missed.
OFF = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
BACK = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 15, 21, 30, tzinfo=UTC)


def _instance(state, iid, started, beat):
    state.execute(
        "INSERT INTO scheduler_instances (id, host, pid, started_at, heartbeat_at)"
        " VALUES (?, 'pc', 1, ?, ?)",
        [iid, started.isoformat(), beat.isoformat()],
    )


#: The portfolio moved to real money before the PC went off.
LIVE_SINCE = datetime(2026, 12, 2, tzinfo=UTC)


def _live(state, pid=PF, since=LIVE_SINCE):
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state,
            pid,
            stage,
            actor="u",
            reason="r",
            gate_report={"target": stage, "passed": True},
            clock=FixedClock(since),
        )


def _gap(state, off=OFF, back=BACK):
    _instance(state, "before", datetime(2026, 12, 1, tzinfo=UTC), off)
    _instance(state, "after", back, NOW)


def _stop_fill(state):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " portfolio_id, protective, created_at, updated_at)"
        " VALUES ('stop-1', 'AAPL.US', 'sell', 10, 'stop', 'filled', 'filled', ?, 1, ?, ?)",
        [PF, "2026-12-01T14:00:00+00:00", "2026-12-14T15:00:00+00:00"],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES ('stop-1', 'AAPL.US', 10, 95.5, 1, ?, ?)",
        ["2026-12-14T15:00:00+00:00", PF],
    )


def _ctx(state, *, dry_run=False, day=date(2026, 12, 15)):
    return GateContext(state=state, as_of=day, portfolio_id=PF, owner_id=None, dry_run=dry_run)


def test_a_full_session_missed_is_time_off(state):
    _gap(state)
    off = last_time_off(state)
    assert off is not None
    assert off.sessions == (date(2026, 12, 14),)
    assert off.off_from == OFF and off.off_until == BACK


def test_a_restart_inside_one_night_is_not_time_off(state):
    _gap(state, off=datetime(2026, 12, 14, 22, 0, tzinfo=UTC))
    assert last_time_off(state) is None


def test_one_scheduler_alone_never_counts_as_time_off(state):
    _instance(state, "only", BACK, NOW)
    assert last_time_off(state) is None


def test_the_gate_holds_buys_of_a_real_money_book_and_lists_what_changed(state):
    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    _live(state)
    _gap(state)
    _stop_fill(state)
    sent = []
    verdict = DowntimeHoldGate(publish=sent.append).check(_ctx(state))
    assert verdict is not None and verdict.halt == "buys"
    assert "confirm" in verdict.reason
    [hold] = holds(state, PF)
    assert hold.sessions == 1 and hold.confirmed_at is None
    assert hold.changes == (
        {
            "kind": "fill",
            "ticker": "AAPL.US",
            "side": "sell",
            "quantity": 10.0,
            "price": 95.5,
            "protective": True,
            "at": "2026-12-14T15:00:00+00:00",
        },
    )
    [event] = sent
    assert event.audience.portfolio_id == PF and event.dedupe_key == f"downtime:{hold.id}"
    assert "AAPL.US" in event.body and event.urgency == "high"
    # the next run reads the same hold and does not notify twice
    assert DowntimeHoldGate(publish=sent.append).check(_ctx(state)) is not None
    assert len(sent) == 1 and len(holds(state, PF)) == 1


def test_a_confirmed_hold_lets_the_book_trade_and_is_audited(state):
    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    _live(state)
    _gap(state)
    gate = DowntimeHoldGate(publish=lambda e: None)
    gate.check(_ctx(state))
    [hold] = holds(state, PF)
    confirm_hold(state, PF, hold.id, actor="user:owner")
    assert gate.check(_ctx(state)) is None
    assert hold_in_force(state, PF) is None
    [row] = state.sql("SELECT action, actor FROM audit_log WHERE action = ?", [CONFIRMED_ACTION])
    assert row["actor"] == "user:owner"
    with pytest.raises(DowntimeError):
        confirm_hold(state, PF, hold.id, actor="user:owner")


def test_a_dry_run_holds_but_writes_nothing(state):
    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    _live(state)
    _gap(state)
    sent = []
    verdict = DowntimeHoldGate(publish=sent.append).check(_ctx(state, dry_run=True))
    assert verdict is not None and verdict.halt == "buys"
    assert holds(state, PF) == [] and sent == []


def test_a_paper_book_is_never_held(state):
    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    _gap(state)
    assert DowntimeHoldGate(publish=lambda e: None).check(_ctx(state)) is None
    assert holds(state, PF) == []


def test_a_hold_cannot_be_deleted_or_rewritten(state):
    import sqlite3

    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    _live(state)
    _gap(state)
    DowntimeHoldGate(publish=lambda e: None).check(_ctx(state))
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("DELETE FROM downtime_holds")
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("UPDATE downtime_holds SET sessions = 9")


def test_the_gate_is_found_by_the_registry():
    from stonks.production.hooks import registered_gates

    assert "downtime_hold" in {g.name for g in registered_gates()}


# ---- a second restart, and every sender of new entries ----------------------------------


def _gate(sent=None):
    from stonks.production.hooks.downtime_hold import DowntimeHoldGate

    return DowntimeHoldGate(publish=(sent if sent is not None else []).append)


def test_a_quick_second_restart_does_not_hide_the_time_off(state):
    """The PC boots, an update restarts Stonks ten minutes later, and only
    then the daily run comes."""
    _live(state)
    _gap(state)
    _instance(state, "updated", datetime(2026, 12, 15, 21, 40, tzinfo=UTC), NOW)
    verdict = _gate().check(_ctx(state))
    assert verdict is not None and verdict.halt == "buys"
    [hold] = holds(state, PF)
    assert hold.off_from == OFF and hold.off_until == BACK


def test_a_restart_after_the_confirmation_does_not_ask_again(state):
    _live(state)
    _gap(state)
    _gate().check(_ctx(state))
    [hold] = holds(state, PF)
    confirm_hold(state, PF, hold.id, actor="user:owner")
    _instance(state, "updated", datetime(2026, 12, 15, 21, 40, tzinfo=UTC), NOW)
    assert _gate().check(_ctx(state)) is None
    assert len(holds(state, PF)) == 1


def test_two_times_off_before_the_next_run_are_one_hold(state):
    _live(state)
    _gap(state)
    # on for an hour on Tuesday, off again until Thursday: Wednesday missed too
    state.execute(
        "UPDATE scheduler_instances SET heartbeat_at = ? WHERE id = 'after'",
        [datetime(2026, 12, 15, 13, 0, tzinfo=UTC).isoformat()],
    )
    again = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    _instance(state, "again", again, again)
    assert _gate().check(_ctx(state, day=date(2026, 12, 17))) is not None
    [hold] = holds(state, PF)
    assert (hold.off_from, hold.off_until) == (OFF, again)
    assert hold.sessions == 3  # Monday, Tuesday and Wednesday


def test_time_off_before_the_book_traded_real_money_does_not_count(state):
    _gap(state)
    _live(state, since=datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    assert _gate().check(_ctx(state)) is None
    assert holds(state, PF) == []


def test_the_notice_names_five_tickers_at_most_and_no_size_or_price():
    """REQ-NOTIF-TRADE-7: a push service must not see the holdings."""
    changes = [
        {"kind": "fill", "ticker": f"T{i}.US", "side": "sell", "quantity": 41.0, "price": 95.5,
         "protective": True}
        for i in range(7)
    ]  # fmt: skip
    text = describe_changes([*changes, {"kind": "stop_ended", "ticker": "T0.US", "quantity": 41}])
    assert sum(f"T{i}.US" in text for i in range(7)) == 5
    assert "2 more" in text
    assert "41" not in text and "95.5" not in text


def test_the_intraday_engine_holds_new_entries_too(state):
    from stonks.production.intraday_halts import event_verdict

    _live(state)
    _gap(state)
    verdict = event_verdict(state, PF, now=NOW)
    assert verdict.mode == "buys" and not verdict.cancel_working
    assert "confirm" in verdict.reasons[0]
    [hold] = holds(state, PF)
    confirm_hold(state, PF, hold.id, actor="user:owner")
    assert event_verdict(state, PF, now=NOW).mode is None


def test_the_intraday_engine_holds_new_entries_when_the_time_off_cannot_be_read(state, monkeypatch):
    from stonks.production import intraday_halts

    def broken(*args, **kwargs):
        raise RuntimeError("the calendar did not load")

    monkeypatch.setattr(intraday_halts, "real_money_hold", broken)
    assert intraday_halts.event_verdict(state, PF, now=NOW).mode == "buys"


def test_live_options_open_nothing_while_the_hold_is_in_force(state):
    from stonks.options.live.run import _halt_refusal

    assert _halt_refusal(state, PF, NOW.date()) is None
    _live(state)
    _gap(state)
    assert "confirm" in (_halt_refusal(state, PF, NOW.date()) or "")
