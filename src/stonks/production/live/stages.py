"""The live stage of a portfolio (roadmap 19.9, design section 1).

Every portfolio stands on one stage on the way to real money::

    sim_paper -> gateway_readonly -> broker_paper -> live_small -> live_scale

- ``exchange_practice`` (REQ-EXEC-STAGE-1, owner decision LEAD24) takes the
  place of ``broker_paper`` at an exchange that has no test account, and
  nowhere else. Orders fill in Stonks from the exchange's live quotes and
  none is sent. A portfolio walks one of the two, never both: which one is
  the broker's own answer (``production.live.practice``), and
  :func:`change_stage` refuses the other.
- ``gateway_readonly`` (REQ-EXEC-STAGE-14, owner decision EXEC4): the
  broker gateway is connected, and account sync, reconcile and preview run
  against it, but no order is sent, not even a close (the account may hold
  positions Stonks does not own). Moving on to ``broker_paper`` needs its
  own gate report.

- A **promotion** moves exactly one stage up. It needs a gate report that
  passed, computed at that moment (``production.live.gates``). Who may
  promote (the owner, with a fresh second factor and a typed confirmation)
  is checked by the service layer before it calls :func:`change_stage`.
- A **demotion** moves any number of stages down with a reason. It needs no
  report: moving down only reduces risk (P28, P40).

Every change writes a ``live_stage_changes`` row first (append-only) and an
``audit_log`` row, then moves ``portfolios.live_stage``. A trigger refuses
any stage write without its log row. There is no automatic ramp: a dirty
week raises an alert and never changes the stage.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast, get_args

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.store.state import SqliteState

LiveStage = Literal[
    "sim_paper",
    "gateway_readonly",
    "broker_paper",
    "exchange_practice",
    "live_small",
    "live_scale",
]
Direction = Literal["promote", "demote"]

#: Every stage, lowest first. ``broker_paper`` and ``exchange_practice`` are
#: the same step (:func:`stage_index`).
STAGES: tuple[LiveStage, ...] = get_args(LiveStage)
#: Practice at an exchange that has no test account.
PRACTICE: LiveStage = "exchange_practice"
#: The stages that trade real money.
REAL_MONEY: frozenset[LiveStage] = frozenset({"live_small", "live_scale"})
#: The stages at which no order may reach a broker (REQ-EXEC-STAGE-14).
READ_ONLY: frozenset[LiveStage] = frozenset({"gateway_readonly"})
DEFAULT_STAGE: LiveStage = "sim_paper"

TABLE = "live_stage_changes"


class StageError(ValueError):
    """A stage change that breaks a rule (skips a stage, no report, ...)."""


@dataclass(frozen=True)
class StageChange:
    id: int
    portfolio_id: str
    from_stage: LiveStage
    to_stage: LiveStage
    direction: Direction
    actor: str
    reason: str
    gate_report: dict[str, Any] | None
    created_at: str


def stages_enabled(state: SqliteState) -> bool:
    """The state DB carries the stage tables (migration 037)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def stage_path(*, test_account: bool = True) -> tuple[LiveStage, ...]:
    """The stages a portfolio walks, lowest first. ``test_account``: its
    broker has one, so it practises in ``broker_paper``."""
    skipped = PRACTICE if test_account else "broker_paper"
    return tuple(s for s in STAGES if s != skipped)


def stage_index(stage: str) -> int:
    """How far up ``stage`` is. ``broker_paper`` and ``exchange_practice``
    stand on the same step."""
    if stage not in STAGES:
        raise StageError(f"unknown stage {stage!r}; stages are {', '.join(STAGES)}")
    known = cast(LiveStage, stage)
    return stage_path(test_account=known != PRACTICE).index(known)


def next_stage(stage: LiveStage, *, test_account: bool = True) -> LiveStage | None:
    """The stage a promotion leads to (``None`` from the top)."""
    path = stage_path(test_account=test_account)
    i = stage_index(stage)
    return path[i + 1] if i + 1 < len(path) else None


def trades_real_money(stage: LiveStage) -> bool:
    return stage in REAL_MONEY


def sends_orders(stage: LiveStage) -> bool:
    """Orders may reach a broker at ``stage`` (not at ``gateway_readonly``)."""
    return stage not in READ_ONLY


