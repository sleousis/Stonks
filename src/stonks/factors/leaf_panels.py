"""Panels of several formulas over one universe without holding every bar
(REQ-LEAD-RANK-11).

A formula whose operators look along one name only (no ``CSRank`` or
another cross-section) gives a name the same values whatever other names are
read with it. So the names are read in chunks of :data:`CHUNK_NAMES`, each
chunk's bars are read and adjusted once for all the formulas, and only the
wanted dates are kept. A formula with a cross-section needs every name at
once and goes through :func:`~stonks.factors.engine.panel_from_lake`.

The values are those of :func:`~stonks.factors.engine.panel_from_lake`:
each formula sees bars from its own warm-up on, as it does alone.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from stonks.core.timeutil import day_end, day_start
from stonks.factors.engine import (
    PanelRequest,
    panel_from_lake,
    prepare_bars,
    read_bars,
    warmup_days,
)
from stonks.factors.expression import Call, Node, lookback
from stonks.factors.sql import compile_sql
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.duck import connect_memory, registered

__all__ = ["CHUNK_NAMES", "has_cross_section", "node_panels"]

#: Names read at a time. 250 names over 15 years are about a million bars.
CHUNK_NAMES = 250


def has_cross_section(node: Node) -> bool:
    """Whether a value of ``node`` depends on the other names of its date."""
    if not isinstance(node, Call):
        return False
    return node.spec.kind == "cross" or any(has_cross_section(a) for a in node.series)


def node_panels(
    nodes: Sequence[Node],
    lake: Any,
    request: PanelRequest,
    dates: pd.DatetimeIndex | None = None,
) -> list[pd.DataFrame]:
    """The panel of each of ``nodes`` (dates by tickers), at ``dates`` only
    when given, in the order of ``nodes``."""
    out: dict[int, pd.DataFrame] = {}
    alone: list[int] = []
    for i, node in enumerate(nodes):
        if has_cross_section(node):
            whole = panel_from_lake(node, lake, request)
            out[i] = whole if dates is None else whole.reindex(dates)
        else:
            alone.append(i)
    if alone:
        chosen = [nodes[i] for i in alone]
        names = request.universe
        parts: list[list[pd.DataFrame]] = [[] for _ in alone]
        for at in range(0, len(names), CHUNK_NAMES):
            chunk = replace(request, universe=names[at : at + CHUNK_NAMES])
            for piece, panel in zip(parts, _chunk(chosen, lake, chunk, dates), strict=True):
                piece.append(panel)
        for i, pieces in zip(alone, parts, strict=True):
            out[i] = _side_by_side(pieces, names, dates)
    return [out[i] for i in range(len(nodes))]


def _chunk(
    nodes: Sequence[Node], lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None
) -> list[pd.DataFrame]:
    starts: list[datetime] = [
        day_start(request.start - timedelta(days=warmup_days(lookback(n), request.interval)))
        for n in nodes
    ]
    raw = read_bars(lake, request.universe, request.interval, min(starts), day_end(request.end))
    actions = LakeCorporateActions(lake).load(list(request.universe))
    prepared = prepare_bars(raw, actions, request.membership)
    names = list(request.universe)
    if prepared.empty:
        index = dates if dates is not None else pd.DatetimeIndex([], name="timestamp")
        return [pd.DataFrame(index=index, columns=names, dtype=float) for _ in nodes]
    first = pd.Timestamp(day_start(request.start))
    stamps = pd.DatetimeIndex(sorted(prepared["timestamp"].unique()))
    stamps = pd.DatetimeIndex(stamps[stamps >= first])
    wanted = stamps if dates is None else pd.DatetimeIndex(dates)
    out: list[pd.DataFrame] = []
    con = connect_memory()
    try:
        with (
            registered(con, "all_bars", prepared),
            registered(con, "wanted", pd.DataFrame({"at": wanted})),
        ):
            for node, start in zip(nodes, starts, strict=True):
                con.execute(
                    "CREATE OR REPLACE TEMP VIEW factor_bars AS SELECT * FROM all_bars"
                    f" WHERE timestamp >= TIMESTAMP '{start:%Y-%m-%d %H:%M:%S}'"
                )
                long = con.execute(
                    f"SELECT v.ticker, v.timestamp, v.value FROM ({compile_sql(node, 'factor_bars')})"
                    " v SEMI JOIN wanted w ON v.timestamp = w.at"
                ).fetchdf()
                out.append(_wide(long, wanted, names))
            con.execute("DROP VIEW factor_bars")
    finally:
        con.close()
    return out


def _wide(long: pd.DataFrame, index: pd.DatetimeIndex, names: list[str]) -> pd.DataFrame:
    long["timestamp"] = pd.to_datetime(long["timestamp"])
    long = long.drop_duplicates(["timestamp", "ticker"], keep="first")
    table = long.pivot(index="timestamp", columns="ticker", values="value")
    table.index = pd.DatetimeIndex(table.index)
    table = table.reindex(index=index, columns=names).astype(float)
    table.index.name = "timestamp"
    table.columns.name = None
    return table


def _side_by_side(
    pieces: list[pd.DataFrame], names: Sequence[str], dates: pd.DatetimeIndex | None
) -> pd.DataFrame:
    if len(pieces) == 1:
        return pieces[0]
    index = dates
    if index is None:
        index = pd.DatetimeIndex(sorted(set().union(*(p.index for p in pieces))), name="timestamp")
    table = pd.concat([p.reindex(index) for p in pieces], axis=1)
    return table.reindex(columns=list(names))
