"""The newest value of many formulas over many tickers, from one read
(REQ-UNIV-SCR-12).

:func:`stonks.factors.engine.latest_values` answers one formula for a
decision: it reads the bars, adjusts them ticker by ticker and evaluates
the whole window. A screen asks for several formulas over thousands of
tickers on one date. :class:`LatestValues` reads their bars once, adjusts
them as whole columns and lets the SQL return only each ticker's last bar.
Both give the same values (``tests/unit/test_factor_latest.py``).

Plain lakes only. A formula with a ``sector`` group needs each day's label
and a point-in-time view reads through its own methods, so both stay with
``latest_values``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.timeutil import day_start
from stonks.factors.engine import latest_values, warmup_days
from stonks.factors.expression import Node, groups_of, lookback
from stonks.factors.sql import compile_sql
from stonks.features.price_adjustment import many_series_factors
from stonks.store.bars import bars_relation
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.duck import connect_memory, registered
from stonks.strategies._common import as_datetime, visible_cutoff

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

__all__ = ["LatestValues"]

_PRICES = ("open", "high", "low", "close")


class LatestValues:
    """Formula values at each ticker's last bar complete at ``as_of``."""

    def __init__(
        self,
        lake: DuckDBLake,
        tickers: Sequence[str],
        as_of: Any,
        *,
        interval: Interval = Interval.DAY_1,
        max_age_days: int = 10,
    ) -> None:
        self._lake = lake
        self._tickers = list(dict.fromkeys(tickers))
        self._at = as_datetime(as_of)
        self._interval = interval
        self._max_age = max_age_days
        #: The adjusted bars read so far and the day they start on. ``ticker``
        #: holds the position in :attr:`_tickers`, not the code itself.
        self._bars: pd.DataFrame | None = None
        self._from: datetime | None = None

    def values(self, node: Node) -> dict[str, float]:
        """``{ticker: value}``. A ticker whose last bar is older than
        ``max_age_days`` or whose value is empty is left out."""
        if not self._tickers:
            return {}
        if "sector" in groups_of(node):
            return latest_values(
                node,
                self._lake,
                self._tickers,
                self._at,
                interval=self._interval,
                max_age_days=self._max_age,
            )
        warm = warmup_days(lookback(node), self._interval) + self._max_age
        start = day_start(self._at.date() - timedelta(days=warm))
        bars = self._adjusted(start)
        if bars.empty:
            return {}
        oldest = self._at - timedelta(days=self._max_age + 1)
        # the formula reads the same window it reads on its own
        source = "(SELECT *, TRUE AS member, CAST(NULL AS VARCHAR) AS grp_sector"
        source += f" FROM latest_bars WHERE timestamp >= TIMESTAMP '{start}')"
        con = connect_memory()
        try:
            with registered(con, "latest_bars", bars):
                rows = con.execute(
                    "SELECT ticker, arg_max_null(value, timestamp) AS value"
                    f" FROM ({compile_sql(node, source)})"
                    " GROUP BY ticker HAVING max(timestamp) >= ?",
                    [oldest],
                ).fetchall()
        finally:
            con.close()
        return {
            self._tickers[i]: float(value)
            for i, value in sorted(rows)
            if value is not None and math.isfinite(value)
        }

    def _adjusted(self, start: datetime) -> pd.DataFrame:
        if self._bars is not None and self._from is not None and self._from <= start:
            return self._bars
        self._bars, self._from = self._read(start), start
        return self._bars

    def _read(self, start: datetime) -> pd.DataFrame:
        """Every bar from ``start`` on, by ticker and time, its fields fully
        adjusted, with the factors ``pf`` and ``vf``."""
        wanted = pd.DataFrame(
            {"code": np.arange(len(self._tickers), dtype="int32"), "name": self._tickers}
        )
        con = self._lake.con
        with registered(con, "_latest_tickers", wanted):
            raw = con.execute(
                "SELECT w.code AS ticker, b.timestamp, b.open, b.high, b.low, b.close,"
                " b.adj_close, CAST(b.volume AS DOUBLE) AS volume"
                f" FROM {bars_relation(self._lake, self._tickers, self._interval)} b"
                " JOIN _latest_tickers w ON w.name = b.ticker"
                " WHERE b.ticker = ANY(?) AND b.interval = ? AND b.timestamp BETWEEN ? AND ?"
                " ORDER BY w.code, b.timestamp",
                [
                    self._tickers,
                    self._interval.code,
                    start,
                    visible_cutoff(self._at, self._interval),
                ],
            ).fetchdf()
        if raw.empty:
            return raw
        codes = raw["ticker"].to_numpy()
        present = [self._tickers[i] for i in np.unique(codes)]
        actions = LakeCorporateActions(self._lake).load(present)
        pf, vf = many_series_factors(
            codes,
            raw["timestamp"].to_numpy(dtype="datetime64[us]"),
            raw["close"].to_numpy(dtype=float),
            raw["adj_close"].to_numpy(dtype=float),
            lambda code: actions.for_ticker(self._tickers[code]),
        )
        out = {"ticker": codes, "timestamp": raw["timestamp"]}
        for col in _PRICES:
            out[col] = raw[col].to_numpy(dtype=float) * pf
        out["volume"] = raw["volume"].to_numpy(dtype=float) * vf
        return pd.DataFrame(out | {"pf": pf, "vf": vf})
