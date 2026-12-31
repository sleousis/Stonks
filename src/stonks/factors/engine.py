"""Factor panels: evaluate an expression over a universe and window
(roadmap 22.2).

A *panel* is a date-by-ticker frame: one row per bar timestamp in the
window, one column per universe ticker, NaN where there is no value.

How a panel is built:

1. **Read** the universe's bars from ``start`` minus the formula's warm-up
   to ``end`` (never later, so even the label cannot read past the window
   end). A plain lake is read with one query; a point-in-time view
   (:class:`~stonks.store.pit.PointInTimeLake`) through its typed
   ``get_bars``, so a strategy's panel sees only what was known.
2. **Adjust** for splits and dividends with the same factors the rest of the
   system uses (:class:`~stonks.features.price_adjustment.SeriesAdjustment`,
   from corporate actions or the vendor's ``adj_close``). Fields go in
   fully adjusted, and the SQL rescales each result to the units known on
   its date (:mod:`stonks.factors.sql`).
3. **Mark membership**: with a stored universe's point-in-time spans a
   ticker counts only on dates it was a member. History outside the spans
   still feeds rolling windows (it was known), but ``CSRank`` and the
   output skip it.
4. **Group** (REQ-LEAD-RANK-3): a formula with a ``sector`` group gets
   each row's sector as known on its date
   (:func:`~stonks.factors.groups.sector_labels`, P12). The ``size`` group
   is computed by the SQL from the bars themselves.
5. **Evaluate** the compiled SQL in a private in-memory DuckDB and pivot.
   :func:`group_fallbacks` gives the rows where a group was too small and
   the whole universe was used.

:class:`FactorEngine` adds the panel cache (:mod:`stonks.factors.cache`).
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.timeutil import day_end, day_start
from stonks.factors.expression import SIZE_WINDOW, Node, groups_of, lookback
from stonks.factors.groups import sector_labels
from stonks.factors.sql import MIN_GROUP_NAMES, SIZE_GROUPS, compile_sql
from stonks.features.price_adjustment import many_series_factors
from stonks.logging import get_logger
from stonks.store.bars import bars_relation
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.duck import connect_memory, registered
from stonks.store.pit import PointInTimeLake
from stonks.strategies._common import as_datetime, visible_cutoff

__all__ = [
    "MIN_GROUP_NAMES",
    "SIZE_GROUPS",
    "SIZE_WINDOW",
    "PanelRequest",
    "evaluate",
    "evaluate_each",
    "evaluate_long",
    "group_fallbacks",
    "latest_values",
    "latest_values_each",
    "member_grid",
    "members_on",
    "membership_frame",
    "membership_spans",
    "panel_from_lake",
    "prepare_bars",
    "prepared_from_lake",
    "read_bars",
    "warmup_days",
]

_log = get_logger("stonks.factors.engine")

_BAR_COLUMNS = ["ticker", "timestamp", "open", "high", "low", "close", "adj_close", "volume"]
_FIELDS = ("open", "high", "low", "close")


@dataclass(frozen=True)
class PanelRequest:
    """What to evaluate over: tickers, a window and an interval.

    ``membership`` (``ticker, start_date, end_date`` spans, ``end_date``
    empty for open) limits each ticker to the dates it was a member; without
    it every ticker counts on every date. ``end_date`` is exclusive. ``universe_id`` names the stored
    universe the spans came from (for cache keys and reports)."""

    universe: tuple[str, ...]
    start: date
    end: date
    interval: Interval = Interval.DAY_1
    universe_id: str | None = None
    membership: pd.DataFrame | None = field(default=None, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "universe", tuple(dict.fromkeys(self.universe)))
        if not self.universe:
            raise ValueError("the universe is empty")
        if self.start > self.end:
            raise ValueError("start must not be after end")


def warmup_days(bars: int, interval: Interval) -> int:
    """Calendar days that cover ``bars`` bars of ``interval`` with room for
    weekends and holidays."""
    if bars <= 0:
        return 0
    step = interval.to_timedelta()
    if interval.is_intraday:
        sessions = math.ceil(bars * step / timedelta(hours=6))
        return int(sessions * 1.5) + 10
    return int(bars * step.days * 1.5) + 10


# ---- reading --------------------------------------------------------------------------


def read_bars(
    lake: Any, tickers: Sequence[str], interval: Interval, start: datetime, end: datetime
) -> pd.DataFrame:
    """Raw bars of ``tickers`` with ``start <= timestamp <= end``. A
    point-in-time view clamps ``end`` to what it has seen."""
    tickers = list(tickers)
    if isinstance(lake, PointInTimeLake) or not callable(getattr(lake, "sql", None)):
        frames = []
        for ticker in tickers:
            got = lake.get_bars(ticker, interval, start, end)
            if got is not None and not got.empty:
                got = got.copy()
                got["ticker"] = ticker
                frames.append(got)
        if not frames:
            return pd.DataFrame(columns=_BAR_COLUMNS)
        out = pd.concat(frames, ignore_index=True)
        for col in _BAR_COLUMNS:
            if col not in out.columns:
                out[col] = np.nan
        return pd.DataFrame(out[_BAR_COLUMNS])
    return lake.sql(
        f"SELECT {', '.join(_BAR_COLUMNS)} FROM {bars_relation(lake, tickers, interval)} "
        "WHERE ticker = ANY(?) AND interval = ? AND timestamp BETWEEN ? AND ? "
        "ORDER BY ticker, timestamp",
        [tickers, interval.code, start, end],
    )


def members_on(membership: pd.DataFrame | None, tickers: Any, stamps: Any) -> np.ndarray:
    """One flag per pair of ``tickers`` and ``stamps``: the ticker was a
    member on the stamp's day, from ``start_date`` up to the day before
    ``end_date`` (docs/universes.md). Everyone is without ``membership``.
    Each span looks only at its own ticker's rows, so the work grows with
    the rows and not with members times rows."""
    days = pd.DatetimeIndex(pd.to_datetime(stamps)).normalize()
    if membership is None:
        return np.ones(len(days), dtype=bool)
    mask = np.zeros(len(days), dtype=bool)
    codes, names = pd.factorize(np.asarray(tickers, dtype=object), use_na_sentinel=False)
    order = np.argsort(codes, kind="stable")
    ends = np.cumsum(np.bincount(codes, minlength=len(names)))
    rows_of = {str(name): order[ends[i - 1] if i else 0 : ends[i]] for i, name in enumerate(names)}
    for ticker, lo, hi in membership_spans(membership):
        rows = rows_of.get(ticker)
        if rows is not None:
            mine = days[rows]
            mask[rows] |= np.asarray((mine >= lo.floor("D")) & (mine < hi))
    return mask


def member_grid(
    membership: pd.DataFrame | None, names: Sequence[str], stamps: pd.DatetimeIndex
) -> np.ndarray:
    """:func:`members_on` for every one of ``stamps`` (rows) and ``names``
    (columns)."""
    flat = members_on(
        membership,
        np.tile(np.asarray(names, dtype=object), len(stamps)),
        np.repeat(np.asarray(stamps), len(names)),
    )
    return flat.reshape(len(stamps), len(names))


def membership_spans(membership: pd.DataFrame) -> list[tuple[str, pd.Timestamp, pd.Timestamp]]:
    """``(ticker, first day, end day)`` per span; the end day is exclusive
    and an open span ends at ``Timestamp.max``."""
    out: list[tuple[str, pd.Timestamp, pd.Timestamp]] = []
    for ticker, start, end in zip(
        membership["ticker"], membership["start_date"], membership["end_date"], strict=True
    ):
        hi = pd.Timestamp(end) if pd.notna(end) else pd.Timestamp.max
        out.append((str(ticker), cast(pd.Timestamp, pd.Timestamp(start)), cast(pd.Timestamp, hi)))
    return out


def prepare_bars(
    bars: pd.DataFrame,
    actions: Any = None,
    membership: pd.DataFrame | None = None,
    sectors: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """The engine's input relation (see :mod:`stonks.factors.sql`) from raw
    bars: fields in fully adjusted units, ``pf``, ``vf``, ``member`` and
    ``grp_sector``. ``actions`` is a
    :class:`~stonks.core.corporate_actions.CorporateActions` (or ``None``
    for the ``adj_close`` fallback). ``sectors`` is a stamps by tickers frame
    of the sector known at each bar (:func:`sector_labels`), matched on the
    exact stamp; without it every sector is empty."""
    if bars.empty:
        out = pd.DataFrame(columns=["ticker", "timestamp", *_FIELDS, "volume", "pf", "vf"])
        out["member"] = pd.Series(dtype=bool)
        out["grp_sector"] = pd.Series(dtype=object)
        return out
    codes, names = pd.factorize(bars["ticker"].astype(str))
    stamps = pd.to_datetime(bars["timestamp"])
    order = np.lexsort((stamps.to_numpy(dtype="datetime64[us]"), codes))
    rows, codes = bars.iloc[order], codes[order]
    stamps = stamps.iloc[order].reset_index(drop=True)
    closes = rows["close"].to_numpy(dtype=float)
    adjusted = "adj_close" in rows.columns
    pf, vf = many_series_factors(
        codes,
        stamps.to_numpy(dtype="datetime64[us]"),
        closes,
        rows["adj_close"].to_numpy(dtype=float) if adjusted else np.full(len(rows), np.nan),
        lambda code: actions.for_ticker(str(names[code])) if actions is not None else [],
    )
    out = pd.DataFrame({"ticker": names.take(codes), "timestamp": stamps})
    for col in _FIELDS:
        out[col] = rows[col].to_numpy(dtype=float) * pf
    out["volume"] = rows["volume"].to_numpy(dtype=float) * vf
    out["pf"], out["vf"] = pf, vf
    out["member"] = members_on(membership, out["ticker"], out["timestamp"])
    out["grp_sector"] = _sector_column(out, sectors)
    return out


def _sector_column(rows: pd.DataFrame, sectors: pd.DataFrame | None) -> pd.Series:
    """Each row's sector at its own bar from a stamps by tickers frame. Rows
    match on their exact stamp, so an intraday bar never takes a label its
    day learned later (P12)."""
    empty = pd.Series([None] * len(rows), index=rows.index, dtype=object)
    if sectors is None or sectors.empty:
        return empty
    long = sectors.copy()
    long.index = pd.DatetimeIndex(pd.to_datetime(long.index)).as_unit("ns")
    long = long.loc[~long.index.duplicated(keep="last")]
    stacked = long.stack(future_stack=True)
    keys = pd.MultiIndex.from_arrays(
        [
            pd.DatetimeIndex(pd.to_datetime(rows["timestamp"])).as_unit("ns"),
            rows["ticker"].astype(str),
        ]
    )
    picked = stacked.reindex(keys).to_numpy(dtype=object)
    out = [v if isinstance(v, str) and v else None for v in picked]
    return pd.Series(out, index=rows.index, dtype=object)


def prepared_from_lake(
    nodes: Sequence[Node],
    lake: Any,
    tickers: Sequence[str],
    interval: Interval,
    start: datetime,
    end: datetime,
    membership: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """The :func:`prepare_bars` frame that ``nodes`` need, read from
    ``lake``. Every panel, dataset and point-in-time value starts here, so a
    formula has the same corporate actions and sectors in each of them. The
    sector of a bar is the one known at its close (P12)."""
    raw = read_bars(lake, tickers, interval, start, end)
    if raw.empty:
        return prepare_bars(raw)
    actions = LakeCorporateActions(lake).load(list(tickers))
    sectors = None
    if any("sector" in groups_of(node) for node in nodes):
        stamps = pd.DatetimeIndex(sorted(pd.to_datetime(raw["timestamp"]).unique()))
        sectors = sector_labels(lake, tickers, stamps, decision_interval=interval)
    return prepare_bars(raw, actions, membership, sectors)


# ---- evaluating -----------------------------------------------------------------------


def evaluate_each(
    nodes: Sequence[Node],
    prepared: pd.DataFrame,
    *,
    starts: Sequence[datetime] | None = None,
    wanted: pd.DatetimeIndex | None = None,
) -> Iterator[pd.DataFrame]:
    """``ticker, timestamp, value, group_fallback`` of each of ``nodes`` in
    turn, for every member row of one :func:`prepare_bars` frame. With
    ``starts`` a formula sees the bars from its own start on, and only the
    rows at ``wanted`` come back when it is given."""
    pick = "" if wanted is None else " SEMI JOIN wanted w ON v.timestamp = w.at"
    stamps = pd.DataFrame({"at": wanted if wanted is not None else pd.DatetimeIndex([])})
    con = connect_memory()
    try:
        with registered(con, "all_bars", prepared), registered(con, "wanted", stamps):
            for i, node in enumerate(nodes):
                source = "all_bars"
                if starts is not None:
                    source = "factor_bars"
                    con.execute(
                        "CREATE OR REPLACE TEMP VIEW factor_bars AS SELECT * FROM all_bars"
                        f" WHERE timestamp >= TIMESTAMP '{starts[i]:%Y-%m-%d %H:%M:%S}'"
                    )
                long = con.execute(
                    f"SELECT v.* FROM ({compile_sql(node, source)}) v{pick}"
                ).fetchdf()
                long["timestamp"] = pd.to_datetime(long["timestamp"])
                if groups_of(node):
                    _say_fallbacks(node, long)
                yield long
            con.execute("DROP VIEW IF EXISTS factor_bars")
    finally:
        con.close()


def evaluate_long(node: Node, prepared: pd.DataFrame) -> pd.DataFrame:
    """:func:`evaluate_each` of one ``node``."""
    return next(evaluate_each([node], prepared))


def evaluate(
    node: Node,
    prepared: pd.DataFrame,
    columns: Sequence[str],
    *,
    start: Any = None,
) -> pd.DataFrame:
    """The panel of ``node`` over a :func:`prepare_bars` frame: rows are the
    timestamps from ``start`` on (all when ``None``), columns ``columns``."""
    empty = pd.DataFrame(index=pd.DatetimeIndex([], name="timestamp"), columns=list(columns))
    if prepared.empty:
        return empty.astype(float)
    return _wide(evaluate_long(node, prepared), prepared, columns, start=start)


def _wide(
    long: pd.DataFrame, prepared: pd.DataFrame, columns: Sequence[str], *, start: Any
) -> pd.DataFrame:
    """The panel of an :func:`evaluate_long` frame over a non-empty
    :func:`prepare_bars` frame."""
    if start is not None:
        long = pd.DataFrame(long.loc[long["timestamp"] >= pd.Timestamp(start)])
    wide = long.pivot_table(
        index="timestamp", columns="ticker", values="value", aggfunc="first", dropna=False
    )
    stamps = pd.DatetimeIndex(sorted(prepared["timestamp"].unique()))
    if start is not None:
        stamps = stamps[stamps >= pd.Timestamp(start)]
    wide = wide.reindex(index=stamps, columns=list(columns)).astype(float)
    wide.index.name = "timestamp"
    wide.columns.name = None
    return wide


def group_fallbacks(
    node: Node,
    prepared: pd.DataFrame,
    columns: Sequence[str],
    *,
    start: Any = None,
) -> pd.DataFrame:
    """Dates by ``columns``: true where a grouped operator of ``node`` used
    the whole universe because the name's group was missing or had fewer
    than :data:`MIN_GROUP_NAMES` names on the date (REQ-LEAD-RANK-3)."""
    empty = pd.DataFrame(index=pd.DatetimeIndex([], name="timestamp"), columns=list(columns))
    if prepared.empty:
        return empty.astype(bool)
    long = evaluate_long(node, prepared)
    if start is not None:
        long = long[long["timestamp"] >= pd.Timestamp(start)]
    wide = long.pivot_table(
        index="timestamp", columns="ticker", values="group_fallback", aggfunc="max"
    )
    stamps = pd.DatetimeIndex(sorted(prepared["timestamp"].unique()))
    if start is not None:
        stamps = stamps[stamps >= pd.Timestamp(start)]
    wide = wide.reindex(index=stamps, columns=list(columns)).fillna(False).astype(bool)
    wide.index.name = "timestamp"
    wide.columns.name = None
    return wide


def panel_from_lake(node: Node, lake: Any, request: PanelRequest) -> pd.DataFrame:
    """The panel of ``node`` for ``request``, read from ``lake``. Nothing
    after ``request.end`` is read, so a label's future reads stop there."""
    warm = warmup_days(lookback(node), request.interval)
    lo = day_start(request.start - timedelta(days=warm))
    hi = day_end(request.end)
    prepared = prepared_from_lake(
        [node], lake, request.universe, request.interval, lo, hi, request.membership
    )
    _log.debug(
        "factor.panel", expression=str(node), tickers=len(request.universe), rows=len(prepared)
    )
    return evaluate(node, prepared, request.universe, start=day_start(request.start))


