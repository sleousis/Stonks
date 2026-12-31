"""The exact version on trial, rerun once a week over the days since it
went on trial (REQ-LEAD-GAP-9, P12).

A strategy on trial keeps a test book that decides once a day with the
data of that day. This rerun is a backtest of the same version from the
day it went on trial, with today's data. The two lines together show how
much late or revised data changes a result.

- **It counts no look.** The rerun chooses nothing and tests no setting.
  It writes to its own two tables only, never to the trial ledger, the lab
  runs or the look counts.
- **Revised data is named.** The same version with the same code gives the
  same past, unless the data behind it was revised. When a day's return
  differs from the last rerun, the day is stored with its old and its new
  value for good (``trial_rerun_moves``). After an update of Stonks or of
  the fitted model the version is another one, and nothing is compared.

An approved strategy that somebody follows on paper is rerun too, from the
day it last went on trial, so the follower sees their result next to it
(REQ-LEAD-GAP-2).

A strategy that cannot be rerun keeps its reason, and the others still run.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.types import Portfolio as Book
from stonks.logging import get_logger
from stonks.production.live.record import BacktestRunner, ReplayRun
from stonks.registry.store import StrategyHandle, StrategyRegistry
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.trial_rerun")

#: A day's return that differs by less is the same figure (float noise).
SAME = 1e-7


@dataclass(frozen=True)
class RerunMove:
    """A past value that revised data moved. Growth of 1 since the start."""

    day: date
    old_growth: float
    new_growth: float
    found_at: str


@dataclass(frozen=True)
class TrialRerun:
    strategy_id: str
    on_trial_since: date
    ran_at: str
    #: The last session it covers (``None``: it did not run).
    through: date | None = None
    #: Why it did not run, in one sentence.
    missing: str | None = None
    #: ``(day, growth of 1)`` from the day it went on trial.
    points: tuple[tuple[date, float], ...] = ()
    #: Every past value a rerun of this trial moved, oldest find first.
    moves: tuple[RerunMove, ...] = ()


@dataclass
class RerunSummary:
    ran: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    moved: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ran": len(self.ran), "failed": self.failed, "moved": self.moved}


def on_trial_since(state: SqliteState, strategy_id: str) -> date:
    """The day of the strategy's newest move to ``shadow``."""
    rows = state.sql(
        "SELECT MAX(created_at) AS at FROM status_changes"
        " WHERE strategy_id = ? AND kind = 'status' AND to_status = 'shadow'",
        [strategy_id],
    )
    at = rows[0]["at"] if rows else None
    if not at:
        at = state.sql("SELECT created_at FROM strategies WHERE id = ?", [strategy_id])[0][0]
    parsed = datetime.fromisoformat(at)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC).date()


def version_id(handle: StrategyHandle, model_version: int | None, code: str | None) -> str:
    """The exact version: its class, settings, fitted model and code."""
    parts = [handle.class_path, handle.params, handle.artifact_sha256, model_version, code]
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def reruns_due(state: SqliteState, registry: StrategyRegistry) -> list[StrategyHandle]:
    """Every strategy on trial, then each approved one that a portfolio
    follows on paper."""
    followed = {
        r["strategy_id"]
        for r in state.sql(
            "SELECT DISTINCT strategy_id FROM subscriptions WHERE enabled = 1 AND mode = 'paper'"
            " AND portfolio_id IS NOT NULL AND weight > 0"
        )
    }
    active = [h for h in registry.list_all(status="active") if h.id in followed]
    return [*registry.list_all(status="shadow"), *active]


def rerun_trials(
    state: SqliteState,
    registry: StrategyRegistry,
    run: BacktestRunner,
    *,
    through: date,
    initial_cash: float,
    code: str | None = None,
    model_version: Callable[[str], int | None] = lambda _: None,
    clock: Clock = SYSTEM_CLOCK,
) -> RerunSummary:
    """Rerun every strategy of :func:`reruns_due` through ``through`` and store the
    result. ``run`` is the lab's backtest with the costs of a test."""
    out = RerunSummary()
    for handle in reruns_due(state, registry):
        since = on_trial_since(state, handle.id)
        if through <= since:
            continue  # its first full session is still ahead
        version = version_id(handle, model_version(handle.id), code)
        try:
            found = run(
                [registry.load(handle.id)],
                [1.0],
                Book(cash=initial_cash, positions={}),
                since,
                through,
                None,  # the currency its names trade in, as in its test
            )
            if isinstance(found, str):
                raise ValueError(found)
            points = _growth(ReplayRun.of(found))
        except Exception as exc:  # one strategy never stops the others
            _log.warning("trial_rerun.failed", strategy=handle.id, error=str(exc))
            _keep_reason(state, handle.id, version, since, clock)
            out.failed.append(handle.id)
            continue
        moves = _moves(_stored_points(state, handle.id, version, since), points)
        _store(state, handle.id, version, since, points, moves, clock)
        out.ran.append(handle.id)
        if moves:
            out.moved[handle.id] = len(moves)
    return out


