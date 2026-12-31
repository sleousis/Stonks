"""StatusBoardService: every component's state for
``GET /api/status/components``.

P49: the answer never waits on a slow store. Each probe has its own
:class:`~stonks.app.last_known.LastKnown`: every stale probe is started at
once on its own background thread, the answer waits for them at most
``response_budget_seconds`` in total, and a probe still running keeps
going while its last reading is served with its age and ``refreshing``.
There is one check per probe at a time, however often the monitor polls,
and nothing is read until the first request. The whole answer is reused
for ``response_cache_seconds``, so the page's many checks of one poll cost
one read. While a probe's last check failed it shows its ``on_error`` state
(``unknown``, or ``down`` for a store) with a fixed sentence, never its
older good reading and never a 500; LastKnown logs the error.

Thresholds come from the base settings (TOML and env), so the answer never
waits on a read of the console overrides either.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.last_known import LastKnown, Reading
from stonks.app.status_board.models import (
    ComponentState,
    OutagesView,
    OutageView,
    OverallState,
    StatusComponentsView,
    StatusComponentView,
    StatusPageView,
)
from stonks.app.status_board.registry import Probe, ProbeEnv, ProbeResult, registered_probes
from stonks.config import Settings
from stonks.core.clock import SYSTEM_CLOCK

__all__ = ["StatusBoardService", "overall_state"]

FIRST_CHECK = "Checking."
CHECK_FAILED = "The check could not run."
TOO_OLD = "No fresh reading lately, so the state is not known."


def overall_state(states: Sequence[ComponentState]) -> OverallState:
    """``down`` when any component is down, ``degraded`` when any is
    degraded or unknown, else ``up``. ``off`` never counts."""
    if "down" in states:
        return "down"
    if "degraded" in states or "unknown" in states:
        return "degraded"
    return "up"


class StatusBoardService:
    def __init__(
        self,
        services: Any,
        *,
        settings: Callable[[], Settings],
        probes: Sequence[Probe] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._services = services
        self._settings = settings
        self._probes = list(probes) if probes is not None else registered_probes()
        self._clock = clock or (lambda: SYSTEM_CLOCK.now())
        # start() never waits: components() does the waiting, once for
        # every probe together.
        self._readers: dict[str, LastKnown[ProbeResult]] = {
            p.key: LastKnown(f"status-{p.key}", wait_seconds=0.0) for p in self._probes
        }
        self._memory: dict[str, dict[str, Any]] = {p.key: {} for p in self._probes}
        self._cache_lock = threading.Lock()
        self._cached: tuple[float, StatusComponentsView] | None = None
        #: When each part that is down now was first seen down.
        self._down_since: dict[str, datetime] = {}
        self._down_lock = threading.Lock()

    @property
    def probes(self) -> list[Probe]:
        return list(self._probes)

    def page(self) -> StatusPageView:
        return StatusPageView(url=self._settings().status_board.page_url)

    def components(self) -> StatusComponentsView:
        settings = self._settings()
        cfg = settings.status_board
        with self._cache_lock:
            cached = self._cached
            if cached is not None and time.monotonic() - cached[0] < cfg.response_cache_seconds:
                return cached[1]
        view, settled = self._read(settings)
        with self._cache_lock:
            # Only a settled answer is reused: one with a check still
            # running would hold back its reading for the whole window.
            self._cached = (time.monotonic(), view) if settled else None
        return view

    def outages(self, scope: Scope | None) -> OutagesView:
        """The parts that are down now and since when, for the console's one
        line (REQ-UX-RESIL-8). Only the probes with an ``audience`` run, so
        an open console does not refresh the whole board. A broker outage
        is for admins and for people with a broker portfolio: nobody else
        hears about a broker they do not use. ``scope`` is ``None`` when
        nobody is signed in (open reads on loopback)."""
        broker_books = self._uses_broker(scope)
        probes = [
            p
            for p in self._probes
            if p.audience == "everyone" or (p.audience == "broker_books" and broker_books)
        ]
        view, _ = self._read(self._settings(), probes)
        outages = []
        for key, part in view.components.items():
            since = self._since(key, part.state, view.checked_at)
            if since is not None:
                outages.append(
                    OutageView(key=key, name=part.name, message=part.message, since=since)
                )
        return OutagesView(checked_at=view.checked_at, outages=outages)

    def _uses_broker(self, scope: Scope | None) -> bool:
        if scope is None:
            return False
        if scope.role == Role.ADMIN:
            return True
        with self._services.context.state() as state:
            return any(p.kind == "broker" for p in PortfolioRepository(state).list(scope))

    def _since(self, key: str, state: ComponentState, now: datetime) -> datetime | None:
        """Since when ``key`` is down, or ``None`` while it is not. The
        component's own time wins; else the first time the board saw it."""
        with self._down_lock:
            if state == "unknown":
                return None  # no fresh reading: neither down nor back
            if state != "down":
                self._down_since.pop(key, None)
                return None
            first = self._down_since.setdefault(key, now)
        result = self._readers[key].peek().value
        own = result.since if result is not None and result.state == "down" else None
        return own or first

    def _read(
        self, settings: Settings, probes: Sequence[Probe] | None = None
    ) -> tuple[StatusComponentsView, bool]:
        """The answer for ``probes`` (every one by default), and whether
        every check had ended (settled)."""
        probes = self._probes if probes is None else probes
        cfg = settings.status_board
        now = self._clock()
        deadline = time.monotonic() + cfg.response_budget_seconds
        for probe in probes:
            self._start(probe, settings, now, float(getattr(cfg, probe.refresh)))
        for probe in probes:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self._readers[probe.key].wait_idle(left)
        readings = {p.key: self._readers[p.key].peek() for p in probes}
        views = {
            p.key: self._view(p, readings[p.key], now, cfg.stale_after_seconds) for p in probes
        }
        view = StatusComponentsView(
            checked_at=now,
            overall=overall_state([v.state for v in views.values()]),
            components=views,
        )
        return view, all(r.running_seconds is None for r in readings.values())

    def wait_idle(self, timeout: float) -> bool:
        """Tests: wait for every running check to end."""
        return all(r.wait_idle(timeout) for r in self._readers.values())

    # ---- internals ---------------------------------------------------------------------

    def _start(self, probe: Probe, settings: Settings, now: datetime, fresh_for: float) -> None:
        memory = self._memory[probe.key]

        def check() -> ProbeResult:
            env = ProbeEnv(services=self._services, settings=settings, now=now, memory=memory)
            return probe.read(env)

        self._readers[probe.key].start(check, fresh_for=fresh_for)

    def _view(
        self, probe: Probe, reading: Reading[ProbeResult], now: datetime, stale_after: float
    ) -> StatusComponentView:
        base: dict[str, Any] = {
            "name": probe.name,
            "group": probe.group,
            "refreshing": reading.running_seconds is not None,
        }
        if reading.error is not None:
            # The last check failed (``error`` stays until one succeeds):
            # an older good reading must not hide it.
            return StatusComponentView(**base, state=probe.on_error, message=CHECK_FAILED)
        if reading.value is None:
            return StatusComponentView(**base, state="unknown", message=FIRST_CHECK)
        result = reading.value
        age = reading.age_seconds or 0.0
        state: ComponentState = result.state
        message = result.message
        if age > stale_after:
            state, message = "unknown", TOO_OLD
        return StatusComponentView(
            **base,
            state=state,
            message=message,
            measured_at=now - timedelta(seconds=age),
            age_seconds=round(age, 1),
        )
