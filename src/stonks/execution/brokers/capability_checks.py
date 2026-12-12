"""The last answer a portfolio's broker gave for a capability that is only
known by asking (REQ-ADV-OPTLIVE-12).

A protocol says what a broker can do (``capability_report``). Some answers
depend on the account: without the IBKR options data add-on, option quotes
come back empty. The job that asks records the answer here, and the gate
and the portfolio page read it. One row per portfolio and capability
(migration 089). Before that migration nothing is recorded or read.
"""

from __future__ import annotations

from dataclasses import dataclass

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.brokers.capability_checks")

TABLE = "broker_capability_checks"
#: Option quotes came back (``False``: none did).
OPTION_QUOTES = "option_quotes"


@dataclass(frozen=True)
class CapabilityCheck:
    portfolio_id: str
    capability: str
    available: bool
    detail: str | None
    checked_at: str


def _has_table(state: SqliteState) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]))


def record_check(
    state: SqliteState,
    portfolio_id: str,
    capability: str,
    available: bool,
    detail: str | None = None,
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Keep the broker's latest answer. Never raises: a failed write is
    logged, and the caller's run goes on."""
    try:
        if not _has_table(state):
            return
        state.execute(
            f"INSERT INTO {TABLE} (portfolio_id, capability, available, detail, checked_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (portfolio_id, capability) DO UPDATE SET"
            " available = excluded.available, detail = excluded.detail,"
            " checked_at = excluded.checked_at",
            [portfolio_id, capability, int(available), detail, iso_now(clock)],
        )
    except Exception as exc:
        _log.warning(
            "broker.capability_check_not_recorded",
            portfolio_id=portfolio_id,
            capability=capability,
            error=str(exc),
        )


def last_check(state: SqliteState, portfolio_id: str, capability: str) -> CapabilityCheck | None:
    """The latest answer, or ``None`` when never asked."""
    if not _has_table(state):
        return None
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? AND capability = ?",
        [portfolio_id, capability],
    )
    if not rows:
        return None
    r = rows[0]
    return CapabilityCheck(
        portfolio_id=r["portfolio_id"],
        capability=r["capability"],
        available=bool(r["available"]),
        detail=r["detail"],
        checked_at=r["checked_at"],
    )
