"""A spike in sign-ups, failed sign-ins or 429 answers reaches every admin
within five minutes (REQ-QUAL-OBS-7)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from stonks.access_alerts import AccessAlertsSettings
from stonks.access_alerts.watch import AccessWatch
from stonks.accounts import DEFAULT_OWNER_ID
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 13, 12, 10, tzinfo=UTC)


@pytest.fixture
def state_path(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _fail(path, n: int, at: datetime) -> None:
    with SqliteState(path) as state:
        for i in range(n):
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (?, '203.0.113.9', 'password', 0, ?)",
                [f"p{i}@example.com", at.isoformat()],
            )


def _watch(path, clock, *, limited=lambda since, until: 0, publish=None, **cfg):
    sent: list = []
    watch = AccessWatch(
        path,
        lambda: AccessAlertsSettings(**cfg),
        limited=limited,
        publish=publish or sent.append,
        clock=clock,
    )
    return watch, sent


def test_failed_sign_ins_alert_the_admins_once(state_path):
    clock = Clock()
    watch, sent = _watch(state_path, clock, min_failed_signins=20)
    _fail(state_path, 19, NOW - timedelta(minutes=2))
    assert watch.check() == []
    _fail(state_path, 1, NOW - timedelta(minutes=1))
    assert watch.check() == ["failed_signins"]
    assert sent[0].audience.kind == "admins"
    assert sent[0].urgency == "high"
    assert "20 failed sign-ins" in sent[0].body
    assert "example.com" not in sent[0].body and "203.0.113.9" not in sent[0].body
    clock.now += timedelta(minutes=1)
    assert watch.check() == []  # the same spike


def test_a_lasting_spike_is_told_again_after_the_cooldown(state_path):
    clock = Clock()
    watch, sent = _watch(state_path, clock, min_failed_signins=5, repeat_minutes=60)
    _fail(state_path, 5, NOW)
    assert watch.check() == ["failed_signins"]
    clock.now += timedelta(minutes=61)
    _fail(state_path, 8, clock.now)
    assert watch.check() == ["failed_signins"]
    assert sent[0].dedupe_key != sent[1].dedupe_key


def test_a_restart_does_not_repeat_the_alert(state_path):
    clock = Clock()
    first, sent = _watch(state_path, clock, min_failed_signins=5)
    _fail(state_path, 5, NOW)
    first.check()
    second, again = _watch(state_path, clock, min_failed_signins=5)
    second.check()
    assert sent[0].dedupe_key == again[0].dedupe_key  # the router drops the copy


def test_sign_ups_by_people_count_and_invited_ones_do_not(state_path):
    clock = Clock()
    watch, sent = _watch(state_path, clock, min_signups=3)
    with SqliteState(state_path) as state:
        users = UserRepository(state)
        for i in range(6):
            user = users.create(
                display_name=f"P{i}", role="trader", actor="test", email=f"p{i}@example.com"
            )
            state.execute(
                "UPDATE users SET origin = ?, created_at = ? WHERE id = ?",
                ["self" if i < 2 else "admin", NOW.isoformat(), user.id],
            )
    assert watch.check() == []
    with SqliteState(state_path) as state:
        state.execute("UPDATE users SET origin = 'self' WHERE email = 'p5@example.com'")
    assert watch.check() == ["signups"]
    assert "3 sign-ups" in sent[0].body


def test_rate_limited_answers_count(state_path):
    clock = Clock()
    watch, sent = _watch(
        state_path,
        clock,
        limited=lambda since, until: 150 if until - since <= timedelta(minutes=5) else 0,
        min_rate_limited=100,
    )
    assert watch.check() == ["rate_limited"]
    assert "150 requests" in sent[0].body


def test_a_busy_normal_is_not_a_spike(state_path):
    """Over the floor but in line with the last day: no alert."""
    clock = Clock()
    watch, _ = _watch(state_path, clock, min_failed_signins=5, factor=4)
    for slot in range(1, 289):  # 6 in every 5 minutes of the last day
        _fail(state_path, 6, NOW - timedelta(minutes=5 * slot + 1))
    _fail(state_path, 10, NOW)
    assert watch.check() == []
    _fail(state_path, 20, NOW)
    assert watch.check() == ["failed_signins"]


def test_a_failed_send_is_tried_again(state_path):
    clock = Clock()
    tries: list = []

    def publish(event):
        tries.append(event)
        if len(tries) == 1:
            raise RuntimeError("outbox busy")

    watch, _ = _watch(state_path, clock, publish=publish, min_failed_signins=5)
    _fail(state_path, 5, NOW)
    assert watch.check() == []
    assert watch.check() == ["failed_signins"]


def test_off_checks_nothing(state_path):
    watch, sent = _watch(state_path, Clock(), enabled=False, min_failed_signins=1)
    _fail(state_path, 5, NOW)
    assert watch.check() == [] and sent == []


def test_the_thread_checks_and_stops_and_survives_errors(state_path):
    calls = []

    def limited(since, until):
        calls.append(1)
        raise RuntimeError("no counter")

    watch, _ = _watch(state_path, Clock(), limited=limited)
    watch.start(every_seconds=0.01)
    deadline = time.monotonic() + 10
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    watch.stop()
    assert len(calls) >= 3
    assert not watch.running


def test_the_alert_is_never_later_than_five_minutes():
    """The check interval is capped, so a spike waits at most that long."""
    assert AccessAlertsSettings().check_seconds <= 60
    with pytest.raises(ValueError):
        AccessAlertsSettings(check_seconds=600)


def test_a_published_alert_lands_in_every_admins_outbox(state_path):
    clock = Clock()
    with SqliteState(state_path) as state:
        users = UserRepository(state)
        ids = {
            role: users.create(
                display_name=role, role=role, actor="test", email=f"{role}@example.com"
            ).id
            for role in ("admin", "trader")
        }
    _fail(state_path, 30, NOW)
    watch = AccessWatch(
        state_path, AccessAlertsSettings, limited=lambda since, until: 0, clock=clock
    )
    assert watch.check() == ["failed_signins"]
    with SqliteState(state_path) as state:
        told = {r["user_id"] for r in state.sql("SELECT user_id FROM notification_outbox")}
    assert told == {DEFAULT_OWNER_ID, ids["admin"]}