def _say_fallbacks(node: Node, long: pd.DataFrame) -> None:
    """Log the rows where a group was too small."""
    flagged = long["group_fallback"].fillna(False).to_numpy(dtype=bool)
    if flagged.any():
        _log.info(
            "factor.group_fallback",
            expression=str(node),
            rows=int(flagged.sum()),
            share=round(float(flagged.mean()), 4),
            min_group_names=MIN_GROUP_NAMES,
        )


def latest_values(
    node: Node,
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    *,
    interval: Interval = Interval.DAY_1,
    max_age_days: int = 10,
) -> dict[str, float]:
    """``{ticker: value}`` at each ticker's last bar complete at a decision
    on ``as_of`` (read through ``lake``, a point-in-time view in a
    backtest). A daily decision sees its own day's bar, an intraday one only
    the days before (RS-03, :func:`~stonks.strategies._common.visible_cutoff`).
    A ticker whose last bar is older than ``max_age_days`` (delisted,
    halted) or whose value is empty is left out."""
    return latest_values_each(
        [node], lake, tickers, as_of, interval=interval, max_age_days=max_age_days
    )[0]


def latest_values_each(
    nodes: Sequence[Node],
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    *,
    interval: Interval = Interval.DAY_1,
    max_age_days: int = 10,
) -> list[dict[str, float]]:
    """:func:`latest_values` of each of ``nodes``, with one read of the bars
    for all of them."""
    if not tickers or not nodes:
        return [{} for _ in nodes]
    at = as_datetime(as_of)
    starts = [
        day_start(at.date() - timedelta(days=warmup_days(lookback(n), interval) + max_age_days))
        for n in nodes
    ]
    prepared = prepared_from_lake(
        nodes, lake, tickers, interval, min(starts), visible_cutoff(at, interval)
    )
    if prepared.empty:
        return [{} for _ in nodes]
    oldest = at - timedelta(days=max_age_days + 1)
    return [_newest(long, oldest) for long in evaluate_each(nodes, prepared, starts=starts)]


def _newest(long: pd.DataFrame, oldest: datetime) -> dict[str, float]:
    """Each ticker's value on its last row, when that is not before ``oldest``."""
    last = long.sort_values("timestamp").groupby("ticker", sort=False).tail(1)
    out: dict[str, float] = {}
    for ticker, stamp, value in zip(last["ticker"], last["timestamp"], last["value"], strict=True):
        if stamp >= oldest and value is not None and math.isfinite(value):
            out[str(ticker)] = float(value)
    return out


def membership_frame(spans: Mapping[str, Sequence[tuple[date, date | None]]]) -> pd.DataFrame:
    """A ``membership`` frame from ``{ticker: [(start, end), ...]}``."""
    rows = [
        {"ticker": t, "start_date": lo, "end_date": hi}
        for t, ranges in spans.items()
        for lo, hi in ranges
    ]
    return pd.DataFrame(rows, columns=["ticker", "start_date", "end_date"])
