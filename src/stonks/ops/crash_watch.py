"""Crash watch: alert the admins when ``stonks serve`` keeps crashing.

On the home PC the Windows service (WinSW, REQ-OPS-DEP-26) restarts the app
after every crash without a limit. That keeps the app up, but a crash loop
would go unseen. The app therefore keeps two small files next to the state
DB:

- ``app-running.json`` is written at start and removed at a clean stop
  (the lifespan shutdown, which a drained restart also runs). Finding it
  at the next start means the last run ended without a clean stop: a crash.
- ``app-crashes.json`` lists the crash times of the last window and when
  the last alert went out.

When ``threshold`` crashes fall within ``window_minutes``, one error alert
goes to every admin through the notifier (the outbox reaches their own
channels, REQ-OPS-HLT-11), at most once per window. Nothing here may stop the app from starting: a
broken file is logged and replaced.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify import Notification, Notifier
from stonks.ops.config import CrashWatchConfig

_log = get_logger("stonks.ops.crash_watch")

RUNNING_FILE = "app-running.json"
CRASHES_FILE = "app-crashes.json"


def _utcnow() -> datetime:
    return SYSTEM_CLOCK.now()


class CrashWatch:
    def __init__(
        self,
        folder: str | Path,
        config: CrashWatchConfig | None = None,
        *,
        notifier: Notifier | None = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._folder = Path(folder)
        self._config = config or CrashWatchConfig()
        self._notifier = notifier
        self._clock = clock

    @property
    def _running(self) -> Path:
        return self._folder / RUNNING_FILE

    @property
    def _crashes(self) -> Path:
        return self._folder / CRASHES_FILE

    def started(self) -> None:
        """Call once at app start. Never raises."""
        if not self._config.enabled:
            return
        try:
            self._started()
        except Exception as exc:  # the app must start whatever happens here
            _log.warning("crash_watch.failed", error=f"{type(exc).__name__}: {exc}")

    def stopped(self) -> None:
        """Call at a clean stop. Never raises."""
        if not self._config.enabled:
            return
        try:
            self._running.unlink(missing_ok=True)
        except OSError as exc:
            _log.warning("crash_watch.stop_failed", error=str(exc))

    def recent_crashes(self) -> list[datetime]:
        """Crash times within the window, oldest first."""
        cutoff = self._clock() - timedelta(minutes=self._config.window_minutes)
        return [t for t in self._load()[0] if t >= cutoff]

    # ---- internals -------------------------------------------------------------

    def _started(self) -> None:
        now = self._clock()
        self._folder.mkdir(parents=True, exist_ok=True)
        crashes, alerted_at = self._load()
        if self._running.exists():
            crashes.append(now)
            _log.warning("crash_watch.unclean_stop", previous=self._read_running())
        cutoff = now - timedelta(minutes=self._config.window_minutes)
        crashes = [t for t in crashes if t >= cutoff]
        loop = len(crashes) >= self._config.threshold
        # At most one alert per window: a loop that lasts for hours alerts
        # once an hour, not at every restart.
        if loop and (alerted_at is None or alerted_at < cutoff):
            self._alert(crashes, now)
            alerted_at = now
        self._save(crashes, alerted_at)
        self._write(self._running, {"pid": os.getpid(), "started_at": now.isoformat()})

    def _alert(self, crashes: list[datetime], now: datetime) -> None:
        minutes = self._config.window_minutes
        message = (
            f"Stonks crashed {len(crashes)} times in the last {minutes} minutes and was "
            "restarted each time. Check the app log for the error."
        )
        _log.error("crash_watch.loop", crashes=len(crashes), window_minutes=minutes)
        if self._notifier is None:
            return
        self._notifier.notify(
            Notification(
                level="error",
                title="Stonks keeps crashing",
                message=message,
                fields={
                    "crashes": len(crashes),
                    "window_minutes": minutes,
                    "dedupe_key": f"app_crash_loop:{now.strftime('%Y-%m-%dT%H:%M')}",
                },
            )
        )

    def _load(self) -> tuple[list[datetime], datetime | None]:
        try:
            raw = json.loads(self._crashes.read_text(encoding="utf-8"))
            crashes = sorted(datetime.fromisoformat(t) for t in raw.get("crashes", []))
            alerted = raw.get("alerted_at")
            return crashes, datetime.fromisoformat(alerted) if alerted else None
        except FileNotFoundError:
            return [], None
        except (ValueError, TypeError, AttributeError, OSError) as exc:
            _log.warning("crash_watch.unreadable", file=str(self._crashes), error=str(exc))
            return [], None

    def _save(self, crashes: list[datetime], alerted_at: datetime | None) -> None:
        self._write(
            self._crashes,
            {
                "crashes": [t.isoformat() for t in crashes],
                "alerted_at": alerted_at.isoformat() if alerted_at else None,
            },
        )

    def _read_running(self) -> Any:
        try:
            return json.loads(self._running.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None

    @staticmethod
    def _write(path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
