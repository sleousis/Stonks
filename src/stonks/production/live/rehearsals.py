"""Rehearsals before real money (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8).

The gate from ``broker_paper`` to ``live_small`` (design section 1, "gate
1 report") asks that the owner has rehearsed, at the broker's paper
account, what goes wrong in real life:

- ``reauth``: the weekly re-authentication of the gateway handled;
- ``gateway_restart``: the gateway restarted during a session;
- ``forced_disconnect``: the connection cut on purpose and recovered;
- ``broker_outage``: the broker outage drill (``docs/runbooks/broker-outage.md``);
- ``downtime``: the PC off for a full session with open paper positions,
  before the first real-money stage and once a year after (REQ-EXEC-DOWN-8).

A person does the rehearsal (restart the gateway, pull the cable, turn the
PC off). Afterwards ``stonks live rehearsal record`` (or the API) lets
Stonks check the outcome itself, and stores one ``live_rehearsals`` row
(state migration 153) with each check:

- ``stage``: the portfolio trades at the broker's paper account or above
  (the time-off drill: exactly ``broker_paper``, so the positions are
  paper). ``exchange_practice`` counts the same;
- ``gateway``: the broker answers, logged in on the right account;
- ``reconcile``: every open order synced with nothing left unknown, and no
  broker drift halt in force: recovered without drift;
- for ``downtime`` also ``positions`` (the book holds some) and ``stops``
  (each one still has a stop the broker confirms).

A rehearsal passes when every check passes. Rows are never changed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal, get_args

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.corporate_actions import CorporateActions
from stonks.core.progress import counted
from stonks.logging import get_logger
from stonks.production.corporate_actions import ActionsFor
from stonks.production.live.stages import PRACTICE, get_stage, stage_index
from stonks.production.ownership import manual_positions, owned_positions, traded_tickers
from stonks.store.state import SqliteState

__all__ = [
    "GATE_REHEARSALS",
    "KIND_TITLES",
    "REHEARSAL_KINDS",
    "Rehearsal",
    "RehearsalCheck",
    "RehearsalKind",
    "latest_rehearsal",
    "record_rehearsal",
    "rehearsals",
    "verify_rehearsal",
]

_log = get_logger("stonks.production.live.rehearsals")

TABLE = "live_rehearsals"
RehearsalKind = Literal[
    "reauth", "gateway_restart", "forced_disconnect", "broker_outage", "downtime"
]
REHEARSAL_KINDS: tuple[str, ...] = get_args(RehearsalKind)
#: What the gate to ``live_small`` checks besides the time-off drill.
GATE_REHEARSALS: tuple[RehearsalKind, ...] = (
    "reauth",
    "gateway_restart",
    "forced_disconnect",
    "broker_outage",
)
KIND_TITLES: dict[str, str] = {
    "reauth": "weekly re-authentication",
    "gateway_restart": "gateway restart",
    "forced_disconnect": "forced disconnect",
    "broker_outage": "broker outage drill",
    "downtime": "time-off drill",
}
_EPS = 1e-9


@dataclass(frozen=True)
class RehearsalCheck:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class Rehearsal:
    id: int
    portfolio_id: str
    kind: str
    ran_at: datetime
    ran_by: str
    stage: str | None
    passed: bool
    checks: tuple[RehearsalCheck, ...]
    note: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> Rehearsal:
        try:
            raw = json.loads(row["checks_json"] or "[]")
        except ValueError:
            raw = []
        checks = tuple(
            RehearsalCheck(str(c.get("name")), bool(c.get("ok")), str(c.get("detail") or ""))
            for c in raw
            if isinstance(c, dict)
        )
        when = datetime.fromisoformat(str(row["ran_at"]))
        return cls(
            id=int(row["id"]),
            portfolio_id=str(row["portfolio_id"]),
            kind=str(row["kind"]),
            ran_at=when if when.tzinfo else when.replace(tzinfo=UTC),
            ran_by=str(row["ran_by"]),
            stage=row["stage"],
            passed=bool(row["passed"]),
            checks=checks,
            note=row["note"],
        )


def recorded(state: SqliteState) -> bool:
    """The state DB carries the table (migration 153)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def _kind(kind: str) -> RehearsalKind:
    if kind not in REHEARSAL_KINDS:
        raise ValueError(f"unknown rehearsal {kind!r}: one of {', '.join(REHEARSAL_KINDS)}")
    return kind  # type: ignore[return-value]


