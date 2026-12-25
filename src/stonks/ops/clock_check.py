"""Is the server clock right (REQ-OPS-DEP-22).

Scheduled runs (SCHED-1, SCHED-3) fire on the server clock, so a clock
that drifted fires them early or late. The check asks a trusted time
server how far the local clock is off, at start and in each health run,
and the health report fails past ``[production.health]
max_clock_skew_seconds``.

The time source is a seam: :class:`TimeSource` gives the local clock's
offset from trusted time. :class:`SntpSource` asks an NTP server over UDP
with the standard library (one request, a short timeout). Tests inject
their own source, so they never reach the network.

A health run reuses an answer for :data:`CACHE_SECONDS`: the console
reads the report every minute, and one question per few minutes is
enough to see a drift.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from stonks.logging import get_logger

_log = get_logger("stonks.ops.clock_check")

__all__ = [
    "ANSWER_SECONDS",
    "CACHE_SECONDS",
    "ClockReading",
    "SntpSource",
    "TimeSource",
    "clock_offset",
    "read_clock",
    "start_clock_check",
]

#: How long one answer from the time server is reused.
CACHE_SECONDS = 300.0
#: The longest a health run waits for the time server. The socket has its
#: own timeout, but a name lookup on a PC that is offline has none.
ANSWER_SECONDS = 3.0
#: Seconds between 1900-01-01 (NTP) and 1970-01-01 (Unix).
_NTP_EPOCH = 2_208_988_800


class TimeSource(Protocol):
    """A trusted clock: how far the local clock is off, in seconds
    (positive when the local clock is ahead). Raises when it cannot tell."""

    def offset_seconds(self) -> float: ...


@dataclass(frozen=True)
class SntpSource:
    """One SNTP request (RFC 4330) to ``server`` on port 123."""

    server: str
    timeout: float = 2.0

    def offset_seconds(self) -> float:
        packet = b"\x23" + 47 * b"\0"  # version 4, client mode
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(self.timeout)
            # connect, then send: the hermetic test runs refuse it at once
            sock.connect((self.server, 123))
            sent = time.time()
            sock.send(packet)
            answer = sock.recv(48)
            received = time.time()
        if len(answer) < 48:
            raise OSError("the time server sent a short answer")
        server_received = _ntp_time(answer[32:40])
        server_sent = _ntp_time(answer[40:48])
        if server_sent <= 0:
            raise OSError("the time server sent no time")
        # The standard NTP offset: trusted minus local, flipped so a local
        # clock that runs ahead is positive.
        trusted_minus_local = ((server_received - sent) + (server_sent - received)) / 2
        return -trusted_minus_local


def _ntp_time(raw: bytes) -> float:
    seconds, fraction = struct.unpack("!II", raw)
    if seconds == 0:
        return 0.0
    return seconds - _NTP_EPOCH + fraction / 2**32


@dataclass(frozen=True)
class ClockReading:
    #: Local minus trusted, in seconds. None when the source did not answer.
    offset: float | None
    #: Why there is no offset, in plain words.
    problem: str | None = None


def clock_offset(server: str) -> float:
    """The offset from ``server``. Tests replace this function, so a
    default run never reaches the network."""
    return SntpSource(server).offset_seconds()


_cache: dict[str, tuple[float, ClockReading]] = {}
_cache_lock = threading.Lock()


def read_clock(
    server: str,
    *,
    source: TimeSource | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> ClockReading:
    """Ask ``source`` (default: the NTP ``server``) how far the clock is
    off. A failure is a reading with a problem, never an exception. The
    default source's answer is reused for :data:`CACHE_SECONDS`."""
    if source is not None:
        return _ask(source.offset_seconds)
    with _cache_lock:
        cached = _cache.get(server)
        if cached is not None and monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
    reading = _ask_within(ANSWER_SECONDS, lambda: clock_offset(server))
    with _cache_lock:
        _cache[server] = (monotonic(), reading)
    return reading


def _ask(fn: Callable[[], float]) -> ClockReading:
    try:
        return ClockReading(offset=float(fn()))
    except Exception as exc:
        _log.info("clock_check.unanswered", error=f"{type(exc).__name__}: {exc}")
        return ClockReading(offset=None, problem="the time server did not answer")


def _ask_within(seconds: float, fn: Callable[[], float]) -> ClockReading:
    """:func:`_ask`, but no answer after ``seconds`` is no answer. The
    question goes on alone on its daemon thread, which holds nothing."""
    answers: list[ClockReading] = []
    thread = threading.Thread(
        target=lambda: answers.append(_ask(fn)), name="stonks-clock-question", daemon=True
    )
    thread.start()
    thread.join(seconds)
    if answers:
        return answers[0]
    _log.info("clock_check.unanswered", error=f"no answer within {seconds:g} s")
    return ClockReading(offset=None, problem="the time server did not answer")


def start_clock_check(server: str, max_skew_seconds: float) -> threading.Thread | None:
    """At start: ask once on a helper thread and log a warning when the
    clock is off, so a start never waits on the network."""
    if not server:
        return None

    def run() -> None:
        reading = read_clock(server)
        if reading.offset is None:
            _log.info("clock_check.start_unknown", problem=reading.problem)
        elif abs(reading.offset) > max_skew_seconds:
            _log.warning(
                "clock_check.skewed",
                offset_seconds=round(reading.offset, 3),
                limit_seconds=max_skew_seconds,
            )
        else:
            _log.info("clock_check.ok", offset_seconds=round(reading.offset, 3))

    thread = threading.Thread(target=run, name="stonks-clock-check", daemon=True)
    thread.start()
    return thread
