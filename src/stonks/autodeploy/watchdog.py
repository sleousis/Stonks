"""Ends a deployer that hangs, so its supervisor starts it again.

The supervisor (``deploy/pc/supervisor.ps1``) sees a deployer that exits, not
one that stands still. So the deployer watches itself from a second thread:
every sleep, command, request and state write is a sign of life. When none
came for ``limit_s`` plus the time limit of the command under way, it ends its
children and exits with ``HUNG_EXIT_CODE``. The next start resumes from the
journal, the same as after a crash (docs/design/auto-deploy.md section 9).

Quiet time is counted in looks, not read from a clock: a PC that slept all
night did not hang.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from stonks.autodeploy.contract import HUNG_EXIT_CODE
from stonks.autodeploy.http import Http, HttpResponse
from stonks.autodeploy.system import Clock, ProcessHandle, RunResult, Shell, end_children

__all__ = [
    "DEPLOY_LIMIT_S",
    "IDLE_LIMIT_S",
    "Watchdog",
    "WatchedClock",
    "WatchedHttp",
    "WatchedShell",
]

#: Between deploys one pass takes seconds.
IDLE_LIMIT_S = 15 * 60.0
#: A deploy step also copies and removes large folders without a command.
DEPLOY_LIMIT_S = 60 * 60.0


class Watchdog:
    def __init__(self, limit_s: float = IDLE_LIMIT_S, *, every_s: float = 15.0) -> None:
        self.limit_s = limit_s
        self.every_s = every_s
        self._quiet = 0.0
        self._allowed = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        """A sign of life."""
        with self._lock:
            self._quiet = 0.0

    @contextlib.contextmanager
    def during(self, seconds: float | None) -> Iterator[None]:
        """One call with a time limit of its own (``None``: without one)."""
        with self._lock:
            self._quiet, self._allowed = 0.0, float("inf") if seconds is None else seconds
        try:
            yield
        finally:
            with self._lock:
                self._quiet = self._allowed = 0.0

    def look(self) -> bool:
        """Count one interval; whether the deployer has been quiet too long."""
        with self._lock:
            self._quiet += self.every_s
            return self._quiet > self.limit_s + self._allowed

    def start(self) -> None:
        self.beat()
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _watch(self) -> None:
        while not self._stop.wait(self.every_s):
            if self.look():
                self._end()

    def _end(self) -> None:
        # Nothing in here may keep the process: whatever fails, it exits.
        try:
            sys.stderr.write(
                f"no sign of life for {self._quiet:.0f} s: the deployer hangs and ends itself;"
                " the supervisor starts it again\n"
            )
            sys.stderr.flush()
            # A child left behind would hold the log, and the supervisor
            # would wait for it.
            end_children()
        finally:
            os._exit(HUNG_EXIT_CODE)


class WatchedClock:
    def __init__(self, clock: Clock, watchdog: Watchdog) -> None:
        self._clock = clock
        self._watchdog = watchdog

    def now(self) -> datetime:
        return self._clock.now()

    def sleep(self, seconds: float) -> None:
        with self._watchdog.during(seconds):
            self._clock.sleep(seconds)


class WatchedShell:
    def __init__(self, shell: Shell, watchdog: Watchdog) -> None:
        self._shell = shell
        self._watchdog = watchdog

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        low_priority: bool = False,
    ) -> RunResult:
        with self._watchdog.during(timeout):
            return self._shell.run(
                args, cwd=cwd, env=env, timeout=timeout, low_priority=low_priority
            )

    def spawn(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        log: Path | None = None,
    ) -> ProcessHandle:
        return self._shell.spawn(args, cwd=cwd, env=env, log=log)


class WatchedHttp:
    def __init__(self, http: Http, watchdog: Watchdog) -> None:
        self._http = http
        self._watchdog = watchdog

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: Any = None,
        timeout: float = 10.0,
    ) -> HttpResponse:
        with self._watchdog.during(timeout):
            return self._http.request(method, url, headers=headers, body=body, timeout=timeout)