# ---- the checks -----------------------------------------------------------------------


def _stage_check(state: SqliteState, portfolio_id: str, kind: str) -> RehearsalCheck:
    stage = get_stage(state, portfolio_id)
    if kind == "downtime":
        ok = stage in ("broker_paper", PRACTICE)
        need = "the paper or practice stage, so the positions are paper"
    else:
        ok = stage_index(stage) >= stage_index("broker_paper")
        need = "the broker's paper account (broker_paper) or above"
    detail = f"the portfolio is in {stage}" + ("" if ok else f": the rehearsal needs {need}")
    return RehearsalCheck("stage", ok, detail)


def _gateway_check(broker: object | None) -> RehearsalCheck:
    if broker is None:
        return RehearsalCheck("gateway", False, "the portfolio trades at no broker")
    probe = getattr(broker, "login_check", None)
    if not callable(probe):
        return RehearsalCheck("gateway", True, "this broker has no login check: reconcile only")
    try:
        found = probe()
    except Exception as exc:
        return RehearsalCheck("gateway", False, f"the gateway did not answer: {exc}")
    connected = bool(getattr(found, "connected", getattr(found, "ok", False)))
    fault = getattr(found, "fault", None)
    ok = connected and fault is None
    detail = str(getattr(found, "detail", "") or ("logged in" if ok else "not connected"))
    return RehearsalCheck("gateway", ok, detail)


def _reconcile_check(
    state: SqliteState, broker: object | None, portfolio_id: str, today: date
) -> RehearsalCheck:
    from stonks.execution.reconcile import startup_reconcile
    from stonks.production.halts import active_halts, halts_enabled

    if broker is None:
        return RehearsalCheck("reconcile", False, "the portfolio trades at no broker")
    try:
        found = startup_reconcile(broker, state, portfolio_id=portfolio_id)  # type: ignore[arg-type]
    except Exception as exc:
        return RehearsalCheck("reconcile", False, f"the reconcile could not run: {exc}")
    problems: list[str] = []
    if found.unresolved:
        problems.append(f"{counted(len(found.unresolved), 'order')} still unknown")
    lost = [c for c in found.summary.unknown_orders if c not in found.unresolved]
    if lost:
        problems.append(f"the broker did not know {counted(len(lost), 'open order')} of the ledger")
    if found.summary.failed_orders:
        problems.append(f"{counted(len(found.summary.failed_orders), 'order')} could not be read")
    if halts_enabled(state):
        drift = [
            h
            for h in active_halts(state, today, portfolio_id=portfolio_id)
            if h.kind == "broker_drift"
        ]
        if drift:
            problems.append("a broker drift halt is in force")
    if problems:
        return RehearsalCheck("reconcile", False, ", ".join(problems))
    s = found.summary
    return RehearsalCheck(
        "reconcile",
        True,
        f"no drift: checked {s.orders_checked} orders, booked {s.fills_inserted} fills",
    )


def _stop_checks(
    state: SqliteState,
    portfolio_id: str,
    today: date,
    settings_for: Any,
    actions: CorporateActions | None,
) -> list[RehearsalCheck]:
    from stonks.production.live.unprotected import unprotected_positions

    held = {
        t: q
        for t, q in {
            **owned_positions(state, portfolio_id, actions, on=today),
            **manual_positions(state, portfolio_id, actions, on=today),
        }.items()
        if abs(q) > _EPS
    }
    if not held:
        return [
            RehearsalCheck(
                "positions", False, "the book holds no position: open some at broker paper first"
            )
        ]
    positions = RehearsalCheck("positions", True, f"{counted(len(held), 'position')} held")
    if actions is None:
        # a stop from before a split nobody could read would pass as whole
        detail = "the stock splits could not be read, so no stop could be checked: try again"
        return [positions, RehearsalCheck("stops", False, detail)]
    gaps = [
        p
        for p in unprotected_positions(
            state, portfolio_id, settings_for=settings_for, on=today, actions=actions
        )
        if p.holder != "outside"
    ]
    if gaps:
        names = ", ".join(sorted({p.ticker for p in gaps}))
        return [
            positions,
            RehearsalCheck("stops", False, f"no confirmed stop at the broker: {names}"),
        ]
    return [positions, RehearsalCheck("stops", True, "every position kept its stop at the broker")]


