"""What happened to a real-money record, in one list (REQ-LEAD-GAP-6).

A change of strategy, model version, weight, limit or amount, a deposit, a
withdrawal, a manual order, a halt and a stage move are each kept in their
own table. :func:`record_events` reads them together for one portfolio, so
the record's chart marks them and lists them below it, each with its date
and reason.

None of them restarts or shortens the record: the record is the stored
sessions of ``live_record_days`` from the first live day
(:func:`stonks.production.live.record.first_live_day`), and nothing here
writes or removes one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.store.state import SqliteState

EventKind = Literal[
    "strategy",
    "model_version",
    "weight",
    "limit",
    "amount",
    "deposit",
    "withdrawal",
    "manual_order",
    "halt",
    "stage",
]

#: Each kind in everyday words.
KIND_WORDS: dict[EventKind, str] = {
    "strategy": "Strategy changed",
    "model_version": "Model version changed",
    "weight": "Weight changed",
    "limit": "Limits changed",
    "amount": "Amount changed",
    "deposit": "Deposit",
    "withdrawal": "Withdrawal",
    "manual_order": "Order by hand",
    "halt": "Trading halted",
    "stage": "Stage moved",
}

#: ``audit_log`` actions and the kind each one is.
_AUDIT_KINDS: dict[str, EventKind] = {
    "subscription.create": "strategy",
    "subscription.enable": "strategy",
    "subscription.mode": "strategy",
    "subscription.auto_paused": "strategy",
    "subscriptions.paused": "strategy",
    "subscription.weight": "weight",
    "live.allocation_set": "amount",
    "portfolio.risk_policy": "limit",
    "order.place": "manual_order",
    "order.change": "manual_order",
    "strategy_stop.engage": "halt",
    "strategy_stop.resume": "halt",
}


@dataclass(frozen=True)
class RecordEvent:
    day: date
    kind: EventKind
    #: The kind in everyday words.
    title: str
    reason: str
    #: When it happened (ISO time), to order events of one day.
    at: str
    #: The strategy it is about, when it is about one.
    strategy_id: str | None = None


def record_events(
    state: SqliteState, portfolio_id: str, *, since: date | None = None
) -> list[RecordEvent]:
    """Every event of the portfolio from ``since`` (all when ``None``),
    oldest first."""
    start = since.isoformat() if since else ""
    out: list[RecordEvent] = []
    out += _audit(state, portfolio_id, start)
    out += _cash_flows(state, portfolio_id, start)
    out += _halts(state, portfolio_id, start)
    out += _stages(state, portfolio_id, start)
    out += _model_versions(state, portfolio_id, start)
    return sorted(out, key=lambda e: (e.at, e.kind))


def _event(kind: EventKind, at: str, reason: str, strategy_id: str | None = None) -> RecordEvent:
    return RecordEvent(
        day=date.fromisoformat(at[:10]),
        kind=kind,
        title=KIND_WORDS[kind],
        reason=reason.strip() or KIND_WORDS[kind],
        at=at,
        strategy_id=strategy_id,
    )


def _details(raw: Any) -> Mapping[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _audit(state: SqliteState, portfolio_id: str, start: str) -> list[RecordEvent]:
    marks = ", ".join("?" for _ in _AUDIT_KINDS)
    rows = state.sql(
        f"SELECT action, target_id, details_json, created_at FROM audit_log"
        f" WHERE portfolio_id = ? AND created_at >= ? AND action IN ({marks}) ORDER BY id",
        [portfolio_id, start, *_AUDIT_KINDS],
    )
    out: list[RecordEvent] = []
    for row in rows:
        details = _details(row["details_json"])
        kind = _AUDIT_KINDS[row["action"]]
        reason = details.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            reason = _audit_words(row["action"], details, row["target_id"])
        strategy = details.get("strategy_id")
        out.append(
            _event(
                kind,
                row["created_at"],
                _REASON_WORDS.get(reason, reason),
                strategy if isinstance(strategy, str) and strategy else None,
            )
        )
    return out


#: Reasons the system writes as a code, in everyday words.
_REASON_WORDS: dict[str, str] = {
    "default_book": "followed when it was approved",
}


def _audit_words(action: str, details: Mapping[str, Any], target: str | None) -> str:
    if action == "subscription.mode" and details.get("to"):
        return f"follow set to {details['to']}"
    if action.startswith("order."):
        return f"{action.split('.', 1)[1]} {target or ''}".strip()
    return action.replace("_", " ").replace(".", ": ")


def _cash_flows(state: SqliteState, portfolio_id: str, start: str) -> list[RecordEvent]:
    rows = state.sql(
        "SELECT kind, note, flow_date, created_at FROM portfolio_cash_flows"
        " WHERE portfolio_id = ? AND flow_date >= ? ORDER BY id",
        [portfolio_id, start[:10]],
    )
    return [
        _event(
            "deposit" if r["kind"] == "deposit" else "withdrawal",
            # the flow's own date, the time it was booked to order a day
            f"{r['flow_date']}T{str(r['created_at'])[11:] or '00:00:00'}",
            r["note"] or "",
        )
        for r in rows
    ]


def _halts(state: SqliteState, portfolio_id: str, start: str) -> list[RecordEvent]:
    rows = state.sql(
        "SELECT h.reason, h.tripped_at, h.cleared_at, h.clear_reason FROM risk_halts h"
        " WHERE (h.portfolio_id = ? OR h.scope = 'global' OR (h.scope = 'user' AND h.user_id ="
        " (SELECT owner_id FROM portfolios WHERE id = ?)))"
        " AND (h.tripped_at >= ? OR h.cleared_at >= ?) ORDER BY h.id",
        [portfolio_id, portfolio_id, start, start],
    )
    out: list[RecordEvent] = []
    for r in rows:
        if r["tripped_at"] >= start:
            out.append(_event("halt", r["tripped_at"], r["reason"]))
        if r["cleared_at"] and r["cleared_at"] >= start:
            out.append(_event("halt", r["cleared_at"], f"cleared: {r['clear_reason'] or ''}"))
    return out


def _stages(state: SqliteState, portfolio_id: str, start: str) -> list[RecordEvent]:
    rows = state.sql(
        "SELECT from_stage, to_stage, reason, created_at FROM live_stage_changes"
        " WHERE portfolio_id = ? AND created_at >= ? ORDER BY id",
        [portfolio_id, start],
    )
    return [
        _event(
            "stage",
            r["created_at"],
            f"{_stage(r['from_stage'])} to {_stage(r['to_stage'])}: {r['reason']}",
        )
        for r in rows
    ]


def _stage(stage: str) -> str:
    from stonks.production.live.alerts import STAGE_WORDS

    return STAGE_WORDS.get(stage, stage)


def _model_versions(state: SqliteState, portfolio_id: str, start: str) -> list[RecordEvent]:
    rows = state.sql(
        "SELECT e.strategy_id, e.version, e.reason, e.created_at FROM model_version_events e"
        " WHERE e.kind = 'swap' AND e.created_at >= ? AND e.strategy_id IN"
        " (SELECT strategy_id FROM subscriptions WHERE portfolio_id = ?) ORDER BY e.id",
        [start, portfolio_id],
    )
    return [
        _event(
            "model_version",
            r["created_at"],
            f"version {r['version']}: {r['reason']}",
            r["strategy_id"],
        )
        for r in rows
    ]
