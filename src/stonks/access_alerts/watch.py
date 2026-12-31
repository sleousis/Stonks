"""Looks for a spike once a minute and tells the admins.

``AccessWatch`` runs inside ``stonks serve``, because every sign-in and
every 429 answer happens there. So it needs no scheduler and no monitor.
Sign-ups and failed sign-ins are read from the state DB. 429 answers come
from the request metrics, which live in the same process.

The alert holds counts only, never an email or an address. It goes out with
high urgency, so quiet hours do not hold it. A spike alerts once, and again
after ``repeat_minutes`` while it lasts. The dedupe key names the hour, so a
restart during a spike does not send it twice.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.access_alerts.settings import AccessAlertsSettings
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.store.state import SqliteState

__all__ = ["AccessWatch"]

_log = get_logger("stonks.access_alerts")

_DAY = timedelta(hours=24)

#: Counts events in ``(since, until]``.
Counter = Callable[[datetime, datetime], int]


@dataclass(frozen=True)
class _Signal:
    name: str
    title: str
    #: ``{n}`` and ``{minutes}`` are filled in.
    body: str
    floor: int
    deep_link: str
    count: Counter


class AccessWatch:
    def __init__(
        self,
        state_path: str | Path,
        settings: Callable[[], AccessAlertsSettings],
        *,
        limited: Counter,
        publish: Callable[[Event], Any] | None = None,
        clock: Callable[[], datetime] = lambda: SYSTEM_CLOCK.now(),
    ) -> None:
        self._state_path = Path(state_path)
        self._settings = settings
        self._limited = limited
        self._publish = publish
        self._clock = clock
        self._sent: dict[str, datetime] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the thread ------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, every_seconds: float | None = None) -> None:
        if self.running:
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(
                self._settings().check_seconds if every_seconds is None else every_seconds
            ):
                try:
                    self.check()
                except Exception as exc:  # the next look tries again
                    _log.warning("access_alerts.check_failed", error=str(exc))

        self._thread = threading.Thread(target=loop, name="stonks-access-alerts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    # ---- one look --------------------------------------------------------------

    def check(self) -> list[str]:
        """Send what spiked and return the names sent."""
        cfg = self._settings()
        if not cfg.enabled:
            return []
        now = self._clock()
        window = timedelta(minutes=cfg.window_minutes)
        sent = []
        with SqliteState(self._state_path) as state:
            for signal in self._signals(state, cfg):
                n = signal.count(now - window, now)
                if n < signal.floor:
                    continue
                # The last day before this window sets what is usual.
                usual = signal.count(now - _DAY, now - window) / ((_DAY - window) / window)
                if n < cfg.factor * usual:
                    continue
                last = self._sent.get(signal.name)
                if last is not None and now - last < timedelta(minutes=cfg.repeat_minutes):
                    continue
                _log.warning("access_alerts.spike", kind=signal.name, count=n)
                if self._send(state, signal, n, cfg.window_minutes, now):
                    self._sent[signal.name] = now
                    sent.append(signal.name)
        return sent

    def _send(
        self, state: SqliteState, signal: _Signal, n: int, minutes: int, now: datetime
    ) -> bool:
        event = Event(
            category="system",
            level="warning",
            urgency="high",
            title=signal.title,
            body=signal.body.format(n=n, minutes=minutes),
            audience=Audience.admins(),
            dedupe_key=f"access:{signal.name}:{now.astimezone(UTC):%Y-%m-%dT%H}",
            deep_link=signal.deep_link,
        )
        try:
            if self._publish is not None:
                self._publish(event)
            else:
                from stonks.notify.router import configured_router

                configured_router(state).publish(event)
        except Exception as exc:
            _log.error("access_alerts.send_failed", kind=signal.name, error=str(exc))
            return False
        return True

    def _signals(self, state: SqliteState, cfg: AccessAlertsSettings) -> list[_Signal]:
        def rows(sql: str) -> Counter:
            def count(since: datetime, until: datetime) -> int:
                found = state.sql(sql, [_iso(since), _iso(until)])
                return int(found[0]["n"])

            return count

        return [
            _Signal(
                name="failed_signins",
                title="Many failed sign-ins",
                body=(
                    "{n} failed sign-ins in the last {minutes} minutes. Someone may be"
                    " guessing passwords. Read the audit log."
                ),
                floor=cfg.min_failed_signins,
                deep_link="/admin/audit",
                count=rows(
                    "SELECT COUNT(*) AS n FROM login_attempts"
                    " WHERE success = 0 AND created_at > ? AND created_at <= ?"
                ),
            ),
            _Signal(
                name="signups",
                title="Many new sign-ups",
                body=(
                    "{n} sign-ups in the last {minutes} minutes. If you do not expect"
                    " them, close sign-up in the settings."
                ),
                floor=cfg.min_signups,
                deep_link="/admin/users",
                count=rows(
                    "SELECT COUNT(*) AS n FROM users"
                    " WHERE origin = 'self' AND created_at > ? AND created_at <= ?"
                ),
            ),
            _Signal(
                name="rate_limited",
                title="Many requests refused",
                body=(
                    "{n} requests in the last {minutes} minutes were refused for coming"
                    " too fast. A script may be running wild."
                ),
                floor=cfg.min_rate_limited,
                deep_link="/health",
                count=self._limited,
            ),
        ]


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="seconds")
