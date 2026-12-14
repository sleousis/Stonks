"""The latest stored mark of an option contract: what the portfolio page,
the journal and the portfolio Greeks value a held option at."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING

from stonks.app.serialize import finite

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake


def option_marks(lake: DuckDBLake, contract_ids: Sequence[str]) -> dict[str, tuple[float, date]]:
    """Each contract's latest quote mark (the mid, else the last trade) per
    share, with its day. A contract with no quote is left out."""
    quotes = lake.sql(
        """
        SELECT contract_id, as_of, bid, ask, "last"
          FROM option_quotes
         WHERE contract_id = ANY(?)
           AND (("last" IS NOT NULL) OR (bid IS NOT NULL AND ask IS NOT NULL))
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY contract_id ORDER BY as_of DESC, source) = 1
        """,
        [list(contract_ids)],
    )
    marks: dict[str, tuple[float, date]] = {}
    for r in quotes.to_dict("records"):
        bid, ask, last = (finite(r[k]) for k in ("bid", "ask", "last"))
        mark = (bid + ask) / 2.0 if bid is not None and ask is not None else last
        if mark is None:
            continue
        day = r["as_of"]
        marks[str(r["contract_id"])] = (mark, day.date() if isinstance(day, datetime) else day)
    return marks
