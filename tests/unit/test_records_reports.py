"""The reports of a record, fixed when it is declared (REQ-LEAD-PROOF-2),
and its progress to a full year (REQ-LEAD-PROOF-1)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.records import RecordError, declare_record, list_entries, seal_due, verify_record
from stonks.records.progress import record_progress
from stonks.records.reports import (
    REPORT_SESSIONS,
    build_report,
    decide,
    record_reports,
    write_due_reports,
)

PF = "pf_reports"
DECLARED = FixedClock(datetime(2027, 1, 4, 18, 0, tzinfo=UTC))
START = date(2027, 1, 5)


@pytest.fixture(autouse=True)
def _book(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES (?, 'usr_owner', 'Book', 'simulated', '2026-01-01')",
        [PF],
    )


def _strategy(state, sid="mom", *, oos=0.10, p95=0.20):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, artifact_path, status, created_at,"
        " updated_at) VALUES (?, 'x.Y', '{}', 'p', 'shadow', '2026-01-01', '2026-01-01')",
        [sid],
    )
    for test_id, metrics in (
        ("oos", {"max_drawdown_oos": -oos, "cagr_oos": 0.1}),
        ("mc_trades", {"p05_return": -0.1, "p95_return": 0.3, "p95_max_dd": p95}),
    ):
        state.execute(
            "INSERT INTO survival_reports (strategy_id, test_id, passed, metrics_json, created_at)"
            " VALUES (?, ?, 1, ?, 'x')",
            [sid, test_id, json.dumps(metrics)],
        )


def _declare(state, rules=None, versions=None):
    return declare_record(
        state, portfolio_id=PF, name="Book", benchmark="SPY.US", start_date=START,
        versions=versions or {"mom": "v1"}, rules=rules or {}, actor="user:t", clock=DECLARED,
    )  # fmt: skip


def _sessions(state, returns):
    value, day = 10_000.0, START - timedelta(days=1)
    for r in [0.0, *returns]:
        value *= 1 + r
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, '{}', ?, ?, 'tick')",
            [day.isoformat(), f"{day}T21:00:00Z", value, value, PF],
        )
        day += timedelta(days=1)
    return day


def test_the_declaration_seals_the_dates_the_quit_rule_and_the_expectation(state):
    _strategy(state)
    record = _declare(state, rules={"max_positions": 10})
    sealed = list_entries(state, record.id)[0].private["rules"]
    assert sealed["reports_after_sessions"] == [20, 60, 120, 252] == list(REPORT_SESSIONS)
    # 1.5 times the tested 10% fall is tighter than the 20% of the other test
    assert sealed["quit_rule"] == {"stop_at_drop": pytest.approx(0.15), "from": "the tests"}
    assert sealed["expectation"]["yearly_return_low"] == -0.1
    assert sealed["expectation"]["worst_drop"] == 0.2
    assert sealed["max_positions"] == 10
    assert verify_record(state, record.id).ok


def test_the_traders_own_quit_rule_wins_and_a_silly_one_is_refused(state):
    _strategy(state)
    record = _declare(state, rules={"quit_rule": {"stop_at_drop": 0.08}})
    assert record.rules["quit_rule"] == {"stop_at_drop": 0.08, "from": "the trader"}
    for bad in (0, 1.5, "a lot", None):
        with pytest.raises(RecordError, match="quit rule"):
            _declare(state, rules={"quit_rule": {"stop_at_drop": bad}})


def test_the_trader_cannot_pick_other_report_dates(state):
    record = _declare(state, rules={"reports_after_sessions": [252]})
    assert record.rules["reports_after_sessions"] == [20, 60, 120, 252]


def test_each_report_is_written_once_from_its_own_sessions(state):
    _strategy(state)
    record = _declare(state)
    end = _sessions(state, [0.001] * 61)
    seal_due(state, record.id, end)
    first, second = write_due_reports(state, record)
    assert (first.after_sessions, second.after_sessions) == (20, 60)
    assert first.result == pytest.approx(1.001**20 - 1)
    assert first.session == (START + timedelta(days=19)).isoformat()
    assert first.expected_high == pytest.approx(1.3 ** (20 / 252) - 1)
    assert first.decision == "keep" and "Too early to tell" in first.reason
    assert write_due_reports(state, record) == []
    assert [r.after_sessions for r in record_reports(state, record.id)] == [20, 60]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute("UPDATE record_reports SET decision = 'stop'")


def test_the_quit_rule_says_stop_even_while_it_is_early(state):
    _strategy(state)
    record = _declare(state)
    end = _sessions(state, [-0.02] * 20)
    seal_due(state, record.id, end)
    [report] = write_due_reports(state, record)
    assert report.decision == "stop"
    assert "says stop at 15.0%" in report.reason


@pytest.mark.parametrize(
    ("kwargs", "decision"),
    [
        ({"result": 0.05, "worst_drop": 0.05}, "keep"),
        ({"result": -0.20, "worst_drop": 0.10}, "watch"),
        ({"result": 0.05, "worst_drop": 0.12}, "watch"),
        ({"result": 0.05, "worst_drop": 0.15}, "stop"),
    ],
)
def test_keep_watch_or_stop(kwargs, decision):
    got, reason = decide(
        sessions=120, expected_low=-0.1, expected_worst_drop=0.11, stop_at_drop=0.15, **kwargs
    )
    assert got == decision and reason


def test_a_record_without_a_quit_rule_says_so():
    _, reason = decide(sessions=120, result=0.05, worst_drop=0.9, expected_low=-0.1,
                       expected_worst_drop=None, stop_at_drop=None)  # fmt: skip
    assert "No quit rule was written before the start" in reason


def test_a_session_without_a_return_is_counted_as_missing():
    facts = [
        {"session": "2027-01-05", "value": 100.0, "base_value": None, "cash_flows": []},
        {"session": "2027-01-06", "value": 101.0, "base_value": 100.0, "cash_flows": []},
    ]
    report = build_report(2, facts, {})
    assert report.missing == 1 and report.result == pytest.approx(0.01)


def test_the_trading_run_writes_the_due_report(state):
    from stonks.production.hooks.record_seal import RecordSealHook
    from tests.unit.test_records_seal import _tick

    record = _declare(state)
    end = _sessions(state, [0.001] * 20)
    out = RecordSealHook().run(_tick(state, end))
    assert out is not None and out["record_reports"] == 1
    assert len(record_reports(state, record.id)) == 1


# ---- REQ-LEAD-PROOF-1: progress -----------------------------------------------------------


def test_progress_counts_sessions_gaps_and_what_was_reconciled(state):
    record = _declare(state)
    _sessions(state, [0.001] * 3)
    state.execute("DELETE FROM portfolio_snapshots WHERE as_of = '2027-01-06'")
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, 'broker_paper', 'live_small',"
        " 'promote', 'u', 'r', '{}', '2027-01-04T00:00:00Z')",
        [PF],
    )
    state.execute(
        "INSERT INTO live_gate_days (portfolio_id, session_date, stage, drift_items, clean,"
        " computed_at) VALUES (?, '2027-01-05', 'live_small', 0, 1, 'x')",
        [PF],
    )
    seal_due(state, record.id, date(2027, 1, 8))
    days = [START + timedelta(days=i) for i in range(3)]
    p = record_progress(state, record, session_days=lambda a, b: days)
    assert (p.sessions, p.sessions_needed) == (2, 252)
    assert p.gaps == ("2027-01-06",)
    assert (p.reconciled, p.reconciled_pct) == (1, 50.0)
    assert p.full is False


def test_a_paper_record_has_no_real_money_sessions(state):
    record = _declare(state)
    seal_due(state, record.id, _sessions(state, [0.001] * 3))
    p = record_progress(state, record)
    assert p.sessions == 0 and p.reconciled_pct is None and not p.full
