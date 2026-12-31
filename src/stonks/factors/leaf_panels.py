"""Panels of several formulas over one universe with one read of its bars
(REQ-LEAD-RANK-11).

The bars are read and adjusted once for all the formulas, and only the
wanted dates are kept. A formula whose operators look along one name only
(no ``CSRank`` or another cross-section) gives a name the same values
whatever other names are read with it. So in a universe of more than
:data:`CHUNK_NAMES` names those formulas read that many names at a time,
and never hold every bar. A formula with a cross-section needs every name
at once.

The values are those of :func:`~stonks.factors.engine.panel_from_lake`:
each formula sees bars from its own warm-up on, as it does alone.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from stonks.core.timeutil import day_end, day_start
from stonks.factors.engine import (
    PanelRequest,
    evaluate_each,
    prepared_from_lake,
    warmup_days,
)
from stonks.factors.expression import Call, Node, lookback

__all__ = ["CHUNK_NAMES", "has_cross_section", "iter_node_panels", "node_panels"]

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
    return list(iter_node_panels(nodes, lake, request, dates))


def iter_node_panels(
    nodes: Sequence[Node],
    lake: Any,
    request: PanelRequest,
    dates: pd.DatetimeIndex | None = None,
) -> Iterator[pd.DataFrame]:
    """:func:`node_panels` one at a time. Formulas read in parts are held
    until every part is read."""
    names = request.universe
    small = len(names) <= CHUNK_NAMES
    whole = [i for i, node in enumerate(nodes) if small or has_cross_section(node)]
    alone = [i for i in range(len(nodes)) if i not in set(whole)]
    parts: dict[int, list[pd.DataFrame]] = {i: [] for i in alone}
    if alone:
        chosen = [nodes[i] for i in alone]
        for at in range(0, len(names), CHUNK_NAMES):
            chunk = replace(request, universe=names[at : at + CHUNK_NAMES])
            for i, panel in zip(alone, _read(chosen, lake, chunk, dates), strict=True):
                parts[i].append(panel)
    together = _read([nodes[i] for i in whole], lake, request, dates)
    for i in range(len(nodes)):
        yield _side_by_side(parts.pop(i), names, dates) if i in parts else next(together)


def _read(
    nodes: Sequence[Node], lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None
) -> Iterator[pd.DataFrame]:
    """The panels of ``nodes`` from one read of every name of ``request``."""
    if not nodes:
        return
    starts: list[datetime] = [
        day_start(request.start - timedelta(days=warmup_days(lookback(n), request.interval)))
        for n in nodes
    ]
    prepared = prepared_from_lake(
        nodes,
        lake,
        request.universe,
        request.interval,
        min(starts),
        day_end(request.end),
        request.membership,
    )
    names = list(request.universe)
    if prepared.empty:
        index = dates if dates is not None else pd.DatetimeIndex([], name="timestamp")
        for _ in nodes:
            yield pd.DataFrame(index=index, columns=names, dtype=float)
        return
    first = pd.Timestamp(day_start(request.start))
    stamps = pd.DatetimeIndex(sorted(prepared["timestamp"].unique()))
    wanted = pd.DatetimeIndex(stamps[stamps >= first] if dates is None else dates)
    for long in evaluate_each(nodes, prepared, starts=starts, wanted=wanted):
        yield _wide(long, wanted, names)


def _wide(long: pd.DataFrame, index: pd.DatetimeIndex, names: list[str]) -> pd.DataFrame:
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
