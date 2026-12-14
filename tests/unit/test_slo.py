"""Service levels (REQ-OPS-PERF-6, REQ-OPS-OBS-9, REQ-QUAL-OBS-8): what counts
as on time or up, the 28-day result, the quarter's error budget, the probe and
the weekly report."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from stonks.config import Settings
from stonks.notify.router import NotificationRouter
from stonks.retention.base import RetentionContext
from stonks.retention.rules.slo_samples import SloSamplesRule
from stonks.retention.settings import RetentionSettings
from stonks.scheduling.calendar import get_calendar
from stonks.scheduling.jobs import build_trigger
from stonks.slo.base import Tally
from stonks.slo.job import run_job
from stonks.slo.probe import ApiProbe, api_url, set_local_port
from stonks.slo.service import board, quarter_bounds, registered_levels
from stonks.slo.settings import SloSettings
from stonks.slo.store import SLOT, SloStore
from stonks.store.state import SqliteState

#: A Friday after the close and both deadlines, late in the quarter.
NOW = datetime(2026, 12, 11, 23, 30, tzinfo=UTC)
OPEN = datetime(2026, 12, 11, 14, 30, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def settings(state, tmp_path) -> Settings:
    s = Settings()
    s.state.path = tmp_path / "state.sqlite"
    return s


def _level(view, key: str):
    return next(v for v in view.levels if v.key == key)


def _fires(settings: Settings, action: str, start: datetime, end: datetime):
    job = next(j for j in settings.scheduler.jobs if j.action == action)
    return job, build_trigger(job.trigger).fires_between(start, end)


def _run(state, job, fire, *, minutes=10, status="succeeded", key=None, detail=None):
    done = None if minutes is None else fire.scheduled_for + timedelta(minutes=minutes)
    at = fire.scheduled_for.isoformat(timespec="microseconds")
    state.execute(
        "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of, status,"
        " catch_up, actor, instance_id, started_at, finished_at, detail_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 't', 'i', ?, ?, ?)",
        [
            f"{job.name}:{key or fire.key}",
            job.name,
            job.action,
            key or fire.key,
            at,
            fire.as_of.isoformat(),
            status,
            at,
            None if done is None else done.isoformat(timespec="microseconds"),
            detail,
        ],
    )


def _all_runs(state, settings, action="tick", *, skip=()):
    job, fires = _fires(settings, action, NOW - timedelta(days=28), NOW)
    for i, fire in enumerate(fires):
        if i not in skip:
            _run(state, job, fire)
    return job, fires


# ---- the written targets ------------------------------------------------------------


def test_the_targets_are_the_owners_numbers():
    cfg = SloSettings()
    assert (cfg.tick_objective, cfg.ingest_objective) == (0.99, 0.99)
    assert cfg.availability_objective == 0.995
    assert cfg.window_days == 28
    assert [lv.key for lv in registered_levels()] == [
        "tick_on_time",
        "ingest_on_time",
        "api_availability",
        "alert_delivery",
    ]
    with pytest.raises(ValidationError):
        SloSettings(tick_objective=1.0)  # no error budget at all


def test_quarter_bounds():
    start, end = quarter_bounds(date(2026, 12, 11))
    assert start == datetime(2026, 10, 1, tzinfo=UTC)
    assert end == datetime(2027, 1, 1, tzinfo=UTC)
    assert quarter_bounds(date(2026, 4, 1))[1] == datetime(2026, 7, 1, tzinfo=UTC)


def test_a_fresh_install_has_no_data_and_no_misses(state, settings):
    view = board(state, settings, NOW)
    assert {v.state for v in view.levels} == {"no_data"}
    assert all(v.result is None and v.budget_used is None for v in view.levels)


def test_tally_adds_and_never_goes_negative():
    assert Tally(3, 4) + Tally(1, 1) == Tally(4, 5)
    assert Tally(5, 4).bad == 0
    assert Tally().share is None


# ---- jobs with a deadline --------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "key"), [("tick", "tick_on_time"), ("ingest_prices", "ingest_on_time")]
)
def test_every_run_on_time_meets_the_target(state, settings, action, key):
    _, fires = _all_runs(state, settings, action)
    level = _level(board(state, settings, NOW), key)
    assert (level.good, level.total, level.result) == (len(fires), len(fires), 1.0)
    assert level.state == "met" and level.budget_used == 0


def test_a_tick_that_never_ran_spends_the_quarter(state, settings):
    _, fires = _all_runs(state, settings, skip=(5,))
    tick = _level(board(state, settings, NOW), "tick_on_time")
    assert tick.total == len(fires) and tick.good == len(fires) - 1
    # 99 % of about 64 sessions leaves less than one miss.
    assert tick.state == "spent" and tick.budget_used > 1


@pytest.mark.parametrize(
    ("run", "good"),
    [
        ({"minutes": 59}, True),
        ({"minutes": 61}, False),  # finished after the 60 minute deadline
        ({"status": "failed"}, False),
        ({"status": "skipped"}, True),  # nothing to do is not late
        ({"status": "skipped", "detail": '{"reason": "paused_for_restart"}'}, False),
        ({"minutes": None, "status": "running"}, False),
    ],
)
def test_what_counts_as_on_time(state, settings, run, good):
    job, fires = _all_runs(state, settings, skip=(3,))
    _run(state, job, fires[3], **run)
    tick = _level(board(state, settings, NOW), "tick_on_time")
    assert tick.good == len(fires) - (0 if good else 1)


def test_a_rerun_by_hand_before_the_deadline_counts(state, settings):
    job, fires = _all_runs(state, settings, skip=(3,))
    _run(state, job, fires[3], status="failed")
    _run(state, job, fires[3], minutes=40, key="manual:x")
    assert _level(board(state, settings, NOW), "tick_on_time").good == len(fires)


def test_a_run_before_its_deadline_is_not_judged_yet(state, settings):
    _, fires = _all_runs(state, settings)
    soon = fires[-1].scheduled_for + timedelta(minutes=20)
    total = _level(board(state, settings, soon), "tick_on_time").total
    _, window = _fires(settings, "tick", soon - timedelta(days=28), soon)
    assert total == len([f for f in window if f.scheduled_for >= fires[0].scheduled_for]) - 1


def test_sessions_before_the_first_run_are_not_counted(state, settings):
    job, fires = _fires(settings, "tick", NOW - timedelta(days=28), NOW)
    _run(state, job, fires[-2])
    _run(state, job, fires[-1])
    tick = _level(board(state, settings, NOW), "tick_on_time")
    assert (tick.good, tick.total) == (2, 2)


def test_a_switched_off_job_is_off(state, settings):
    next(j for j in settings.scheduler.jobs if j.action == "tick").enabled = False
    view = board(state, settings, NOW)
    assert _level(view, "tick_on_time").state == "off"
    assert _level(view, "ingest_on_time").state == "no_data"


# ---- API availability --------------------------------------------------------------------


def _fill(state, start: datetime, end: datetime) -> list[str]:
    slots = []
    for s in get_calendar("XNYS").sessions(start.date(), end.date()):
        slot = s.open
        while slot < s.close:
            if start <= slot < end:
                slots.append(slot.isoformat(timespec="minutes"))
            slot += SLOT
    state.con.executemany(
        "INSERT INTO slo_api_slots (slot, ok, failed) VALUES (?, 5, 0)", [(s,) for s in slots]
    )
    return slots


def test_full_market_hours_are_100_percent(state, settings):
    slots = _fill(state, NOW - timedelta(days=28), NOW)
    api = _level(board(state, settings, NOW), "api_availability")
    assert api.result == 1.0 and api.state == "met"
    assert api.total == len(slots) * 5  # minutes


def test_minutes_with_no_reading_count_as_down(state, settings):
    slots = _fill(state, NOW - timedelta(days=28), NOW)
    state.con.executemany(
        "DELETE FROM slo_api_slots WHERE slot = ?", [(s,) for s in slots[200:230]]
    )
    api = _level(board(state, settings, NOW), "api_availability")
    assert api.total - api.good == pytest.approx(150)
    assert api.result < 0.995 and api.state == "spent"


def test_a_short_outage_lowers_the_result_and_keeps_the_budget(state, settings):
    slots = _fill(state, NOW - timedelta(days=28), NOW)
    state.execute("UPDATE slo_api_slots SET ok = 2, failed = 3 WHERE slot = ?", [slots[40]])
    api = _level(board(state, settings, NOW), "api_availability")
    assert api.total - api.good == pytest.approx(3)
    assert api.state == "met" and 0 < api.budget_used < 1


def test_a_reading_lost_to_drift_is_not_an_outage(state, settings):
    slots = _fill(state, NOW - timedelta(days=28), NOW)
    state.execute("UPDATE slo_api_slots SET ok = 4 WHERE slot = ?", [slots[40]])
    assert _level(board(state, settings, NOW), "api_availability").result == 1.0


def _answers(*answers):
    left = iter(answers)

    def fetch(url: str, timeout: float) -> bool:
        out = next(left)
        if isinstance(out, Exception):
            raise out
        return out

    return fetch


def _slots(state) -> list[tuple[int, int]]:
    return [(r["ok"], r["failed"]) for r in state.sql("SELECT * FROM slo_api_slots ORDER BY slot")]


def test_the_probe_records_market_hours_only(state, settings):
    probe = ApiProbe(settings, "http://x", fetch=_answers(True, False, OSError("x")))
    assert probe.check(OPEN - timedelta(minutes=1)) is None
    assert _slots(state) == []
    assert probe.check(OPEN) is True
    assert probe.check(OPEN + timedelta(minutes=1)) is False
    assert probe.check(OPEN + timedelta(minutes=5)) is False
    assert _slots(state) == [(1, 1), (0, 1)]


def test_an_address_that_never_answered_is_not_an_outage(state, settings):
    """A scheduler on a machine with no API records nothing."""
    ApiProbe(settings, "http://x", fetch=_answers(False)).check(OPEN)
    assert _slots(state) == []
    assert _level(board(state, settings, NOW), "api_availability").state == "no_data"


def test_the_probe_is_silent_when_off(state, settings):
    settings.slo = SloSettings(enabled=False)
    assert ApiProbe(settings, "http://x", fetch=_answers()).check(OPEN) is None


def test_the_probe_asks_a_real_server(state, settings):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Live(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200 if self.path == "/api/health/live" else 404)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Live)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    probe = ApiProbe(settings, f"http://127.0.0.1:{server.server_address[1]}")
    assert probe.check(OPEN) is True
    server.shutdown()
    server.server_close()
    assert probe.check(OPEN + timedelta(minutes=1)) is False
    assert _slots(state) == [(1, 1)]


def test_where_the_probe_looks(settings):
    settings.api.port = 8123
    try:
        assert api_url(settings, {}) == "http://127.0.0.1:8123"
        set_local_port(9001)  # stonks serve --port 9001
        assert api_url(settings, {}) == "http://127.0.0.1:9001"
        assert api_url(settings, {"STONKS_API_URL": "http://api:8000/"}) == "http://api:8000"
        settings.slo = SloSettings(probe_url="http://host:1/")
        assert api_url(settings, {}) == "http://host:1"
    finally:
        set_local_port(None)


# ---- alert delivery -------------------------------------------------------------------------


def _deliver(state, n: int, *, status="sent", took=10.0, age_hours=48.0, deferred=0):
    created = NOW - timedelta(hours=age_hours)
    done = created + timedelta(seconds=took)
    uid = state.sql("SELECT id FROM users LIMIT 1")[0]["id"]
    stamp = created.isoformat(timespec="seconds")
    for _ in range(n):
        note = state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " created_at) VALUES (?, 'system', 'info', 'normal', 't', 'b', ?)",
            [uid, stamp],
        ).lastrowid
        sent = done.isoformat(timespec="seconds") if status == "sent" else None
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, status,"
            " deferred, next_attempt_at, sent_at, created_at, updated_at)"
            " VALUES (?, ?, 'telegram', ?, ?, ?, ?, ?, ?)",
            [note, uid, status, deferred, stamp, sent, stamp, stamp],
        )


def test_alerts_are_judged_on_the_time_they_took(state, settings):
    _deliver(state, 197)
    _deliver(state, 1, took=600)  # over five minutes
    _deliver(state, 1, status="dead")
    _deliver(state, 1, status="pending")  # still waiting two days later
    _deliver(state, 5, status="pending", deferred=1)  # held by quiet hours
    _deliver(state, 5, status="skipped")  # the person has no target
    _deliver(state, 5, status="pending", age_hours=0.01)  # not late yet
    alerts = _level(board(state, settings, NOW), "alert_delivery")
    assert (alerts.good, alerts.total) == (197, 200)
    assert alerts.state == "spent"


def test_one_late_alert_never_spends_the_budget_alone(state, settings):
    _deliver(state, 9)
    _deliver(state, 1, took=600)
    alerts = _level(board(state, settings, NOW), "alert_delivery")
    assert alerts.result == 0.9 and alerts.state == "below"


# ---- the job -----------------------------------------------------------------------------------


def test_the_report_goes_out_once_a_week_and_the_warning_once_a_quarter(state, settings):
    _all_runs(state, settings, skip=(5,))
    events = []
    router = NotificationRouter(state, {})

    def publish(event):
        events.append(event)
        return router.publish(event)

    first = run_job(settings, NOW, publish=publish)
    assert first[0] == "succeeded" and first[1]["spent"] == ["tick_on_time"]
    assert [e.level for e in events] == ["warning", "info"]
    assert all(e.audience.kind == "admins" for e in events)
    assert "94.7%" in events[1].body and "Trading run on time" in events[1].body
    run_job(settings, NOW + timedelta(days=1), publish=publish)  # Saturday
    assert len(events) == 2
    run_job(settings, NOW + timedelta(days=3), publish=publish)  # a new week
    assert [e.level for e in events] == ["warning", "info", "info"]


def test_the_job_skips_when_off_or_with_nothing_measured(state, settings):
    sent = []
    assert run_job(settings, NOW, publish=sent.append)[1] == {"reason": "no_data"}
    settings.slo = SloSettings(enabled=False)
    assert run_job(settings, NOW, publish=sent.append) == ("skipped", {"reason": "off"})
    assert sent == []


# ---- retention ---------------------------------------------------------------------------------


def test_old_readings_are_pruned(state):
    store = SloStore(state)
    store.record(NOW - timedelta(days=500), ok=True)
    store.record(NOW, ok=True)
    ctx = RetentionContext(settings=RetentionSettings(), now=NOW, state=state)
    assert SloSamplesRule().apply(ctx) == {"pruned": 1}
    assert len(_slots(state)) == 1