def real_money_books(state: SqliteState, strategy_id: str | None = None) -> int:
    """How many active portfolios at ``live_small`` or ``live_scale`` have
    an enabled approve or automatic follow (of ``strategy_id`` when given):
    the books whose orders are real money, whatever the system broker is.
    A paused follow counts too, so a ticket never understates real money.
    A fixed mix plan that orders at its broker counts as well, and belongs
    to no strategy (REQ-LEAD-PLAN-3)."""
    if not stages_enabled(state):
        return 0
    marks = ", ".join("?" * len(REAL_MONEY))
    where = "" if strategy_id is None else " AND s.strategy_id = ?"
    rows = state.sql(
        "SELECT COUNT(DISTINCT p.id) AS n FROM portfolios p"
        " JOIN subscriptions s ON s.portfolio_id = p.id"
        f" WHERE p.status = 'active' AND p.live_stage IN ({marks})"
        f" AND s.enabled = 1 AND s.mode IN ('approve', 'auto'){where}",
        [*sorted(REAL_MONEY), *([] if strategy_id is None else [strategy_id])],
    )
    follows = int(rows[0]["n"]) if rows else 0
    return follows + (_real_money_plans(state) if strategy_id is None else 0)


def _real_money_plans(state: SqliteState) -> int:
    """The portfolios at a real-money stage whose fixed mix plan orders at
    the broker (0 on a state DB before migration 158)."""
    if not state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'invest_plans'"):
        return 0
    marks = ", ".join("?" * len(REAL_MONEY))
    rows = state.sql(
        "SELECT COUNT(DISTINCT p.id) AS n FROM portfolios p"
        " JOIN invest_plans i ON i.portfolio_id = p.id"
        f" WHERE p.status = 'active' AND p.live_stage IN ({marks}) AND i.status != 'ended'"
        " AND json_extract(i.terms_json, '$.book') = 'broker'",
        sorted(REAL_MONEY),
    )
    return int(rows[0]["n"])


@dataclass(frozen=True)
class OtherFollows:
    """Other people's portfolios that trade a strategy, counted by follow
    mode and by whether their orders are real money. Never whose they are."""

    mode: str
    live: bool
    portfolios: int


def other_follows(state: SqliteState, strategy_id: str, user_id: str) -> list[OtherFollows]:
    """The active portfolios of everyone but ``user_id`` whose enabled follow
    of ``strategy_id`` places orders (an alerts-only follow trades nothing),
    real money first (REQ-STRAT-GATE-12). Counts only: nobody sees another
    person's portfolios by name (REQ-API-AUTH-18)."""
    stage = "p.live_stage" if stages_enabled(state) else "NULL"
    marks = ", ".join("?" * len(REAL_MONEY))
    rows = state.sql(
        "SELECT s.mode AS mode,"
        f" (s.mode != 'paper' AND COALESCE({stage}, '') IN ({marks})) AS live,"
        " COUNT(DISTINCT p.id) AS n"
        " FROM portfolios p JOIN subscriptions s ON s.portfolio_id = p.id"
        " WHERE p.status = 'active' AND p.owner_id != ? AND s.strategy_id = ?"
        " AND s.enabled = 1 AND s.mode != 'notify'"
        " GROUP BY 1, 2 ORDER BY 2 DESC, 1",
        [*sorted(REAL_MONEY), user_id, strategy_id],
    )
    return [OtherFollows(str(r["mode"]), bool(r["live"]), int(r["n"])) for r in rows]


def get_stage(state: SqliteState, portfolio_id: str) -> LiveStage:
    """The portfolio's stage (``sim_paper`` for an unknown portfolio or a
    state DB before migration 037)."""
    if not stages_enabled(state):
        return DEFAULT_STAGE
    rows = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [portfolio_id])
    if not rows or rows[0]["live_stage"] not in STAGES:
        return DEFAULT_STAGE
    return cast(LiveStage, rows[0]["live_stage"])


def stage_history(state: SqliteState, portfolio_id: str, limit: int = 100) -> list[StageChange]:
    """The portfolio's stage changes, newest first."""
    if not stages_enabled(state):
        return []
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY id DESC LIMIT ?",
        [portfolio_id, limit],
    )
    return [_change(r) for r in rows]


