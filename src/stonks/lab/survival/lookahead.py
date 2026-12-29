"""Look-ahead and warm-up check (REQ-LAB-SURV-18, principle P12).

The engine hands a strategy a point-in-time view at every decision, so a
strategy cannot read the future through it. A strategy can still peek in
other ways: it can keep the raw lake from ``fit``, reach the lake behind
the view, or learn future prices while fitting. This test catches all of
them from the outside, without reading the strategy's code:

1. Pick ``n_cuts`` decision bars spread evenly over the scoring window
   (the validation window by default).
2. For each cut point ``t``, build a fresh copy of the strategy on the
   whole lake and score every universe ticker at ``t``.
3. Build another fresh copy on a lake that holds only what was known at
   ``t``: bars of every interval up to the last one visible at the
   decision, and dated rows (filings, versions, dividends, macro prints,
   news, ...) up to the decision. A figure's first version stays even
   when it was seen later, as the view shows it then too (statement,
   macro and sector versions). Score the same tickers at ``t``.
4. A signal is a ticker where either side gave a score. It is a mismatch
   when the two scores differ (beyond ``tolerance``, relative) or only one
   side has a score. An honest strategy cannot tell the two lakes apart,
   so any mismatch means it used data from after ``t``.

Strategies with a ``fit`` of their own are fitted on each lake, so look-ahead
learned while fitting shows up too. A fit that is not deterministic (an
unseeded model) makes its own mismatches: seed it.

The warm-up check keeps only the last ``warmup_bars`` bars before each cut
point and scores again with the whole-lake copy. A score that moves means
the strategy's value depends on how far back the data starts (an average
anchored at the first bar, a recursive filter that has not settled). It is
reported for information, and fails the test only when
``max_warmup_share`` is set. ``warmup_bars=0`` turns it off.

The test never writes to the run's lake: both cut lakes are in-memory
copies of the universe's data. The cut lake is cut from the latest point
backwards and the warm-up lake is trimmed from the earliest point
forwards, so each needs only one copy.

The idea comes from Freqtrade's look-ahead and recursive analysis. No code
was taken from it (GPL): see docs/design/open-source-adopt-or-build.md.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.core.timeutil import day_end
from stonks.lab.dataset import ScoringWindow, data_tickers, scoring_window
from stonks.lab.lake_copy import copy_universe_lake
from stonks.lab.tuning.base import fitted_strategy
from stonks.logging import get_logger
from stonks.store.bars import bars_relation
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.store.statement_versions import STATEMENT_KEY
from stonks.strategies._common import decision_interval

_log = get_logger("stonks.lab.survival.lookahead")

#: Never cut: bar bookkeeping, settings and membership (an exit dated
#: later reads as still open at a decision, so the view needs the row).
_UNCUT_TABLES = frozenset(
    {
        "bars",
        "bar_series",
        "bar_series_writes",
        "bar_partitions",
        "bar_fetch_ranges",
        "stream_bars",
        "lake_settings",
        "lake_restores",
        "instruments",
        "instrument_ids",
        "universe_definitions",
        "universe_membership",
        "universe_refresh_failures",
        "index_constituent_changes",
        "index_constituent_snapshots",
        "schema_migrations",
        "ingest_runs",
    }
)

#: The column that says when a row became known, in order of preference,
#: and what it is compared with: ``reach`` (the close of the decision bar)
#: or ``day`` (the last day whose rows are known). Rows stamped later are
#: removed from the cut lake. The point-in-time view never shows such a
#: row, so an honest strategy reads the same data on both lakes.
_STAMP_COLUMNS: tuple[tuple[str, str], ...] = (
    ("known_at", "reach"),
    ("published_at", "reach"),
    ("event_time", "reach"),
    ("filing_date", "day"),
    ("report_date", "day"),
    ("ex_date", "day"),
    ("observation_date", "day"),
    ("snapshot_date", "day"),
    ("rating_date", "day"),
    ("transaction_date", "day"),
    ("date", "day"),
)

#: Version tables whose first version the point-in-time view shows even
#: when it was seen after the decision (it is the oldest value there is),
#: with the columns that name one figure. The cut keeps that first version
#: and drops only later versions seen after the decision.
_FIRST_VERSION_KEYS: dict[str, tuple[str, ...]] = {
    "income_statement_versions": STATEMENT_KEY,
    "balance_sheet_versions": STATEMENT_KEY,
    "cash_flow_statement_versions": STATEMENT_KEY,
    "macro_indicators_versions": ("country_iso", "indicator", "observation_date"),
    "instrument_sector_versions": ("ticker",),
}

_ERROR = object()


class LookAheadTest:
    id = "lookahead"
    progress_label = "Look-ahead check"
    #: Share of the suite's progress bar: it scores the universe twice per
    #: cut point and refits strategies that learn.
    progress_weight = 2

    #: Plain words for each option, shown by the console's options editor.
    option_help: ClassVar[dict[str, str]] = {
        "n_cuts": "How many decision days to cut the data at and check.",
        "tolerance": "Largest relative difference between two scores that still counts as equal.",
        "max_mismatch_share": "Largest share of signals that may change when later data is removed.",
        "warmup_bars": "Bars of history kept for the warm-up check. 0 turns it off.",
        "max_warmup_share": (
            "Largest share of signals that may change with less history. Empty reports only."
        ),
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(
        self,
        n_cuts: int = 8,
        tolerance: float = 1e-9,
        max_mismatch_share: float = 0.0,
        warmup_bars: int = 250,
        max_warmup_share: float | None = None,
        window: ScoringWindow = "val",
    ) -> None:
        if n_cuts < 1:
            raise ValueError("n_cuts must be >= 1")
        if tolerance < 0:
            raise ValueError("tolerance must be >= 0")
        if not 0.0 <= max_mismatch_share <= 1.0:
            raise ValueError("max_mismatch_share must be between 0 and 1")
        if warmup_bars < 0:
            raise ValueError("warmup_bars must be >= 0")
        if max_warmup_share is not None and not 0.0 <= max_warmup_share <= 1.0:
            raise ValueError("max_warmup_share must be between 0 and 1")
        if window not in ("val", "full"):
            raise ValueError(f"window must be 'val' or 'full', got {window!r}")
        self._n_cuts = n_cuts
        self._tol = tolerance
        self._max_share = max_mismatch_share
        self._warmup = warmup_bars
        self._max_warmup = max_warmup_share
        self._window: ScoringWindow = window

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        window = scoring_window(context, strategy, self._window)
        interval: Interval = getattr(context, "interval", Interval.DAY_1)
        universe = [str(t) for t in context.universe]
        tickers = data_tickers(context)
        stamps = _decision_stamps(context.lake, universe, interval, window[1])
        in_window = [s for s in stamps if s.date() >= window[0]]
        cuts = _spread(in_window, self._n_cuts)
        _log.info("lookahead.start", cuts=len(cuts), window=[str(w) for w in window])

        build = _builder(strategy, context)
        bars = _bars_up_to(context.lake, tickers, window[1])
        full_scores: dict[datetime, dict[str, Any]] = {}
        instances: dict[datetime, Strategy] = {}
        for t in cuts:
            instances[t] = build(context.lake)
            full_scores[t] = _scores(instances[t], context.lake, universe, t, interval)

        mismatches: list[tuple[datetime, str]] = []
        checked = 0
        with _lake_copy(context.lake, tickers, bars) as cut_lake:
            for t in sorted(cuts, reverse=True):
                _cut(cut_lake, t, interval)
                cut_scores = _scores(build(cut_lake), cut_lake, universe, t, interval)
                for ticker in universe:
                    a, b = full_scores[t][ticker], cut_scores[ticker]
                    if a is None and b is None:
                        continue
                    checked += 1
                    if not _same(a, b, self._tol):
                        mismatches.append((t, ticker))

        warm_checked, warm_mismatches = 0, 0
        if self._warmup > 0:
            with _lake_copy(context.lake, tickers, bars) as warm_lake:
                for t in sorted(cuts):
                    i = stamps.index(t)
                    if i - self._warmup <= 0:
                        continue  # less history than the warm-up: nothing to drop
                    _trim_before(warm_lake, stamps[i - self._warmup])
                    warm = _scores(instances[t], warm_lake, universe, t, interval)
                    for ticker in universe:
                        a, b = full_scores[t][ticker], warm[ticker]
                        if a is None and b is None:
                            continue
                        warm_checked += 1
                        warm_mismatches += not _same(a, b, self._tol)

        share = len(mismatches) / checked if checked else 0.0
        warm_share = warm_mismatches / warm_checked if warm_checked else 0.0
        passed = checked > 0 and share <= self._max_share
        if self._max_warmup is not None and warm_share > self._max_warmup:
            passed = False
        metrics = {
            "cuts": float(len(cuts)),
            "signals_checked": float(checked),
            "lookahead_mismatches": float(len(mismatches)),
            "lookahead_share": share,
            "warmup_bars": float(self._warmup),
            "warmup_checked": float(warm_checked),
            "warmup_mismatches": float(warm_mismatches),
            "warmup_share": warm_share,
        }
        return SurvivalReport(
            test_id=self.id,
            passed=passed,
            metrics=metrics,
            notes=_notes(
                len(cuts), checked, mismatches, self._warmup, warm_checked, warm_mismatches
            ),
        )


# ---- the strategy -----------------------------------------------------------


def _builder(strategy: Strategy, context: Any) -> Callable[[Any], Strategy]:
    """A fresh copy of ``strategy`` (same class and params, the run's
    costs) fitted on the given lake. A strategy without a ``fit`` of its
    own fits in no time."""
    cls = type(strategy)
    params = dict(getattr(strategy, "params", {}) or {})
    costs = getattr(context, "costs", None)

    def build(lake: Any) -> Strategy:
        dataset = context if lake is context.lake else dataclasses.replace(context, lake=lake)
        return fitted_strategy(cls, params, dataset, costs=costs)

    return build


def _scores(
    strategy: Strategy, lake: Any, universe: Sequence[str], as_of: datetime, interval: Interval
) -> dict[str, Any]:
    """Each ticker's score at ``as_of`` through a point-in-time view of
    ``lake``, as the engine asks for it: ``None`` for no signal, a float,
    or :data:`_ERROR` when the strategy raised."""
    # the engine hands strategies this view in place of the lake (BL-49)
    view: Any = PitSession(lake, listed=universe).at(as_of, decision_interval=interval)
    out: dict[str, Any] = {}
    with decision_interval(interval):
        for ticker in universe:
            try:
                value = strategy.estimate_return(ticker, as_of, view)
            except Exception as exc:  # a peeking strategy may run off the cut data
                _log.debug("lookahead.raised", ticker=ticker, as_of=str(as_of), error=str(exc))
                out[ticker] = _ERROR
                continue
            if value is None:
                out[ticker] = None
            else:
                v = float(value)
                out[ticker] = v if math.isfinite(v) else None
    return out


def _same(a: Any, b: Any, tol: float) -> bool:
    if a is None or b is None or a is _ERROR or b is _ERROR:
        return a is b
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


# ---- the lakes --------------------------------------------------------------


def _decision_stamps(
    lake: DuckDBLake, universe: Sequence[str], interval: Interval, end: date
) -> list[datetime]:
    """Every bar stamp of the decision interval for the universe, up to
    the window end, oldest first (history before the window included)."""
    frame = lake.sql(
        f"""
        SELECT DISTINCT timestamp
          FROM {bars_relation(lake, list(universe), interval)}
         WHERE ticker = ANY(?) AND interval = ? AND timestamp <= ?
         ORDER BY timestamp
        """,
        [list(universe), interval.code, day_end(end)],
    )
    return [ts.to_pydatetime() for ts in pd.DatetimeIndex(frame["timestamp"])]


def _spread(stamps: Sequence[datetime], n: int) -> list[datetime]:
    """Up to ``n`` stamps spread evenly from the first to the last."""
    if not stamps:
        return []
    picks = np.unique(np.linspace(0, len(stamps) - 1, min(n, len(stamps))).round().astype(int))
    return [stamps[int(i)] for i in picks]


def _bars_up_to(lake: DuckDBLake, tickers: Sequence[str], end: date) -> pd.DataFrame:
    """Every bar (all intervals) of ``tickers`` up to the end of ``end``."""
    return lake.sql(
        f"""
        SELECT ticker, timestamp, interval, open, high, low, close, adj_close, volume
          FROM {bars_relation(lake, list(tickers))}
         WHERE ticker = ANY(?) AND timestamp <= ?
         ORDER BY ticker, interval, timestamp
        """,
        [list(tickers), day_end(end)],
    )


@contextmanager
def _lake_copy(
    source: DuckDBLake, tickers: Sequence[str], bars: pd.DataFrame
) -> Iterator[DuckDBLake]:
    """An in-memory copy of the universe's tables holding ``bars``, closed
    on exit."""
    lake = copy_universe_lake(source, tickers)
    try:
        for code, frame in bars.groupby("interval", sort=False):
            lake.upsert_bars(frame, interval=Interval.parse(str(code)))
        yield lake
    finally:
        lake.close()


def _cut(lake: DuckDBLake, as_of: datetime, interval: Interval) -> None:
    """Remove from ``lake`` everything not known at a decision on the bar
    starting ``as_of``: later bars of every interval and later dated rows."""
    view = PitSession(lake).at(as_of, decision_interval=interval)
    codes = [str(r[0]) for r in lake.con.execute("SELECT DISTINCT interval FROM bars").fetchall()]
    for code in codes:
        cutoff = view.bar_cutoff(Interval.parse(code))
        lake.con.execute("DELETE FROM bars WHERE interval = ? AND timestamp > ?", [code, cutoff])
    bounds = {"reach": view.reach, "day": view.known_through}
    for table, column, kind in _stamped_tables(lake):
        try:
            first_key = _FIRST_VERSION_KEYS.get(table) if column == "known_at" else None
            if first_key:
                _cut_later_versions(lake, table, first_key, bounds[kind])
                continue
            lake.con.execute(f'DELETE FROM "{table}" WHERE "{column}" > ?', [bounds[kind]])
        except Exception as exc:  # an odd column type: keep the rows, log it
            _log.warning("lookahead.cut_skipped", table=table, column=column, error=str(exc))


def _cut_later_versions(lake: DuckDBLake, table: str, key: Sequence[str], bound: datetime) -> None:
    """Drop the versions of ``table`` seen after ``bound``, except each
    figure's first version (the view shows it at every decision)."""
    partition = ", ".join(f'"{c}"' for c in key)
    lake.con.execute(
        f'DELETE FROM "{table}" WHERE rowid IN ('
        "SELECT rowid FROM (SELECT rowid, known_at,"
        f" MIN(known_at) OVER (PARTITION BY {partition}) AS first_seen"
        f' FROM "{table}") WHERE known_at > ? AND known_at > first_seen)',
        [bound],
    )