def _growth(found: ReplayRun) -> list[tuple[date, float]]:
    if not found.curve or float(found.curve[0]) <= 0:
        raise ValueError("no prices since it went on trial")
    base = float(found.curve[0])
    return [
        (d.date() if isinstance(d, datetime) else d, float(v) / base)
        for d, v in zip(found.dates, found.curve, strict=False)
    ]


def _moves(
    old: Sequence[tuple[date, float]], new: Sequence[tuple[date, float]]
) -> list[tuple[date, float, float]]:
    """The past days whose own return changed. A day after one of them has
    another value too, but only because of it, so it is not named."""
    before = dict(old)
    after = dict(new)
    shared = sorted(before.keys() & after.keys())
    out: list[tuple[date, float, float]] = []
    for prev, day in zip(shared, shared[1:], strict=False):
        was = before[day] / before[prev] - 1.0
        now = after[day] / after[prev] - 1.0
        if abs(was - now) > SAME:
            out.append((day, before[day], after[day]))
    return out


def _stored_points(
    state: SqliteState, strategy_id: str, version: str, since: date
) -> list[tuple[date, float]]:
    rows = state.sql(
        "SELECT points_json FROM trial_reruns"
        " WHERE strategy_id = ? AND version = ? AND on_trial_since = ?",
        [strategy_id, version, since.isoformat()],
    )
    return _points(rows[0]["points_json"]) if rows else []


def _points(text: str) -> list[tuple[date, float]]:
    return [(date.fromisoformat(d), float(v)) for d, v in json.loads(text)]


def _store(
    state: SqliteState,
    strategy_id: str,
    version: str,
    since: date,
    points: Sequence[tuple[date, float]],
    moves: Sequence[tuple[date, float, float]],
    clock: Clock,
) -> None:
    now = iso_now(clock)
    with state.transaction():
        state.execute(
            "INSERT INTO trial_reruns (strategy_id, version, on_trial_since, through, missing,"
            " points_json, ran_at) VALUES (?, ?, ?, ?, NULL, ?, ?)"
            " ON CONFLICT (strategy_id, version, on_trial_since) DO UPDATE SET"
            " through = excluded.through, missing = NULL, points_json = excluded.points_json,"
            " ran_at = excluded.ran_at",
            [
                strategy_id,
                version,
                since.isoformat(),
                points[-1][0].isoformat(),
                json.dumps([[d.isoformat(), v] for d, v in points]),
                now,
            ],
        )
        for day, old, new in moves:
            state.execute(
                "INSERT INTO trial_rerun_moves (strategy_id, version, on_trial_since, day,"
                " old_growth, new_growth, found_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [strategy_id, version, since.isoformat(), day.isoformat(), old, new, now],
            )


def _keep_reason(
    state: SqliteState, strategy_id: str, version: str, since: date, clock: Clock
) -> None:
    """A rerun that failed keeps the points of the last one that worked."""
    state.execute(
        "INSERT INTO trial_reruns (strategy_id, version, on_trial_since, through, missing,"
        " points_json, ran_at) VALUES (?, ?, ?, NULL, ?, '[]', ?)"
        " ON CONFLICT (strategy_id, version, on_trial_since) DO UPDATE SET"
        " missing = excluded.missing, ran_at = excluded.ran_at",
        [
            strategy_id,
            version,
            since.isoformat(),
            "the last rerun failed, the server log says why",
            iso_now(clock),
        ],
    )


def latest_rerun(state: SqliteState, strategy_id: str) -> TrialRerun | None:
    """The newest rerun of the strategy's newest trial, with every past
    value that revised data moved during that trial."""
    rows = state.sql(
        "SELECT * FROM trial_reruns WHERE strategy_id = ?"
        " ORDER BY on_trial_since DESC, ran_at DESC LIMIT 1",
        [strategy_id],
    )
    if not rows:
        return None
    r = rows[0]
    moves = state.sql(
        "SELECT day, old_growth, new_growth, found_at FROM trial_rerun_moves"
        " WHERE strategy_id = ? AND on_trial_since = ? ORDER BY id",
        [strategy_id, r["on_trial_since"]],
    )
    return TrialRerun(
        strategy_id=strategy_id,
        on_trial_since=date.fromisoformat(r["on_trial_since"]),
        ran_at=r["ran_at"],
        through=date.fromisoformat(r["through"]) if r["through"] else None,
        missing=r["missing"],
        points=tuple(_points(r["points_json"])),
        moves=tuple(
            RerunMove(
                day=date.fromisoformat(m["day"]),
                old_growth=float(m["old_growth"]),
                new_growth=float(m["new_growth"]),
                found_at=m["found_at"],
            )
            for m in moves
        ),
    )
