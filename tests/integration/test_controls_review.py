"""The quarterly controls review (owner decision PORT8, REQ-PORT-PRE-12):
the checklist, the sign-off, the once-per-quarter reminder, and nothing
blocks while it is late."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime

import pytest

from stonks.production.controls_review import (
    build_checklist,
    latest_sign_off,
    quarter_bounds,
    quarter_of,
    send_reminder,
    sign_off,
)
from stonks.production.halts import trip_halt


@pytest.fixture
def settings(tmp_path):
    from stonks.config import Settings

    return Settings(state={"path": tmp_path / "state.sqlite"}, notify={"backends": []})


def test_quarters_are_named_and_bounded():
    assert quarter_of(date(2026, 12, 6)) == "2026-Q4"
    assert quarter_of(date(2026, 1, 1)) == "2026-Q1"
    assert quarter_bounds("2026-Q4") == (date(2026, 10, 1), date(2026, 12, 31))
    assert quarter_bounds("2026-Q1") == (date(2026, 1, 1), date(2026, 3, 31))
    with pytest.raises(ValueError):
        quarter_bounds("2026-Q5")


def test_the_checklist_lists_limits_trips_and_the_drill(state, settings):
    trip_halt(state, "drawdown", reason="dd", actor="system", portfolio_id="pf_default")
    state.execute(
        "INSERT INTO kill_switch_drills (ran_at, ran_by, portfolio_id, broker, passed,"
        " report_json) VALUES (?, 'cli:me', NULL, 'simulated', 1, '{}')",
        [datetime.now(UTC).isoformat()],
    )
    quarter = quarter_of(datetime.now(UTC).date())
    c = build_checklist(state, settings, quarter)
    keys = {line.key for line in c.limits}
    assert "production.risk.max_weight_per_ticker" in keys
    assert "production.risk.rules.circuit_breaker.max_month_loss" in keys
    assert c.risk_enabled is True
    assert [t.kind for t in c.trips] == ["drawdown"]
    assert c.last_drill is not None and c.last_drill.passed and c.drill_current
    assert c.signed_off is None


def test_a_sign_off_is_kept_and_append_only(state, settings):
    quarter = quarter_of(datetime.now(UTC).date())
    done = sign_off(state, build_checklist(state, settings, quarter), actor="user:a", notes="ok")
    assert latest_sign_off(state, quarter) == done
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("UPDATE controls_reviews SET notes = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        state.execute("DELETE FROM controls_reviews")


def test_the_reminder_goes_to_admins_once_per_quarter_until_signed_off(state, settings):
    sent: list = []
    today = date(2026, 12, 7)
    assert send_reminder(state, today, publish=sent.append) is True
    [event] = sent
    assert event.audience.kind == "admins" and event.dedupe_key == "controls_review:2026-Q4"
    assert "drill" in event.body
    state.execute(
        "INSERT INTO controls_reviews (quarter, signed_off_by, signed_off_at)"
        " VALUES ('2026-Q4', 'user:a', 'x')"
    )
    assert send_reminder(state, today, publish=sent.append) is False
    assert len(sent) == 1


@pytest.mark.parametrize("backend", ["local", "api", "in_process"])
def test_the_job_runs_on_every_backend(tmp_path, backend):
    from datetime import timedelta

    from stonks.config import Settings
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.local import LOCAL_ACTIONS
    from stonks.scheduling.triggers import Fire, IntervalTrigger
    from stonks.store.state import SqliteState

    registry = {"local": LOCAL_ACTIONS, "api": API_ACTIONS, "in_process": IN_PROCESS_ACTIONS}
    settings = Settings(state={"path": tmp_path / "state.sqlite"}, notify={"backends": []})
    with SqliteState(settings.state.path) as s:
        s.migrate()
    at = datetime(2026, 12, 7, 8, tzinfo=UTC)
    ctx = RunContext(
        spec=JobSpec("controls_review", "controls_review", IntervalTrigger(timedelta(days=7))),
        fire=Fire(at, at.date(), "k"),
        run_id="srun_t",
        now=at,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )
    out = registry[backend].get("controls_review")(ctx)
    assert out.status == "succeeded" and out.detail["quarter"] == "2026-Q4"
