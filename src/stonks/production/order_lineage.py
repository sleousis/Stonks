"""The data an order was decided on (REQ-DATA-GOV-5, P42).

Every order the tick decides carries ``decision_context["data"]``: the
session of the daily bar its price came from, the source and ingest run
that last wrote that series (``bar_series_writes``, REQ-DATA-STORE-13), and
the day's second-source price check (``price_checks`` row id and this
ticker's result in it). So a live order can be traced back to the exact
data behind it.

- :func:`data_lineage` reads it for a set of priced tickers;
- :func:`stamp_lineage` adds it to orders, never replacing a ``data`` block
  an order already names.

Reading provenance never stops a tick: a lake or state that cannot answer
leaves those fields ``None`` and logs why.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from typing import Any

from stonks.core.types import Order
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.order_lineage")

#: The interval the tick prices from.
DAILY = "1d"


def data_lineage(
    lake: Any, state: SqliteState, bar_dates: Mapping[str, date], as_of: date
) -> dict[str, dict[str, Any]]:
    """Per ticker of ``bar_dates`` (ticker: session of its priced bar), what
    the order's data was: ``bar_session``, ``bar_interval``, ``source``,
    ``ingest_run_id``, ``price_check_id`` and ``price_check_status``."""
    if not bar_dates:
        return {}
    writers = _writers(lake, list(bar_dates))
    check_id, statuses = _price_check(state, as_of)
    out: dict[str, dict[str, Any]] = {}
    for ticker, day in bar_dates.items():
        source, run_id = writers.get(ticker, (None, None))
        out[ticker] = {
            "bar_session": day.isoformat(),
            "bar_interval": DAILY,
            "source": source,
            "ingest_run_id": run_id,
            "price_check_id": check_id,
            "price_check_status": statuses.get(ticker),
        }
    return out


def stamp_lineage(
    orders: Sequence[Order], lineage: Mapping[str, Mapping[str, Any]]
) -> list[Order]:
    """``orders`` with ``decision_context["data"]`` from ``lineage``. An
    order with no priced bar, or one that already names its data, is kept
    as it is."""
    out: list[Order] = []
    for order in orders:
        data = lineage.get(order.ticker)
        context = dict(order.decision_context or {})
        if data is None or "data" in context:
            out.append(order)
            continue
        context["data"] = dict(data)
        out.append(replace(order, decision_context=context))
    return out


def _writers(lake: Any, tickers: list[str]) -> dict[str, tuple[str | None, int | None]]:
    try:
        frame = lake.bar_last_writes(tickers)
    except Exception as exc:  # a busy lake still links the session
        _log.warning("order_lineage.writers_unreadable", error=str(exc))
        return {}
    out: dict[str, tuple[str | None, int | None]] = {}
    for row in frame.to_dict("records"):
        if str(row.get("interval")) != DAILY:
            continue
        run = row.get("run_id")
        out[str(row["ticker"])] = (
            str(row["source"]) if row.get("source") else None,
            int(run) if run is not None and run == run else None,  # NaN is not a run
        )
    return out


def _price_check(state: SqliteState, as_of: date) -> tuple[int | None, dict[str, str]]:
    from stonks.production.price_check import latest_check

    try:
        row = latest_check(state, as_of)
    except Exception as exc:
        _log.warning("order_lineage.price_check_unreadable", error=str(exc))
        return None, {}
    if row is None:
        return None, {}
    statuses = {
        str(i["ticker"]): str(i["status"]) for i in row.get("items") or [] if i.get("ticker")
    }
    return int(row["id"]), statuses
