"""What one session of a record holds, read from the ledger.

The private layer of a sealed entry is exactly :func:`session_facts`, so
``stonks record verify`` can work it out again later and compare. Every
figure comes from tables that are only appended to or that the trading run
writes: the newest snapshot of the day (``portfolio_snapshots``), the
deposits and withdrawals (:func:`stonks.insights.flows.recorded_flows`),
the fills of the day (``fills``) and the stage changes
(``live_stage_changes``).

A split changes no value of a snapshot (the holdings scale, the price
scales back), so it changes no facts (REQ-LEAD-SEAL-8). A dividend the
broker corrects later changes the value of its day, and the next seal adds
a correction entry.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState

#: The facts of one session, the payload of a private ``session`` entry
#: without its ``kind``.
Facts = dict[str, Any]


def _has_table(state: SqliteState, name: str) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name]))


def ledger_sessions(state: SqliteState, portfolio_id: str) -> list[date]:
    """Every day the portfolio has a snapshot for, oldest first."""
    rows = state.sql(
        "SELECT DISTINCT as_of FROM portfolio_snapshots"
        " WHERE portfolio_id = ? AND as_of IS NOT NULL ORDER BY as_of",
        [portfolio_id],
    )
    return [date.fromisoformat(str(r["as_of"])[:10]) for r in rows]


def _value_on(state: SqliteState, portfolio_id: str, day: date) -> float | None:
    rows = state.sql(
        "SELECT total_value FROM portfolio_snapshots WHERE portfolio_id = ? AND as_of = ?"
        " ORDER BY id DESC LIMIT 1",
        [portfolio_id, day.isoformat()],
    )
    return float(rows[0]["total_value"]) if rows else None


def _value_before(state: SqliteState, portfolio_id: str, day: date) -> float | None:
    rows = state.sql(
        "SELECT total_value FROM portfolio_snapshots WHERE portfolio_id = ? AND as_of < ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [portfolio_id, day.isoformat()],
    )
    return float(rows[0]["total_value"]) if rows else None


def stage_on(state: SqliteState, portfolio_id: str, day: date) -> str:
    """The portfolio's live stage on ``day`` from its stage changes: the
    stage of the last change on or before it, the stage before the first
    change, else the stage it has now."""
    from stonks.production.live.stages import get_stage

    if not _has_table(state, "live_stage_changes"):
        return get_stage(state, portfolio_id)
    rows = state.sql(
        "SELECT from_stage, to_stage, created_at FROM live_stage_changes"
        " WHERE portfolio_id = ? ORDER BY id",
        [portfolio_id],
    )
    if not rows:
        return get_stage(state, portfolio_id)
    stage = str(rows[0]["from_stage"])
    for r in rows:
        if str(r["created_at"])[:10] <= day.isoformat():
            stage = str(r["to_stage"])
    return stage


def _flows(state: SqliteState, portfolio_id: str, day: date) -> list[dict[str, Any]]:
    from stonks.insights.flows import recorded_flows

    return [
        {"amount": f.signed, "currency": f.currency}
        for f in recorded_flows(state, portfolio_id)
        if f.day == day
    ]


def _fills(state: SqliteState, portfolio_id: str, day: date) -> list[dict[str, Any]]:
    rows = state.sql(
        f"SELECT f.ticker, {AS_TRADED}, f.fee FROM fills f"
        " WHERE f.portfolio_id = ? AND substr(f.filled_at, 1, 10) = ? ORDER BY f.id",
        [portfolio_id, day.isoformat()],
    )
    return [
        {
            "ticker": r["ticker"],
            "quantity": float(r["quantity"]),
            "price": float(r["price"]),
            "fee": float(r["fee"] or 0.0),
        }
        for r in rows
    ]


def session_facts(
    state: SqliteState, portfolio_id: str, day: date, versions: Mapping[str, str]
) -> Facts | None:
    """The facts of ``day`` for the portfolio, ``None`` without a snapshot
    of that day. ``base_value`` is the value of the session before, so the
    return follows from the private layer alone."""
    value = _value_on(state, portfolio_id, day)
    if value is None:
        return None
    fills = _fills(state, portfolio_id, day)
    return {
        "session": day.isoformat(),
        "value": value,
        "base_value": _value_before(state, portfolio_id, day),
        "cash_flows": _flows(state, portfolio_id, day),
        "fills": fills,
        "fees": round(sum(f["fee"] for f in fills), 10),
        "stage": stage_on(state, portfolio_id, day),
        "versions": dict(sorted(versions.items())),
    }


def session_return(facts: Mapping[str, Any]) -> float | None:
    """The session's return: ``V / (V_before + flows) - 1`` (a flow lands
    at the start of its day, as :func:`stonks.insights.returns.twr`).
    ``None`` without a base or when the base is not positive."""
    base = facts.get("base_value")
    if base is None:
        return None
    flow = sum(float(f["amount"]) for f in facts.get("cash_flows", ()))
    start = float(base) + flow
    if start <= 0:
        return None
    return float(facts["value"]) / start - 1.0
