"""The latest stored mark of an option contract: what the portfolio page,
the journal and the portfolio Greeks value a held option at."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING

from stonks.app.serialize import finite
from stonks.core.options import parse_contract_id
from stonks.options.chain import OptionQuote

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake


def option_marks(lake: DuckDBLake, contract_ids: Sequence[str]) -> dict[str, tuple[float, date]]:
    """Each contract's latest quote mark per share, with its day, by the rule
    the chain and the backtest use (``OptionQuote.mark``: the mid of a real
    market, else the last trade). A day whose quote gives no mark leaves the
    day before, and a contract that never had one is left out."""
    marks = _marks(lake, contract_ids, latest_only=True)
    left = [cid for cid in contract_ids if cid not in marks]
    return marks | _marks(lake, left, latest_only=False)


def _marks(
    lake: DuckDBLake, contract_ids: Sequence[str], *, latest_only: bool
) -> dict[str, tuple[float, date]]:
    """The marks from each contract's latest quote, or from the latest of
    all its quotes that gives one."""
    if not contract_ids:
        return {}
    newest = "ROW_NUMBER() OVER (PARTITION BY contract_id ORDER BY as_of DESC, source)"
    quotes = lake.sql(
        f"""
        SELECT contract_id, as_of, bid, ask, "last"
          FROM option_quotes
         WHERE contract_id = ANY(?)
           AND (("last" IS NOT NULL) OR (bid IS NOT NULL AND ask IS NOT NULL))
        {f"QUALIFY {newest} = 1" if latest_only else ""}
         ORDER BY contract_id, as_of DESC, source
        """,
        [list(contract_ids)],
    )
    marks: dict[str, tuple[float, date]] = {}
    for r in quotes.to_dict("records"):
        cid = str(r["contract_id"])
        if cid in marks:
            continue
        day = r["as_of"]
        day = day.date() if isinstance(day, datetime) else day
        bid, ask, last = (finite(r[k]) for k in ("bid", "ask", "last"))
        mark = OptionQuote(parse_contract_id(cid), day, bid, ask, last).mark
        if mark is not None:
            marks[cid] = (mark, day)
    return marks
