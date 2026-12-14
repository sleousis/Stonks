"""Whether a running backfill still gets anywhere (REQ-DATA-BF-13).

The run writes a small file next to the state database: which process runs
it, when the work last moved (a phase listed, a unit stored, a chunk of a
bulk day stored) and, while it waits on purpose (the budget reset, a retry
that is not due), until when. The ``backfill_stalled`` health check reads
it, from the app, the scheduler or the shell.

A heartbeat is not enough for that: a fetch that hangs beats every few
seconds and stores nothing. A file, not a table, for two reasons. A stall
may be the state database itself, and the check must not scan the units.

Writing never raises and never holds the run: a pulse that cannot be
written is logged once and the backfill goes on.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.processes import owner_alive, this_owner

_log = get_logger("stonks.ingest.backfill.pulse")

PULSE_FILE = "backfill_pulse.json"
#: Fewest seconds between two writes while the work keeps moving.
_WRITE_SECONDS = 15.0


@dataclass(frozen=True)
class Pulse:
    #: The process that runs (or ran) the backfill (``stonks.processes``).
    owner: str
    running: bool
    #: When a phase was last listed, or a unit or a chunk last stored.
    moved_at: datetime
    #: The run waits on purpose until then.
    waiting_until: datetime | None = None

    @property
    def active(self) -> bool:
        """The run is still going, as far as this machine can tell. A run
        whose process died is not stalled, it is over."""
        return self.running and owner_alive(self.owner) is not False

    def quiet_seconds(self, now: datetime) -> float:
        """How long nothing moved, a wait on purpose left out."""
        since = max(self.moved_at, self.waiting_until or self.moved_at)
        return max(0.0, (now - since).total_seconds())


def pulse_path(state_path: str | Path) -> Path:
    return Path(state_path).parent / PULSE_FILE


def read_pulse(state_path: str | Path) -> Pulse | None:
    """The last pulse written, or ``None`` when no run wrote one or the
    file cannot be read (no run is accused of stalling on a torn file)."""
    path = pulse_path(state_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        waiting = raw.get("waiting_until")
        return Pulse(
            owner=str(raw["owner"]),
            running=bool(raw["running"]),
            moved_at=_aware(raw["moved_at"]),
            waiting_until=_aware(waiting) if waiting else None,
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        _log.warning("backfill.pulse_unreadable", error=str(exc))
        return None


class PulseWriter:
    """Writes one run's pulse. Used by the run's own thread only."""

    def __init__(self, state_path: str | Path, *, clock: Callable[[], datetime]) -> None:
        self._path = pulse_path(state_path)
        self._clock = clock
        self._owner = this_owner()
        self._moved_at = clock()
        self._waiting: datetime | None = None
        self._written = float("-inf")
        self._warned = False

    def start(self) -> None:
        self._moved_at, self._waiting = self._clock(), None
        self._write(running=True)

    def moved(self) -> None:
        """Something was listed or stored."""
        was_waiting = self._waiting is not None
        self._moved_at, self._waiting = self._clock(), None
        if was_waiting or time.monotonic() - self._written >= _WRITE_SECONDS:
            self._write(running=True)

    def waiting(self, until: datetime) -> None:
        """The run waits on purpose until ``until``."""
        if self._waiting != until:
            self._waiting = until
            self._write(running=True)

    def end(self) -> None:
        """The run is over, however it ended."""
        self._write(running=False)

    def _write(self, *, running: bool) -> None:
        pulse = Pulse(self._owner, running, self._moved_at, self._waiting)
        self._written = time.monotonic()
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(pulse), default=_iso), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            if not self._warned:
                _log.warning("backfill.pulse_unwritable", error=str(exc))
            self._warned = True


def end_stale_pulse(state_path: str | Path) -> None:
    """At app start: a run an earlier app process left open is over. A run
    whose process still lives (the standalone ``run``) is left alone."""
    pulse = read_pulse(state_path)
    if pulse is None or not pulse.running or owner_alive(pulse.owner):
        return
    path = pulse_path(state_path)
    try:
        path.unlink()
    except OSError as exc:
        _log.warning("backfill.pulse_unwritable", error=str(exc))


def _iso(value: Any) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


def _aware(raw: str) -> datetime:
    when = datetime.fromisoformat(raw)
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)