def real_money_start(state: SqliteState, portfolio_id: str) -> datetime | None:
    """When the portfolio last moved from paper to real money, or ``None``
    when no such change is on record."""
    for change in stage_history(state, portfolio_id, 10_000):  # newest first
        if trades_real_money(change.to_stage) and not trades_real_money(change.from_stage):
            return _moment(change.created_at)
    return None


def stage_timeline(state: SqliteState, portfolio_id: str) -> Callable[[datetime], LiveStage]:
    """The stage the portfolio stood on at a moment, from its logged
    changes. A change counts from its own second on."""
    changes = [
        (_moment(c.created_at), c) for c in reversed(stage_history(state, portfolio_id, 10_000))
    ]
    current = get_stage(state, portfolio_id)

    def at(when: datetime) -> LiveStage:
        stage = changes[0][1].from_stage if changes else current
        for moment, change in changes:
            if moment > when:
                break
            stage = change.to_stage
        return stage

    return at


def _moment(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    return at.replace(microsecond=0)


def change_stage(
    state: SqliteState,
    portfolio_id: str,
    to_stage: LiveStage,
    *,
    actor: str,
    reason: str,
    gate_report: dict[str, Any] | None = None,
    test_account: bool = True,
    clock: Clock = SYSTEM_CLOCK,
) -> StageChange:
    """Move the portfolio to ``to_stage`` and log it, in one transaction.

    A promotion goes one stage up and needs ``gate_report`` (a
    ``GateReport`` as a dict) for ``to_stage`` that passed. A demotion goes
    down any number of stages and ignores ``gate_report``. ``test_account``:
    the portfolio's broker has one. A stage of the other path is refused."""
    target = stage_index(to_stage)
    if to_stage not in stage_path(test_account=test_account):
        raise StageError(
            "exchange_practice is only for an exchange with no test account: this broker has"
            " one, so practise in broker_paper"
            if test_account
            else "this exchange has no test account: practise in exchange_practice"
        )
    if not isinstance(reason, str) or not reason.strip():
        raise StageError("a reason is required")
    if not isinstance(actor, str) or not actor.strip():
        raise StageError("an actor is required")
    with state.transaction():
        rows = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [portfolio_id])
        if not rows:
            raise StageError(f"portfolio {portfolio_id!r} not found")
        current = cast(LiveStage, rows[0]["live_stage"])
        now = stage_index(current)
        if target == now:
            raise StageError(
                f"the portfolio is already in {current}"
                if to_stage == current
                else f"{current} and {to_stage} are the same step: move down first"
            )
        direction: Direction = "promote" if target > now else "demote"
        report: dict[str, Any] | None = None
        if direction == "promote":
            if target != now + 1:
                raise StageError(
                    "move up one stage at a time:"
                    f" {current} leads to {next_stage(current, test_account=test_account)}"
                )
            if not gate_report:
                raise StageError(f"moving up to {to_stage} needs a gate report")
            if gate_report.get("target") != to_stage:
                raise StageError("the gate report is for another stage")
            if not gate_report.get("passed"):
                raise StageError(f"the gate to {to_stage} did not pass")
            report = gate_report
        created = iso_now(clock)
        cur = state.execute(
            f"INSERT INTO {TABLE} (portfolio_id, from_stage, to_stage, direction, actor,"
            " reason, gate_report_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                portfolio_id,
                current,
                to_stage,
                direction,
                actor.strip(),
                reason.strip(),
                json.dumps(report, sort_keys=True, default=str) if report is not None else None,
                created,
            ],
        )
        state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [to_stage, portfolio_id])
        AuditLog(state).record(
            actor,
            f"live.stage_{direction}d",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={
                "from_stage": current,
                "to_stage": to_stage,
                "reason": reason.strip(),
                "change_id": cur.lastrowid,
            },
        )
        row = state.sql(f"SELECT * FROM {TABLE} WHERE id = ?", [cur.lastrowid])[0]
    return _change(row)


def _change(row: Any) -> StageChange:
    raw = row["gate_report_json"]
    return StageChange(
        id=int(row["id"]),
        portfolio_id=row["portfolio_id"],
        from_stage=row["from_stage"],
        to_stage=row["to_stage"],
        direction=row["direction"],
        actor=row["actor"],
        reason=row["reason"],
        gate_report=json.loads(raw) if raw else None,
        created_at=row["created_at"],
    )
