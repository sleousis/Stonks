"""Stop one strategy in one portfolio (owner decision PORT5, REQ-PORT-HALT-23).

A ``strategy_stops`` row stops a strategy's new orders in one portfolio:
its buys and short sales are dropped there, its exits (sells of longs,
covers) still go through, and the positions it holds stay. Stopping a
strategy for everyone stays the admin registry action (retire, back on
trial).

- :func:`stop_strategy` opens a stop (idempotent while one is open);
- :func:`resume_strategy` is the logged resume: an actor and a reason,
  once (a trigger refuses any other change, and every delete);
- :func:`stopped_strategies` is what the trading run and the intraday
  engine read for a portfolio;
- :func:`gate_stopped` drops the opening orders of stopped strategies.

Who may stop what is the app layer's job (``stonks.app.halts``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.types import Order
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.strategy_stops")

TABLE = "strategy_stops"
#: The gate name decisions and logs carry.
GATE = "strategy_stop"


class StrategyStopError(ValueError):
    """A stop request that breaks a rule (missing reason, resumed twice, ...)."""


@dataclass(frozen=True)
class StrategyStop:
    id: int
    portfolio_id: str
    strategy_id: str
    user_id: str
    reason: str
    stopped_by: str
    stopped_at: str
    cleared_at: str | None = None
    cleared_by: str | None = None
    clear_reason: str | None = None

    @property
    def active(self) -> bool:
        return self.cleared_at is None

    @classmethod
    def from_row(cls, row: Any) -> StrategyStop:
        return cls(
            id=int(row["id"]),
            portfolio_id=row["portfolio_id"],
            strategy_id=row["strategy_id"],
            user_id=row["user_id"],
            reason=row["reason"],
            stopped_by=row["stopped_by"],
            stopped_at=row["stopped_at"],
            cleared_at=row["cleared_at"],
            cleared_by=row["cleared_by"],
            clear_reason=row["clear_reason"],
        )


def stops_enabled(state: SqliteState) -> bool:
    """The state DB carries the table (migration 069)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def _now() -> str:
    return SYSTEM_CLOCK.now().isoformat()


def _required(value: str | None, what: str) -> str:
    text = (value or "").strip()
    if not text:
        raise StrategyStopError(f"a strategy stop needs a {what}")
    return text


def get_stop(state: SqliteState, stop_id: int) -> StrategyStop:
    rows = state.sql(f"SELECT * FROM {TABLE} WHERE id = ?", [stop_id])
    if not rows:
        raise StrategyStopError(f"no strategy stop with id {stop_id}")
    return StrategyStop.from_row(rows[0])


def stop_strategy(
    state: SqliteState,
    *,
    portfolio_id: str,
    strategy_id: str,
    user_id: str,
    actor: str,
    reason: str,
) -> tuple[StrategyStop, bool]:
    """Open a stop; ``(stop, created)``. An open one is returned as it is."""
    reason_ = _required(reason, "reason")
    actor_ = _required(actor, "actor")
    with state.transaction():
        rows = state.sql(
            f"SELECT * FROM {TABLE} WHERE portfolio_id = ? AND strategy_id = ?"
            " AND cleared_at IS NULL",
            [portfolio_id, strategy_id],
        )
        if rows:
            return StrategyStop.from_row(rows[0]), False
        cur = state.execute(
            f"INSERT INTO {TABLE} (portfolio_id, strategy_id, user_id, reason, stopped_by,"
            " stopped_at) VALUES (?, ?, ?, ?, ?, ?)",
            [portfolio_id, strategy_id, user_id, reason_, actor_, _now()],
        )
        created = get_stop(state, int(cur.lastrowid or 0))
    _log.warning(
        "strategy_stop.opened",
        stop_id=created.id,
        portfolio_id=portfolio_id,
        strategy_id=strategy_id,
        actor=actor_,
    )
    return created, True


def resume_strategy(state: SqliteState, stop_id: int, *, actor: str, reason: str) -> StrategyStop:
    """Close an open stop with who and why."""
    actor_ = _required(actor, "actor")
    reason_ = _required(reason, "reason")
    with state.transaction():
        stop = get_stop(state, stop_id)
        if not stop.active:
            raise StrategyStopError(f"strategy stop {stop_id} was already resumed")
        state.execute(
            f"UPDATE {TABLE} SET cleared_at = ?, cleared_by = ?, clear_reason = ?"
            " WHERE id = ? AND cleared_at IS NULL",
            [_now(), actor_, reason_, stop_id],
        )
        resumed = get_stop(state, stop_id)
    _log.warning("strategy_stop.resumed", stop_id=stop_id, actor=actor_)
    return resumed


def list_stops(
    state: SqliteState, *, include_cleared: bool = False, user_id: str | None = None
) -> list[StrategyStop]:
    """Stops, newest first: open ones only unless ``include_cleared``."""
    if not stops_enabled(state):
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if not include_cleared:
        clauses.append("cleared_at IS NULL")
    if user_id is not None:
        clauses.append("user_id = ?")
        params.append(user_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = state.sql(f"SELECT * FROM {TABLE}{where} ORDER BY id DESC", params)
    return [StrategyStop.from_row(r) for r in rows]


def stopped_strategies(state: SqliteState, portfolio_ids: Iterable[str | None]) -> set[str]:
    """The strategies stopped in any of ``portfolio_ids`` (a broker
    portfolio's stop also stops its paper account). Without the table: none."""
    ids = sorted({p for p in portfolio_ids if p})
    if not ids or not stops_enabled(state):
        return set()
    marks = ", ".join("?" * len(ids))
    rows = state.sql(
        f"SELECT DISTINCT strategy_id FROM {TABLE}"
        f" WHERE cleared_at IS NULL AND portfolio_id IN ({marks})",
        ids,
    )
    return {str(r["strategy_id"]) for r in rows}


def reduces(order: Order) -> bool:
    """A sell of a long or a cover of a short (never a short sale)."""
    if order.position_effect is not None:
        return order.position_effect == "close"
    return order.side == "sell"


def gate_stopped(orders: Sequence[Order], stopped: set[str]) -> tuple[list[Order], list[Order]]:
    """``(kept, dropped)``: the opening orders of a stopped strategy are
    dropped, its exits and every other strategy's orders are kept."""
    if not stopped:
        return list(orders), []
    kept: list[Order] = []
    dropped: list[Order] = []
    for o in orders:
        if o.strategy_id in stopped and not reduces(o):
            dropped.append(o)
        else:
            kept.append(o)
    return kept, dropped
