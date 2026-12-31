"""``portfolio_runs``: what one tick did to one portfolio (roadmap 15.5, S6).

The tick writes one row per portfolio it trades (a broker portfolio's paper
account is a portfolio of its own): the mode, the status, counts, whether a
risk halt was in force and which paper and auto subscriptions took part.
The auto gate counts a subscription's paper days from these rows
(:func:`stonks.accounts.paper.paper_days_completed`). A same-day re-run of
the same tick id replaces its row; a new tick id adds one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.store.state import SqliteState

RunMode = Literal["legacy", "paper", "auto"]
RunStatus = Literal["ok", "partial", "error", "noop", "paused"]

TABLE = "portfolio_runs"


@dataclass(frozen=True)
class PortfolioRun:
    tick_id: str
    portfolio_id: str
    as_of: date
    mode: RunMode
    status: RunStatus
    started_at: str
    finished_at: str
    orders_placed: int = 0
    fills: int = 0
    orders_rejected: int = 0
    #: A risk halt (circuit breaker, drawdown) was in force for the book.
    risk_breached: bool = False
    halted: Literal["buys", "all"] | None = None
    error: str | None = None
    paper_subscriptions: Sequence[str] = ()
    auto_subscriptions: Sequence[str] = ()
    #: The constructor (``method``) and every knob value of this run, flat
    #: (REQ-PORT-CON-16). ``None`` for rows before migration 109.
    construction: Mapping[str, Any] | None = None

    @classmethod
    def from_row(cls, row: Any) -> PortfolioRun:
        return cls(
            tick_id=row["tick_id"],
            portfolio_id=row["portfolio_id"],
            as_of=date.fromisoformat(row["as_of"]),
            mode=row["mode"],
            status=row["status"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            orders_placed=int(row["orders_placed"]),
            fills=int(row["fills"]),
            orders_rejected=int(row["orders_rejected"]),
            risk_breached=bool(row["risk_breached"]),
            halted=row["halted"],
            error=row["error"],
            paper_subscriptions=tuple(json.loads(row["paper_subscriptions_json"])),
            auto_subscriptions=tuple(json.loads(row["auto_subscriptions_json"])),
            construction=_construction(row),
        )


def runs_recorded(state: SqliteState) -> bool:
    """The table exists (migration 020)."""
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]))


def _construction(row: Any) -> dict[str, Any] | None:
    try:
        raw = row["construction_json"]
    except (IndexError, KeyError):  # a row from before migration 109
        return None
    return json.loads(raw) if raw else None


def _has_construction(state: SqliteState) -> bool:
    return any(r["name"] == "construction_json" for r in state.sql(f"PRAGMA table_info({TABLE})"))


def record_run(state: SqliteState, run: PortfolioRun) -> None:
    _record(state, run)
    if run.construction is not None and _has_construction(state):
        state.execute(
            f"UPDATE {TABLE} SET construction_json = ? WHERE tick_id = ? AND portfolio_id = ?",
            [json.dumps(dict(run.construction), sort_keys=True), run.tick_id, run.portfolio_id],
        )


def _record(state: SqliteState, run: PortfolioRun) -> None:
    state.execute(
        f"""
        INSERT INTO {TABLE}
            (tick_id, portfolio_id, as_of, mode, status, orders_placed, fills,
             orders_rejected, risk_breached, halted, error, paper_subscriptions_json,
             auto_subscriptions_json, started_at, finished_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (tick_id, portfolio_id) DO UPDATE SET
            mode = excluded.mode, status = excluded.status,
            orders_placed = excluded.orders_placed, fills = excluded.fills,
            orders_rejected = excluded.orders_rejected,
            risk_breached = excluded.risk_breached, halted = excluded.halted,
            error = excluded.error,
            paper_subscriptions_json = excluded.paper_subscriptions_json,
            auto_subscriptions_json = excluded.auto_subscriptions_json,
            finished_at = excluded.finished_at
        """,
        [
            run.tick_id,
            run.portfolio_id,
            run.as_of.isoformat(),
            run.mode,
            run.status,
            run.orders_placed,
            run.fills,
            run.orders_rejected,
            int(run.risk_breached),
            run.halted,
            run.error,
            json.dumps(sorted(run.paper_subscriptions)),
            json.dumps(sorted(run.auto_subscriptions)),
            run.started_at,
            run.finished_at,
        ],
    )


def last_decided(state: SqliteState, portfolio_id: str, before: date) -> date | None:
    """The newest day before ``before`` on which the portfolio's run could
    trade: it did not fail, was not paused, its strategies were scored and no
    full halt held it. ``None`` when there is no such run."""
    if not runs_recorded(state):
        return None
    rows = state.sql(
        f"SELECT MAX(as_of) AS day FROM {TABLE} r WHERE portfolio_id = ? AND as_of < ?"
        " AND status IN ('ok', 'partial', 'noop') AND COALESCE(halted, '') <> 'all'"
        # a run over one book keeps its summary at the top level
        " AND NOT EXISTS (SELECT 1 FROM tick_runs t WHERE t.id = r.tick_id AND 'not_scored' IN ("
        "json_extract(t.summary_json, '$.reason'),"
        " json_extract(t.summary_json, '$.portfolios.\"' || r.portfolio_id || '\".reason')))",
        [portfolio_id, before.isoformat()],
    )
    return date.fromisoformat(rows[0]["day"]) if rows[0]["day"] else None


def list_runs(state: SqliteState, portfolio_id: str, *, limit: int = 100) -> list[PortfolioRun]:
    """The portfolio's runs, newest first."""
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY as_of DESC, id DESC LIMIT ?",
        [portfolio_id, limit],
    )
    return [PortfolioRun.from_row(r) for r in rows]


