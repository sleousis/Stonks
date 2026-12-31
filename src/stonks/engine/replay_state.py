"""Scratch state for an engine replay.

A replay trades the real portfolio ids of ``[[engine.books]]`` with the
simulated broker. Writing that into the live state DB would mix replayed
orders, fills, snapshots, intraday P&L, run rows and even ``intraday_loss``
halts into the ledger the tick and the live engine read. So a replay
runs on a scratch copy:

- the live state DB is copied with SQLite's online backup API, so the
  replay sees the live strategies, portfolios and halts in force, and the
  copy is consistent while the server writes;
- the engine's control files (lock, stop request) live beside the copy, so
  a replay never takes the live engine's lock;
- ``--state PATH`` reuses a scratch DB, for a replay that resumes after a
  crash. The live state DB itself is refused.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from stonks.core.clock import SYSTEM_CLOCK

REPLAYS_DIR = "engine_replays"


class ReplayStateError(ValueError):
    """The scratch state asked for is the live one, or cannot be made."""


@dataclass(frozen=True)
class ReplayState:
    #: The scratch state DB the replay reads and writes.
    path: Path
    #: The replay's own control folder (lock and stop files).
    control_dir: Path
    #: True when this call made the copy (False: an existing scratch DB).
    created: bool


def default_replay_path(live_state: str | Path, session: date, *, now: datetime) -> Path:
    """``<state dir>/engine_replays/<session>-<UTC stamp>/state.sqlite``."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return Path(live_state).parent / REPLAYS_DIR / f"{session.isoformat()}-{stamp}" / "state.sqlite"


def prepare_replay_state(
    live_state: str | Path,
    session: date,
    *,
    path: str | Path | None = None,
    now: datetime | None = None,
) -> ReplayState:
    """The scratch state for one replay: ``path`` if it exists, else a fresh
    copy of ``live_state`` at ``path`` (or the default path)."""
    live = Path(live_state)
    target = (
        Path(path)
        if path is not None
        else default_replay_path(live, session, now=now or SYSTEM_CLOCK.now())
    )
    if _same_file(target, live):
        raise ReplayStateError(
            f"{target} is the live state DB: a replay writes only to scratch state"
        )
    created = False
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy(live, target)
        created = True
    return ReplayState(path=target, control_dir=target.parent / "engine", created=created)


def _same_file(a: Path, b: Path) -> bool:
    if a.exists() and b.exists():
        return a.samefile(b)
    return a.resolve() == b.resolve()


def _copy(live: Path, target: Path) -> None:
    """SQLite online backup: one consistent snapshot while the server writes.
    A missing live DB gives an empty scratch DB (migrated by the engine's
    state open)."""
    dst = sqlite3.connect(target)
    try:
        if live.exists():
            src = sqlite3.connect(f"{live.resolve().as_uri()}?mode=ro", uri=True)
            try:
                src.backup(dst)
            finally:
                src.close()
            dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
