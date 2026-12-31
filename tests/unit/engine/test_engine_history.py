"""Engine history, order owners in the ledger, the crash limit and the
decision step budget (REQ-ADV-IMON-12, REQ-ADV-PROC-8, REQ-ADV-PROC-9,
REQ-ADV-ENGINE-13). Hermetic: recordings replayed from tmp_path."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.engine.control import EngineControl
from stonks.engine.crash_guard import (
    CrashLimit,
    EngineCrashLoopError,
    check_crash_limit,
    recent_crashes,
)
from stonks.engine.history import ENGINE_ACTOR, EngineHistory
from stonks.engine.monitor import EngineMonitor
from stonks.engine.recovery import EngineRuns, ledger_fills
from stonks.engine.sessions import FLATTEN_STRATEGY_ID, SessionRules
from stonks.production.halts import active_halts
from tests.unit.engine.engine_fixtures import book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, minute_lake

PF = DEFAULT_PORTFOLIO_ID
DAY = DAYS[0]
RULES = SessionRules(flatten_at_close=True, flatten_minutes=5, entry_cutoff_minutes=10)


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    return record(day_frame(DAY), tmp_path_factory.mktemp("rec"))


def _events(state, kind: str | None = None) -> list[Any]:
    rows = EngineHistory(state).list(limit=1000)
    return [r for r in rows if kind is None or r.kind == kind]


# ---- the history table ----------------------------------------------------------------


def test_history_rows_are_append_only(state) -> None:
    history = EngineHistory(state)
    row_id = history.record("start_request", actor="admin@example.com", reason="open early")
    assert row_id is not None
    (event,) = history.list()
    assert (event.kind, event.actor, event.reason) == (
        "start_request",
        "admin@example.com",
        "open early",
    )
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("UPDATE engine_events SET reason = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("DELETE FROM engine_events")


def test_history_refuses_an_unknown_kind(state) -> None:
    with pytest.raises(ValueError, match="unknown engine event kind"):
        EngineHistory(state).record("reboot", actor="x")  # type: ignore[arg-type]


def test_history_pages_newest_first(state) -> None:
    history = EngineHistory(state)
    ids = [history.record("stop_request", actor="a", reason=str(i)) for i in range(5)]
    first = history.list(limit=2)
    assert [e.id for e in first] == ids[::-1][:2]
    older = history.list(limit=10, before_id=first[-1].id)
    assert [e.id for e in older] == ids[::-1][2:]


# ---- start, stop and flatten rows (IMON-12) -----------------------------------------


def test_a_run_writes_start_flatten_and_stop_with_actor_and_reason(
    lake, state, recording, tmp_path
) -> None:
    control = EngineControl(tmp_path / "engine")
    control.request_start("open the morning session", actor="admin@example.com")
    process = replay_process(lake, state, recording, [book(PF, sessions=RULES)], control=control)
    process.run()
    (start,) = _events(state, "start")
    assert start.actor == "admin@example.com"
    assert start.reason == "open the morning session"
    assert start.run_id == process.run_id
    assert not control.start_path.exists()  # the request is consumed
    flattens = _events(state, "flatten")
    assert flattens and all(f.book_id == book(PF).id and f.portfolio_id == PF for f in flattens)
    assert all(f.details["tickers"] for f in flattens)
    (stop,) = _events(state, "stop")
    assert stop.actor == ENGINE_ACTOR
    assert stop.reason == "the source ended"
    assert stop.details["status"] == "stopped"


def test_a_stop_request_names_who_asked(lake, state, recording, tmp_path) -> None:
    control = EngineControl(tmp_path / "engine")
    process = replay_process(lake, state, recording, [book(PF)], control=control)
    seen = {"n": 0}

    def stop_after(_routed: Any) -> None:
        seen["n"] += 1
        if seen["n"] == 20:
            control.request_stop("end of the test", actor="trader@example.com")

    process.decision_subscribers.append(stop_after)
    process.run()
    (stop,) = _events(state, "stop")
    assert (stop.actor, stop.reason) == ("trader@example.com", "end of the test")


# ---- owners in the ledger (PROC-8) ----------------------------------------------------


def test_catalog_and_flatten_orders_keep_their_owner_in_the_ledger(lake, state, recording) -> None:
    process = replay_process(lake, state, recording, [book(PF, sessions=RULES)])
    process.run()
    rows = state.sql("SELECT strategy_id, strategy_owner FROM orders WHERE portfolio_id = ?", [PF])
    assert rows
    # strategy "0" is a catalog strategy, not in the registry
    assert all(r["strategy_id"] is None for r in rows)
    owners = {r["strategy_owner"] for r in rows}
    assert owners == {"0", FLATTEN_STRATEGY_ID}
    # a restart learns every holding's owner from the ledger alone
    assert {f.strategy_id for f in ledger_fills(state, PF, None, on=DAY)} <= {
        "0",
        FLATTEN_STRATEGY_ID,
    }
    assert all(f.strategy_id is not None for f in ledger_fills(state, PF, None, on=DAY))


# ---- the crash limit (PROC-9) ---------------------------------------------------------


def _crashed_runs(state, n: int, at: datetime, mode: str = "replay") -> None:
    runs = EngineRuns(state)
    for i in range(n):
        run_id = f"eng_crash_{mode}_{i}"
        state.execute(
            "INSERT INTO engine_runs (id, session_date, mode, status, started_at, heartbeat_at)"
            " VALUES (?, ?, ?, 'crashed', ?, ?)",
            [run_id, DAY.isoformat(), mode, (at - timedelta(minutes=i)).isoformat(),
             at.isoformat()],
        )  # fmt: skip
    assert runs.latest() is not None


def test_recent_crashes_counts_only_the_window_and_the_mode(state) -> None:
    now = datetime(2026, 9, 24, 14, 30, tzinfo=UTC)
    _crashed_runs(state, 2, now - timedelta(minutes=1))
    _crashed_runs(state, 1, now - timedelta(minutes=30), mode="live")
    assert recent_crashes(state, now, timedelta(minutes=10), mode="replay") == 2
    assert recent_crashes(state, now, timedelta(minutes=10), mode="live") == 0


def test_the_crash_limit_halts_the_books_and_alerts_the_admins_once(state) -> None:
    now = datetime(2026, 9, 24, 14, 30, tzinfo=UTC)
    _crashed_runs(state, 3, now - timedelta(minutes=1), mode="live")
    sent: list[Any] = []
    with pytest.raises(EngineCrashLoopError, match="crashed 3 times"):
        check_crash_limit(state, [PF], now=now, limit=CrashLimit(), publish=sent.append)
    halts = active_halts(state, now.date(), portfolio_id=PF)
    assert [(h.kind, h.halt) for h in halts] == [("operational", "all")]
    assert len(sent) == 1 and sent[0].audience.kind == "admins"
    # a second refused start keeps the halt and does not alert again
    with pytest.raises(EngineCrashLoopError):
        check_crash_limit(state, [PF], now=now, limit=CrashLimit(), publish=sent.append)
    assert len(sent) == 1
    assert len(active_halts(state, now.date(), portfolio_id=PF)) == 1
    assert len(_events(state, "crash_limit")) == 2


def test_under_the_limit_nothing_happens(state) -> None:
    now = datetime(2026, 9, 24, 14, 30, tzinfo=UTC)
    _crashed_runs(state, 2, now, mode="live")
    check_crash_limit(state, [PF], now=now, limit=CrashLimit(), publish=lambda _e: None)
    assert active_halts(state, now.date(), portfolio_id=PF) == []


def test_the_engine_refuses_to_start_after_three_crashes(lake, state, recording) -> None:
    start = datetime(DAY.year, DAY.month, DAY.day, tzinfo=UTC)
    _crashed_runs(state, 3, start - timedelta(minutes=2))
    process = replay_process(lake, state, recording, [book(PF)], notify_halts=False)
    with pytest.raises(EngineCrashLoopError):
        process.start()
    assert process.run_id is None
    assert state.sql("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 0
    assert [h.kind for h in active_halts(state, DAY, portfolio_id=PF)] == ["operational"]


def test_a_crash_found_at_start_is_in_the_history(lake, state, recording) -> None:
    state.execute(
        "INSERT INTO engine_runs (id, session_date, mode, status, started_at, heartbeat_at)"
        " VALUES ('eng_old', ?, 'replay', 'running', ?, ?)",
        [DAY.isoformat(), "2026-09-23T14:00:00+00:00", "2026-09-23T14:05:00+00:00"],
    )
    process = replay_process(lake, state, recording, [book(PF)])
    process.start()
    (crash,) = _events(state, "crash")
    assert crash.run_id == "eng_old"
    assert crash.actor == ENGINE_ACTOR


# ---- the decision step budget (ENGINE-13) ---------------------------------------------


class _Driver:
    class _Stats:
        handler_errors: dict[str, int] = {}

    def __init__(self) -> None:
        self.stats = self._Stats()


def test_the_monitor_counts_and_logs_a_budget_breach() -> None:
    monitor = EngineMonitor(_Driver(), decision_budget=5.0)  # type: ignore[arg-type]
    assert monitor.record_decision(0.2) is False
    assert monitor.record_decision(6.0) is True
    assert monitor.budget_breaches == 1
    assert monitor.decision_step.count == 2


def test_every_close_is_timed_against_the_budget(lake, state, recording) -> None:
    ticks = iter(range(0, 10**6, 3))  # each step "takes" 3 s of wall time
    process = replay_process(
        lake, state, recording, [book(PF)], decision_budget=2.0, perf=lambda: float(next(ticks))
    )
    stats = process.run()
    monitor = process.monitor
    assert monitor.decision_step.count == stats.bar_closes
    assert monitor.budget_breaches == stats.bar_closes
    snap = monitor.snapshot()
    assert snap["decision_budget"] == {"seconds": 2.0, "breaches": stats.bar_closes}
    assert snap["latency"]["decision_step"]["counts"]