@dataclass(frozen=True)
class KnobChange:
    """One construction knob of the latest run against the run before."""

    name: str
    value: Any
    #: The value the run before used (``None`` when it had no such knob).
    previous: Any = None
    changed: bool = False


@dataclass(frozen=True)
class ConstructionRecord:
    """How the latest run built the book and what changed since the run
    before (REQ-PORT-CON-16)."""

    portfolio_id: str
    tick_id: str
    as_of: date
    method: str | None
    knobs: tuple[KnobChange, ...]
    previous_tick_id: str | None = None
    previous_as_of: date | None = None
    #: The constructor changed too (the knobs then belong to another one).
    method_changed: bool = False


def construction_record(state: SqliteState, portfolio_id: str) -> ConstructionRecord | None:
    """The newest recorded construction of ``portfolio_id`` against the
    one before it, or ``None`` when no run recorded one."""
    if not runs_recorded(state) or not _has_construction(state):
        return None
    rows = state.sql(
        f"SELECT tick_id, as_of, construction_json FROM {TABLE}"
        " WHERE portfolio_id = ? AND construction_json IS NOT NULL"
        " ORDER BY as_of DESC, id DESC LIMIT 2",
        [portfolio_id],
    )
    if not rows:
        return None
    latest = dict(json.loads(rows[0]["construction_json"]))
    before = dict(json.loads(rows[1]["construction_json"])) if len(rows) > 1 else None
    method = latest.pop("method", None)
    previous_method = before.pop("method", None) if before is not None else None
    knobs = tuple(
        KnobChange(
            name=name,
            value=latest.get(name),
            previous=None if before is None else before.get(name),
            changed=before is not None and before.get(name) != latest.get(name),
        )
        for name in sorted(str(k) for k in {*latest, *(before or {})})
    )
    return ConstructionRecord(
        portfolio_id=portfolio_id,
        tick_id=rows[0]["tick_id"],
        as_of=date.fromisoformat(rows[0]["as_of"]),
        method=method,
        knobs=knobs,
        previous_tick_id=rows[1]["tick_id"] if before is not None else None,
        previous_as_of=date.fromisoformat(rows[1]["as_of"]) if before is not None else None,
        method_changed=before is not None and previous_method != method,
    )
