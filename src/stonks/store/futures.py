"""Futures contracts in the lake (REQ-LEAD-FUT-1).

:func:`upsert_contracts` writes contracts by symbol, and a later write
never erases a known field with an unknown one, like statement upserts.
:func:`load_contracts` reads them back as
:class:`~stonks.core.futures.FuturesContract`. :func:`priceable` splits
contracts into the ones that may get a price and the ones that may not,
with what each one lacks.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.futures import FuturesContract, priceable

__all__ = ["load_contracts", "priceable", "upsert_contracts"]

_COLUMNS = (
    "symbol",
    "root",
    "asset_class",
    "exchange",
    "multiplier",
    "tick_size",
    "currency",
    "session",
    "first_notice",
    "last_trade",
    "settlement",
    "initial_margin",
)
_KEEP = tuple(c for c in _COLUMNS if c not in ("symbol", "root", "asset_class"))


def upsert_contracts(con: Any, contracts: Iterable[FuturesContract]) -> int:
    """Insert or update ``contracts`` on the lake connection ``con``.
    Returns how many were written."""
    rows = [c.to_row() for c in contracts]
    if not rows:
        return 0
    now = SYSTEM_CLOCK.now().replace(tzinfo=None)
    names = ", ".join((*_COLUMNS, "updated_at"))
    marks = ", ".join("?" for _ in range(len(_COLUMNS) + 1))
    keep = ", ".join(f"{c} = COALESCE(EXCLUDED.{c}, futures_contracts.{c})" for c in _KEEP)
    sql = (
        f"INSERT INTO futures_contracts ({names}) VALUES ({marks}) "
        "ON CONFLICT (symbol) DO UPDATE SET root = EXCLUDED.root, "
        f"asset_class = EXCLUDED.asset_class, {keep}, updated_at = EXCLUDED.updated_at"
    )
    for row in rows:
        con.execute(sql, [*(row[c] for c in _COLUMNS), now])
    return len(rows)


def _value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    if value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    return value


def load_contracts(
    con: Any, *, root: str | None = None, symbols: Sequence[str] | None = None
) -> list[FuturesContract]:
    """Contracts of one ``root`` or with the given ``symbols`` (all when
    neither is given), earliest last trade day first."""
    where: list[str] = []
    params: list[Any] = []
    if root is not None:
        where.append("root = ?")
        params.append(root)
    if symbols is not None:
        where.append("symbol = ANY(?)")
        params.append(list(symbols))
    sql = f"SELECT {', '.join(_COLUMNS)} FROM futures_contracts"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY last_trade NULLS LAST, symbol"
    rows = con.execute(sql, params).fetchall()
    return [
        FuturesContract(**{c: _value(v) for c, v in zip(_COLUMNS, row, strict=True)})
        for row in rows
    ]
