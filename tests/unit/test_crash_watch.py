"""The app's crash watch (REQ-OPS-DEP-26): the Windows service restarts
``stonks serve`` after every crash without a limit, so the app itself
alerts the admins once it crashed 3 times within an hour."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.notify import Notification, Notifier
from stonks.ops.config import CrashWatchConfig
from stonks.ops.crash_watch import CrashWatch


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.t


def _watch(tmp_path, clock, notifier, **cfg) -> CrashWatch:
    return CrashWatch(tmp_path, CrashWatchConfig(**cfg), notifier=notifier, clock=clock)


def test_a_clean_stop_is_not_a_crash(tmp_path):
    clock, notifier = Clock(), Recorder()
    for _ in range(5):
        w = _watch(tmp_path, clock, notifier)
        w.started()
        w.stopped()
        clock.t += timedelta(minutes=1)
    assert _watch(tmp_path, clock, notifier).recent_crashes() == []
    assert notifier.sent == []


def test_three_crashes_in_an_hour_alert_once(tmp_path):
    clock, notifier = Clock(), Recorder()
    _watch(tmp_path, clock, notifier).started()  # never stopped: a crash follows
    for _ in range(4):
        clock.t += timedelta(minutes=5)
        _watch(tmp_path, clock, notifier).started()
    # Starts 2, 3, 4 and 5 each found the previous run unfinished: 4 crashes,
    # but one alert for the loop.
    [alert] = notifier.sent
    assert alert.level == "error"
    assert "3 times" in alert.message or "crashed" in alert.title
    assert alert.fields["dedupe_key"].startswith("app_crash_loop:")
    assert len(_watch(tmp_path, clock, notifier).recent_crashes()) == 4


def test_two_crashes_do_not_alert(tmp_path):
    clock, notifier = Clock(), Recorder()
    for _ in range(3):
        _watch(tmp_path, clock, notifier).started()
        clock.t += timedelta(minutes=5)
    assert len(_watch(tmp_path, clock, notifier).recent_crashes()) == 2
    assert notifier.sent == []


def test_crashes_older_than_the_window_do_not_count(tmp_path):
    clock, notifier = Clock(), Recorder()
    for _ in range(4):
        _watch(tmp_path, clock, notifier).started()
        clock.t += timedelta(minutes=40)
    # Crashes at +40, +80, +120 min: never 3 inside one hour.
    assert notifier.sent == []


def test_a_new_loop_after_quiet_alerts_again(tmp_path):
    clock, notifier = Clock(), Recorder()
    for _ in range(4):
        _watch(tmp_path, clock, notifier).started()
        clock.t += timedelta(minutes=1)
    assert len(notifier.sent) == 1
    w = _watch(tmp_path, clock, notifier)
    w.started()
    w.stopped()
    clock.t += timedelta(hours=3)
    for _ in range(4):
        _watch(tmp_path, clock, notifier).started()
        clock.t += timedelta(minutes=1)
    assert len(notifier.sent) == 2


def test_off_records_nothing(tmp_path):
    clock, notifier = Clock(), Recorder()
    for _ in range(5):
        _watch(tmp_path, clock, notifier, enabled=False).started()
    assert notifier.sent == []
    assert list(tmp_path.iterdir()) == []


def test_an_unreadable_file_never_stops_the_start(tmp_path):
    clock, notifier = Clock(), Recorder()
    (tmp_path / "app-crashes.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "app-running.json").write_text("garbage", encoding="utf-8")
    w = _watch(tmp_path, clock, notifier)
    w.started()  # counts the unfinished run, rewrites the file
    assert len(w.recent_crashes()) == 1