def _trim_before(lake: DuckDBLake, first: datetime) -> None:
    """Drop every bar stamped before ``first`` (the warm-up start)."""
    lake.con.execute("DELETE FROM bars WHERE timestamp < ?", [first])


def _stamped_tables(lake: DuckDBLake) -> list[tuple[str, str, str]]:
    """``(table, column, kind)`` for every base table with a known-time
    column (:data:`_STAMP_COLUMNS`), skipping :data:`_UNCUT_TABLES`."""
    rows = lake.con.execute(
        "SELECT c.table_name, c.column_name"
        "  FROM information_schema.columns c"
        "  JOIN information_schema.tables t"
        "    ON t.table_schema = c.table_schema AND t.table_name = c.table_name"
        " WHERE c.table_schema = 'main' AND t.table_type = 'BASE TABLE'"
    ).fetchall()
    columns: dict[str, set[str]] = {}
    for table, column in rows:
        columns.setdefault(str(table), set()).add(str(column))
    out: list[tuple[str, str, str]] = []
    for table in sorted(columns):
        if table in _UNCUT_TABLES:
            continue
        for column, kind in _STAMP_COLUMNS:
            if column in columns[table]:
                out.append((table, column, kind))
                break
    return out


# ---- the words --------------------------------------------------------------


def _notes(
    cuts: int,
    checked: int,
    mismatches: Sequence[tuple[datetime, str]],
    warmup: int,
    warm_checked: int,
    warm_mismatches: int,
) -> str:
    if not checked:
        return (
            f"No signals on the {cuts} days checked, so look-ahead could not be checked. "
            "Try the full window or more cut points."
        )
    if mismatches:
        when, ticker = min(mismatches)
        head = (
            f"Look-ahead found: {len(mismatches)} of {checked} signals changed when the data "
            f"after the decision was removed. First: {ticker} on {when.date()}."
        )
    else:
        head = (
            f"No look-ahead: all {checked} signals on {cuts} days stayed the same "
            "with the data after each decision removed."
        )
    if warmup <= 0:
        return head
    if not warm_checked:
        return f"{head} Warm-up not checked: less than {warmup} bars of history."
    if warm_mismatches:
        return (
            f"{head} Warm-up: {warm_mismatches} of {warm_checked} signals changed with only "
            f"{warmup} bars of history, so results depend on where the data starts."
        )
    return f"{head} Warm-up: {warmup} bars of history are enough."