def verify_rehearsal(
    state: SqliteState,
    portfolio_id: str,
    kind: str,
    broker: object | None,
    *,
    actions_for: ActionsFor,
    settings_for: Callable[[str | None], Any] | None = None,
    today: date | None = None,
) -> list[RehearsalCheck]:
    """Stonks' own checks after a person ran rehearsal ``kind``. Reads the
    broker and reconciles orders; never sends an order."""
    kind = _kind(kind)
    day = today or SYSTEM_CLOCK.now().date()
    checks = [
        _stage_check(state, portfolio_id, kind),
        _gateway_check(broker),
        _reconcile_check(state, broker, portfolio_id, day),
    ]
    if kind == "downtime":
        if settings_for is None:
            from stonks.config import RiskPolicy
            from stonks.production.live.stop_choice import stop_settings_for

            settings_for = stop_settings_for(state, RiskPolicy(), portfolio_id)
        tickers = traded_tickers(state, [portfolio_id])
        checks += _stop_checks(state, portfolio_id, day, settings_for, actions_for(tickers))
    return checks


# ---- the record -----------------------------------------------------------------------


def record_rehearsal(
    state: SqliteState,
    portfolio_id: str,
    kind: str,
    checks: Sequence[RehearsalCheck],
    *,
    ran_by: str,
    note: str | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> Rehearsal:
    """Store one rehearsal with its checks. It passes when every check
    passes (and there is at least one)."""
    kind = _kind(kind)
    passed = bool(checks) and all(c.ok for c in checks)
    cur = state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, kind, ran_at, ran_by, stage, passed, checks_json,"
        " note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            portfolio_id,
            kind,
            clock.now().astimezone(UTC).isoformat(),
            ran_by,
            get_stage(state, portfolio_id),
            int(passed),
            json.dumps([asdict(c) for c in checks]),
            (note or "").strip()[:500] or None,
        ],
    )
    rid = int(cur.lastrowid or 0)
    _log.info(
        "rehearsal.recorded", portfolio_id=portfolio_id, kind=kind, passed=passed, ran_by=ran_by
    )
    return Rehearsal.from_row(state.sql(f"SELECT * FROM {TABLE} WHERE id = ?", [rid])[0])


def rehearsals(state: SqliteState, portfolio_id: str, *, limit: int = 50) -> list[Rehearsal]:
    """The portfolio's rehearsals, newest first."""
    if not recorded(state):
        return []
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY ran_at DESC, id DESC LIMIT ?",
        [portfolio_id, limit],
    )
    return [Rehearsal.from_row(r) for r in rows]


def latest_rehearsal(
    state: SqliteState, portfolio_ids: Sequence[str], kind: str
) -> Rehearsal | None:
    """The newest rehearsal of ``kind`` on any of ``portfolio_ids``, passed
    or not: a failed one after a pass supersedes it."""
    if not recorded(state) or not portfolio_ids:
        return None
    marks = ", ".join("?" for _ in portfolio_ids)
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE kind = ? AND portfolio_id IN ({marks})"
        " ORDER BY ran_at DESC, id DESC LIMIT 1",
        [_kind(kind), *portfolio_ids],
    )
    return Rehearsal.from_row(rows[0]) if rows else None


def owner_portfolios(state: SqliteState, portfolio_id: str) -> list[str]:
    """``portfolio_id`` and the other portfolios of its owner: the time-off
    drill proves the owner's set-up (PC, gateway, broker stops), so one on
    any of their paper books counts for each."""
    rows = state.sql(
        "SELECT p.id FROM portfolios p JOIN portfolios me ON me.owner_id IS p.owner_id"
        " WHERE me.id = ?",
        [portfolio_id],
    )
    found = [str(r["id"]) for r in rows]
    return found if portfolio_id in found else [portfolio_id, *found]
