"""What people call the tickers of a chat turn (CHAT-GRND-1).

Many tool results only hold a code ("AAPL.US") while the answer says "Apple".
The figure check gets the names from here, so a figure of Microsoft given as
one of Apple does not pass because nobody told it who Apple is.
"""

from __future__ import annotations

from collections.abc import Sequence

from stonks.store.lake import DuckDBLake

#: Tickers looked up for one answer. A longer list is a screen, and its rows
#: carry their names.
MOST_NAMES = 500


def company_names(lake: DuckDBLake, tickers: Sequence[str]) -> dict[str, str]:
    """The name of each ticker the lake knows one for."""
    asked = list(tickers)[:MOST_NAMES]
    if not asked:
        return {}
    marks = ", ".join("?" * len(asked))
    rows = lake.con.execute(
        f"SELECT id, name FROM instruments WHERE name IS NOT NULL AND id IN ({marks})",
        asked,
    ).fetchall()
    return {str(ticker): str(name) for ticker, name in rows}


__all__ = ["MOST_NAMES", "company_names"]
