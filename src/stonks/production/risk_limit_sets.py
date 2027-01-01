"""The risk limits a trading run applied, each set stored once and named by
its hash in the run's summary (REQ-PORT-RULE-21). The sets are append only,
so a past decision keeps showing the limits in force then."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.store.state import SqliteState

__all__ = ["LIMITS_HASH_KEY", "LIMITS_KEY", "limits_entry", "with_limits"]

_log = get_logger("stonks.production.risk_limit_sets")

LIMITS_KEY = "risk_limits"
LIMITS_HASH_KEY = "risk_limits_hash"


def limits_entry(state: SqliteState, limits: dict[str, Any]) -> dict[str, Any]:
    """The summary entry of a book that applied ``limits``: the hash of the
    stored set, or the limits themselves when the set cannot be stored. The
    record is never lost and never stops a run."""
    text = json.dumps(limits, sort_keys=True)
    digest = hashlib.sha256(text.encode()).hexdigest()
    try:
        state.execute(
            "INSERT OR IGNORE INTO risk_limit_sets (hash, limits_json, created_at)"
            " VALUES (?, ?, ?)",
            [digest, text, SYSTEM_CLOCK.now().isoformat()],
        )
    except sqlite3.Error as exc:
        _log.warning("risk_limits.set_not_stored", error=str(exc))
        return {LIMITS_KEY: limits}
    return {LIMITS_HASH_KEY: digest}


def with_limits(state: SqliteState, summary: dict[str, Any]) -> dict[str, Any]:
    """``summary`` with every named set in full again, for the run and for
    each of its portfolios. A name with no set stays as it is."""
    books = summary.get("portfolios")
    parts = [summary, *(books.values() if isinstance(books, dict) else ())]
    named = {p[LIMITS_HASH_KEY] for p in parts if isinstance(p, dict) and LIMITS_HASH_KEY in p}
    if not named:
        return summary
    marks = ",".join("?" * len(named))
    found = {
        r["hash"]: json.loads(r["limits_json"])
        for r in state.sql(
            f"SELECT hash, limits_json FROM risk_limit_sets WHERE hash IN ({marks})", sorted(named)
        )
    }

    def full(part: Any) -> Any:
        if not isinstance(part, dict) or part.get(LIMITS_HASH_KEY) not in found:
            return part
        rest = {k: v for k, v in part.items() if k != LIMITS_HASH_KEY}
        return {**rest, LIMITS_KEY: found[part[LIMITS_HASH_KEY]]}

    out = full(summary)
    if isinstance(books, dict):
        out = {**out, "portfolios": {pid: full(book) for pid, book in books.items()}}
    return out
