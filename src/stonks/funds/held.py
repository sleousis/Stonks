"""Which funds people hold, for the weekly refresh of their holdings lists
(REQ-BOOKS-LT-8)."""

from __future__ import annotations

from typing import Any

from stonks.calendars.tracking import held_tickers
from stonks.store.state import SqliteState

#: ``instruments.security_type`` values that hold other instruments.
FUND_TYPES = ("etf", "fund")


def held_funds(state: SqliteState, lake: Any) -> list[str]:
    """Every fund with a position in any portfolio that is not archived,
    sorted, each once. A ticker counts as a fund by its security type, or
    because the lake already holds a list for it."""
    books = state.sql("SELECT id FROM portfolios WHERE status != 'archived' ORDER BY id")
    held = held_tickers(state, [r["id"] for r in books])
    if not held:
        return []
    df = lake.sql(
        "SELECT id FROM instruments WHERE id = ANY(?) AND lower(security_type) = ANY(?)"
        " UNION SELECT DISTINCT fund FROM fund_holdings WHERE fund = ANY(?)",
        [held, list(FUND_TYPES), held],
    )
    return sorted({str(t) for t in df["id"]})
