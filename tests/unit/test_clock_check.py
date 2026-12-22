"""The server clock check (REQ-OPS-DEP-22). Every source is injected, so
no test reaches a time server."""

from __future__ import annotations

import struct
import threading
import time
from datetime import UTC, datetime

import pytest

from stonks.config import HealthConfig, Settings, StateConfig
from stonks.ops import clock_check
from stonks.ops.clock_check import ClockReading, read_clock
from stonks.production.health import check_health

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class Fixed:
    def __init__(self, offset: float) -> None:
        self.offset = offset
        self.asked = 0

    def offset_seconds(self) -> float:
        self.asked += 1
        return self.offset


class Silent:
    def offset_seconds(self) -> float:
        raise OSError("timed out")


def _clock(state, tmp_path, source, **config):
    settings = Settings(state=StateConfig(path=state.path))
    report = check_health(
        state, None, [], HealthConfig(**config), now=NOW, settings=settings, time_source=source
    )
    return report, {c.name: c for c in report.checks}.get("clock")


def test_a_clock_within_two_seconds_passes(state, tmp_path):
    report, check = _clock(state, tmp_path, Fixed(0.4))
    assert check is not None and check.ok
    assert "0.4 s" in check.detail


def test_a_clock_off_by_more_than_two_seconds_fails_the_report(state, tmp_path):
    report, check = _clock(state, tmp_path, Fixed(-3.2))
    assert check is not None and not check.ok and not check.warning
    assert "3.2 s behind" in check.detail
    assert check in report.failures
    # the detail moves each run; the alert compares one key
    assert check.alert_key == "skewed"


def test_the_limit_is_a_setting(state, tmp_path):
    _, check = _clock(state, tmp_path, Fixed(1.5), max_clock_skew_seconds=1.0)
    assert check is not None and not check.ok


def test_a_time_server_that_does_not_answer_is_a_warning(state, tmp_path):
    report, check = _clock(state, tmp_path, Silent())
    assert check is not None and not check.ok and check.warning
    assert check not in report.failures


def test_an_empty_server_turns_the_check_off(state, tmp_path):
    settings = Settings(state=StateConfig(path=state.path))
    report = check_health(
        state, None, [], HealthConfig(clock_server=""), now=NOW, settings=settings
    )
    assert "clock" not in {c.name for c in report.checks}


def test_the_default_source_is_asked_once_per_cache_window(monkeypatch):
    asked: list[str] = []

    def offset(server: str) -> float:
        asked.append(server)
        return 0.1

    monkeypatch.setattr(clock_check, "clock_offset", offset)
    monkeypatch.setattr(clock_check, "_cache", {})
    for at in (0.0, 10.0, 299.0, 400.0):
        assert read_clock("time.test", monotonic=lambda at=at: at).offset == 0.1
    assert asked == ["time.test", "time.test"]  # at 0 and again at 400


def test_a_name_lookup_that_hangs_never_holds_the_health_run(monkeypatch):
    """An offline PC can wait half a minute for the name lookup, which the
    socket's own timeout does not cover."""
    release = threading.Event()

    def stuck(server: str) -> float:
        release.wait(30)
        return 0.0

    monkeypatch.setattr(clock_check, "clock_offset", stuck)
    monkeypatch.setattr(clock_check, "_cache", {})
    monkeypatch.setattr(clock_check, "ANSWER_SECONDS", 0.05)
    started = time.monotonic()
    try:
        reading = read_clock("time.test")
    finally:
        release.set()
    assert time.monotonic() - started < 5
    assert reading == ClockReading(offset=None, problem="the time server did not answer")


def test_a_failing_source_is_a_reading_with_a_problem():
    assert read_clock("x", source=Silent()) == ClockReading(
        offset=None, problem="the time server did not answer"
    )


def test_sntp_reads_the_offset_from_the_answer(monkeypatch):
    """The NTP arithmetic on a canned answer: the server is 5 s ahead."""
    local = [1_000.0, 1_000.2]  # sent, received
    server = 1_005.1 + 2_208_988_800

    def ntp(seconds: float) -> bytes:
        whole = int(seconds)
        return struct.pack("!II", whole, int((seconds - whole) * 2**32))

    answer = b"\x24" + 31 * b"\0" + ntp(server) + ntp(server)

    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, t):
            pass

        def connect(self, addr):
            assert addr == ("time.test", 123)

        def send(self, data):
            pass

        def recv(self, n):
            return answer

    monkeypatch.setattr(clock_check.socket, "socket", Sock)
    times = iter(local)
    monkeypatch.setattr(clock_check.time, "time", lambda: next(times))
    offset = clock_check.SntpSource("time.test").offset_seconds()
    assert offset == pytest.approx(-5.0, abs=0.01)
