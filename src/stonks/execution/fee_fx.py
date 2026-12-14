"""The FX rate of a commission charged in another currency (REQ-EXEC-ORD-7).

A broker reports a commission in its own currency (``fills.fee`` and
``fills.fee_currency``). Stonks keeps that amount as it came and stores next
to it the rate into the portfolio's base currency, ``fills.fee_fx_rate``:
units of the base currency per one unit of the fee's currency, known on the
day of the fill (P12).

The rates live in the lake, and a fill is often booked by a process that
does not hold the lake. So booking stores only the rate nobody has to look
up (1.0, the same currency), and :func:`stamp_fee_rates` fills in the rest
wherever the lake is open: the daily run and the broker checks. A day with no stored rate stays empty and is tried
again, it is never guessed.
"""

from __future__ import annotations

from collections.abc import Callable, Set
from datetime import date
from typing import Any

from stonks.fx.rates import FxRates, load_fx_rates, normalize_currency
from stonks.logging import get_logger
from stonks.production.ledger import ledger_columns
from stonks.store.state import SqliteState

__all__ = ["RatesLoader", "lake_rates", "stamp_fee_rates"]

_log = get_logger("stonks.execution.fee_fx")

#: The FX rates among these currencies. Called only when a fill needs one.
RatesLoader = Callable[[Set[str]], FxRates]


def lake_rates(lake: Any) -> RatesLoader:
    """Rates from an open lake."""
    return lambda currencies: load_fx_rates(lake, currencies)


def stamp_fee_rates(
    state: SqliteState, rates: RatesLoader | None = None, *, portfolio_id: str | None = None
) -> int:
    """Store the missing ``fee_fx_rate`` of every fill with a fee currency
    (of ``portfolio_id`` when given). Without ``rates`` only fees in the
    portfolio's own currency get theirs. Returns how many fills changed.
    Never raises for rates that cannot be read: the fills wait."""
    if not {"fee_currency", "fee_fx_rate", "portfolio_id"} <= ledger_columns(state, "fills"):
        return 0
    sql = (
        "SELECT f.id, f.fee_currency, f.filled_at, p.base_currency FROM fills f"
        " JOIN portfolios p ON p.id = f.portfolio_id"
        " WHERE f.fee_currency IS NOT NULL AND f.fee_fx_rate IS NULL"
    )
    params: list[Any] = []
    if portfolio_id is not None:
        sql += " AND f.portfolio_id = ?"
        params.append(portfolio_id)
    found: list[tuple[float, int]] = []
    foreign: list[Any] = []
    for row in state.sql(sql, params):
        if normalize_currency(row["fee_currency"]) == normalize_currency(row["base_currency"]):
            found.append((1.0, int(row["id"])))
        else:
            foreign.append(row)
    if foreign and rates is not None:
        found += _lookup(foreign, rates)
    if found:
        with state.transaction():
            for rate, fill_id in found:
                state.execute(
                    "UPDATE fills SET fee_fx_rate = ? WHERE id = ? AND fee_fx_rate IS NULL",
                    [rate, fill_id],
                )
    return len(found)


def _lookup(rows: list[Any], rates: RatesLoader) -> list[tuple[float, int]]:
    codes = {str(r["fee_currency"]) for r in rows} | {str(r["base_currency"]) for r in rows}
    try:
        fx = rates(codes)
    except Exception as exc:
        _log.warning("fee_fx.rates_unreadable", error=str(exc))
        return []
    out: list[tuple[float, int]] = []
    for row in rows:
        day = date.fromisoformat(str(row["filled_at"])[:10])
        rate = fx.rate(str(row["fee_currency"]), str(row["base_currency"]), day)
        if rate is None:
            _log.info(
                "fee_fx.no_rate",
                fill_id=row["id"],
                source=row["fee_currency"],
                target=row["base_currency"],
            )
            continue
        out.append((rate, int(row["id"])))
    return out
