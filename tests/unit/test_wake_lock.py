"""The wake lock `stonks serve` holds in market hours (REQ-OPS-DEP-20)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.ops.config import WakeConfig
from stonks.ops.wake import (
    NullWakeLock,
    WakeKeeper,
    WakeLock,
    default_wake_lock,
    in_market_hours,
    wake_calendars,
)
from stonks.scheduling.calendar import AlwaysOpenCalendar, Session, get_calendar
from stonks.scheduling.config import SchedulerConfig


class FakeLock(WakeLock):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def hold(self) -> None:
        self.calls.append("hold")

    def release(self) -> None:
        self.calls.append("release")


class OneSession(AlwaysOpenCalendar):
    """A calendar with one session, 14:30 to 21:00 UTC on 2026-12-10."""

    def session(self, day: date) -> Session | None:
        if day != date(2026, 12, 10):
            return None
        return Session(
            day,
            datetime(2026, 12, 10, 14, 30, tzinfo=UTC),
            datetime(2026, 12, 10, 21, 0, tzinfo=UTC),
        )


CONFIG = WakeConfig(minutes_before_open=60, minutes_after_close=120)


def test_awake_from_an_hour_before_open_to_two_hours_after_close():
    cal = [OneSession()]
    assert not in_market_hours(cal, datetime(2026, 12, 10, 13, 29, tzinfo=UTC), CONFIG)
    assert in_market_hours(cal, datetime(2026, 12, 10, 13, 31, tzinfo=UTC), CONFIG)
    assert in_market_hours(cal, datetime(2026, 12, 10, 22, 59, tzinfo=UTC), CONFIG)
    assert not in_market_hours(cal, datetime(2026, 12, 10, 23, 1, tzinfo=UTC), CONFIG)
    assert not in_market_hours(cal, datetime(2026, 12, 11, 15, 0, tzinfo=UTC), CONFIG)


def test_the_keeper_holds_once_and_releases_once():
    lock = FakeLock()
    keeper = WakeKeeper([OneSession()], CONFIG, lock_factory=lambda: lock)
    keeper.step(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    keeper.step(datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    keeper.step(datetime(2026, 12, 10, 16, 0, tzinfo=UTC))
    keeper.step(datetime(2026, 12, 11, 2, 0, tzinfo=UTC))
    assert lock.calls == ["hold", "release"]
    assert keeper.holding is False


def test_the_thread_releases_on_stop():
    lock = FakeLock()
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    keeper = WakeKeeper([OneSession()], CONFIG, lock_factory=lambda: lock, clock=lambda: now)
    keeper.start()
    assert keeper.wait_until_checked(timeout=5)
    keeper.stop()
    assert lock.calls == ["hold", "release"]


def test_a_failing_lock_never_stops_the_app():
    class Broken(WakeLock):
        def hold(self) -> None:
            raise OSError("no power API")

        def release(self) -> None:
            raise OSError("no power API")

    keeper = WakeKeeper([OneSession()], CONFIG, lock_factory=Broken)
    keeper.step(datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    keeper.step(datetime(2026, 12, 11, 2, 0, tzinfo=UTC))


def test_calendars_come_from_the_scheduled_jobs_and_the_setting():
    config = WakeConfig(calendars=["XLON"])
    names = sorted(c.name for c in wake_calendars(SchedulerConfig(), config))
    # XETR: the submit checks before the Xetra open (REQ-LEAD-START-5)
    assert names == sorted({"XNYS", "XLON", "XETR"})


def test_an_unknown_calendar_is_skipped():
    config = WakeConfig(calendars=["NOPE"])
    names = [c.name for c in wake_calendars(SchedulerConfig(), config)]
    assert "NOPE" not in names and "XNYS" in names


def test_off_platforms_without_a_power_api_get_a_no_op():
    lock = default_wake_lock(platform="linux")
    assert isinstance(lock, NullWakeLock)
    lock.hold()
    lock.release()


def test_real_calendar_session_counts():
    cal = [get_calendar("XNYS")]
    # Thursday 2026-12-10, 15:00 UTC is inside the NYSE session.
    assert in_market_hours(cal, datetime(2026, 12, 10, 15, 0, tzinfo=UTC), CONFIG)
    assert not in_market_hours(cal, datetime(2026, 12, 13, 15, 0, tzinfo=UTC), CONFIG)
    assert timedelta(minutes=CONFIG.minutes_before_open) == timedelta(hours=1)


def test_turned_off_starts_nothing():
    from types import SimpleNamespace

    from stonks.ops.wake import start_wake_keeper

    settings = SimpleNamespace(wake=WakeConfig(enabled=False), scheduler=SchedulerConfig())
    assert start_wake_keeper(settings) is None
