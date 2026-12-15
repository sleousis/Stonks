"""Files of the strategy inventory and of one strategy's history
(REQ-STRAT-INV-6, REQ-STRAT-AUD-5). Admins only.

Both read the state DB alone, write nothing, and pass every CSV cell through
:func:`stonks.app.exports.to_csv`, so a name that starts like a formula
stays text in a spreadsheet.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.exports import to_csv
from stonks.app.serialize import to_jsonable
from stonks.app.strategy_names import strategy_authors, strategy_names
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.registry.reviews import review_states
from stonks.registry.versions import ModelVersionRegistry

__all__ = ["HISTORY_HEADER", "INVENTORY_HEADER", "HistoryFormat", "StrategyExportService"]

HistoryFormat = Literal["csv", "json"]

INVENTORY_HEADER = (
    "id",
    "name",
    "class",
    "status",
    "tier",
    "creator",
    "created_at",
    "approved_by",
    "approved_on",
    "last_reviewed_on",
    "last_reviewed_by",
    "next_review_on",
    "model_version",
)

HISTORY_HEADER = (
    "at",
    "record",
    "version",
    "from_status",
    "to_status",
    "actor",
    "actor_name",
    "reason",
    "override",
    "check_passed",
)


class StrategyExportService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def inventory(self, principal: Principal, *, now: datetime | None = None) -> str:
        """Every registered strategy, oldest first, one row each. The
        approval is the latest move to approved, whatever the status is now."""
        require(principal, Permission.AUDIT_READ)
        today = (now or datetime.now(UTC)).date()
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT s.id, s.class_path, s.status, s.created_at,"
                " (SELECT c.actor FROM status_changes c WHERE c.strategy_id = s.id"
                "   AND c.kind = 'status' AND c.to_status = 'active'"
                "   ORDER BY c.id DESC LIMIT 1) AS approved_by,"
                # no version is on record before the first retrain: it is v1
                " COALESCE((SELECT v.version FROM model_versions v WHERE v.strategy_id = s.id"
                "   AND v.status = 'live'), 1) AS model_version"
                " FROM strategies s ORDER BY s.created_at, s.id"
            )
            ids = [r["id"] for r in rows]
            names = strategy_names(state, ids)
            authors = strategy_authors(state, ids)
            people = _people(state)
            every = self._ctx.settings.registry.review_days()
            reviews = {
                r.strategy_id: r for r in review_states(state, today, every, strategy_ids=ids)
            }
        return to_csv(
            INVENTORY_HEADER,
            (
                [
                    r["id"],
                    names[r["id"]],
                    r["class_path"],
                    r["status"],
                    reviews[r["id"]].tier,
                    authors[r["id"]],
                    r["created_at"],
                    _who(r["approved_by"], people),
                    _iso(reviews[r["id"]].approved_at),
                    _iso(reviews[r["id"]].last_reviewed_at),
                    _who(reviews[r["id"]].last_reviewed_by, people),
                    _iso(reviews[r["id"]].next_review_on),
                    r["model_version"],
                ]
                for r in rows
            ),
        )

    def history(self, principal: Principal, strategy_id: str, fmt: HistoryFormat) -> str:
        """One strategy's whole record, oldest first: status changes,
        interventions, reviews and model version events. JSON also holds the
        go-live and swap check reports."""
        require(principal, Permission.AUDIT_READ)
        events = self._events(strategy_id)
        if fmt == "json":
            return json.dumps(
                {"strategy_id": strategy_id, "events": to_jsonable(events)},
                indent=2,
                allow_nan=False,
            )
        return to_csv(HISTORY_HEADER, ([e[h] for h in HISTORY_HEADER] for e in events))

    def _events(self, strategy_id: str) -> list[dict[str, Any]]:
        with self._ctx.state() as state:
            if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id]):
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            registry = self._ctx.registry_on(state)
            changes = registry.status_history(strategy_id)
            versions = ModelVersionRegistry.on(registry).history(strategy_id)
            reviews = state.sql(
                "SELECT reviewed_by, reviewed_at, notes, outcome FROM strategy_reviews"
                " WHERE strategy_id = ? ORDER BY id",
                [strategy_id],
            )
            people = _people(state)
        events = [
            _event(
                c.created_at,
                c.kind,
                c.actor,
                c.reason,
                from_status=c.from_status,
                to_status=c.to_status,
                override=c.override,
                check_passed=c.golive_passed,
                check_report=c.golive_report,
            )
            # a review's own row below carries it, outcome included
            for c in changes
            if c.kind != "review"
        ]
        events += [
            _event(r["reviewed_at"], "review", r["reviewed_by"], _review_reason(r)) for r in reviews
        ]
        events += [
            _event(
                v.created_at,
                f"version_{v.kind}",
                v.actor,
                v.reason,
                version=v.version,
                from_status=v.from_status,
                to_status=v.to_status,
                override=v.override,
                check_passed=v.check_passed,
                check_report=v.check_report,
            )
            for v in versions
        ]
        for event in events:
            event["actor_name"] = people.get(event["actor"])
        # a stable sort: rows of one second keep the order of their own log
        return sorted(events, key=lambda e: datetime.fromisoformat(e["at"]))


def _review_reason(row: Any) -> str:
    """A review's notes, after its outcome when it was not a pass."""
    outcome = row["outcome"] or "passed"
    if outcome == "passed":
        return str(row["notes"])
    return f"{outcome}: {row['notes']}" if row["notes"] else str(outcome)


def _event(
    at: str,
    record: str,
    actor: str,
    reason: str,
    *,
    version: int | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    override: bool = False,
    check_passed: bool | None = None,
    check_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "at": at,
        "record": record,
        "version": version,
        "from_status": from_status,
        "to_status": to_status,
        "actor": actor,
        "actor_name": None,
        "reason": reason,
        "override": override,
        "check_passed": check_passed,
        "check_report": check_report,
    }


def _people(state: Any) -> dict[str, str]:
    """``user:<id>`` -> display name of everyone with an account."""
    return {
        f"user:{r['id']}": r["display_name"]
        for r in state.sql("SELECT id, display_name FROM users")
    }


def _who(actor: str | None, people: dict[str, str]) -> str | None:
    return None if actor is None else people.get(actor, actor)


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()
