"""What one session of a record holds, read from the ledger.

The private layer of a sealed entry is exactly :meth:`SessionLedger.facts`, so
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

from bisect import bisect_left
from collections.abc import Mapping
from datetime import date
from functools import cached_property
from typing import Any

from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState

#: The facts of one session, the payload of a private ``session`` entry
#: without its ``kind``.
Facts = dict[str, Any]


def _has_table(state: SqliteState, name: str) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name]))


class SessionLedger:
    """One portfolio's snapshots, deposits, fills and stage changes, read
    once, and the facts of any session worked out from them. The one place
    that says what a session holds."""

    def __init__(self, state: SqliteState, portfolio_id: str) -> None:
        self._state = state
        self._portfolio_id = portfolio_id
        #: The value of each snapshot day, days ascending. The newest snapshot of a day counts.
        self._values: dict[str, float] = {
            str(r["as_of"]): float(r["total_value"])
            for r in state.sql(
                "SELECT as_of, total_value FROM portfolio_snapshots"
                " WHERE portfolio_id = ? AND as_of IS NOT NULL ORDER BY as_of, id",
                [portfolio_id],
            )
        }
        self._days = list(self._values)
        self._flows = _flows_by_day(state, portfolio_id)
        self._fills = _fills_by_day(state, portfolio_id)
        self._stages = _stage_changes(state, portfolio_id)

    def sessions(self) -> list[date]:
        """Every day the portfolio has a snapshot for, oldest first."""
        return [date.fromisoformat(day[:10]) for day in self._days]

    def facts(self, day: date, versions: Mapping[str, str]) -> Facts | None:
        """The facts of ``day``, ``None`` without a snapshot of that day.
        ``base_value`` is the value of the session before, so the return
        follows from the private layer alone."""
        key = day.isoformat()
        value = self._values.get(key)
        if value is None:
            return None
        before = bisect_left(self._days, key)
        fills = [dict(f) for f in self._fills.get(key, ())]
        return {
            "session": key,
            "value": value,
            "base_value": self._values[self._days[before - 1]] if before else None,
            "cash_flows": [dict(f) for f in self._flows.get(key, ())],
            "fills": fills,
            "fees": round(sum(f["fee"] for f in fills), 10),
            "stage": self.stage(day),
            "versions": dict(sorted(versions.items())),
        }

    def stage(self, day: date) -> str:
        """The portfolio's live stage on ``day`` from its stage changes: the
        stage of the last change on or before it, the stage before the first
        change, else the stage it has now."""
        if not self._stages:
            return self._stage_now
        stage = self._stages[0][1]
        for changed_on, _, to_stage in self._stages:
            if changed_on <= day.isoformat():
                stage = to_stage
        return stage

    @cached_property
    def _stage_now(self) -> str:
        from stonks.production.live.stages import get_stage

        return get_stage(self._state, self._portfolio_id)


def _stage_changes(state: SqliteState, portfolio_id: str) -> list[tuple[str, str, str]]:
    """``(day, from, to)`` of each stage change, in the order they were made."""
    if not _has_table(state, "live_stage_changes"):
        return []
    rows = state.sql(
        "SELECT from_stage, to_stage, created_at FROM live_stage_changes"
        " WHERE portfolio_id = ? ORDER BY id",
        [portfolio_id],
    )
    return [(str(r["created_at"])[:10], str(r["from_stage"]), str(r["to_stage"])) for r in rows]


def _flows_by_day(state: SqliteState, portfolio_id: str) -> dict[str, list[dict[str, Any]]]:
    from stonks.insights.flows import recorded_flows

    out: dict[str, list[dict[str, Any]]] = {}
    for f in recorded_flows(state, portfolio_id):
        out.setdefault(f.day.isoformat(), []).append({"amount": f.signed, "currency": f.currency})
    return out


def _fills_by_day(state: SqliteState, portfolio_id: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for r in state.sql(
        f"SELECT f.ticker, {AS_TRADED}, f.fee, substr(f.filled_at, 1, 10) AS day FROM fills f"
        " WHERE f.portfolio_id = ? ORDER BY f.id",
        [portfolio_id],
    ):
        out.setdefault(str(r["day"]), []).append(
            {
                "ticker": r["ticker"],
                "quantity": float(r["quantity"]),
                "price": float(r["price"]),
                "fee": float(r["fee"] or 0.0),
            }
        )
    return out


def session_facts(
    state: SqliteState, portfolio_id: str, day: date, versions: Mapping[str, str]
) -> Facts | None:
    """:meth:`SessionLedger.facts` for one question. Ask one
    :class:`SessionLedger` about several days."""
    return SessionLedger(state, portfolio_id).facts(day, versions)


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
